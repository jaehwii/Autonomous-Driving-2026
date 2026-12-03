'''
    GPU-batched copy of the training simulator (utils/env.py F1Wrapper over f1tenth_gym), MiniSim style:
    every environment's state is a row of (N, ...) tensors on one device, step / reset work on all of them at
    once with masks, nothing loops over environments.

        TrackBank   every track of the run on the device: squared distance field of the occupancy (int16, exact:
                    the CPU's scipy EDT is resolution * sqrt(integer)), centerline cubic spline (scipy's own
                    coefficients) and polyline, race line + speed plan of utils/preview.TrackPreview, corridor
                    widths, start-pose data, the reference-lap table of the lap bonus
        GpuVecEnv   N environments: per-episode sim2real draws (F1Wrapper._apply_sim2real incl. HARD_PROB),
                    steering / speed delay, servo, speed loop (gain, a_max / a_brake, start kick, slew limit,
                    command scale), single-track model with RK4 (f1tenth_gym dynamic_models.vehicle_dynamics_st),
                    1080-beam lidar by sphere tracing on the distance field (laser_models.get_scan), TTC + footprint
                    collision, frenet progress (cartesian_to_frenet2 incl. its Nelder-Mead projection), laps,
                    success, stuck, time limit, observation (lidar bins + noise, speed, action history, speed
                    limit, track preview + localization noise), F1Wrapper.calc_reward, privileged critic input,
                    auto-reset with training_mix families and track weights
        GymVecAdapter  numpy view with the AsyncVectorEnv interface train_ppo_s2r.py uses (final_info, set_attr, call)

    Everything that the CPU simulator computes in float64 is float64 here (dynamics, projections, lidar in
    `lidar_dtype=torch.float64`); see tools_gpu/parity_test.py for the measured differences.
    The existing CPU environment is not changed or imported at run time except for its defaults / helpers.

    Use in train_ppo_s2r.py (not wired in yet):
        venv = make_training_env(IL.get_args([]), env_config(args), N, seed=args.seed, bank_cache='results/gpu_bank_cache')
    replaces gym.vector.AsyncVectorEnv([make_env ...]): same reset / step / info['final_info'] / set_attr / call
    interface (GymVecAdapter). For the full speed keep the rollout on the GPU instead (GpuVecEnv directly: obs,
    rewards, dones, info tensors; the per-env Python loops of the rollout over N become tensor ops).
'''
import math
import os

import numpy as np
import torch

try:
    import triton
    import triton.language as tl
    HAVE_TRITON = True
except Exception:          # CPU-only torch: the torch reference paths are used
    HAVE_TRITON = False

TWO_PI = 2.0 * np.pi
G = 9.81
REAR_GRIP_RATIO = 1.15         # f1tenth_gym dynamic_models.REAR_GRIP_RATIO
STEER_P_GAIN = 40.0            # dynamic_models.STEER_P_GAIN
SPEED_P_GAIN = 10.0
RAW_BEAMS = 1080
FOV = 4.7                      # RaceCar default fov [rad]
THETA_DIS = 2000
SCAN_EPS = 0.0001
SCAN_MAX = 30.0
TTC_THRESH = 0.005


# ===================================================================================================== helpers
def _pad_stack(arrays, value=0.0, dtype=np.float64):
    n = max(len(a) for a in arrays)
    shape = (len(arrays), n) + tuple(np.asarray(arrays[0]).shape[1:])
    out = np.full(shape, value, dtype=dtype)
    for i, a in enumerate(arrays):
        out[i, :len(a)] = a
    return out


def python_floordiv(a, b):
    '''Python's float // (fmod based), elementwise on tensors'''
    mod = torch.fmod(a, b)
    div = (a - mod) / b
    fd = torch.floor(div)
    return fd + ((div - fd) > 0.5).to(a.dtype)


def wrap_pi(a):
    return torch.remainder(a + np.pi, TWO_PI) - np.pi


# ===================================================================================================== track bank
class TrackBank:
    '''
        All tracks of a run as padded tensors on `device`. Built from the same objects the CPU env builds
        (utils.track_gen.to_track -> gym Track with scipy splines, utils.preview.TrackPreview), so the numbers
        are the CPU's own.
    '''

    def __init__(self, paths, device, preview_cfg, lidar_cfg=None, ref_grid=None, verbose=True):
        from scipy.ndimage import distance_transform_edt
        from utils.track_gen import to_track
        from utils.preview import TrackPreview
        self.paths = [os.path.abspath(p) for p in paths]
        self.names = [os.path.basename(p) for p in self.paths]
        self.device = torch.device(device)
        self.T = len(paths)
        dev = self.device
        flat, offs, H, W, res, org = [], [], [], [], [], []
        cl_brk, cl_coef, cl_pts, cl_s, cl_xy, wl, wr = [], [], [], [], [], [], []
        rl_xy_raw = []
        pv = dict(xy=[], heading=[], k=[], v=[], n=[], ds=[], L=[])
        total = 0
        self.free_is_nonzero = True
        for ti, p in enumerate(self.paths):
            track = to_track(p)
            with np.load(p) as z:
                occ = np.asarray(z['occupancy'])
                resolution = float(z['resolution'])
                origin = np.asarray(z['origin'], np.float64)
            # lidar distance field: scipy EDT of the float occupancy (nonzero = free), as ScanSimulator2D.set_map
            # scipy's EDT is sqrt(integer squared cell distance), correctly rounded: squaring and rounding gets the
            # integer back, and resolution * sqrt(d2) on the device is then the CPU's distance bit for bit (checked)
            dist = distance_transform_edt(track.occupancy_map)
            d2 = np.rint(dist * dist).astype(np.int64)
            if d2.max() > 32767:
                raise ValueError(f'{p}: distance field too large for int16')
            if not np.array_equal(resolution * dist, resolution * np.sqrt(d2.astype(np.float64))):
                raise AssertionError('distance field mismatch vs scipy EDT')
            if not np.array_equal(occ > 128, track.occupancy_map != 0):
                self.free_is_nonzero = False
            flat.append(torch.from_numpy(d2.astype(np.int16).reshape(-1)))
            offs.append(total)
            total += d2.size
            H.append(occ.shape[0]); W.append(occ.shape[1]); res.append(resolution); org.append(origin)
            # centerline (Track.centerline.spline: CubicSpline2D through float32 points)
            sp = track.centerline.spline
            cl_brk.append(np.asarray(sp.spline.x, np.float64))
            cl_coef.append(np.transpose(np.asarray(sp.spline.c, np.float64), (1, 0, 2)))      # (m, 4, 2)
            cl_pts.append(np.asarray(sp.points, np.float32))
            cl_s.append(np.asarray(sp.s, np.float64))
            cl_xy.append(np.stack([track.centerline.xs, track.centerline.ys], 1).astype(np.float64))
            wl.append(np.asarray(track.w_left, np.float64)); wr.append(np.asarray(track.w_right, np.float64))
            rl_xy_raw.append(np.stack([track.raceline.xs, track.raceline.ys], 1).astype(np.float64))
            tp = TrackPreview(rl_xy_raw[-1], preview_cfg)
            pv['xy'].append(tp.xy); pv['heading'].append(tp.heading); pv['k'].append(tp.k); pv['v'].append(tp.v)
            pv['n'].append(tp.n); pv['ds'].append(tp.ds); pv['L'].append(tp.L)
            if verbose and (ti + 1) % 50 == 0:
                print(f'[TrackBank] {ti + 1}/{self.T} tracks', flush=True)
        self.d2 = torch.cat(flat).to(dev)
        self.cells = total
        i64 = lambda a: torch.as_tensor(np.asarray(a), dtype=torch.int64, device=dev)
        f64 = lambda a: torch.as_tensor(np.asarray(a), dtype=torch.float64, device=dev)
        self.off, self.H, self.W = i64(offs), i64(H), i64(W)
        self.res = f64(res)
        org = np.stack(org)
        self.ox, self.oy = f64(org[:, 0]), f64(org[:, 1])
        self.oc, self.os_ = f64(np.cos(org[:, 2])), f64(np.sin(org[:, 2]))
        self.Wres = f64([w * r for w, r in zip(W, res)])          # `width * resolution` as in xy_2_rc
        self.Hres = f64([h * r for h, r in zip(H, res)])
        self.last = i64([o + h * w - 1 for o, h, w in zip(offs, H, W)])      # dt[-1, -1] for points off the map
        self.org_x, self.org_y = f64(org[:, 0]), f64(org[:, 1])
        # centerline spline
        self.cl_nseg = i64([len(b) - 1 for b in cl_brk])
        self.cl_brk = f64(_pad_stack(cl_brk, np.inf))
        self.cl_coef = f64(_pad_stack(cl_coef, 0.0))
        self.cl_L = f64([b[-1] for b in cl_brk])
        self.bsteps = int(np.ceil(np.log2(max(len(b) for b in cl_brk)))) + 1
        self.cl_pts = torch.as_tensor(_pad_stack(cl_pts, 0.0, np.float32), device=dev)     # closed polyline (n+1, 2)
        self.cl_npts = i64([len(a) for a in cl_pts])
        self.cl_s = f64(_pad_stack(cl_s, np.inf))
        self.cl_xy = f64(_pad_stack(cl_xy, 0.0))
        self.cl_n = i64([len(a) for a in cl_xy])
        self.w_left, self.w_right = f64(_pad_stack(wl, 0.0)), f64(_pad_stack(wr, 0.0))
        self.w_n = i64([len(a) for a in wl])
        self.rl_raw = f64(_pad_stack(rl_xy_raw, np.inf))           # raw race line (start poses)
        self.rl_raw_n = i64([len(a) for a in rl_xy_raw])
        # preview race line
        self.pv_xy = f64(_pad_stack(pv['xy'], np.inf))
        self.pv_heading, self.pv_k, self.pv_v = (f64(_pad_stack(pv[k], 0.0)) for k in ('heading', 'k', 'v'))
        self.pv_n, self.pv_ds, self.pv_L = i64(pv['n']), f64(pv['ds']), f64(pv['L'])
        self.preview_cfg = preview_cfg
        ck = [np.round(np.asarray(preview_cfg['curv_ahead']) / ds).astype(int) for ds in pv['ds']]
        cv = [np.round(np.asarray(preview_cfg['speed_ahead']) / ds).astype(int) for ds in pv['ds']]
        self.pv_ck, self.pv_cv = i64(np.stack(ck)), i64(np.stack(cv))
        self.pv_w = i64([int(2.5 / ds) for ds in pv['ds']])        # TrackPreview.WINDOW
        self.pv_wmax = max(int(2.5 / ds) for ds in pv['ds'])
        self.pv_ds_min = min(pv['ds'])
        # bounding circles of groups of race-line points / centerline segments (exact nearest search)
        self._groups()
        # gym `length` for laps_steps: Track.centerline.spline.s[-1]
        self.rl_raw_np = rl_xy_raw
        self.ref_grid = None
        if ref_grid is not None:
            self.build_ref_grid(**ref_grid)

    GROUP = 32
    VERSION = 1

    def _groups(self):
        '''centers / radii of consecutive groups of GROUP preview points and GROUP centerline segments'''
        g = self.GROUP
        dev = self.device

        def circles(pts, npts):            # pts (T, M, 2) float64 with inf padding beyond npts
            T, M, _ = pts.shape
            ng = (M + g - 1) // g
            P = torch.full((T, ng * g, 2), float('nan'), dtype=torch.float64, device=dev)
            P[:, :M] = pts
            idx = torch.arange(ng * g, device=dev)
            P[idx[None, :].expand(T, -1) >= npts[:, None]] = float('nan')
            P = P.view(T, ng, g, 2)
            lo = torch.nan_to_num(P, nan=float('inf')).amin(2)
            hi = torch.nan_to_num(P, nan=float('-inf')).amax(2)
            c = (lo + hi) / 2
            r = torch.sqrt(torch.nan_to_num(((P - c[:, :, None]) ** 2).sum(-1), nan=0.0).amax(2))
            valid = torch.isfinite(c).all(-1)
            c = torch.where(valid[..., None], c, torch.full_like(c, 1e9))
            return c, r * (1 + 1e-9) + 1e-9, valid
        self.pv_gc, self.pv_gr, _ = circles(self.pv_xy, self.pv_n)
        # centerline segments: group circle over both end points of each segment
        P = self.cl_pts.double()
        nseg = self.cl_npts - 1
        a = P[:, :-1]
        b = P[:, 1:]
        M = a.shape[1]
        ab = torch.stack([a, b], 2)          # (T, M, 2 pts, 2)
        ng = (M + g - 1) // g
        AB = torch.full((self.T, ng * g, 2, 2), float('nan'), dtype=torch.float64, device=dev)
        AB[:, :M] = ab
        idx = torch.arange(ng * g, device=dev)
        AB[idx[None, :].expand(self.T, -1) >= nseg[:, None]] = float('nan')
        AB = AB.view(self.T, ng, g * 2, 2)
        lo = torch.nan_to_num(AB, nan=float('inf')).amin(2)
        hi = torch.nan_to_num(AB, nan=float('-inf')).amax(2)
        c = (lo + hi) / 2
        r = torch.sqrt(torch.nan_to_num(((AB - c[:, :, None]) ** 2).sum(-1), nan=0.0).amax(2))
        valid = torch.isfinite(c).all(-1)
        self.cl_gc = torch.where(valid[..., None], c, torch.full_like(c, 1e9))
        self.cl_gr = r * (1 + 1e-9) + 1e-6

    def build_ref_grid(self, mu, a_acc, cap, v_min, grip_share=0.6):
        '''
            F1Wrapper._reference_lap (lap bonus): lap time of the raw race line at speed_profile(v_min, cap,
            grip_share * mu * g, a_acc, min(a_acc, grip)). Tabulated per track over (mu, a_acc, cap) grids and
            interpolated multilinearly (exact at the grid points; tools_gpu/parity_test.py measures the error).
        '''
        from utils.raceline import curvature_smooth
        mu, a_acc, cap = (np.asarray(x, np.float64) for x in (mu, a_acc, cap))
        out = np.zeros((self.T, len(mu), len(a_acc), len(cap)))
        for t, xy in enumerate(self.rl_raw_np):
            k = np.abs(curvature_smooth(xy))
            seg = np.linalg.norm(np.roll(xy, -1, axis=0) - xy, axis=1)
            out[t] = _ref_grid_numba(k, seg, mu, a_acc, cap, float(v_min), float(grip_share))
        self.ref_axes = [torch.as_tensor(a, device=self.device) for a in (mu, a_acc, cap)]
        self.ref_grid = torch.as_tensor(out, device=self.device)

    def ref_lap(self, tid, mu, a_acc, cap):
        '''multilinear interpolation of the reference-lap table (clamped to the grid)'''
        idx, wts = [], []
        for ax, v in zip(self.ref_axes, (mu, a_acc, cap)):
            if len(ax) == 1:
                idx.append((torch.zeros_like(tid), torch.zeros_like(tid)))
                wts.append(torch.zeros_like(v))
                continue
            v = v.clamp(ax[0], ax[-1])
            i = torch.searchsorted(ax, v.contiguous(), right=True).clamp(1, len(ax) - 1) - 1
            w = (v - ax[i]) / (ax[i + 1] - ax[i])
            idx.append((i, i + 1)); wts.append(w)
        out = torch.zeros_like(mu)
        for b0 in (0, 1):
            for b1 in (0, 1):
                for b2 in (0, 1):
                    w = ((wts[0] if b0 else 1 - wts[0]) * (wts[1] if b1 else 1 - wts[1]) * (wts[2] if b2 else 1 - wts[2]))
                    out = out + w * self.ref_grid[tid, idx[0][b0], idx[1][b1], idx[2][b2]]
        return out

    # ---------------------------------------------------------------- disk cache (building 334 tracks takes minutes)
    @staticmethod
    def cache_key(paths, preview_cfg, ref_grid):
        import hashlib
        import json
        h = hashlib.sha1()
        for p in paths:
            p = os.path.abspath(p)
            h.update(f'{p}:{os.path.getmtime(p)}:{os.path.getsize(p)}'.encode())
        h.update(json.dumps(preview_cfg, sort_keys=True, default=str).encode())
        h.update(json.dumps({k: np.asarray(v).tolist() if not np.isscalar(v) else v for k, v in (ref_grid or {}).items()},
                            sort_keys=True).encode())
        h.update(str(TrackBank.VERSION).encode())      # raise VERSION when TrackBank's contents change
        return h.hexdigest()[:16]

    @classmethod
    def build(cls, paths, device, preview_cfg, ref_grid=None, cache_dir=None, verbose=True):
        '''TrackBank(...), loaded from / saved to cache_dir/trackbank_<key>.pt when cache_dir is given'''
        if cache_dir is None:
            return cls(paths, device, preview_cfg, ref_grid=ref_grid, verbose=verbose)
        os.makedirs(cache_dir, exist_ok=True)
        f = os.path.join(cache_dir, f'trackbank_{cls.cache_key(paths, preview_cfg, ref_grid)}.pt')
        if os.path.exists(f):
            st = torch.load(f, map_location='cpu', weights_only=False)
            bank = cls.__new__(cls)
            dev = torch.device(device)
            for k, v in st.items():
                if torch.is_tensor(v):
                    v = v.to(dev)
                elif isinstance(v, list) and v and torch.is_tensor(v[0]):
                    v = [x.to(dev) for x in v]
                setattr(bank, k, v)
            bank.device = dev
            if verbose:
                print(f'[TrackBank] {bank.T} tracks from {f}', flush=True)
            return bank
        bank = cls(paths, device, preview_cfg, ref_grid=ref_grid, verbose=verbose)
        st = {}
        for k, v in vars(bank).items():
            if torch.is_tensor(v):
                v = v.cpu()
            elif isinstance(v, list) and v and torch.is_tensor(v[0]):
                v = [x.cpu() for x in v]
            st[k] = v
        torch.save(st, f + '.tmp')
        os.replace(f + '.tmp', f)
        return bank

    def memory_bytes(self):
        return sum(v.numel() * v.element_size() for v in vars(self).values() if torch.is_tensor(v))


def _ref_grid_numba(k, seg, mu, a_acc, cap, v_min, grip_share):
    '''utils.raceline.speed_profile + lap_time for every (mu, a_acc, cap) of the grids (numba, parallel over the grid)'''
    from numba import njit, prange

    global _REF_KERNEL
    if '_REF_KERNEL' not in globals():
        @njit(cache=False, parallel=True)
        def kern(k, seg, mu, a_acc, cap, v_min, grip_share):
            n = len(k)
            na, nb, nc = len(mu), len(a_acc), len(cap)
            out = np.zeros(na * nb * nc)
            for q in prange(na * nb * nc):
                a, b, c = q // (nb * nc), (q // nc) % nb, q % nc
                grip = grip_share * mu[a] * 9.81
                acc = a_acc[b]
                brk = min(acc, grip)
                v = np.empty(n)
                for i in range(n):
                    v[i] = min(max(np.sqrt(grip / (k[i] + 1e-6)), v_min), cap[c])
                for _ in range(2):
                    for i in range(n - 1, -1, -1):
                        j = (i + 1) % n
                        v[i] = min(v[i], np.sqrt(v[j] ** 2 + 2.0 * brk * seg[i]))
                    for i in range(n):
                        j = (i - 1) % n
                        v[i] = min(v[i], np.sqrt(v[j] ** 2 + 2.0 * acc * seg[j]))
                t = 0.0
                for i in range(n):
                    t += seg[i] / max(max(v[i], v_min), 1e-3)
                out[q] = t
            return out.reshape(na, nb, nc)
        _REF_KERNEL = kern
    return _REF_KERNEL(k, seg, mu, a_acc, cap, v_min, grip_share)


# ===================================================================================================== geometry kernels
def spline_eval(bank, tid, s, nu=0):
    '''
        scipy CubicSpline (bc periodic, extrapolate periodic) of the centerline at s, derivative nu, as PPoly.__call__:
        x = x0 + (s - x0) % L, interval x[i] <= x < x[i+1], power sum in the order of scipy's evaluate_poly1.
        returns (k, 2)
    '''
    L = bank.cl_L[tid]
    x = torch.remainder(s, L)                          # x0 = 0
    nseg = bank.cl_nseg[tid]
    lo, hi = torch.zeros_like(nseg), nseg.clone()      # x[lo] <= x < x[hi]: searchsorted(right) - 1
    for _ in range(bank.bsteps):
        go = (hi - lo) > 1
        mid = (lo + hi) // 2
        le = bank.cl_brk[tid, mid] <= x
        lo = torch.where(go & le, mid, lo)
        hi = torch.where(go & ~le, mid, hi)
    i = torch.minimum(lo, nseg - 1)
    dx = (x - bank.cl_brk[tid, i])[:, None]
    c = bank.cl_coef[tid, i]                           # (k, 4, 2): c[0] * dx^3 + ...
    if nu == 0:
        res = c[:, 3]
        z = dx
        res = res + c[:, 2] * z
        z = z * dx
        res = res + c[:, 1] * z
        z = z * dx
        res = res + c[:, 0] * z
    elif nu == 1:
        res = c[:, 2] * 1.0
        z = dx
        res = res + c[:, 1] * z * 2.0
        z = z * dx
        res = res + c[:, 0] * z * 3.0
    elif nu == 2:
        res = c[:, 1] * 2.0
        z = dx
        res = res + c[:, 0] * z * 6.0
    else:
        raise ValueError(nu)
    return res


NN_GROUPS = 8        # candidate groups of the exact nearest searches (a miss is counted / falls back, see below)


def nearest_segment_f32(bank, tid, px, py, exact=True):
    '''
        f1tenth_gym track.utils.nearest_point_on_trajectory(point float32, centerline points float32) ->
        index of the nearest segment (np.argmin of its distances). Search: bounding circles of GROUP segments, the
        NN_GROUPS closest candidate groups, then the distances of their segments (numba's float32 / float64 mix).
        The answer is proven exact when the next group's lower bound exceeds the best distance; otherwise
        exact=True recomputes those queries over all segments (host sync), exact=False keeps the candidate answer.
        returns index, proven-exact mask
    '''
    g = TrackBank.GROUP
    q = torch.stack([px, py], 1).double()                                  # float32 values
    dc = torch.linalg.vector_norm(bank.cl_gc[tid] - q[:, None], dim=-1)   # (k, ng)
    lb = dc - bank.cl_gr[tid]
    K = min(NN_GROUPS, lb.shape[1])
    lbs, order = torch.sort(lb, dim=1)
    cand = order[:, :K]
    seg = (cand[:, :, None] * g + torch.arange(g, device=q.device)).reshape(len(tid), -1)
    d, segc = _seg_dist_f32(bank, tid, px, py, seg)
    best = d.amin(1)
    ok = (lbs[:, K] > best + 1e-6) if lb.shape[1] > K else torch.ones_like(best, dtype=torch.bool)
    big = torch.iinfo(torch.int64).max
    j = torch.where(d == best[:, None], segc, torch.full_like(segc, big)).amin(1)   # np.argmin: first minimum
    if exact and not bool(ok.all()):
        bad = (~ok).nonzero()[:, 0]
        M = bank.cl_pts.shape[1] - 1
        segall = torch.arange(M, device=q.device)[None].expand(len(bad), -1)
        d2, segc2 = _seg_dist_f32(bank, tid[bad], px[bad], py[bad], segall)
        j[bad] = torch.where(d2 == d2.amin(1, keepdim=True), segc2, torch.full_like(segc2, big)).amin(1)
    return j, ok


def _seg_dist_f32(bank, tid, px, py, seg):
    nseg = (bank.cl_npts[tid] - 1)[:, None]
    valid = seg < nseg
    segc = torch.where(valid, seg, torch.zeros_like(seg))
    a = bank.cl_pts[tid[:, None], segc]                                     # (k, S, 2) float32
    b = bank.cl_pts[tid[:, None], segc + 1]
    dx = b[..., 0] - a[..., 0]
    dy = b[..., 1] - a[..., 1]
    l2 = dx * dx + dy * dy
    qx, qy = px[:, None], py[:, None]
    # numba: diffs, l2s and np.dot in float32 (the inputs are float32), t / projections / distances in float64
    dot = (qx - a[..., 0]) * dx + (qy - a[..., 1]) * dy
    t = (dot.double() / l2.double()).clamp(0.0, 1.0)
    prx = a[..., 0].double() + t * dx.double()
    pry = a[..., 1].double() + t * dy.double()
    ex, ey = qx.double() - prx, qy.double() - pry
    d = torch.sqrt(ex * ex + ey * ey)
    d = torch.where(valid, d, torch.full_like(d, float('inf')))
    return d, segc


def nearest_point(xy, tid, n, gc, gr, qx, qy, exact=True):
    '''
        nearest point of a padded point set (cKDTree.query) for float64 queries, same scheme as nearest_segment_f32.
        xy (T, M, 2) points of the bank (inf padded), tid / n (k,) track and point count per query, gc / gr (k, ng)
        group circles. returns index, distance, ok
    '''
    g = TrackBank.GROUP
    q = torch.stack([qx, qy], 1)
    dc = torch.linalg.vector_norm(gc - q[:, None], dim=-1)
    lb = dc - gr
    K = min(NN_GROUPS, lb.shape[1])
    lbs, order = torch.sort(lb, dim=1)
    cand = order[:, :K]
    idx = (cand[:, :, None] * g + torch.arange(g, device=q.device)).reshape(len(qx), -1)
    idx = torch.minimum(idx, torch.full_like(idx, xy.shape[1] - 1))
    valid = idx < n[:, None]
    p = xy[tid[:, None], idx]
    d = torch.hypot(p[..., 0] - qx[:, None], p[..., 1] - qy[:, None])
    d = torch.where(valid, d, torch.full_like(d, float('inf')))
    big = torch.iinfo(torch.int64).max
    dmin = d.amin(1)
    j = torch.where(d == dmin[:, None], idx, torch.full_like(idx, big)).amin(1)
    ok = (lbs[:, K] > dmin + 1e-9) if lb.shape[1] > K else torch.ones_like(dmin, dtype=torch.bool)
    if exact and not bool(ok.all()):
        bad = (~ok).nonzero()[:, 0]
        p = xy[tid[bad]]
        d2 = torch.hypot(p[..., 0] - qx[bad, None], p[..., 1] - qy[bad, None])
        d2 = torch.nan_to_num(d2, nan=float('inf'))
        j[bad] = d2.argmin(1)
        dmin[bad] = d2.amin(1)
    return j, dmin, ok


def nelder_mead_projection(bank, tid, px, py, s0, max_iter=200):
    '''
        CubicSpline2D.calc_arclength: scipy.optimize.fmin(distance_to_spline, s0) (Nelder-Mead, xtol = ftol = 1e-4,
        maxiter = maxfun = 200), replayed step for step for all queries at once. px, py float32 values (as float64).
        returns closest s, distance
    '''
    def f(s):
        p = spline_eval(bank, tid, s, 0)
        ex, ey = px - p[:, 0], py - p[:, 1]
        return torch.sqrt(ex * ex + ey * ey)
    x0 = s0
    x1 = torch.where(x0 != 0, (1 + 0.05) * x0, torch.full_like(x0, 0.00025))
    f0, f1 = f(x0), f(x1)
    sw = f1 < f0
    s_a, s_b = torch.where(sw, x1, x0), torch.where(sw, x0, x1)
    f_a, f_b = torch.where(sw, f1, f0), torch.where(sw, f0, f1)
    fcalls = torch.full_like(x0, 2.0)
    active = torch.ones_like(x0, dtype=torch.bool)
    it = 1
    while it < max_iter:
        conv = ((s_b - s_a).abs() <= 1e-4) & ((f_a - f_b).abs() <= 1e-4)
        active = active & ~conv & (fcalls < 200)
        if it % 4 == 1 and not bool(active.any()):
            break
        xbar = s_a
        xr = (1 + 1) * xbar - 1 * s_b
        fxr = f(xr)
        exp_ = fxr < f_a
        xe = (1 + 1 * 2) * xbar - 1 * 2 * s_b
        cont = ~exp_ & (fxr < f_b)
        xc = (1 + 0.5 * 1) * xbar - 0.5 * 1 * s_b
        xcc = (1 - 0.5) * xbar + 0.5 * s_b
        x2 = torch.where(exp_, xe, torch.where(cont, xc, xcc))
        f2 = f(x2)
        new_b = torch.where(exp_, torch.where(f2 < fxr, xe, xr),
                            torch.where(cont, torch.where(f2 <= fxr, xc, s_b), torch.where(f2 < f_b, xcc, s_b)))
        new_fb = torch.where(exp_, torch.where(f2 < fxr, f2, fxr),
                             torch.where(cont, torch.where(f2 <= fxr, f2, f_b), torch.where(f2 < f_b, f2, f_b)))
        shrink = ~exp_ & torch.where(cont, ~(f2 <= fxr), ~(f2 < f_b))
        xs = s_a + 0.5 * (s_b - s_a)
        fs = f(xs) if bool(shrink.any()) else xs
        new_b = torch.where(shrink, xs, new_b)
        new_fb = torch.where(shrink, fs, new_fb)
        fcalls = fcalls + active.double() * (2.0 + shrink.double())
        # sort (stable for 2 elements)
        sw = new_fb < f_a
        na, nb = torch.where(sw, new_b, s_a), torch.where(sw, s_a, new_b)
        nfa, nfb = torch.where(sw, new_fb, f_a), torch.where(sw, f_a, new_fb)
        s_a, s_b = torch.where(active, na, s_a), torch.where(active, nb, s_b)
        f_a, f_b = torch.where(active, nfa, f_a), torch.where(active, nfb, f_b)
        it += 1
    return s_a, f_a



if HAVE_TRITON:
    from triton.language.extra.cuda import libdevice

    @triton.jit
    def _spline_f(sv, px, py, brk_ptr, coef_ptr, L, nseg, mask, BSTEPS: tl.constexpr):
        """distance from (px, py) to the centerline spline at s (scipy PPoly, periodic)"""
        m = libdevice.fmod(sv, L)
        x = tl.where((m != 0) & (m < 0), m + L, m)
        lo = tl.zeros_like(nseg)
        hi = nseg
        for _ in tl.static_range(BSTEPS):
            go = (hi - lo) > 1
            mid = (lo + hi) // 2
            bm = tl.load(brk_ptr + mid, mask=mask & go, other=0.0)
            le = bm <= x
            lo = tl.where(go & le, mid, lo)
            hi = tl.where(go & ~le, mid, hi)
        i = tl.minimum(lo, nseg - 1)
        b0 = tl.load(brk_ptr + i, mask=mask, other=0.0)
        dx = x - b0
        cb = coef_ptr + i * 8
        c0x = tl.load(cb + 0, mask=mask, other=0.0)
        c0y = tl.load(cb + 1, mask=mask, other=0.0)
        c1x = tl.load(cb + 2, mask=mask, other=0.0)
        c1y = tl.load(cb + 3, mask=mask, other=0.0)
        c2x = tl.load(cb + 4, mask=mask, other=0.0)
        c2y = tl.load(cb + 5, mask=mask, other=0.0)
        c3x = tl.load(cb + 6, mask=mask, other=0.0)
        c3y = tl.load(cb + 7, mask=mask, other=0.0)
        z = dx
        rx = c3x + c2x * z
        ry = c3y + c2y * z
        z = z * dx
        rx = rx + c1x * z
        ry = ry + c1y * z
        z = z * dx
        rx = rx + c0x * z
        ry = ry + c0y * z
        ex = px - rx
        ey = py - ry
        return tl.sqrt(ex * ex + ey * ey)

    @triton.jit
    def _nm_kernel(s0_ptr, px_ptr, py_ptr, tid_ptr, brk_ptr, coef_ptr, L_ptr, nseg_ptr, out_s_ptr, out_f_ptr,
                   n, brk_stride, coef_stride, consts_ptr, max_iter,
                   BLOCK: tl.constexpr, BSTEPS: tl.constexpr):
        pid = tl.program_id(0)
        q = pid * BLOCK + tl.arange(0, BLOCK)
        mask = q < n
        c105 = tl.load(consts_ptr)
        zdelt = tl.load(consts_ptr + 1)
        xtol = tl.load(consts_ptr + 2)
        ftol = tl.load(consts_ptr + 3)
        tid = tl.load(tid_ptr + q, mask=mask, other=0)
        px = tl.load(px_ptr + q, mask=mask, other=0.0)
        py = tl.load(py_ptr + q, mask=mask, other=0.0)
        x0 = tl.load(s0_ptr + q, mask=mask, other=0.0)
        L = tl.load(L_ptr + tid, mask=mask, other=1.0)
        nseg = tl.load(nseg_ptr + tid, mask=mask, other=1)
        bp = brk_ptr + tid * brk_stride
        cp = coef_ptr + tid * coef_stride
        x1 = tl.where(x0 != 0, c105 * x0, zdelt)
        f0 = _spline_f(x0, px, py, bp, cp, L, nseg, mask, BSTEPS)
        f1 = _spline_f(x1, px, py, bp, cp, L, nseg, mask, BSTEPS)
        sw = f1 < f0
        sa = tl.where(sw, x1, x0)
        sb = tl.where(sw, x0, x1)
        fa = tl.where(sw, f1, f0)
        fb = tl.where(sw, f0, f1)
        fcalls = tl.zeros_like(nseg) + 2
        active = mask
        it = 1
        go = tl.max(active.to(tl.int32), axis=0) > 0
        while go & (it < max_iter):
            conv = (tl.abs(sb - sa) <= xtol) & (tl.abs(fa - fb) <= ftol)
            active = active & ~conv & (fcalls < 200)
            xbar = sa
            xr = 2.0 * xbar - 1.0 * sb
            fxr = _spline_f(xr, px, py, bp, cp, L, nseg, active, BSTEPS)
            ex_ = fxr < fa
            cont = (~ex_) & (fxr < fb)
            xe = 3.0 * xbar - 2.0 * sb
            xc = 1.5 * xbar - 0.5 * sb
            xcc = 0.5 * xbar + 0.5 * sb
            x2 = tl.where(ex_, xe, tl.where(cont, xc, xcc))
            f2 = _spline_f(x2, px, py, bp, cp, L, nseg, active, BSTEPS)
            nb = tl.where(ex_, tl.where(f2 < fxr, xe, xr), tl.where(cont, tl.where(f2 <= fxr, xc, sb), tl.where(f2 < fb, xcc, sb)))
            nfb = tl.where(ex_, tl.where(f2 < fxr, f2, fxr), tl.where(cont, tl.where(f2 <= fxr, f2, fb), tl.where(f2 < fb, f2, fb)))
            shrink = (~ex_) & tl.where(cont, ~(f2 <= fxr), ~(f2 < fb))
            xs = sa + 0.5 * (sb - sa)
            fs = _spline_f(xs, px, py, bp, cp, L, nseg, active & shrink, BSTEPS)
            nb = tl.where(shrink, xs, nb)
            nfb = tl.where(shrink, fs, nfb)
            fcalls = fcalls + tl.where(active, tl.where(shrink, 3, 2), 0)
            sw2 = nfb < fa
            na = tl.where(sw2, nb, sa)
            nb2 = tl.where(sw2, sa, nb)
            nfa = tl.where(sw2, nfb, fa)
            nfb2 = tl.where(sw2, fa, nfb)
            sa = tl.where(active, na, sa)
            sb = tl.where(active, nb2, sb)
            fa = tl.where(active, nfa, fa)
            fb = tl.where(active, nfb2, fb)
            it += 1
            go = tl.max(active.to(tl.int32), axis=0) > 0
        tl.store(out_s_ptr + q, sa, mask=mask)
        tl.store(out_f_ptr + q, fa, mask=mask)


_NM_CONSTS = {}


def nelder_mead_projection_triton(bank, tid, px, py, s0, max_iter=200):
    n = len(tid)
    dev = px.device
    if dev not in _NM_CONSTS:
        _NM_CONSTS[dev] = torch.as_tensor([1 + 0.05, 0.00025, 1e-4, 1e-4], dtype=torch.float64, device=dev)
    out_s = torch.empty(n, dtype=torch.float64, device=dev)
    out_f = torch.empty(n, dtype=torch.float64, device=dev)
    BLOCK = 64
    bsteps = int(np.ceil(np.log2(bank.cl_brk.shape[1] + 1))) + 1
    _nm_kernel[(triton.cdiv(n, BLOCK),)](s0.contiguous(), px.contiguous(), py.contiguous(), tid.contiguous(),
                                        bank.cl_brk, bank.cl_coef, bank.cl_L, bank.cl_nseg, out_s, out_f,
                                        n, bank.cl_brk.shape[1], bank.cl_coef.shape[1] * 8, _NM_CONSTS[dev], max_iter,
                                        BLOCK=BLOCK, BSTEPS=bsteps, enable_fp_fusion=False)
    return out_s, out_f


def cartesian_to_frenet2(bank, tid, x32, y32, yaw32, exact=True):
    '''Track.cartesian_to_frenet2 on the float32 poses of the gym observation. returns s, ey, phi, search-ok mask'''
    j, ok = nearest_segment_f32(bank, tid, x32, y32, exact)
    s0 = bank.cl_s[tid, j]
    px, py = x32.double(), y32.double()
    if HAVE_TRITON and px.is_cuda:
        s, dist = nelder_mead_projection_triton(bank, tid, px, py, s0)
    else:
        s, dist = nelder_mead_projection(bank, tid, px, py, s0)
    L = bank.cl_L[tid]                                                         # spline.s[-1]
    s = torch.where(s > L, s - L, s)
    s = torch.where(s < 0, s + L, s)
    d1 = spline_eval(bank, tid, s, 1)
    p = spline_eval(bank, tid, s, 0)
    dx, dy = px - p[:, 0], py - p[:, 1]
    sign = torch.sign(dx * (-d1[:, 1]) + dy * d1[:, 0])
    ey = dist * sign
    yaw_c = torch.remainder(torch.atan2(d1[:, 1], d1[:, 0]), TWO_PI)
    phi = yaw32.double() - yaw_c
    return s, ey, phi, ok


def centerline_curvature(bank, tid, s):
    d1 = spline_eval(bank, tid, s, 1)
    d2 = spline_eval(bank, tid, s, 2)
    dx, dy, ddx, ddy = d1[:, 0], d1[:, 1], d2[:, 0], d2[:, 1]
    return (ddy * dx - ddx * dy) / ((dx ** 2 + dy ** 2) ** (3 / 2))


# ===================================================================================================== lidar
if HAVE_TRITON:
    @triton.jit
    def _dt_lookup(x, y, ox, oy, oc, os_, Wres, Hres, res, W, off, last, d2_ptr, mask, F64: tl.constexpr):
        xt = x - ox
        yt = y - oy
        xr = xt * oc + yt * os_
        yr = (-xt) * os_ + yt * oc
        oob = (xr < 0) | (xr >= Wres) | (yr < 0) | (yr >= Hres)
        xr = tl.where(oob, 0.0, xr)
        yr = tl.where(oob, 0.0, yr)
        c = (xr / res).to(tl.int64)
        r = (yr / res).to(tl.int64)
        idx = tl.where(oob, last, off + r * W + c)
        d2 = tl.load(d2_ptr + idx, mask=mask, other=0).to(x.dtype)
        if F64:
            out = tl.sqrt(d2) * res          # sqrt.rn.f64
        else:
            out = tl.sqrt_rn(d2) * res
        return out

    @triton.jit
    def _lidar_kernel(out_ptr, lx_ptr, ly_ptr, th0_ptr, tid_ptr, sin_ptr, cos_ptr,
                      ox_ptr, oy_ptr, oc_ptr, os_ptr, wres_ptr, hres_ptr, res_ptr, w_ptr, off_ptr, last_ptr, d2_ptr,
                      n_rays, consts_ptr, max_iter,
                      NB: tl.constexpr, BLOCK: tl.constexpr, F64: tl.constexpr):
        # float scalars come from a float64 tensor (python float arguments would be float32)
        incr = tl.load(consts_ptr)
        eps = tl.load(consts_ptr + 1)
        max_range = tl.load(consts_ptr + 2)
        pid = tl.program_id(0)
        ray = pid * BLOCK + tl.arange(0, BLOCK)
        mask = ray < n_rays
        env = ray // NB
        beam = ray % NB
        tid = tl.load(tid_ptr + env, mask=mask, other=0)
        th = tl.load(th0_ptr + env, mask=mask, other=0.0) + beam.to(tl.float64) * incr
        th = tl.where(th >= 2000.0, th - 2000.0, th)
        k = th.to(tl.int64)
        if F64:
            dt_ = tl.float64
        else:
            dt_ = tl.float32
        s = tl.load(sin_ptr + k, mask=mask, other=0.0).to(dt_)
        c = tl.load(cos_ptr + k, mask=mask, other=0.0).to(dt_)
        x = tl.load(lx_ptr + env, mask=mask, other=0.0).to(dt_)
        y = tl.load(ly_ptr + env, mask=mask, other=0.0).to(dt_)
        ox = tl.load(ox_ptr + tid, mask=mask, other=0.0).to(dt_)
        oy = tl.load(oy_ptr + tid, mask=mask, other=0.0).to(dt_)
        oc = tl.load(oc_ptr + tid, mask=mask, other=1.0).to(dt_)
        os_ = tl.load(os_ptr + tid, mask=mask, other=0.0).to(dt_)
        wres = tl.load(wres_ptr + tid, mask=mask, other=1.0).to(dt_)
        hres = tl.load(hres_ptr + tid, mask=mask, other=1.0).to(dt_)
        res = tl.load(res_ptr + tid, mask=mask, other=1.0).to(dt_)
        W = tl.load(w_ptr + tid, mask=mask, other=1)
        off = tl.load(off_ptr + tid, mask=mask, other=0)
        last = tl.load(last_ptr + tid, mask=mask, other=0)
        dist = _dt_lookup(x, y, ox, oy, oc, os_, wres, hres, res, W, off, last, d2_ptr, mask, F64)
        total = dist
        active = (dist > eps) & (total <= max_range) & mask
        it = 0
        while (tl.max(active.to(tl.int32), axis=0) > 0) & (it < max_iter):
            x = tl.where(active, x + dist * c, x)
            y = tl.where(active, y + dist * s, y)
            nd = _dt_lookup(x, y, ox, oy, oc, os_, wres, hres, res, W, off, last, d2_ptr, active, F64)
            dist = tl.where(active, nd, dist)
            total = tl.where(active, total + dist, total)
            active = active & (dist > eps) & (total <= max_range)
            it += 1
        total = tl.where(total > max_range, max_range, total)
        tl.store(out_ptr + ray, total.to(tl.float64), mask=mask)


class Lidar:
    '''ScanSimulator2D(1080, 4.7).scan for N poses on their tracks (sphere tracing on the distance field)'''

    def __init__(self, bank, dtype=torch.float64, use_triton=None, max_range=SCAN_MAX):
        self.bank, self.dtype = bank, dtype
        dev = bank.device
        self.use_triton = (HAVE_TRITON and dev.type == 'cuda') if use_triton is None else use_triton
        self.incr_angle = FOV / (RAW_BEAMS - 1)
        self.theta_incr = THETA_DIS * self.incr_angle / (2.0 * np.pi)
        theta_arr = np.linspace(0.0, 2 * np.pi, num=THETA_DIS)
        self.sines = torch.as_tensor(np.sin(theta_arr), device=dev)
        self.cosines = torch.as_tensor(np.cos(theta_arr), device=dev)
        self.max_range = float(max_range)
        self.beam = torch.arange(RAW_BEAMS, device=dev, dtype=torch.float64)
        self.consts = torch.as_tensor([self.theta_incr, SCAN_EPS, self.max_range], dtype=torch.float64, device=dev)

    def theta0(self, yaw):
        th = THETA_DIS * (yaw - FOV / 2.0) / (2.0 * np.pi)
        th = torch.fmod(th, float(THETA_DIS))
        return torch.where(th < 0, th + THETA_DIS, th)

    def scan(self, tid, lx, ly, yaw, max_iter=100000):
        th0 = self.theta0(yaw)
        if self.use_triton:
            return self._scan_triton(tid, lx, ly, th0, max_iter)
        return self._scan_torch(tid, lx, ly, th0, max_iter)

    def _scan_triton(self, tid, lx, ly, th0, max_iter):
        b = self.bank
        n = len(tid) * RAW_BEAMS
        out = torch.empty(n, dtype=torch.float64, device=b.device)
        BLOCK = 128
        grid = (triton.cdiv(n, BLOCK),)
        _lidar_kernel[grid](out, lx.contiguous(), ly.contiguous(), th0.contiguous(), tid.contiguous(), self.sines, self.cosines,
                            b.ox, b.oy, b.oc, b.os_, b.Wres, b.Hres, b.res, b.W, b.off, b.last, b.d2,
                            n, self.consts, max_iter,
                            NB=RAW_BEAMS, BLOCK=BLOCK, F64=self.dtype == torch.float64, enable_fp_fusion=False)
        return out.view(len(tid), RAW_BEAMS)

    def _dt(self, rt, x, y):
        b = self.bank
        dt = self.dtype
        xt = x - b.ox[rt].to(dt)
        yt = y - b.oy[rt].to(dt)
        oc, os_ = b.oc[rt].to(dt), b.os_[rt].to(dt)
        xr = xt * oc + yt * os_
        yr = (-xt) * os_ + yt * oc
        oob = (xr < 0) | (xr >= b.Wres[rt].to(dt)) | (yr < 0) | (yr >= b.Hres[rt].to(dt))
        res = b.res[rt].to(dt)
        c = torch.where(oob, torch.zeros_like(xr), xr / res).long()
        r = torch.where(oob, torch.zeros_like(yr), yr / res).long()
        idx = torch.where(oob, b.last[rt], b.off[rt] + r * b.W[rt] + c)
        return torch.sqrt(b.d2[idx].to(dt)) * res

    def _scan_torch(self, tid, lx, ly, th0, max_iter):
        N = len(tid)
        dt = self.dtype
        th = th0[:, None] + self.beam[None] * self.theta_incr
        th = torch.where(th >= THETA_DIS, th - THETA_DIS, th)
        k = th.long().reshape(-1)
        s, c = self.sines[k].to(dt), self.cosines[k].to(dt)
        rt = tid[:, None].expand(N, RAW_BEAMS).reshape(-1)
        x = lx[:, None].expand(N, RAW_BEAMS).reshape(-1).to(dt).clone()
        y = ly[:, None].expand(N, RAW_BEAMS).reshape(-1).to(dt).clone()
        dist = self._dt(rt, x, y)
        total = dist.clone()
        act = ((dist > SCAN_EPS) & (total <= self.max_range)).nonzero()[:, 0]
        it = 0
        while act.numel() > 0 and it < max_iter:
            xa = x[act] + dist[act] * c[act]
            ya = y[act] + dist[act] * s[act]
            da = self._dt(rt[act], xa, ya)
            ta = total[act] + da
            x[act], y[act], dist[act], total[act] = xa, ya, da, ta
            act = act[(da > SCAN_EPS) & (ta <= self.max_range)]
            it += 1
        total = torch.clamp(total, max=self.max_range)
        return total.double().view(N, RAW_BEAMS)


def lidar_geometry(params):
    '''RaceCar's per-beam angle cosines and lidar-to-body distances (check_ttc_jit)'''
    num_beams, fov = RAW_BEAMS, FOV
    incr = fov / (num_beams - 1)
    cosines = np.zeros(num_beams)
    side = np.zeros(num_beams)
    dist_sides = params['width'] / 2.0
    if params.get('front_overhang') is not None:
        front = params['lf'] + params['front_overhang']
    else:
        front = params['length'] / 2.0 + (params['lf'] - params['lr']) / 2.0
    dist_fr = front - params['lidar_pos_offset']
    dist_re = (params['length'] - front) + params['lidar_pos_offset']
    for i in range(num_beams):
        angle = -fov / 2.0 + i * incr
        cosines[i] = np.cos(angle)
        if angle > 0:
            if angle < np.pi / 2:
                side[i] = min(dist_sides / np.sin(angle), dist_fr / np.cos(angle))
            else:
                side[i] = min(dist_sides / np.cos(angle - np.pi / 2.0), dist_re / np.sin(angle - np.pi / 2.0))
        else:
            if angle > -np.pi / 2:
                side[i] = min(dist_sides / np.sin(-angle), dist_fr / np.cos(-angle))
            else:
                side[i] = min(dist_sides / np.cos(-angle - np.pi / 2), dist_re / np.sin(-angle - np.pi / 2))
    return cosines, side


# ===================================================================================================== dynamics
def vehicle_dynamics_st(x, sv_raw, a_raw, p):
    '''dynamic_models.vehicle_dynamics_st for (N, 7) float64 states; p: dict of (N,) or scalar params'''
    X, Y, DELTA, V, PSI, PSI_DOT, BETA = x.unbind(1)
    # steering_constraint
    sv = torch.where((DELTA <= p['s_min']) & (sv_raw <= 0) | (DELTA >= p['s_max']) & (sv_raw >= 0),
                     torch.zeros_like(sv_raw),
                     torch.where(sv_raw <= p['sv_min'], torch.full_like(sv_raw, p['sv_min']),
                                 torch.where(sv_raw >= p['sv_max'], torch.full_like(sv_raw, p['sv_max']), sv_raw)))
    # accl_constraints
    a_max = p['a_max']
    vs = p['v_switch']
    uac = torch.where(V > vs, a_max * (vs / V), a_max * torch.ones_like(V))
    acc = torch.where((V <= p['v_min']) & (a_raw <= 0) | (V >= p['v_max']) & (a_raw >= 0), torch.zeros_like(a_raw),
                      torch.where(a_raw <= -a_max, -a_max * torch.ones_like(a_raw),
                                  torch.where(a_raw >= uac, uac, a_raw)))
    lf, lr, h, m, I, mu = p['lf'], p['lr'], p['h'], p['m'], p['I'], p['mu']
    lwb = lf + lr
    tanD, cosD = torch.tan(DELTA), torch.cos(DELTA)
    # kinematic branch (V < 0.5)
    BETA_HAT = torch.atan(tanD * lr / lwb)
    q = tanD * (lr / lwb)
    BETA_DOT_K = (1 / (1 + q * q)) * (lr / (lwb * (cosD * cosD))) * sv
    cB, sB = torch.cos(BETA), torch.sin(BETA)
    fk = [V * torch.cos(PSI + BETA_HAT), V * torch.sin(PSI + BETA_HAT), sv, acc,
          V * torch.cos(BETA_HAT) * tanD / lwb,
          (1 / lwb) * (acc * cB * tanD - V * sB * tanD * BETA_DOT_K + ((V * cB * sv) / (cosD * cosD))),
          BETA_DOT_K]
    # dynamic branch
    Vs = torch.where(V < 0.5, torch.ones_like(V), V)
    F_zf = m * (G * lr - acc * h) / lwb
    F_zr = m * (G * lf + acc * h) / lwb
    alpha_f = DELTA - BETA - lf * PSI_DOT / Vs
    alpha_r = -BETA + lr * PSI_DOT / Vs

    def tire(f_lin, f_max):
        safe = torch.where(f_max <= 1e-9, torch.ones_like(f_max), f_max)
        return torch.where(f_max <= 1e-9, torch.zeros_like(f_lin), safe * torch.tanh(f_lin / safe))
    F_yf = tire(mu * p['C_Sf'] * F_zf * alpha_f, mu * F_zf)
    F_yr = tire(mu * p['C_Sr'] * F_zr * alpha_r, REAR_GRIP_RATIO * mu * F_zr)
    fd = [V * torch.cos(PSI + BETA), V * torch.sin(PSI + BETA), sv, acc, PSI_DOT,
          (lf * F_yf - lr * F_yr) / I, (F_yf + F_yr) / (m * Vs) - PSI_DOT]
    kin = V < 0.5
    return torch.stack([torch.where(kin, a, b) for a, b in zip(fk, fd)], 1)


def rk4(x, sv, acc, p, dt):
    k1 = vehicle_dynamics_st(x, sv, acc, p)
    k2 = vehicle_dynamics_st(x + dt * (k1 / 2), sv, acc, p)
    k3 = vehicle_dynamics_st(x + dt * (k2 / 2), sv, acc, p)
    k4 = vehicle_dynamics_st(x + dt * k3, sv, acc, p)
    return x + dt * (1 / 6) * (k1 + 2 * k2 + 2 * k3 + k4)


# ===================================================================================================== environment
REWARD_KEYS = ('forward_reward', 'straight_heading_cost', 'straight_offset_cost', 'collision_cost', 'steer_cost',
               'straight_cost', 'time_cost', 'wall_cost', 'lat_cost', 'lat_acc_reward', 'lat_acc_yaw_proxy',
               'bay_cost', 'line_cost', 'deficit_cost', 'lap_bonus')


class GpuVecEnv:
    '''
        N copies of F1Wrapper(args, obs_noise, sim_mode) on the GPU. Reward constants are attributes with the names
        of F1Wrapper's (PROGRESS_COEFF, COLLISION_COST, ...): set them like venv.set_attr does (plain Python floats,
        read when a step is recorded: changing one re-records the CUDA graphs).

        step(actions (N, 2)) -> obs (N, D) float32, reward (N,) float64, terminated, truncated (N,) bool, info dict:
            privileged (N, 15)       of the returned obs (after auto-reset for finished envs)
            final_obs, final_privileged   of the step's own end state (= obs / privileged where not done)
            success, stuck, hard, lap_count, lap_time, track_id   of the step (before auto-reset)
            every key of REWARD_KEYS (N,)

        CUDA graphs (use_graphs, default on CUDA): the step and the resets (in buckets of K envs) are recorded once and
        replayed, so the ~2000 small kernels of a step cost no Python / launch time. One host sync per step (number of
        finished envs). Exact nearest searches without the host fallback in graphs: misses are counted (nn_miss).
    '''

    WORST_END = {'steer_delay': 1, 'speed_delay': 1, 'a_max': 0, 'a_brake': 0, 'mu_scale': 0, 'noise_scale': 1,
                 'speed_gain': 0, 'csf_scale': 0, 'speed_cmd_scale': 1,
                 'steer_scale_left': 0, 'steer_scale_right': 0, 'steer_left_max': 0, 'steer_right_max': 0}
    TRAIN_START_MIX = (('center', 0.25), ('raceline', 0.25), ('random', 0.5))
    START_MAX_HEADING = 0.15
    START_MAX_OFFSET = 0.5
    START_MODES = ('center', 'raceline', 'random')

    def __init__(self, args, tracks, num_envs, device='cuda', sim_mode='train', obs_noise=True, seed=0,
                 families=None, family_shares=None, env_cfg=None, lidar_dtype=torch.float64, bank=None,
                 ref_lap_exact=False, auto_reset=True, use_graphs=None, reset_buckets=(8, 32, 128, 512),
                 bank_cache=None, verbose=True):
        '''
            args:     merged task config (f1tenth.yaml + dynamic.yaml) as for F1Wrapper
            tracks:   track npz paths (all envs) or, with `families`, the union of the family lists
            families: {family: [paths]} and family_shares {family: share}: each env is assigned one family by
                      training_mix.step_budgets (train_ppo_s2r's per-worker families) and samples its tracks
            env_cfg:  F1Wrapper attribute overrides (train_ppo_s2r.env_config), e.g. COLLISION_COST
            bank:     a TrackBank to share (same track list); bank_cache: directory for TrackBank.build's disk cache
            lidar_dtype: torch.float64 = bit-exact ranges, torch.float32 = ~4-6x faster lidar (rare 1-cell differences)
        '''
        from utils.env import F1Wrapper
        from utils.observation import get_obs_config, get_kick_config, get_slew_config
        self.args = args
        self.device = dev = torch.device(device)
        self.N = N = int(num_envs)
        self.sim_mode, self.obs_noise = sim_mode, bool(obs_noise)
        self.auto_reset = auto_reset
        self.use_graphs = (dev.type == 'cuda') if use_graphs is None else bool(use_graphs)
        self.reset_buckets = sorted(set(int(k) for k in reset_buckets if k < N)) + [N]
        self.gen = torch.Generator(device=dev)
        self.gen.manual_seed(int(seed))
        self.dt = float(args.timestep)
        self.max_speed, self.min_speed, self.max_steer = float(args.max_speed), float(args.min_speed), float(args.max_steer)
        self.laps = int(args.get('laps', 1))
        self.obs_cfg = get_obs_config(args)
        self.obs_dim = int(args.obs_dim)
        self.kick_cfg = get_kick_config(args)
        self.s2r = dict(args.get('sim2real', None) or {})
        self.slew = get_slew_config(self.s2r)
        self.preview_cfg = self.obs_cfg['preview']
        self.reward_geometry = dict(args.get('reward_geometry', {}) or {})
        self.sl_cfg = dict(args.get('speed_limit', None) or {})
        self.fixed_speed_cap = None
        self.start_mode = None
        self.base_max_episode_steps = int(args.max_episode_steps)
        self.H = self.obs_cfg['history']['length']
        # reward constants: F1Wrapper's class defaults, then env_cfg (train_ppo_s2r.env_config)
        for k in dir(F1Wrapper):
            if k.isupper():
                setattr(self, k, getattr(F1Wrapper, k))
        for k, v in (env_cfg or {}).items():
            if k == 'uncapped_prob':
                self.sl_cfg['uncapped_prob'] = v
            elif k in ('open_train', 'real_train', 'short_train', 'track_family'):
                continue
            else:
                setattr(self, k, v)
        if self.LAT_ACC_MODE not in ('yaw_proxy', 'path_normal'):
            raise ValueError(self.LAT_ACC_MODE)
        # vehicle parameters (f110_env.set_config)
        self.base_params = dict(mu=args.mu, C_Sf=args.C_Sf, C_Sr=args.C_Sr, lf=args.length_f, lr=args.length_r, h=args.h,
                                m=args.m, I=args.I, s_min=args.s_min, s_max=args.s_max, sv_min=args.sv_min, sv_max=args.sv_max,
                                v_switch=args.v_switch, a_max=args.a_max, v_min=args.v_min, v_max=args.v_max,
                                width=args.width, length=args.length, lidar_pos_offset=args.lidar_pos_offset,
                                front_overhang=args.get('front_overhang', None))
        self.base_params = {k: (float(v) if v is not None else None) for k, v in self.base_params.items()}
        # tracks / families
        if families is not None:
            from utils.training_mix import step_budgets
            tracks = None
            fams = [f for f in families if (family_shares or {}).get(f, 0) > 0 and families[f]]
            alloc = step_budgets({f: family_shares[f] for f in fams}, N)
            if any(alloc.get(f, 0) == 0 for f in fams):
                raise ValueError(f'not enough envs to cover every training family: {alloc}')
            tracks = [os.path.abspath(p) for f in fams for p in families[f]]
            self.family_names = fams
            fam_of_track = [fi for fi, f in enumerate(fams) for _ in families[f]]
            env_fam = [fi for fi, f in enumerate(fams) for _ in range(alloc[f])]
            self.family_alloc = alloc
        else:
            tracks = [os.path.abspath(p) for p in tracks]
            self.family_names = ['all']
            fam_of_track = [0] * len(tracks)
            env_fam = [0] * N
            self.family_alloc = {'all': N}
        if bank is None:
            ref = self._ref_axes() if self.LAP_BONUS > 0 else None
            bank = TrackBank.build(tracks, dev, self.preview_cfg, ref_grid=ref, cache_dir=bank_cache, verbose=verbose)
        elif [os.path.abspath(p) for p in tracks] != bank.paths:
            raise ValueError('bank tracks differ from the env tracks')
        self.bank = bank
        self.track_files = bank.paths
        self.fam_of_track = torch.as_tensor(fam_of_track, device=dev)
        self.env_fam = torch.as_tensor(env_fam, device=dev)
        self.ref_lap_exact = ref_lap_exact
        F = len(self.family_names)
        self.track_cdf = torch.zeros(F, bank.T, dtype=torch.float64, device=dev)
        self.track_last = torch.zeros(F, dtype=torch.int64, device=dev)
        self.set_track_weights(None)
        self.lidar = Lidar(bank, dtype=lidar_dtype)
        cos_b, side_b = lidar_geometry(self.base_params)
        self.beam_cos = torch.as_tensor(cos_b, device=dev)
        self.beam_side = torch.as_tensor(side_b, device=dev)
        lid = self.obs_cfg['lidar']
        if lid['pooling'] != 'min':
            raise NotImplementedError('only min pooling')
        edges = lid['edges'] if lid['edges'] is not None else np.arange(0, RAW_BEAMS + 1, RAW_BEAMS // lid['num_beams'])
        edges = np.asarray(edges)
        width = int(np.diff(edges).max())
        self.pool_idx = torch.as_tensor(np.minimum(edges[:-1, None] + np.arange(width)[None], edges[1:, None] - 1), device=dev)
        self.beam_ar = torch.arange(RAW_BEAMS, device=dev)
        # elapsed-time table: 0.0 + dt + dt ... (F1Wrapper.elapsed and the gym's current_time) and the gym's
        # `current_time // timestep` (Python float floor division) for the time limit
        acc, t = [0.0], 0.0
        for _ in range(80000):
            t += self.dt
            acc.append(t)
        self.time_acc = torch.as_tensor(acc, device=dev, dtype=torch.float64)
        self.time_floordiv = torch.as_tensor([a // self.dt for a in acc], device=dev, dtype=torch.float64)
        # constants used inside the step (no host -> device copies while a graph is recorded)
        n = self.preview_cfg['noise']
        self.loc_a = math.exp(-self.dt / max(n['corr_time'], 1e-3))
        s_ = math.sqrt(1 - self.loc_a ** 2)
        self.loc_std0 = torch.as_tensor([n['xy_std'], n['xy_std'], np.radians(n['yaw_std_deg'])], device=dev)
        self.loc_sstd = torch.as_tensor([n['xy_std'] * s_, n['xy_std'] * s_, np.radians(n['yaw_std_deg']) * s_], device=dev)
        self.ahead = torch.as_tensor(np.asarray(self.reward_geometry.get('straight_ahead', [0.0, 0.5, 1.0, 2.0]), np.float64),
                                     device=dev)
        names, p = zip(*self.TRAIN_START_MIX)
        self.start_cdf = torch.as_tensor(np.cumsum(np.asarray(p) / np.sum(p)), device=dev)
        self.start_code = torch.as_tensor([self.START_MODES.index(nm) for nm in names], device=dev)
        self.nn_miss = torch.zeros((), dtype=torch.int64, device=dev)
        self._curv_d = torch.as_tensor([1.0, 3.0, 6.0, 10.0], dtype=torch.float64, device=dev)
        self._all = torch.arange(N, device=dev)
        self._act = torch.zeros(N, 2, dtype=torch.float32, device=dev)
        self._graphs = {}
        self._graph_out = {}
        self._eager_calls = {}
        self._dyn = {k: torch.tensor(float(getattr(self, k)), dtype=torch.float64, device=dev) for k in self.DYNAMIC}
        self._line_ever = float(self.LINE_COST) > 0
        self._alloc()
        self.obs = None

    # ---------------------------------------------------------------- setup
    def _ref_axes(self):
        '''grids of the reference-lap table over the episode draws that change it (grip, acceleration, speed cap)'''
        mu0 = float(self.args.mu)
        if self.sim_mode in ('train', 'worst') and 'mu_scale' in self.s2r:
            lo, hi = self.s2r['mu_scale']
            mu = np.unique(np.concatenate([np.linspace(mu0 * lo, mu0 * hi, 13), [mu0]]))
        else:
            mu = np.array([mu0])
        if 'a_max' in self.s2r:
            lo, hi = self.s2r['a_max']
            a = np.unique(np.concatenate([np.linspace(lo, hi, 23), [float(self.s2r.get('a_max_nominal', lo))]]))
        else:
            a = np.array([float(self.args.a_max)])
        if self.sl_cfg.get('enabled', False) and self.sim_mode == 'train' and float(self.sl_cfg.get('uncapped_prob', 0.0)) < 1.0:
            lo, hi = self.sl_cfg.get('range', [self.max_speed] * 2)
            cap = np.unique(np.concatenate([np.linspace(lo, hi, 33), [self.max_speed]]))
        else:
            cap = np.array([self.max_speed])
        return dict(mu=mu, a_acc=a, cap=cap, v_min=self.min_speed, grip_share=0.6)

    def _alloc(self):
        N, dev = self.N, self.device
        f64 = lambda *s: torch.zeros(*s, dtype=torch.float64, device=dev)
        f32 = lambda *s: torch.zeros(*s, dtype=torch.float32, device=dev)
        b = lambda *s: torch.zeros(*s, dtype=torch.bool, device=dev)
        i64 = lambda *s: torch.zeros(*s, dtype=torch.int64, device=dev)
        self.tid = i64(N)
        self.state = f64(N, 7)
        for k in ('accel', 'sv', 'a_lim', 'mu', 'a_acc', 'a_brake', 'speed_gain', 'C_Sf', 'steer_left_max', 'steer_right_max',
                  'scale_l', 'scale_r', 'speed_cmd_scale', 'speed_cap', 'speed_scale', 'noise_k', 'prev_speed_cmd', 's', 'ey',
                  'phi', 'delta_s', 'progress', 'last_lap', 'stuck_ref_p', 'stuck_ref_t', 'max_progress', 'steer_ema',
                  'ref_lap', 'min_wall', 'lat_acc', 'max_steps', 'jump_left', 'lost_left'):
            setattr(self, k, f64(N))
        for k in ('hard', 'has_prev', 'collision', 'success', 'stuck', 'straight_prev', 'pv', 'pv_prev', 'lost_ep', 'full_lost'):
            setattr(self, k, b(N))
        for k in ('steer_delay', 'speed_delay', 'rot_beams', 'k', 'laps_done', 'hint'):
            setattr(self, k, i64(N))
        self.a_brake.fill_(float('nan'))
        dmax = max(float(np.max(np.atleast_1d(self.s2r.get(k, 0.0)))) for k in
                   ('steer_delay', 'steer_delay_nominal', 'speed_delay', 'speed_delay_nominal'))
        self.Dmax = int(round(dmax / self.dt)) + 2
        self.steer_q, self.speed_q = f64(N, self.Dmax), f64(N, self.Dmax)
        self.hist = f32(N, max(self.H, 1), 2)
        self.last_action, self.prev_cmd = f32(N, 2), f32(N, 2)
        self.loc_off, self.loc_jump = f64(N, 3), f64(N, 2)
        self.lidar_noise = {k: f64(N) for k in ('noise_std', 'dropout_prob', 'spike_short_prob', 'spike_long_prob')}
        self.scan = f64(N, RAW_BEAMS)

    def set_track_weights(self, weights, default=1.0):
        '''F1Wrapper.set_track_weights for every env (within its family): {track basename: w}, unlisted `default`'''
        T = self.bank.T
        if weights is None:
            w = torch.ones(T, dtype=torch.float64, device=self.device)
        else:
            w = torch.as_tensor([float(weights.get(n, default)) for n in self.bank.names], dtype=torch.float64,
                                device=self.device)
        F = len(self.family_names)
        P = torch.zeros(F, T, dtype=torch.float64, device=self.device)
        P[self.fam_of_track, torch.arange(T, device=self.device)] = w
        P = P / P.sum(1, keepdim=True)
        self.track_cdf.copy_(torch.cumsum(P, 1))
        last = torch.as_tensor([int(np.nonzero(r)[0].max()) for r in P.cpu().numpy() > 0], device=self.device)
        self.track_last.copy_(last)

    # ---------------------------------------------------------------- random helpers
    def _u(self, n, lo=0.0, hi=1.0):
        return lo + (hi - lo) * torch.rand(n, generator=self.gen, device=self.device, dtype=torch.float64)

    def _normal(self, *shape, dtype=torch.float64):
        return torch.randn(*shape, generator=self.gen, device=self.device, dtype=dtype)

    def _full(self, k, v):
        return torch.full((k,), float(v), dtype=torch.float64, device=self.device)

    def _rand(self, key, default, hard):
        '''F1Wrapper._rand for k envs (hard: (k,) bool)'''
        k = len(hard)
        if self.sim_mode == 'train' and key in self.s2r:
            lo, hi = (float(v) for v in self.s2r[key])
            if key in self.WORST_END:
                span = (hi - lo) * self.HARD_FRAC
                hlo, hhi = (hi - span, hi) if self.WORST_END[key] == 1 else (lo, lo + span)
                lo_t = torch.where(hard, self._full(k, hlo), self._full(k, lo))
                hi_t = torch.where(hard, self._full(k, hhi), self._full(k, hi))
            else:
                lo_t, hi_t = lo, hi
            return lo_t + (hi_t - lo_t) * self._u(k)
        if self.sim_mode == 'worst' and key in self.s2r and key in self.WORST_END:
            return self._full(k, self.s2r[key][self.WORST_END[key]])
        return self._full(k, self.s2r.get(f'{key}_nominal', default))

    @staticmethod
    def _put(t, idx, val, valid):
        '''t[idx] = val, only where valid (None = all); val tensor or scalar'''
        if not torch.is_tensor(val):
            val = torch.full((len(idx),) + tuple(t.shape[1:]), val, dtype=t.dtype, device=t.device)
        val = val.to(t.dtype)
        if valid is None:
            t[idx] = val
        else:
            v = valid.view((-1,) + (1,) * (val.dim() - 1))
            t[idx] = torch.where(v, val, t[idx])

    # ---------------------------------------------------------------- reset
    def reset(self, seed=None, options=None):
        '''reset every env (eager). options: {'track': track ids or names per env, 'poses': (N, 3)}'''
        if seed is not None:
            self.gen.manual_seed(int(seed))
        obs, priv = self._reset_body(self._all, None, options or {}, exact=True)
        self.obs = obs
        return obs, {'privileged': priv}

    def _reset_body(self, idx, valid, options=None, exact=False):
        '''F1Wrapper.reset for envs idx (where valid). Returns their observation and privileged vector.'''
        options = options or {}
        k = len(idx)
        dev = self.device
        sm = self.sim_mode
        put = lambda name, val: self._put(getattr(self, name), idx, val, valid)
        hard = (self._u(k) < self.HARD_PROB) if (sm == 'train' and self.HARD_PROB > 0) else torch.zeros(k, dtype=torch.bool, device=dev)
        put('hard', hard)
        if self.obs_noise:
            sr = self.obs_cfg['speed']['scale_range']
            put('speed_scale', self._u(k, sr[0], sr[1]))
            lid = self.obs_cfg['lidar']
            if sm == 'worst':
                kk = self._full(k, float(self.s2r.get('noise_scale', [1.0, 1.0])[self.WORST_END['noise_scale']]))
            elif sm == 'train' and 'noise_scale' in self.s2r:
                kk = self._rand('noise_scale', 1.0, hard)
            else:
                ns = self.s2r.get('noise_scale', [1.0, 1.0])
                kk = self._u(k, float(ns[0]), float(ns[1]))
            put('noise_k', kk)
            for key in ('noise_std', 'dropout_prob', 'spike_short_prob', 'spike_long_prob'):
                self._put(self.lidar_noise[key], idx, float(lid.get(key, 0.0)) * kk, valid)
            rot = float(lid.get('rotation_deg', 0.0))
            put('rot_beams', torch.round(self._u(k, -rot, rot) / 0.25).long() if rot > 0 else 0)
            # per-env overrides (evaluation: the CPU episode's own draws, utils/gpu_eval.py)
            tens = lambda key, dt: torch.as_tensor(np.asarray(options[key]), dtype=dt, device=dev)
            if 'speed_scale' in options:
                put('speed_scale', tens('speed_scale', torch.float64))
            if 'noise_k' in options:
                kk = tens('noise_k', torch.float64)
                put('noise_k', kk)
                for key in ('noise_std', 'dropout_prob', 'spike_short_prob', 'spike_long_prob'):
                    self._put(self.lidar_noise[key], idx, float(lid.get(key, 0.0)) * kk, valid)
            if 'rot_beams' in options:
                put('rot_beams', tens('rot_beams', torch.int64))
        else:
            put('speed_scale', 1.0)
        # track: inverse CDF of the env family's track weights
        if 'track' in options:
            tr = [self.bank.names.index(os.path.basename(t)) if isinstance(t, str) else int(t) for t in options['track']]
            tid = torch.as_tensor(tr, device=dev)
            if len(tid) != k:
                tid = tid[idx]
        else:
            fam = self.env_fam[idx]
            j = torch.searchsorted(self.track_cdf[fam], self._u(k)[:, None], right=True)[:, 0]
            tid = torch.minimum(j, self.track_last[fam])
        put('tid', tid)
        # sim2real (F1Wrapper._apply_sim2real)
        p = self.base_params
        if sm == 'ideal':
            put('steer_delay', 0); put('speed_delay', 0)
            put('steer_left_max', self.max_steer); put('steer_right_max', self.max_steer)
            put('scale_l', 1.0); put('scale_r', 1.0)
            put('a_acc', p['a_max']); put('a_brake', float('nan'))
            mu = self._full(k, p['mu'])
            put('speed_gain', SPEED_P_GAIN); put('C_Sf', p['C_Sf'])
        else:
            put('steer_left_max', torch.clamp(self._rand('steer_left_max', self.max_steer, hard), max=self.max_steer))
            put('steer_right_max', torch.clamp(self._rand('steer_right_max', self.max_steer, hard), max=self.max_steer))
            put('scale_l', self._rand('steer_scale_left', 1.0, hard))
            put('scale_r', self._rand('steer_scale_right', 1.0, hard))
            put('steer_delay', torch.round(self._rand('steer_delay', 0.0, hard) / self.dt).long())
            put('speed_delay', torch.round(self._rand('speed_delay', 0.0, hard) / self.dt).long())
            put('a_acc', self._rand('a_max', p['a_max'], hard))
            put('a_brake', self._rand('a_brake', 0.0, hard) if 'a_brake' in self.s2r else float('nan'))
            mu = self._full(k, p['mu'])
            if sm in ('train', 'worst') and 'mu_scale' in self.s2r:
                mu = mu * self._rand('mu_scale', 1.0, hard)
            put('speed_gain', self._rand('speed_gain', 10.0, hard) if 'speed_gain' in self.s2r else SPEED_P_GAIN)
            put('C_Sf', p['C_Sf'] * self._rand('csf_scale', 1.0, hard) if 'csf_scale' in self.s2r else p['C_Sf'])
        put('mu', mu)
        put('speed_cmd_scale', self._rand('speed_cmd_scale', 1.0, hard) if (sm != 'ideal' and 'speed_cmd_scale' in self.s2r) else 1.0)
        # speed cap (F1Wrapper._sample_speed_cap)
        if self.fixed_speed_cap is not None:
            cap = self._full(k, self.fixed_speed_cap)
        elif not self.sl_cfg.get('enabled', False) or sm == 'ideal':
            cap = self._full(k, self.max_speed)
        elif sm == 'train':
            lo, hi = self.sl_cfg.get('range', [self.max_speed] * 2)
            unc = self._u(k) < float(self.sl_cfg.get('uncapped_prob', 0.0))
            cap = torch.where(unc, self._full(k, self.max_speed), self._u(k, float(lo), float(hi)))
        else:
            cap = self._full(k, self.sl_cfg.get('nominal', self.max_speed))
        if 'cap' in options:                       # per-env fixed cap (evaluation settings)
            cap = torch.as_tensor(np.asarray(options['cap'], np.float64), device=dev)
        cap = torch.clamp(cap, max=self.max_speed)
        put('speed_cap', cap)
        for name in ('steer_q', 'speed_q', 'hist', 'last_action', 'prev_cmd'):
            put(name, 0.0)
        put('has_prev', False); put('prev_speed_cmd', 0.0)
        # start pose
        poses = options.get('poses', None)
        if poses is not None:
            pose = torch.as_tensor(np.asarray(poses, np.float64).reshape(-1, 3), device=dev)
            if len(pose) != k:
                pose = pose[idx]
        else:
            pose = self._start_pose(tid)
        st = torch.zeros(k, 7, dtype=torch.float64, device=dev)
        st[:, 0], st[:, 1] = pose[:, 0], pose[:, 1]
        # the gym's reset step (zero action) leaves the state, only wraps the yaw into [0, 2 pi)
        yaw = pose[:, 2]
        st[:, 4] = torch.where(yaw > TWO_PI, yaw - TWO_PI, torch.where(yaw < 0, yaw + TWO_PI, yaw))
        put('state', st)
        for name in ('accel', 'sv', 'k', 'progress', 'laps_done', 'last_lap', 'stuck_ref_p', 'stuck_ref_t', 'max_progress',
                     'steer_ema', 'lat_acc', 'delta_s'):
            put(name, 0)
        for name in ('success', 'stuck', 'straight_prev', 'collision'):
            put(name, False)
        put('pv', True); put('pv_prev', True); put('hint', -1)
        put('min_wall', float('inf'))
        if self.s2r.get('laps_steps', False) and sm != 'ideal':
            length = self.bank.cl_L[tid]
            put('max_steps', torch.floor(self.laps * length / 1.6 / self.dt) + 400)
        else:
            put('max_steps', float(self.base_max_episode_steps))
        put('ref_lap', self._ref_lap(tid, mu, self.a_acc[idx], cap) if self.LAP_BONUS > 0 else float('nan'))
        # the reset step's scan and frenet pose
        lx, ly = self._lidar_pose(st)
        put('scan', self.lidar.scan(tid, lx, ly, st[:, 4]))
        s, ey, phi, ok = cartesian_to_frenet2(self.bank, tid, st[:, 0].float(), st[:, 1].float(), st[:, 4].float(), exact)
        self._count_miss(ok, valid)
        put('s', s); put('ey', ey); put('phi', phi)
        self._reset_loc(idx, valid)
        if 'loc_off' in options and self.obs_noise and sm != 'ideal' and self.preview_cfg['enabled']:
            put('loc_off', torch.as_tensor(np.asarray(options['loc_off'], np.float64).reshape(-1, 3), device=dev))
        obs = self._observe(idx, valid, exact)
        priv = self._privileged(idx)
        return obs, priv

    def _count_miss(self, ok, valid):
        miss = ~ok if valid is None else (~ok & valid)
        self.nn_miss += miss.sum()

    def _start_pose(self, tid):
        '''F1Wrapper._start_pose'''
        b, dev = self.bank, self.device
        k = len(tid)
        n = b.cl_n[tid]
        i = torch.minimum(torch.floor(self._u(k) * n).long(), n - 1)
        pi, pn, pp = b.cl_xy[tid, i], b.cl_xy[tid, (i + 1) % n], b.cl_xy[tid, (i - 1) % n]
        t = pn - pp
        yaw = torch.atan2(t[:, 1], t[:, 0])
        if self.start_mode is not None:
            mode = torch.full((k,), self.START_MODES.index(self.start_mode), device=dev)
        elif self.sim_mode == 'train':
            j = torch.searchsorted(self.start_cdf, self._u(k), right=True).clamp(max=len(self.start_code) - 1)
            mode = self.start_code[j]
        else:
            mode = torch.zeros(k, dtype=torch.long, device=dev)
        # race line start: nearest raw race-line point to the centerline point
        j = torch.cat([torch.nan_to_num(((b.rl_raw[tid[c:c + 512]] - pi[c:c + 512, None]) ** 2).sum(-1), nan=float('inf')).argmin(1)
                       for c in range(0, k, 512)])
        nr = b.rl_raw_n[tid]
        rj, rn, rp = b.rl_raw[tid, j], b.rl_raw[tid, (j + 1) % nr], b.rl_raw[tid, (j - 1) % nr]
        tr = rn - rp
        m1 = mode == 1
        x = torch.where(m1, rj[:, 0], pi[:, 0])
        y = torch.where(m1, rj[:, 1], pi[:, 1])
        th = torch.where(m1, torch.atan2(tr[:, 1], tr[:, 0]), yaw)
        # random start
        dh = self._u(k, -self.START_MAX_HEADING, self.START_MAX_HEADING)
        margin = 0.3 + 0.8 * torch.abs(torch.sin(dh))
        wl, wr = b.w_left[tid, i], b.w_right[tid, i]
        lo = torch.maximum(-(wr - margin), torch.full_like(wr, -self.START_MAX_OFFSET))
        hi = torch.minimum(wl - margin, torch.full_like(wl, self.START_MAX_OFFSET))
        off = torch.where(hi > lo, lo + (hi - lo) * self._u(k), torch.zeros_like(lo))
        m2 = mode == 2
        x = torch.where(m2, pi[:, 0] - off * torch.sin(yaw), x)
        y = torch.where(m2, pi[:, 1] + off * torch.cos(yaw), y)
        th = torch.where(m2, yaw + dh, th)
        return torch.stack([x, y, th], 1)

    def _ref_lap(self, tid, mu, a_acc, cap):
        if not self.ref_lap_exact and self.bank.ref_grid is not None:
            return self.bank.ref_lap(tid, mu, a_acc, cap)
        from utils.raceline import speed_profile, lap_time
        out = []
        for t, m, a, c in zip(tid.tolist(), mu.tolist(), a_acc.tolist(), cap.tolist()):
            xy = self.bank.rl_raw_np[t]
            grip = 0.6 * m * 9.81
            out.append(lap_time(xy, speed_profile(xy, self.min_speed, c, grip, a, min(a, grip))))
        return torch.as_tensor(out, dtype=torch.float64, device=self.device)

    def _reset_loc(self, idx, valid):
        k = len(idx)
        put = lambda name, val: self._put(getattr(self, name), idx, val, valid)
        lost_env = os.environ.get('F1_LOC_LOST') == '1' or bool(getattr(self, 'force_loc_lost', False))
        if not (self.obs_noise and self.sim_mode != 'ideal' and self.preview_cfg['enabled']):
            # F1Wrapper: no LocalizationNoise at all -> the preview is always valid (F1_LOC_LOST acts through it)
            put('lost_ep', False); put('full_lost', False); put('loc_off', 0.0)
            return
        n = self.preview_cfg['noise']
        train = self.sim_mode == 'train'
        put('loc_off', self._normal(k, 3) * self.loc_std0)
        put('loc_jump', 0.0); put('jump_left', 0.0); put('lost_left', 0.0)
        put('lost_ep', (self._u(k) < n['lost_episode_prob']) if train else False)
        p_full = float(n.get('lost_full_prob', 0.0))
        fl = (self._u(k) < p_full) if (train and p_full > 0) else torch.zeros(k, dtype=torch.bool, device=self.device)
        put('full_lost', fl | lost_env)

    # ---------------------------------------------------------------- sensing
    def _lidar_pose(self, st):
        off = self.base_params['lidar_pos_offset']
        return st[:, 0] + off * torch.cos(st[:, 4]), st[:, 1] + off * torch.sin(st[:, 4])

    def _loc_step(self, idx, valid, x, y, yaw):
        '''LocalizationNoise.step'''
        k = len(idx)
        n = self.preview_cfg['noise']
        dt = self.dt
        put = lambda name, val: self._put(getattr(self, name), idx, val, valid)
        off = self.loc_a * self.loc_off[idx] + self._normal(k, 3) * self.loc_sstd
        put('loc_off', off)
        jl = self.jump_left[idx]
        jump = self.loc_jump[idx]
        if self.sim_mode == 'train':
            new = (jl <= 0) & (self._u(k) < n['jump_prob'])
            jump = torch.where(new[:, None], self._normal(k, 2) * n['jump_std'], jump)
            jl = torch.where(new, torch.full_like(jl, n['jump_time']), jl)
            put('loc_jump', jump)
        jl = jl - dt
        put('jump_left', jl)
        j = torch.where((jl > 0)[:, None], jump, torch.zeros_like(jump))
        ll = self.lost_left[idx]
        lo, hi = n['lost_len']
        newl = self.lost_ep[idx] & (ll <= 0) & (self._u(k) < n['lost_rate'] * dt)
        ll = torch.where(newl, self._u(k, lo, hi), ll) - dt
        put('lost_left', ll)
        jit = self._normal(k, 2) * n['jitter_xy']
        return (x + off[:, 0] + jit[:, 0] + j[:, 0], y + off[:, 1] + jit[:, 1] + j[:, 1], yaw + off[:, 2],
                (ll <= 0) & ~self.full_lost[idx])

    def _preview(self, idx, x, y, yaw, valid_loc, exact):
        '''TrackPreview.features (global nearest race-line point)'''
        b = self.bank
        tid = self.tid[idx]
        i, _, ok = nearest_point(b.pv_xy, tid, b.pv_n[tid], b.pv_gc[tid], b.pv_gr[tid], x, y, exact)
        n = b.pv_n[tid]
        h = b.pv_heading[tid, i]
        p = b.pv_xy[tid, i]
        dx, dy = x - p[:, 0], y - p[:, 1]
        e_y = torch.clamp(-torch.sin(h) * dx + torch.cos(h) * dy, -2.0, 2.0)
        e_psi = torch.remainder(yaw - h + np.pi, TWO_PI) - np.pi
        kk = b.pv_k[tid[:, None], (i[:, None] + b.pv_ck[tid]) % n[:, None]]
        vv = b.pv_v[tid[:, None], (i[:, None] + b.pv_cv[tid]) % n[:, None]]
        cap = self.speed_cap[idx]
        vv = torch.where((cap > 0)[:, None], torch.minimum(vv, cap[:, None]), vv)
        feat = torch.cat([e_y[:, None], e_psi[:, None], kk, vv, torch.ones_like(e_y)[:, None]], 1).float()
        return torch.where(valid_loc[:, None], feat, torch.zeros_like(feat)), ok

    def _observe(self, idx, valid, exact):
        '''F1Wrapper.getObs for envs idx (self.scan, self.state; advances the localization noise)'''
        k = len(idx)
        lid = self.obs_cfg['lidar']
        scan = self.scan[idx].float()                                   # obs_dict scans (float32)
        st = self.state[idx]
        speed = st[:, 3].float().double() / self.speed_cmd_scale[idx]
        if self.obs_noise:
            if float(lid.get('rotation_deg', 0.0)) > 0:
                j = (self.beam_ar[None] - self.rot_beams[idx][:, None]).clamp(0, RAW_BEAMS - 1)
                scan = scan.gather(1, j)
            ln = self.lidar_noise
            rnd = lambda: torch.rand(k, RAW_BEAMS, generator=self.gen, device=self.device)
            scan = scan + (self._normal(k, RAW_BEAMS) * ln['noise_std'][idx][:, None]).float()
            m = rnd() < ln['spike_short_prob'][idx][:, None]
            scan = torch.where(m, scan * (0.1 + 0.6 * rnd()), scan)
            m = rnd() < ln['spike_long_prob'][idx][:, None]
            scan = torch.where(m, scan + (0.5 + 4.5 * rnd()), scan)
            m = rnd() < ln['dropout_prob'][idx][:, None]
            scan = torch.where(m, torch.full_like(scan, float('inf')), scan)
            speed = speed * self.speed_scale[idx] + self._normal(k) * float(self.obs_cfg['speed']['noise_std'])
        # utils.lidar.process_scan
        mr = float(lid['max_range'])
        scan = torch.where(torch.isfinite(scan), scan, torch.full_like(scan, mr))
        scan = torch.where(scan < float(lid['min_valid']), torch.full_like(scan, mr), scan)
        scan = scan.clamp(0.0, mr)
        parts = [scan[:, self.pool_idx].amin(-1)]
        sc = self.obs_cfg['speed']
        if sc['enabled']:
            sp = torch.where(torch.isfinite(speed), speed, torch.zeros_like(speed)).clamp(*sc['clip'])
            parts.append(sp.float()[:, None])
        if self.H > 0:
            parts.append(self.hist[idx].reshape(k, -1))
        if self.obs_cfg['speed_limit']['enabled']:
            cap = self.speed_cap[idx]
            mx = self.obs_cfg['speed_limit']['max']
            parts.append(torch.where(cap <= 0, torch.full_like(cap, mx), torch.clamp(cap, max=mx)).float()[:, None])
        if self.preview_cfg['enabled']:
            if self.obs_noise and self.sim_mode != 'ideal':
                x, y, yaw, vloc = self._loc_step(idx, valid, st[:, 0], st[:, 1], st[:, 4])
            else:
                x, y, yaw = st[:, 0], st[:, 1], st[:, 4]
                vloc = ~self.full_lost[idx]
            feat, ok = self._preview(idx, x, y, yaw, vloc, exact)
            self._count_miss(ok, valid)
            parts.append(feat)
            self._put(self.pv_prev, idx, self.pv[idx], valid)
            self._put(self.pv, idx, vloc, valid)
        return torch.cat(parts, 1).float()

    def _privileged(self, idx):
        b = self.bank
        tid = self.tid[idx]
        st = self.state[idx]
        L = b.cl_L[tid]
        s0 = self.s[idx]
        k = len(idx)
        ss = torch.remainder(s0[None] + self._curv_d[:, None], L[None]).reshape(-1)
        curv = centerline_curvature(b, tid.repeat(4), ss).view(4, k)
        yaw_err = torch.remainder(self.phi[idx] + np.pi, TWO_PI) - np.pi
        cols = [self.ey[idx], yaw_err, st[:, 3], st[:, 2], st[:, 5], st[:, 6], self.steer_delay[idx].double() * self.dt,
                self.a_acc[idx], self.mu[idx], self.speed_cap[idx], self.steer_left_max[idx]] + list(curv)
        return torch.stack(cols, 1).float()

    # ---------------------------------------------------------------- step
    def _params(self, idx, a_max):
        p = dict(self.base_params)
        p['mu'] = self.mu[idx]
        p['C_Sf'] = self.C_Sf[idx]
        p['a_max'] = a_max
        return p

    def _footprint_in_wall(self, tid, st):
        '''F1Wrapper.footprint_in_wall: 6 body points + 2 bumper centers in an occupied cell (or off the grid)'''
        b = self.bank
        p = self.base_params
        if not b.free_is_nonzero:
            raise NotImplementedError('occupancy with values other than 0 / 255')
        front = p['lf'] + (p['front_overhang'] if p['front_overhang'] is not None else 0.10)
        rear = p['length'] - front
        hw = p['width'] / 2.0
        c, sn = torch.cos(st[:, 4]), torch.sin(st[:, 4])
        hit = torch.zeros(len(tid), dtype=torch.bool, device=self.device)
        res, ox, oy, H, W, off = b.res[tid], b.org_x[tid], b.org_y[tid], b.H[tid], b.W[tid], b.off[tid]
        for u, v in ((front, -hw), (front, hw), (0.0, -hw), (0.0, hw), (-rear, -hw), (-rear, hw), (front, None), (-rear, None)):
            if v is None:
                x, y = st[:, 0] + u * c, st[:, 1] + u * sn
            else:
                x = st[:, 0] + u * c - v * sn
                y = st[:, 1] + u * sn + v * c
            i, j = torch.trunc((y - oy) / res), torch.trunc((x - ox) / res)
            out = (i < 0) | (j < 0) | (i >= H) | (j >= W)
            ii = torch.where(out, torch.zeros_like(i), i).long()
            jj = torch.where(out, torch.zeros_like(j), j).long()
            hit |= out | (b.d2[off + ii * W + jj] == 0)
        return hit

    def _line_geometry(self, st, exact):
        '''F1Wrapper.driving_geometry (smoothed race line) with its projection hint (all envs)'''
        b = self.bank
        tid = self.tid
        n = b.pv_n[tid]
        ds = b.pv_ds[tid]
        x, y = st[:, 0], st[:, 1]
        hint = self.hint
        wmax = b.pv_wmax
        offs = torch.arange(-wmax, wmax + 1, device=self.device)
        ii = (hint.clamp(min=0)[:, None] + offs[None]) % n[:, None]
        inwin = offs[None].abs() <= b.pv_w[tid][:, None]
        p = b.pv_xy[tid[:, None], ii]
        d = torch.hypot(p[..., 0] - x[:, None], p[..., 1] - y[:, None])
        d = torch.where(inwin, d, torch.full_like(d, float('inf')))
        kmin = d.argmin(1)       # first minimum in window order (np.argmin)
        dmin = d.gather(1, kmin[:, None])[:, 0]
        jw = ii.gather(1, kmin[:, None])[:, 0]
        jg, _, ok = nearest_point(b.pv_xy, tid, n, b.pv_gc[tid], b.pv_gr[tid], x, y, exact)
        use_w = (hint >= 0) & (dmin < 2.0)
        self._count_miss(ok | use_w, None)
        j = torch.where(use_w, jw, jg)
        self.hint.copy_(j)
        h = b.pv_heading[tid, j]
        pj = b.pv_xy[tid, j]
        ey = -torch.sin(h) * (x - pj[:, 0]) + torch.cos(h) * (y - pj[:, 1])
        ep = torch.remainder(st[:, 4] - h + np.pi, TWO_PI) - np.pi
        ia = (j[:, None] + torch.round(self.ahead[None] / ds[:, None]).long()) % n[:, None]
        thr = float(self.reward_geometry.get('straight_curvature', self.STRAIGHT_CURV))
        straight = b.pv_k[tid[:, None], ia].abs().amax(1) < thr
        if self.STRAIGHT_BACK > 0:
            nb = torch.round(self.STRAIGHT_BACK / ds).long() + 1
            mb = int(round(self.STRAIGHT_BACK / b.pv_ds_min)) + 2
            ar = torch.arange(mb, device=self.device)
            ib = (j[:, None] - ar[None]) % n[:, None]
            kb = torch.where(ar[None] < nb[:, None], b.pv_k[tid[:, None], ib].abs(), torch.zeros_like(ib, dtype=torch.float64))
            straight = straight & (kb.amax(1) < thr)
        return dict(straight=straight, curvature=b.pv_k[tid, j], lateral=ey, heading=ep)

    def step(self, action):
        '''one control step of every env, then auto-reset of the finished ones (see the class docstring)'''
        self._act.copy_(torch.as_tensor(action, device=self.device).reshape(self.N, -1)[:, :2])
        out = self._run('step', None)
        obs, rew, term, trunc = out['obs'].clone(), out['rew'].clone(), out['term'].clone(), out['trunc'].clone()
        info = {k: v.clone() for k, v in out['info'].items()}
        info['final_obs'] = obs.clone()
        info['final_privileged'] = info['privileged'].clone()
        if self.auto_reset:
            done = term | trunc
            n = int(done.sum())                                          # the one host sync per step
            if n > 0:
                K = next(kb for kb in self.reset_buckets if kb >= n)
                order = torch.argsort((~done).to(torch.int8), stable=True)[:K]
                ro = self._run('reset', K, order, done[order])
                v = done[order][:, None]
                obs[order] = torch.where(v, ro['obs'], obs[order])
                info['privileged'][order] = torch.where(v, ro['priv'], info['privileged'][order])
        self.obs = obs
        return obs, rew, term, trunc, info

    def warmup(self):
        '''record the reset graphs of every bucket now (all-invalid masks: no env changes), so that no recording
        happens in the middle of a rollout. The step graph is recorded by the first three steps.'''
        if not (self.use_graphs and self.auto_reset):
            return
        for K in self.reset_buckets:
            order = torch.arange(K, device=self.device)
            valid = torch.zeros(K, dtype=torch.bool, device=self.device)
            for _ in range(3):
                self._run('reset', K, order, valid)
        torch.cuda.synchronize(self.device)

    # graphs ---------------------------------------------------------
    _GRAPH_ATTRS = ('fixed_speed_cap', 'start_mode', 'HARD_PROB', 'HARD_FRAC')
    # reward weights train_ppo_s2r changes during a run (crash adapt, line-guidance anneal): device tensors read inside
    # the recorded graphs and updated in place, so changing them never records a graph again
    DYNAMIC = ('COLLISION_COST', 'LINE_COST')

    def __setattr__(self, name, value):
        if name in self.DYNAMIC:
            dyn = self.__dict__.get('_dyn')
            if dyn is not None and name in dyn:
                dyn[name].fill_(float(value))
                if name == 'LINE_COST' and float(value) > 0 and not self._line_ever:
                    object.__setattr__(self, '_line_ever', True)        # the line term enters the graph: record again
                    if getattr(self, '_graphs', None):
                        self._drop_graphs()
            object.__setattr__(self, name, value)
            return
        # other constants are baked into the recorded CUDA graphs: changing one records them again
        if (name.isupper() or name in self._GRAPH_ATTRS) and getattr(self, '_graphs', None):
            if not (isinstance(value, (int, float, bool, str)) and getattr(self, name, None) == value):
                self._drop_graphs()
        object.__setattr__(self, name, value)

    def _drop_graphs(self):
        '''forget every recorded graph, its outputs and its memory pool (the next ones get a fresh pool). Dropping a
        graph while its outputs stay referenced in a reused pool trips the caching allocator (torch 2.11)'''
        torch.cuda.synchronize(self.device) if self.device.type == 'cuda' else None
        self._graphs.clear()
        self._eager_calls.clear()
        for k in [k for k in self._graph_out if k[0] != 'reset_in']:
            del self._graph_out[k]
        self.__dict__.pop('_pool', None)

    def _run(self, kind, K, order=None, valid=None):
        if kind == 'step':
            fn = lambda: self._step_body()
            key = ('step',)
        else:
            if not self.use_graphs:
                o, p = self._reset_body(order, valid, exact=True)
                return dict(obs=o, priv=p)
            key = ('reset', K)
            buf = self._graph_out.setdefault(('reset_in', K), dict(order=torch.zeros(K, dtype=torch.long, device=self.device),
                                                                    valid=torch.zeros(K, dtype=torch.bool, device=self.device)))
            buf['order'].copy_(order)
            buf['valid'].copy_(valid)

            def fn():
                o, p = self._reset_body(buf['order'], buf['valid'], exact=False)
                return dict(obs=o, priv=p)
        if not self.use_graphs:
            return fn()
        g = self._graphs.get(key)
        if g is not None:
            g.replay()
            return self._graph_out[key]
        calls = self._eager_calls.get(key, 0)
        if calls < 2:                                 # warm up (compiles the Triton kernels) on a side stream
            self._eager_calls[key] = calls + 1
            s = torch.cuda.Stream(self.device)
            s.wait_stream(torch.cuda.current_stream(self.device))
            with torch.cuda.stream(s):
                out = fn()
            torch.cuda.current_stream(self.device).wait_stream(s)
            return out
        g = torch.cuda.CUDAGraph()
        g.register_generator_state(self.gen)
        if not hasattr(self, '_pool'):
            self._pool = torch.cuda.graph_pool_handle()
        with torch.cuda.graph(g, pool=self._pool):
            out = fn()
        self._graphs[key] = g
        self._graph_out[key] = out
        g.replay()
        return out

    def _step_body(self):
        N = self.N
        idx = self._all
        b = self.bank
        dt = self.dt
        exact = not self.use_graphs
        a = self._act.float().clamp(-1.0, 1.0)
        self.prev_cmd.copy_(self.last_action)
        self.last_action.copy_(a)
        c0, c1 = a[:, 0].double(), a[:, 1].double()
        v_now = self.state[:, 3].clone()
        # speed command: [-1, 1] -> [min, max] (float64 as numpy does it), cap, slew, start kick
        speed = torch.minimum(((self.max_speed - self.min_speed) / 2.0) * c1 + (self.max_speed + self.min_speed) / 2.0,
                              self.speed_cap)
        if self.slew is not None:
            up, down = self.slew
            prev = self.prev_speed_cmd
            if up > 0:
                speed = torch.where(self.has_prev & (speed > prev + up * dt), prev + up * dt, speed)
            if down > 0:
                speed = torch.where(self.has_prev & (speed < prev - down * dt), prev - down * dt, speed)
        self.prev_speed_cmd.copy_(speed)
        self.has_prev.fill_(True)
        if self.kick_cfg is not None:
            kick = (v_now < self.kick_cfg['below']) & (speed > 0.0) & (speed < self.kick_cfg['speed'])
            speed = torch.where(kick, torch.full_like(speed, self.kick_cfg['speed']), speed)
        if self.H > 0:
            nrm = (speed - (self.max_speed + self.min_speed) / 2.0) / ((self.max_speed - self.min_speed) / 2.0)
            new = torch.stack([c0, nrm], 1).float().clamp(-1.0, 1.0)
            self.hist.copy_(torch.cat([new[:, None], self.hist[:, :-1]], 1))
        # wheel angle with this episode's per-side lock and linkage scale
        x = torch.clamp(c0.abs(), max=1.0)
        left = c0 > 0
        lock = torch.where(left, self.steer_left_max, self.steer_right_max)
        kk = torch.where(left, self.scale_l, self.scale_r)
        steer = torch.sign(c0) * lock * x * (kk + (1.0 - kk) * x * x)
        # delays: shift register, output = the command `delay` steps ago
        self.steer_q.copy_(torch.cat([steer[:, None], self.steer_q[:, :-1]], 1))
        steer = self.steer_q.gather(1, self.steer_delay[:, None])[:, 0]
        speed = speed * self.speed_cmd_scale
        self.speed_q.copy_(torch.cat([speed[:, None], self.speed_q[:, :-1]], 1))
        speed = self.speed_q.gather(1, self.speed_delay[:, None])[:, 0]
        a_lim = torch.where(torch.isnan(self.a_brake), self.a_acc,
                            torch.where(speed < v_now - 1e-3, self.a_brake, self.a_acc))
        self.a_lim.copy_(a_lim)
        steer, speed = steer.float().double(), speed.float().double()      # the float32 action array into the gym
        # SpeedAction (pid_accl) / SteeringAngleAction (pid_steer)
        st = self.state
        p = self._params(idx, a_lim)
        vd = speed - st[:, 3]
        accl = torch.where(st[:, 3] >= 0.0, self.speed_gain * vd,
                           torch.where(vd > 0, (2.0 * a_lim / p['v_max']) * vd, (2.0 * a_lim / (-p['v_min'])) * vd))
        sv = STEER_P_GAIN * (steer - st[:, 2])
        sv = torch.where(sv > p['sv_max'], torch.full_like(sv, p['sv_max']),
                         torch.where(sv < -p['sv_max'], torch.full_like(sv, -p['sv_max']), sv))
        new = rk4(st, sv, accl, p, dt)
        yaw = new[:, 4]
        new[:, 4] = torch.where(yaw > TWO_PI, yaw - TWO_PI, torch.where(yaw < 0, yaw + TWO_PI, yaw))
        # lidar + TTC (RaceCar.check_ttc: v, yaw, yaw rate, slip := 0 on a hit)
        lx, ly = self._lidar_pose(new)
        scan = self.lidar.scan(self.tid, lx, ly, new[:, 4])
        vel = new[:, 3]
        ttc = (scan - self.beam_side[None]) / (vel[:, None] * self.beam_cos[None])
        ttc_hit = ((ttc < TTC_THRESH) & (ttc >= 0.0)).any(1) & (vel != 0.0)
        zero = ttc_hit[:, None] & (torch.arange(7, device=self.device)[None] >= 3)
        self.state.copy_(torch.where(zero, torch.zeros_like(new), new))
        self.accel.copy_(torch.where(ttc_hit, torch.zeros_like(accl), accl))
        self.sv.copy_(torch.where(ttc_hit, torch.zeros_like(sv), sv))
        self.scan.copy_(scan)
        st = self.state
        self.k += 1
        kk_ = self.k.clamp(max=len(self.time_acc) - 2)
        truncate = self.time_floordiv[kk_ + 1] >= self.max_steps
        # frenet pose from the float32 observation poses (F1Wrapper._step_pose)
        s, ey, phi, ok = cartesian_to_frenet2(b, self.tid, st[:, 0].float(), st[:, 1].float(), st[:, 4].float(), exact)
        self._count_miss(ok, None)
        L = b.cl_L[self.tid]
        ds_ = s - self.s
        wrap = ds_.abs() > L / 2.0
        ds_ = torch.where(wrap & (ds_ < 0), ds_ + L, torch.where(wrap & (ds_ > 0), ds_ - L, ds_))
        ds_ = torch.where(ds_.abs() > 1.0, torch.zeros_like(ds_), ds_)
        self.delta_s.copy_(ds_); self.s.copy_(s); self.ey.copy_(ey); self.phi.copy_(phi)
        fp = self._footprint_in_wall(self.tid, st)
        collision = ttc_hit | fp
        terminate = collision.clone()
        elapsed = self.time_acc[kk_]
        # laps from progress (F1Wrapper.progress_laps), success, stuck
        self.progress += ds_
        lap = self.progress >= (self.laps_done + 1).double() * L
        lap_done = torch.where(lap, elapsed - self.last_lap, torch.full_like(elapsed, float('nan')))
        self.last_lap.copy_(torch.where(lap, elapsed, self.last_lap))
        self.laps_done += lap.long()
        succ = (self.progress >= self.laps * L) & ~collision
        self.success.copy_(succ)
        terminate = terminate | succ
        if self.STUCK_TIME > 0:
            live = ~succ & ~collision
            adv = live & (self.progress >= self.stuck_ref_p + self.STUCK_DIST)
            self.stuck_ref_p.copy_(torch.where(adv, self.progress, self.stuck_ref_p))
            self.stuck_ref_t.copy_(torch.where(adv, elapsed, self.stuck_ref_t))
            self.max_progress.copy_(torch.where(live, torch.maximum(self.max_progress, self.progress), self.max_progress))
            stk = live & ((elapsed - self.stuck_ref_t > self.STUCK_TIME) | (self.max_progress - self.progress > self.BACKWARD_DIST))
            self.stuck.copy_(stk)
            collision = collision | stk
            terminate = terminate | stk
        self.collision.copy_(collision)
        self.min_wall.copy_(scan.float().amin(1).double())
        self.lat_acc.copy_(st[:, 3] * st[:, 5])
        obs = self._observe(idx, None, exact)
        rew, comps = self._reward(a, lap_done, exact)
        priv = self._privileged(idx)
        info = dict(comps)
        info.update(success=self.success.clone(), stuck=self.stuck.clone(), hard=self.hard.clone(),
                    lap_count=self.laps_done.clone(), track_id=self.tid.clone(), lap_time=self.last_lap.clone(), privileged=priv)
        return dict(obs=obs, rew=rew, term=terminate, trunc=truncate, info=info)

    # ---------------------------------------------------------------- reward
    def _reward(self, cmd, lap_done, exact):
        '''F1Wrapper.calc_reward'''
        dev = self.device
        N = self.N
        st = self.state
        zero = torch.zeros(N, dtype=torch.float64, device=dev)
        forward = self.PROGRESS_COEFF * self.delta_s
        collision_cost = torch.where(self.collision, zero + self._dyn['COLLISION_COST'], zero)
        smoothed = self.reward_geometry.get('straight_mode') == 'smoothed_raceline'
        need_geom = smoothed and (self.STEER_RATE_COST > 0 or self.STRAIGHT_STEER_COST > 0
                                  or self.STRAIGHT_HEADING_COST > 0 or self.STRAIGHT_OFFSET_COST > 0)
        geom = self._line_geometry(st, exact) if need_geom else None

        def on_straight():
            if smoothed:
                return geom['straight']
            b = self.bank
            L = b.cl_L[self.tid]
            ok = torch.ones(N, dtype=torch.bool, device=dev)
            for d in (1.0, 3.0, 6.0):
                ok &= centerline_curvature(b, self.tid, torch.remainder(self.s + d, L)).abs() < self.STRAIGHT_CURV
            return ok
        c0 = cmd[:, 0].double()
        steer_cost = zero
        if self.STEER_RATE_COST > 0:
            steer_cost = self.STEER_RATE_COST * (cmd[:, 0] - self.prev_cmd[:, 0]).double() ** 2
            if smoothed:
                steer_cost = torch.where(geom['curvature'].abs() > 0.3,
                                         steer_cost * float(self.reward_geometry.get('corner_steer_rate_scale', 1.0)), steer_cost)
        straight_cost = zero
        straight = None
        per_m = (torch.clamp(self.delta_s, min=0.0) / (self.STRAIGHT_V_REF * self.dt)) if self.STRAIGHT_V_REF > 0 else zero + 1.0
        if self.STRAIGHT_STEER_COST > 0:
            straight = on_straight()
            if self.STRAIGHT_ENTRY_RESET:
                self.steer_ema.copy_(torch.where(straight & ~self.straight_prev, c0, self.steer_ema))
            self.steer_ema.copy_(self.steer_ema + (c0 - self.steer_ema) * min(1.0, self.dt / self.STRAIGHT_EMA_TIME))
            self.straight_prev.copy_(straight)
            straight_cost = torch.where(straight, self.STRAIGHT_STEER_COST * (c0 - self.steer_ema) ** 2 * per_m, zero)
        sh = so = zero
        if self.STRAIGHT_HEADING_COST > 0 or self.STRAIGHT_OFFSET_COST > 0:
            if straight is None:
                straight = on_straight()
            g = geom if geom is not None else self._line_geometry(st, exact)
            sh = torch.where(straight, self.STRAIGHT_HEADING_COST * torch.clamp(g['heading'].abs() - 0.02, min=0.0) ** 2 * per_m, zero)
            so = torch.where(straight, self.STRAIGHT_OFFSET_COST * torch.clamp(g['lateral'].abs() - 0.05, min=0.0) ** 2 * per_m, zero)
            straight_cost = straight_cost + torch.clamp(sh + so, max=0.10)
        time_cost = zero + self.TIME_COST
        wall_cost = self.WALL_COST * torch.clamp(self.WALL_MARGIN - self.min_wall, min=0.0)
        if self.LAT_ACC_MODE == 'path_normal':
            # driving_physics.path_normal_acceleration: |v| (yaw' + slip') from the applied controls
            d = vehicle_dynamics_st(st, self.sv, self.accel, self._params(self._all, self.a_lim))
            lat = st[:, 3].abs() * (d[:, 4] + d[:, 6])
        else:
            lat = self.lat_acc
        lat_cost = self.LAT_COST * torch.clamp(lat.abs() - self.LAT_GRIP_SHARE * self.mu * 9.81, min=0.0)
        lap_bonus = zero
        if self.LAP_BONUS > 0:
            ok = ~torch.isnan(lap_done) & torch.isfinite(self.ref_lap)
            if self.LAP_BONUS_SKIP_FIRST:
                ok &= self.laps_done > 1
            gain = self.LAP_BONUS_REF_SCALE * self.ref_lap - torch.nan_to_num(lap_done)
            lap_bonus = torch.where(ok, self.LAP_BONUS * (gain if self.LAP_BONUS_SIGNED else torch.clamp(gain, min=0.0)), zero)
        bay_cost = zero
        if self.BAY_COST > 0:
            b = self.bank
            L = b.cl_L[self.tid]
            n = b.w_n[self.tid]
            i = torch.floor(torch.remainder(self.s, L) / L * n).long() % n
            wl, wr = b.w_left[self.tid, i], b.w_right[self.tid, i]
            bay_cost = self.BAY_COST * torch.clamp(self.ey.abs() - torch.where(self.ey > 0, wl, wr) - self.BAY_MARGIN, min=0.0)
        line_cost = deficit_cost = zero
        line_on = self.LINE_COST > 0 or self._line_ever      # a weight annealed to 0 stays in the graph (x 0)
        if line_on or self.SPEED_DEFICIT_COST > 0:
            b = self.bank
            tid = self.tid
            i, _, ok = nearest_point(b.pv_xy, tid, b.pv_n[tid], b.pv_gc[tid], b.pv_gr[tid], st[:, 0], st[:, 1], exact)
            self._count_miss(ok, None)
            if line_on:
                h = b.pv_heading[tid, i]
                pj = b.pv_xy[tid, i]
                off = (-torch.sin(h) * (st[:, 0] - pj[:, 0]) + torch.cos(h) * (st[:, 1] - pj[:, 1])).abs()
                line_cost = torch.where(self.pv_prev, torch.clamp(self._dyn['LINE_COST'] * torch.clamp(off - self.LINE_MARGIN, min=0.0) ** 2,
                                                                  max=self.LINE_CAP), zero)
            if self.SPEED_DEFICIT_COST > 0:
                plan_grip = float((self.preview_cfg.get('plan') or {}).get('grip', 0.0) or 0.0)
                scale = torch.sqrt(torch.clamp(self.mu * 9.81 / plan_grip, max=1.2)) if plan_grip > 0 else zero + 1.0
                vp = b.pv_v[tid, i] * scale
                vp = torch.where(self.speed_cap > 0, torch.minimum(vp, self.speed_cap), vp)
                deficit_cost = torch.where(self.hard, zero,
                                           self.SPEED_DEFICIT_COST * torch.clamp(self.SPEED_DEFICIT_SHARE * vp - st[:, 3], min=0.0))
        reward = (forward - collision_cost - steer_cost - straight_cost - time_cost - wall_cost - lat_cost
                  - bay_cost - line_cost - deficit_cost + lap_bonus)
        comps = dict(forward_reward=forward, straight_heading_cost=sh, straight_offset_cost=so, collision_cost=collision_cost,
                     steer_cost=steer_cost, straight_cost=straight_cost, time_cost=time_cost, wall_cost=wall_cost,
                     lat_cost=lat_cost, lat_acc_reward=lat, lat_acc_yaw_proxy=self.lat_acc.clone(), bay_cost=bay_cost,
                     line_cost=line_cost, deficit_cost=deficit_cost, lap_bonus=lap_bonus)
        return reward, comps

    # ---------------------------------------------------------------- misc
    def vehicle_state(self):
        return self.state

    def set_attr(self, name, value):
        if name == 'uncapped_prob':
            self.sl_cfg['uncapped_prob'] = value
            self._drop_graphs()
        else:
            setattr(self, name, value)

    def close(self):
        self._drop_graphs()
        self._graph_out.clear()


# ===================================================================================================== training setup / adapter
def training_families(args):
    '''
        The track families and shares of train_ppo_s2r with training_mix (training_tracks + utils.training_mix.groups_for)
        and the base track weights (base_track_weights -> step_weights: share / (tracks x length)).
        Returns families {name: [paths]}, shares {name: share}, base weights {basename: w}
    '''
    import train_il_s2r as IL
    from utils.training_mix import groups_for, step_weights
    regular = [t for t in IL.list_variants(IL.MAPS) if IL.HOLDOUT not in t]
    groups = groups_for(args, regular)
    shares = dict(args.training_mix)
    fams = {g: [os.path.abspath(p) for p in ps] for g, ps in groups.items() if shares.get(g, 0) > 0}
    return fams, shares, step_weights(groups, shares)


def make_training_env(task_args, env_cfg, num_envs, seed=0, device='cuda', lidar_dtype=torch.float32, bank_cache=None,
                      adapter=True, verbose=True):
    '''
        The GPU counterpart of train_ppo_s2r's AsyncVectorEnv of make_env workers: sim_mode train, obs noise on,
        training_mix families split over the envs like the workers (step_budgets), base track weights set.
        task_args = IL.get_args([]) of the run (merged task config), env_cfg = train_ppo_s2r.env_config(args).
    '''
    fams, shares, base_w = training_families(task_args)
    env = GpuVecEnv(task_args, None, num_envs, device=device, sim_mode='train', obs_noise=True, seed=seed, families=fams,
                    family_shares=shares, env_cfg=env_cfg, lidar_dtype=lidar_dtype, bank_cache=bank_cache, verbose=verbose)
    env.set_track_weights(base_w, 1.0)
    env.warmup()
    return GymVecAdapter(env) if adapter else env


class GymVecAdapter:
    '''
        numpy view of a GpuVecEnv with the gymnasium 0.29 AsyncVectorEnv interface train_ppo_s2r.py reads:
        reset -> obs, info['privileged']; step -> obs, rew, term, trunc, info with info['final_observation'][i],
        info['final_info'][i] (dict: success, stuck, hard, lap_count, lap_split_times[-1], track_file, privileged,
        reward components) for finished envs and info[k] arrays for the reward components; set_attr, call.
        (Copies to the host every step: fine for a first swap-in; a tensor-native rollout avoids it.)
    '''

    def __init__(self, env):
        self.env = env
        self.num_envs = env.N

    def reset(self, seed=None, options=None):
        obs, info = self.env.reset(seed=seed, options=options)
        return obs.cpu().numpy(), {'privileged': info['privileged'].cpu().numpy()}

    def step(self, actions):
        e = self.env
        obs, rew, term, trunc, info = e.step(torch.as_tensor(np.asarray(actions), device=e.device))
        done = (term | trunc)
        host = {k: v.cpu().numpy() for k, v in info.items() if torch.is_tensor(v)}
        out = {k: host[k] for k in REWARD_KEYS}
        out['privileged'] = host['privileged']
        d = host['success'].copy()
        dn = done.cpu().numpy()
        final_obs = np.empty(e.N, dtype=object)
        final_info = np.empty(e.N, dtype=object)
        for i in np.where(dn)[0]:
            final_obs[i] = host['final_obs'][i]
            fi = {k: float(host[k][i]) for k in REWARD_KEYS}
            fi.update(success=bool(host['success'][i]), stuck=bool(host['stuck'][i]), hard=bool(host['hard'][i]),
                      lap_count=int(host['lap_count'][i]), track_file=e.track_files[int(host['track_id'][i])],
                      privileged=host['final_privileged'][i])
            final_info[i] = fi
        out['final_observation'], out['final_info'] = final_obs, final_info
        out['_final_observation'] = out['_final_info'] = dn
        del d
        return obs.cpu().numpy(), rew.cpu().numpy(), term.cpu().numpy(), trunc.cpu().numpy(), out

    def set_attr(self, name, value):
        self.env.set_attr(name, value)

    def call(self, name, *args, **kwargs):
        return getattr(self.env, name)(*args, **kwargs)

    def close(self):
        self.env.close()
