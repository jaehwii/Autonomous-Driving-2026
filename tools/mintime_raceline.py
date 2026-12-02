#!/usr/bin/env python3
'''
Minimum-lap-time race line (12/01). Objective: the lap time of the SAME speed table the expert and the policy
preview use (utils/raceline.speed_profile: curvature over 1 m, lateral / accel / brake limits, v_max) - so the
optimized time is what the car is told to drive. No shape rules (no forced straights, no minimum curvature):
straights, tangent joins, late apexes come out of the time objective. Hard requirements:
  - wall: the line keeps CLEARANCE (0.45 m = car half width 0.15 + 0.30 m, user 12/01 "B") from every occupied
    cell of the track's own occupancy grid; offsets stay in the free interval that is connected to the
    centerline along its normal (never through a thin wall into the next corridor)
  - steering: curvature within STEER_SHARE of full lock (0.5 rad -> R 0.69 m) and the curvature rate the
    steering servo can follow at the planned speed (sv_max 2.65 rad/s x RATE_SHARE)
Variables: lateral offsets from the centerline every KNOT m (periodic cubic spline -> 0.1 m line).
Several starts (centerline, minimum curvature, the stored line, optional extra lines); the fastest feasible wins.
The final choice between lines is made in the closed-loop simulator (tools/eval_raceline_1201.py), not here.

    python3 tools/mintime_raceline.py TRACK.npz [...] --out DIR [--a_lat 6.0] [--extra other_line.npz]
'''
import argparse
import json
import os
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src/f1tenth'))

CLEARANCE = 0.45      # [m] line (car center) to wall; body side to wall 0.30
WHEELBASE = 0.34
MAX_STEER = 0.50      # [rad] full lock (configs/task/f1tenth_preview_1126.yaml)
STEER_SHARE = 0.95    # plan with at most this share of the lock (on the 0.5 m curvature, see LOCK_SPAN)
LOCK_SPAN = 0.5       # [m] curvature span for the lock check: the expert follows with a 0.6 m look-ahead, so
                      # finer kinks are smoothed anyway (stored lines reach 2.1 1/m over 0.3 m, 1.6 over 0.5 m)
SV_MAX = 2.65         # [rad/s] steering servo speed (configs/task/dynamic.yaml)
RATE_SHARE = 0.7
LIMITS = dict(v_min=0.5, v_max=8.0, a_lat=6.0, a_acc=2.9, a_brake=3.7)   # = expert / preview speed table (11/26)
FINE = 0.1            # [m] line spacing (as the stored race lines)
BODY_LON = (-0.31, 0.0, 0.29)   # [m] body sample points from the line point (car 0.60 m long, utils body screen)
BODY_LAT = (-0.15, 0.0, 0.15)   # [m] (car 0.30 m wide)
KNOT = 0.5            # [m] offset variables spacing (finest)
SCALES = (2.0, 1.0, 0.5)   # [m] coarse-to-fine knot spacings


def periodic_spline_matrix(n_knots, n_fine):
    '''(n_fine, n_knots) matrix B: periodic cubic spline through knot values, evaluated at n_fine even samples'''
    from scipy.interpolate import CubicSpline
    s_k = np.arange(n_knots + 1) / n_knots
    s_f = np.arange(n_fine) / n_fine
    B = np.zeros((n_fine, n_knots))
    for j in range(n_knots):
        e = np.zeros(n_knots + 1)
        e[j] = 1.0
        if j == 0:
            e[-1] = 1.0
        B[:, j] = CubicSpline(s_k, e, bc_type='periodic')(s_f)
    return B


def offset_bounds(center, normal, occ_free_dist, origin, res, clearance, reach=3.0, step=0.02):
    '''per centerline point: [lo, hi] offsets along the normal where the wall distance >= clearance, in the interval
       connected to offset 0 (or to the free offset nearest 0 if the centerline itself is too close to a wall)'''
    H, W = occ_free_dist.shape
    offs = np.arange(-reach, reach + 1e-9, step)
    lo, hi = np.zeros(len(center)), np.zeros(len(center))
    best_d = np.zeros(len(center))                  # largest wall distance reachable across this normal
    for i, (c, nrm) in enumerate(zip(center, normal)):
        p = c[None] + offs[:, None] * nrm[None]
        ij = np.floor((p - origin) / res).astype(int)
        ok = (ij[:, 0] >= 0) & (ij[:, 0] < W) & (ij[:, 1] >= 0) & (ij[:, 1] < H)
        d = np.zeros(len(offs))
        d[ok] = occ_free_dist[ij[ok, 1], ij[ok, 0]]
        # the free interval connected to the centerline only (never through a wall into the next corridor)
        best_d[i] = _connected_max(d, int(np.argmin(np.abs(offs))))
        good = d >= clearance
        if not good.any():
            k = int(np.argmax(d))
            lo[i] = hi[i] = offs[k]
            continue
        k0 = int(np.argmin(np.where(good, np.abs(offs), np.inf)))
        a = k0
        while a > 0 and good[a - 1]:
            a -= 1
        b = k0
        while b < len(offs) - 1 and good[b + 1]:
            b += 1
        lo[i], hi[i] = offs[a], offs[b]
    offset_bounds.best_d = best_d
    return lo, hi


def _connected_max(d, k0):
    '''max of d over the run of positive values around index k0'''
    if d[k0] <= 0:
        return 0.0
    a = k0
    while a > 0 and d[a - 1] > 0:
        a -= 1
    b = k0
    while b < len(d) - 1 and d[b + 1] > 0:
        b += 1
    return float(d[a:b + 1].max())


def curvature_np(xy, span):
    from utils.raceline import curvature_smooth
    return curvature_smooth(xy, span=span)


def taut_reference(center, dist, origin, res, clearance, ds=0.2, iters=4000, max_step=0.03, log=None):
    '''Reference path that does not depend on how the centerline was drawn (12/02): the shortest closed path in the
       free space with the same topology as the centerline (a rubber band), kept at least min(clearance, local
       half-width) from the walls. Dead-end pockets and detours of a hand-drawn centerline cost length, so the band
       pulls out of them; corners are hugged on the inside, which leaves the whole corridor width outside the
       reference for the optimizer. Moves are capped and never cross an occupied cell (no jumping through thin
       walls into the next corridor).'''
    from utils.raceline import resample_closed, tangents_normals
    H, W = dist.shape
    gy, gx = np.gradient(dist)

    def at(a, p):
        ij = np.floor((p - origin) / res).astype(int)
        ij[:, 0] = np.clip(ij[:, 0], 0, W - 1)
        ij[:, 1] = np.clip(ij[:, 1], 0, H - 1)
        return a[ij[:, 1], ij[:, 0]]

    def free_move(p0, p1):
        ok = np.ones(len(p0), bool)
        for f in (0.25, 0.5, 0.75, 1.0):
            ok &= at(dist, p0 + f * (p1 - p0)) > res
        return np.where(ok[:, None], p1, p0)

    p, _ = resample_closed(center, ds)
    _, nrm = tangents_normals(p)                             # never ask more than the narrowest corridor gives
    offset_bounds(p, nrm, dist, origin, res, clearance)
    need = min(clearance, 0.9 * float(offset_bounds.best_d.min()))
    for it in range(iters):
        if it and it % 25 == 0:                               # keep the spacing even (linear: no overshoot into walls)
            q = np.vstack([p, p[:1]])
            s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(q, axis=0), axis=1))]
            n = max(int(round(s[-1] / ds)), 16)
            si = np.linspace(0, s[-1], n, endpoint=False)
            p = np.stack([np.interp(si, s, q[:, 0]), np.interp(si, s, q[:, 1])], 1)
        mid = 0.5 * (np.roll(p, 1, 0) + np.roll(p, -1, 0))
        d = mid - p
        nd = np.linalg.norm(d, axis=1, keepdims=True)
        p = free_move(p, p + d * np.minimum(1.0, max_step / (nd + 1e-12)))
        for _ in range(3):                                    # back out to the required wall distance (uphill)
            dd = at(dist, p)
            low = dd < need
            if not low.any():
                break
            g = np.stack([at(gx, p), at(gy, p)], 1)
            gn = np.linalg.norm(g, axis=1, keepdims=True)
            step = np.where(low[:, None], g / (gn + 1e-12) * np.minimum(max_step, (need - dd)[:, None]), 0.0)
            p = free_move(p, p + step)
    k = int(np.argmin(np.sum((p - center[0]) ** 2, 1)))     # same start as the centerline
    p = np.roll(p, -k, 0)
    for _ in range(5):                                        # light smoothing of the polyline kinks
        p = free_move(p, 0.5 * p + 0.25 * (np.roll(p, 1, 0) + np.roll(p, -1, 0)))
    if log:
        L0 = np.sum(np.linalg.norm(np.diff(np.vstack([center, center[:1]]), axis=0), axis=1))
        L1 = np.sum(np.linalg.norm(np.diff(np.vstack([p, p[:1]]), axis=0), axis=1))
        log(f'  reference: taut path {L1:.2f} m (centerline {L0:.2f} m), wall distance min {at(dist, p).min():.2f} m')
    return p


def centered_reference(ref, dist, origin, res, iters=10, ds=0.1):
    '''Centerline for the track file (12/02): the taut reference moved to the middle of the corridor it runs in.
       Each side's wall distance along the normal (connected free run only) is capped at the median half-width,
       so a dead-end pocket or a run-off beside the corridor does not pull the center into it (around a wall tip
       the center then keeps the median half-width from the tip, as in a corridor of the usual width).
       Returns (center, w_left, w_right) with the capped widths (the corridor without pockets, as track_gen's
       w_left / w_right, which the bay cost compares against).'''
    from utils.raceline import resample_closed, tangents_normals
    H, W = dist.shape
    offs = np.arange(0.0, 3.0, 0.01)

    def side(p, nrm):
        out = np.zeros(len(p))
        for i in range(len(p)):
            q = p[i] + offs[:, None] * nrm[i]
            ij = np.floor((q - origin) / res).astype(int)
            ok = (ij[:, 0] >= 0) & (ij[:, 0] < W) & (ij[:, 1] >= 0) & (ij[:, 1] < H)
            d = np.zeros(len(offs))
            d[ok] = dist[ij[ok, 1], ij[ok, 0]]
            blocked = np.where(d <= res * 0.5)[0]
            out[i] = offs[blocked[0]] if len(blocked) else offs[-1]
        return out

    p, _ = resample_closed(np.asarray(ref, float), ds)
    for _ in range(iters):
        _, n = tangents_normals(p)
        wl, wr = side(p, n), side(p, -n)
        cap = float(np.median(0.5 * (wl + wr)))
        wl, wr = np.minimum(wl, cap), np.minimum(wr, cap)
        shift = 0.5 * (wl - wr)
        k = np.ones(21) / 21.0                                 # smooth the shift over ~2 m
        shift = np.convolve(np.r_[shift[-10:], shift, shift[:10]], k, 'valid')
        p = p + shift[:, None] * n
        p, _ = resample_closed(p, ds)
    _, n = tangents_normals(p)
    wl, wr = side(p, n), side(p, -n)
    cap = 1.5 * float(np.median(0.5 * (wl + wr)))           # widths: real walls, pockets cut at 1.5 x the usual
    return p, np.minimum(wl, cap), np.minimum(wr, cap)


class Problem:
    def __init__(self, z, clearance=CLEARANCE, limits=LIMITS, knot=KNOT, reference=None):
        import torch
        from scipy.ndimage import distance_transform_edt
        from utils.raceline import resample_closed, tangents_normals
        self.torch = torch
        self.z, self.limits = z, dict(limits)
        ref = z['centerline'].astype(float) if reference is None else np.asarray(reference, float)
        center, L = resample_closed(ref, FINE)
        self.N = len(center)
        self.L = L
        self.ds_c = L / self.N
        _, normal = tangents_normals(center)
        self.center, self.normal = center, normal
        free = z['occupancy'] > 128
        self.res = float(z['resolution'])
        self.origin = np.asarray(z['origin'][:2], float)
        self.dist = distance_transform_edt(free) * self.res
        lo, hi = offset_bounds(center, normal, self.dist, self.origin, self.res, clearance)
        # corridors narrower than 2 x clearance: there the line can only get as far from the walls as the middle
        self.clear_need = float(min(clearance, offset_bounds.best_d.min()))
        # inside of a tight centerline turn: offsets beyond 0.9 x its radius would fold the line
        kc = curvature_np(center, 0.5)
        rad = 0.9 / np.maximum(np.abs(kc), 1e-6)
        hi = np.where(kc > 0, np.minimum(hi, rad), hi)       # left turn: inside is +normal (left)
        lo = np.where(kc < 0, np.maximum(lo, -rad), lo)
        lo, hi = np.minimum(lo, hi), np.maximum(lo, hi)
        self.lo, self.hi = lo, hi
        T = lambda a: torch.as_tensor(a, dtype=torch.float64)
        self.tc, self.tn = T(center), T(normal)
        self.tlo, self.thi = T(lo), T(hi)
        # wall-distance map for the body footprint (bilinear, differentiable): (1, 1, H, W)
        self.tdist = T(self.dist)[None, None]
        self.body_clear = self.clear_need - 0.15              # body side to wall (0.35 m at clearance 0.50; less only where the corridor is narrower)
        self.set_knots(knot)
        self.kmax = np.tan(STEER_SHARE * MAX_STEER) / WHEELBASE

    def set_knots(self, knot):
        '''offset variables every `knot` m (coarse-to-fine optimization changes this)'''
        torch = self.torch
        self.knot = knot
        self.K = max(8, int(round(self.L / knot)))
        self.B = periodic_spline_matrix(self.K, self.N)
        self.kidx = np.round(np.arange(self.K) * self.N / self.K).astype(int) % self.N
        half = max(1, int(round(0.5 * knot / self.ds_c)))
        win = (self.kidx[:, None] + np.arange(-half, half + 1)[None]) % self.N
        # knot bounds: the tightest fine bound around the knot (the spline between knots is checked by the penalty)
        self.klo, self.khi = self.lo[win].max(1), self.hi[win].min(1)
        bad = self.klo > self.khi
        mid = 0.5 * (self.klo + self.khi)
        self.klo[bad], self.khi[bad] = mid[bad], mid[bad]
        self.tB = torch.as_tensor(self.B, dtype=torch.float64)

    def to_knots(self, n_fine):
        '''fine offsets (N,) -> knot values for the current knots (the spline interpolates its knots)'''
        return np.clip(np.asarray(n_fine)[self.kidx], self.klo, self.khi)

    # ---------------------------------------------------------------- offsets <-> line
    def fine(self, n_knots):
        return self.B @ n_knots

    def line(self, n_knots):
        return self.center + (self.B @ n_knots)[:, None] * self.normal

    def project(self, xy):
        '''knot offsets of an existing closed line: each of its points -> (nearest centerline arc position, signed
           normal offset), then interpolated at the knots along the centerline (periodic)'''
        from scipy.spatial import cKDTree
        from utils.raceline import resample_closed
        p, _ = resample_closed(np.asarray(xy, float), 0.05)
        _, j = cKDTree(self.center).query(p)
        sc = np.arange(self.N) * self.ds_c
        d = p - self.center[j]
        t = np.stack([-self.normal[j, 1], self.normal[j, 0]], 1)
        s_p = sc[j] + np.sum(d * t, 1)
        off = np.sum(d * self.normal[j], 1)
        order = np.argsort(s_p % self.L)
        s_p, off = s_p[order] % self.L, off[order]
        s_k = np.arange(self.K) * self.L / self.K
        n = np.interp(s_k, np.r_[s_p - self.L, s_p, s_p + self.L], np.r_[off, off, off])
        # a little smoothing: clipping at the bounds otherwise leaves kinks the optimizer starts stuck in
        n = (np.roll(n, 1) + 2 * n + np.roll(n, -1)) / 4
        return np.clip(n, self.klo, self.khi)

    # ---------------------------------------------------------------- torch model
    def _curv(self, xy, span):
        torch = self.torch
        k = max(1, int(round(span / FINE)))
        p0, p1, p2 = torch.roll(xy, k, 0), xy, torch.roll(xy, -k, 0)
        a = torch.linalg.norm(p1 - p0, dim=1)
        b = torch.linalg.norm(p2 - p1, dim=1)
        c = torch.linalg.norm(p2 - p0, dim=1)
        cross = (p1 - p0)[:, 0] * (p2 - p1)[:, 1] - (p1 - p0)[:, 1] * (p2 - p1)[:, 0]
        return 2.0 * cross / (a * b * c + 1e-9)

    def _speed(self, kappa, seg):
        '''utils.raceline.speed_profile in closed form: v^2 = min(lateral, accel from any earlier point, brake to
           any later point); constant limits -> cumulative minima (differentiable)'''
        torch = self.torch
        lim = self.limits
        v2lat = torch.clamp(lim['a_lat'] / (kappa.abs() + 1e-6), lim['v_min'] ** 2, lim['v_max'] ** 2)
        n = len(seg)
        S = torch.cat([torch.zeros(1, dtype=seg.dtype), torch.cumsum(torch.cat([seg, seg]), 0)[:-1]])  # 2n
        V = torch.cat([v2lat, v2lat])
        # accel: v_i^2 <= min_{j<=i} V_j + 2 a (S_i - S_j); point j's speed limits the following points
        f = torch.cummin(V - 2 * lim['a_acc'] * S, 0).values + 2 * lim['a_acc'] * S
        fwd = f[n:]
        # brake: v_i^2 <= min_{j>=i} V_j + 2 b (S_j - S_i)
        g = torch.flip(torch.cummin(torch.flip(V + 2 * lim['a_brake'] * S, [0]), 0).values, [0]) - 2 * lim['a_brake'] * S
        bwd = g[:n]
        v2 = torch.minimum(torch.minimum(v2lat, fwd), bwd)
        return torch.sqrt(torch.clamp(v2, lim['v_min'] ** 2, None))

    def _body_penalty(self, xy):
        '''the car body (0.60 x 0.30 m, 3 x 3 points along / across the line heading) keeps body_clear from walls:
           in tight turns the corners swing out although the center line keeps its clearance (11/26 hall maps)'''
        torch = self.torch
        t = torch.roll(xy, -1, 0) - torch.roll(xy, 1, 0)
        t = t / torch.linalg.norm(t, dim=1, keepdim=True).clamp(min=1e-9)
        nrm = torch.stack([-t[:, 1], t[:, 0]], 1)
        pts = torch.cat([xy + u * t + w * nrm for u in BODY_LON for w in BODY_LAT])          # (9N, 2)
        H, W = self.dist.shape
        gx = (pts[:, 0] - self.origin[0]) / self.res / W * 2 - 1
        gy = (pts[:, 1] - self.origin[1]) / self.res / H * 2 - 1
        grid = torch.stack([gx, gy], 1)[None, None]                                          # (1, 1, 9N, 2)
        d = torch.nn.functional.grid_sample(self.tdist, grid, mode='bilinear', align_corners=False,
                                            padding_mode='zeros')[0, 0, 0]
        return torch.sum(torch.relu(self.body_clear - d) ** 2) / 9.0

    def objective(self, n_knots_t, with_terms=False):
        torch = self.torch
        n = self.tB @ n_knots_t
        xy = self.tc + n[:, None] * self.tn
        seg = torch.linalg.norm(torch.roll(xy, -1, 0) - xy, dim=1)
        kap = self._curv(xy, 1.0)                                  # the production speed table's curvature
        v = self._speed(kap, seg)
        T = torch.sum(seg / v)
        # feasibility (soft, steep): walls at the 0.1 m samples, steering lock / rate on short-span curvature
        wall = torch.sum(torch.relu(n - self.thi) ** 2 + torch.relu(self.tlo - n) ** 2)
        k3 = self._curv(xy, LOCK_SPAN)
        lock = torch.sum(torch.relu(k3.abs() - self.kmax) ** 2)
        delta = torch.atan(WHEELBASE * k3)
        ddelta = (torch.roll(delta, -1, 0) - delta) / seg.clamp(min=1e-4)
        rate = torch.sum(torch.relu(ddelta.abs() * v - RATE_SHARE * SV_MAX) ** 2) * FINE
        smooth = torch.sum((torch.roll(n_knots_t, 1) - 2 * n_knots_t + torch.roll(n_knots_t, -1)) ** 2)
        body = self._body_penalty(xy)
        J = T + 2000.0 * wall + 2000.0 * body + 50.0 * lock + 0.5 * rate + 1e-3 * smooth
        if with_terms:
            return J, dict(T=float(T), wall=float(wall), body=float(body), lock=float(lock), rate=float(rate))
        return J

    def solve(self, x0, iters=3000, restarts=3, sigma=0.0, m=8, seed=0):
        '''L-BFGS-B on the lap time averaged over m fixed random offset perturbations of size sigma [m] (a smoothed
           objective: the lap time alone is only piecewise smooth - min / cumulative min / relu - and plain gradient
           descent stopped in poor kinks; utils/raceline.refine_min_time got around it with 2 cm finite
           differences), restarted from its own result'''
        E = np.random.default_rng(seed).normal(0.0, sigma, (m, self.K))
        E[0] = 0.0                                                   # the unperturbed line is always in the average
        x, best = np.asarray(x0, float), None
        for _ in range(restarts):
            x, r = self._solve(x, iters, E)
            if best is not None and r.fun > best[1].fun - 1e-6:
                break
            best = (x, r)
        return best

    def _solve(self, x0, iters, E):
        from scipy.optimize import minimize
        torch = self.torch
        tE = torch.as_tensor(E, dtype=torch.float64)

        def fg(x):
            t = torch.tensor(x, dtype=torch.float64, requires_grad=True)
            J = sum(self.objective(t + e) for e in tE) / len(tE)
            J.backward()
            return float(J), t.grad.numpy().copy()
        r = minimize(fg, np.clip(x0, self.klo, self.khi), jac=True, method='L-BFGS-B',
                     bounds=list(zip(self.klo, self.khi)), options=dict(maxiter=iters, maxfun=iters * 3))
        return r.x, r

    def min_curvature_start(self, iters=300):
        '''minimum summed squared curvature within the same bounds (a start, not a goal)'''
        from scipy.optimize import minimize
        torch = self.torch

        def fg(x):
            t = torch.tensor(x, dtype=torch.float64, requires_grad=True)
            xy = self.tc + (self.tB @ t)[:, None] * self.tn
            J = torch.sum(self._curv(xy, 0.5) ** 2) * FINE
            J.backward()
            return float(J), t.grad.numpy().copy()
        r = minimize(fg, np.zeros(self.K), jac=True, method='L-BFGS-B', bounds=list(zip(self.klo, self.khi)),
                     options=dict(maxiter=iters))
        return r.x

    # ---------------------------------------------------------------- checks with production code
    def check(self, xy):
        '''production speed table lap time + the hard checks on a 0.1 m line'''
        from utils.raceline import resample_closed, speed_profile, lap_time
        p, _ = resample_closed(np.asarray(xy, float), FINE)
        v = speed_profile(p, **self.limits)
        H, W = self.dist.shape
        ij = np.floor((p - self.origin) / self.res).astype(int)
        inside = (ij[:, 0] >= 0) & (ij[:, 0] < W) & (ij[:, 1] >= 0) & (ij[:, 1] < H)
        clr = float(self.dist[ij[inside, 1], ij[inside, 0]].min()) if inside.all() else 0.0
        # body footprint (0.60 x 0.30 m) corners and edges
        from utils.raceline import tangents_normals
        t, nn = tangents_normals(p)
        body = np.array([(u, w) for u in BODY_LON for w in BODY_LAT])
        pts = p[:, None] + t[:, None] * body[None, :, 0, None] + nn[:, None] * body[None, :, 1, None]
        bij = np.floor((pts - self.origin) / self.res).astype(int)
        bij[..., 0] = np.clip(bij[..., 0], 0, W - 1)
        bij[..., 1] = np.clip(bij[..., 1], 0, H - 1)
        body_clr = float(self.dist[bij[..., 1], bij[..., 0]].min())
        k3 = np.abs(curvature_np(p, LOCK_SPAN))
        return dict(lap_s=lap_time(p, v), clearance_m=clr, body_clearance_m=body_clr,
                    max_curv=float(k3.max()), curv_limit=float(self.kmax), length_m=float(
                        np.sum(np.linalg.norm(np.roll(p, -1, 0) - p, axis=1))), v_mean=float(np.mean(v))), p


def optimize_track(path, clearance=CLEARANCE, limits=LIMITS, extra=(), iters=3000, log=print,
                   starts=('centerline', 'min_curvature', 'stored'), reference='taut', passes=3):
    '''reference: 'taut' (default, 12/02) = taut_reference() from the map, independent of the drawn centerline;
       'centerline' = the stored centerline (before 12/02: its detours, e.g. into a dead-end pocket, fixed the
       line's route). passes: after the first optimization the best line becomes the reference and is optimized
       again from zero offset (its normals span the corridor where the line actually runs).'''
    z = np.load(path)
    t0 = time.time()
    ref = None
    if reference == 'taut':
        from scipy.ndimage import distance_transform_edt
        from utils.raceline import resample_closed
        res_ = float(z['resolution'])
        dist = distance_transform_edt(z['occupancy'] > 128) * res_
        ref = taut_reference(resample_closed(z['centerline'].astype(float), 0.1)[0], dist,
                             np.asarray(z['origin'][:2], float), res_, clearance, log=log)
    out, line = _optimize(z, path, clearance, limits, extra, iters, log, starts, ref, t0)
    for k in range(1, passes):
        if line is None:                   # nothing feasible yet: re-centre on the least infeasible line and retry
            log(f'  pass {k + 1}: reference = least infeasible line')
            out2, line2 = _optimize(z, path, clearance, limits, (), iters, log, ('centerline',), out['near_line'], t0)
            out2['starts'] = {**out['starts'], **{f'pass{k + 1}_{n}': v for n, v in out2['starts'].items()}}
            if line2 is not None:
                out2['best']['start'] = f'pass{k + 1}'
            out, line = out2, line2
            continue
        log(f'  pass {k + 1}: reference = best line')
        out2, line2 = _optimize(z, path, clearance, limits, (), iters, log, ('centerline',), line, t0)
        if line2 is None or out2['best']['lap_s'] >= out['best']['lap_s'] - 1e-3:
            break
        out2['starts'] = {**out['starts'], **{f'pass{k + 1}_{n}': v for n, v in out2['starts'].items()}}
        out2['best']['start'] = f"pass{k + 1}"
        out, line = out2, line2
    out.pop('near_line', None)
    out['reference'], out['passes'] = reference, passes
    optimize_track.taut = ref
    out['seconds'] = time.time() - t0
    return out, line


def _optimize(z, path, clearance, limits, extra, iters, log, starts, ref, t0):
    prob = Problem(z, clearance, limits, reference=ref)
    make = {'centerline': lambda: np.zeros(prob.K), 'min_curvature': prob.min_curvature_start,
            'stored': lambda: prob.project(z['raceline'])}
    starts = {k: make[k]() for k in starts}
    for i, e in enumerate(extra):
        starts[f'extra{i}'] = prob.project(np.load(e)['raceline'])
    starts = {k: prob.fine(v) for k, v in starts.items()}        # as fine offsets (knot spacing changes below)
    prob.fine_starts = True
    base, _ = prob.check(z['raceline'])
    out = dict(track=os.path.basename(path), knots=prob.K, length_m=prob.L, stored=base, starts={})
    best, near = None, None
    for name, n_fine in starts.items():
        nit = 0
        for knot in SCALES:                                   # coarse -> fine: escapes poor local optima
            prob.set_knots(knot)
            x, r = prob.solve(prob.to_knots(n_fine), iters)
            n_fine, nit = prob.fine(x), nit + r.nit
        r.nit = nit
        res, p = prob.check(prob.line(x))
        _, terms = prob.objective(prob.torch.tensor(x), with_terms=True)
        prob.set_knots(KNOT)
        tol = prob.res / 2
        need = prob.clear_need
        ok = (res['clearance_m'] >= need - tol and res['body_clearance_m'] >= need - 0.15 - tol
              and res['max_curv'] <= prob.kmax * 1.05)
        res.update(feasible=bool(ok), clearance_needed=need, iters=int(r.nit), **{f'pen_{k}': v for k, v in terms.items() if k != 'T'})
        out['starts'][name] = res
        res['message'] = str(r.message)
        log(f"  {name:14s} lap {res['lap_s']:7.3f} s  clr {res['clearance_m']:.3f}  body {res['body_clearance_m']:.3f}  "
            f"kmax {res['max_curv']:.2f}/{prob.kmax:.2f}  {'ok' if ok else 'INFEASIBLE'}  ({r.nit} it, {str(r.message)[:40]})")
        if ok and (best is None or res['lap_s'] < best[0]['lap_s']):
            best = (res, p, name)
        viol = (max(0.0, need - tol - res['clearance_m']) + max(0.0, need - 0.15 - tol - res['body_clearance_m'])
                + max(0.0, res['max_curv'] / (prob.kmax * 1.05) - 1.0))
        if near is None or viol < near[0]:
            near = (viol, p)
    out['near_line'] = near[1]              # least infeasible line: the next pass's reference when nothing is feasible
    out['seconds'] = time.time() - t0
    if best is None:                       # nothing meets the hard limits (e.g. a turn tighter than the lock allows):
        out['best'] = None                 # keep the stored line; the caller copies it unchanged
        out['kept_stored'] = True
        return out, None
    out['best'] = dict(start=best[2], **best[0])
    return out, best[1]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('tracks', nargs='+')
    ap.add_argument('--out', required=True, help='output dir: <name>.npz (source track with the new raceline) + report.json')
    ap.add_argument('--a_lat', type=float, default=LIMITS['a_lat'], help='[m/s^2] cornering (training speed table: 6.0)')
    ap.add_argument('--a_acc', type=float, default=LIMITS['a_acc'], help='[m/s^2] acceleration (11/24 car 2.7-3.0, not a limit test)')
    ap.add_argument('--a_brake', type=float, default=LIMITS['a_brake'], help='[m/s^2] braking (11/24 car 3.4-4.2, wheels locked)')
    ap.add_argument('--v_max', type=float, default=LIMITS['v_max'], help='[m/s] speed cap')
    ap.add_argument('--clearance', type=float, default=CLEARANCE)
    ap.add_argument('--steer_share', type=float, default=STEER_SHARE, help='share of full lock allowed (0.5 m curvature)')
    ap.add_argument('--rate_share', type=float, default=RATE_SHARE, help='share of the servo speed sv_max allowed')
    ap.add_argument('--iters', type=int, default=3000)
    ap.add_argument('--extra', nargs='*', default=[], help='extra start lines (same map), e.g. Codex candidates')
    ap.add_argument('--scales', nargs='+', type=float, default=None, help='coarse-to-fine knot spacings [m] (default 2 1 0.5)')
    ap.add_argument('--starts', nargs='+', default=['centerline', 'min_curvature', 'stored'],
                    choices=['centerline', 'min_curvature', 'stored'], help='start lines (long tracks: stored only, 1/3 time)')
    ap.add_argument('--reference', default='taut', choices=['taut', 'centerline'],
                    help="path the offsets are measured from: 'taut' = shortest wall-clear loop from the map (default), "
                         "'centerline' = the stored centerline (old behaviour)")
    ap.add_argument('--recenter', action='store_true',
                    help='also replace the centerline (and w_left / w_right / length) in the output by the taut '
                         'reference moved to the corridor middle: removes detours of a hand-drawn centerline (pockets) '
                         'from progress, starts and the bay cost')
    ap.add_argument('--passes', type=int, default=3, help='optimization rounds in all; each later round re-centres on the '
                    'best line (or the least infeasible one when nothing met the limits yet)')
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    lim = dict(LIMITS, a_lat=a.a_lat, a_acc=a.a_acc, a_brake=a.a_brake, v_max=a.v_max)   # must equal the training speed table
    globals()['STEER_SHARE'] = a.steer_share          # read by Problem (kmax)
    globals()['RATE_SHARE'] = a.rate_share
    if a.scales:
        globals()['SCALES'] = tuple(a.scales)
        globals()['KNOT'] = min(a.scales)
    rep = dict(limits=lim, clearance=a.clearance, steer_share=a.steer_share, rate_share=a.rate_share,
               reference=a.reference, passes=a.passes, tracks=[])
    for t in a.tracks:
        print(os.path.basename(t), flush=True)
        r, line = optimize_track(t, a.clearance, lim, a.extra if len(a.tracks) == 1 else (), a.iters, starts=a.starts,
                              reference=a.reference, passes=a.passes)
        rep['tracks'].append(r)
        z = np.load(t)
        d = {k: z[k] for k in z.files}
        if line is None:
            print('  -> no line meets the limits: stored line kept', flush=True)
        else:
            d['raceline'] = line.astype(np.float32)
        if a.recenter and getattr(optimize_track, 'taut', None) is not None:
            from scipy.ndimage import distance_transform_edt
            res_ = float(z['resolution'])
            org = np.asarray(z['origin'][:2], float)
            c, wl, wr = centered_reference(optimize_track.taut, distance_transform_edt(z['occupancy'] > 128) * res_, org, res_)
            k = int(np.argmin(np.sum((c - z['centerline'][0]) ** 2, 1)))     # same start point
            c, wl, wr = np.roll(c, -k, 0), np.roll(wl, -k), np.roll(wr, -k)
            L = float(np.sum(np.linalg.norm(np.roll(c, -1, 0) - c, axis=1)))
            d.update(centerline=c.astype(np.float32), w_left=wl.astype(np.float32), w_right=wr.astype(np.float32), length=L)
            r['recentered'] = dict(length_m=L, old_length_m=float(z['length']) if 'length' in z.files else None,
                                   min_width_m=float((wl + wr).min()))
            print(f"  -> centerline replaced: {L:.2f} m (was {r['recentered']['old_length_m']}), min width {(wl + wr).min():.2f} m", flush=True)
        np.savez_compressed(os.path.join(a.out, os.path.basename(t)), **d)    # (no new line: the stored one, unchanged)
        if line is not None:
            b = r['best']
            print(f"  -> {b['start']}: {b['lap_s']:.3f} s vs stored {r['stored']['lap_s']:.3f} s "
                  f"({(b['lap_s'] / r['stored']['lap_s'] - 1) * 100:+.1f} %), {r['seconds']:.0f} s", flush=True)
        json.dump(rep, open(os.path.join(a.out, 'report.json'), 'w'), indent=1)


if __name__ == '__main__':
    main()
