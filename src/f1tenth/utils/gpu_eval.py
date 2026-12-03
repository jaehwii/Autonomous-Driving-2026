'''
    train_il_s2r.evaluate on the GPU simulator: every (setting, track) episode of an evaluation is one environment of
    a GpuVecEnv (sim_mode eval / worst, obs noise on, no auto-reset), so a whole evaluation runs as one batch.

    Same jobs as IL.evaluate / eval_worker: for each setting (cap, start) and each sorted track i, seed 7 + i, a cap
    tuple is taken in turn (cap[i % len]); 2-lap episodes with the task config's max steps; success = env.success,
    time = elapsed at the end; result rows (name@cap/start, ok, time, steering jitter, phase metrics).

    The episode's own random draws that F1Wrapper.reset takes from np.random.default_rng(seed) are replayed exactly
    (speed-reading scale, lidar noise scale, mount rotation, start pose, initial localization offset), so every model
    and the CPU evaluation see the same start pose and noise level per run. The per-step noise (lidar ranges, speed
    reading, localization jitter) comes from the GPU generator: results match the CPU statistically, and exactly
    with obs noise off (tools_gpu/eval_parity.py).
'''
import copy
import os
import time

import numpy as np
import torch

from utils.gpu_rollout import normalizer  # noqa: F401  (same normalization helpers)


def cpu_episode_draws(seed, path, start, obs_cfg, s2r, mode, obs_noise=True):
    '''the draws F1Wrapper.reset takes from default_rng(seed) for an evaluation episode (sim_mode eval / worst)'''
    from utils.env import F1Wrapper
    rng = np.random.default_rng(seed)
    speed_scale, k, rot_beams = 1.0, 1.0, 0
    if obs_noise:
        sr = obs_cfg['speed']['scale_range']
        speed_scale = rng.uniform(*sr)
        if mode == 'worst':
            k = float(s2r.get('noise_scale', [1.0, 1.0])[F1Wrapper.WORST_END['noise_scale']])
        else:
            k = float(rng.uniform(*s2r.get('noise_scale', [1.0, 1.0])))
        rot = obs_cfg['lidar'].get('rotation_deg', 0.0)
        rot_beams = int(round(rng.uniform(-rot, rot) / 0.25)) if rot > 0 else 0
    with np.load(path) as z:
        xy = np.asarray(z['centerline'], np.float32).astype(np.float64)
        wl, wr = np.asarray(z['w_left']), np.asarray(z['w_right'])
    n = len(xy)
    i = int(rng.integers(n))
    t = xy[(i + 1) % n] - xy[i - 1]
    yaw = float(np.arctan2(t[1], t[0]))
    x, y, th = xy[i, 0], xy[i, 1], yaw
    if start == 'random':
        dh = float(rng.uniform(-F1Wrapper.START_MAX_HEADING, F1Wrapper.START_MAX_HEADING))
        margin = 0.3 + 0.8 * abs(np.sin(dh))
        lo = max(-(float(wr[i]) - margin), -F1Wrapper.START_MAX_OFFSET)
        hi = min(float(wl[i]) - margin, F1Wrapper.START_MAX_OFFSET)
        off = float(rng.uniform(lo, hi)) if hi > lo else 0.0
        x, y = x - off * np.sin(yaw), y + off * np.cos(yaw)
        th = yaw + dh
    elif start != 'center':
        raise ValueError(f'evaluation start {start!r} not supported')
    n_ = obs_cfg['preview']['noise']
    loc_off = (rng.normal(0, [n_['xy_std'], n_['xy_std'], np.radians(n_['yaw_std_deg'])])
               if obs_cfg['preview']['enabled'] and obs_noise else np.zeros(3))
    return dict(speed_scale=speed_scale, noise_k=k, rot_beams=rot_beams, pose=(x, y, th), loc_off=loc_off)


class GpuEvaluator:
    '''evaluate(args, policy, tracks, mode, settings) with IL.evaluate's signature and results'''

    def __init__(self, track_lists, template_actor, device='cuda', lidar_dtype=torch.float64, bank_cache=None,
                 obs_noise=True, actor_device=None, verbose=True):
        import train_il_s2r as IL
        from utils.gpu_env import TrackBank
        from utils.observation import get_obs_config
        self.IL = IL
        self.device = torch.device(device)
        self.args = IL.get_args([])                        # the task config the eval workers use
        self.obs_cfg = get_obs_config(self.args)
        self.s2r = dict(self.args.get('sim2real', None) or {})
        paths = sorted({os.path.abspath(p) for lst in track_lists for p in lst})
        self.bank = TrackBank.build(paths, self.device, self.obs_cfg['preview'], ref_grid=None, cache_dir=bank_cache,
                                    verbose=verbose)
        self.index = {p: i for i, p in enumerate(self.bank.paths)}
        self.template = copy.deepcopy(template_actor).cpu()
        self.lidar_dtype = lidar_dtype
        self.obs_noise = obs_noise
        self.actor_device = torch.device(actor_device) if actor_device else self.device
        self.last_time = 0.0

    def _actor(self, state):
        a = copy.deepcopy(self.template)
        a.load_state_dict({k: torch.as_tensor(np.asarray(v)) if not torch.is_tensor(v) else v.detach().cpu()
                           for k, v in state.items()})
        a.eval()
        return a.to(self.actor_device)

    # ------------------------------------------------------------------ one evaluation / a whole round in one batch
    def _key(self, tracks, mode, settings, lost):
        return (tuple(sorted(os.path.abspath(p) for p in tracks)), mode, repr(tuple(settings)), bool(lost))

    def prefetch(self, policy, specs):
        '''
            run every evaluation of a round as ONE batch (specs: (tracks, mode, settings, lost) as train_ppo_s2r will
            call them); the following evaluate() calls with the same arguments return these results. A round is
            bounded by its slowest episode, so one batch instead of seven sequential ones is ~5x faster.
        '''
        specs = [s for s in specs if len(s[0])]
        t0 = time.time()
        outs = self._run(policy, [(list(t), m, tuple(st) if st is not None else self.IL.EVAL_SETTINGS, bool(l)) for t, m, st, l in specs])
        self.cache = {self._key(t, m, st if st is not None else self.IL.EVAL_SETTINGS, l): o for (t, m, st, l), o in zip(specs, outs)}
        self.last_time = time.time() - t0
        print(f'[gpu eval round] {len(specs)} evaluations, {sum(len(o) for o in outs)} episodes in one batch: '
              f'{self.last_time:.1f} s', flush=True)

    def evaluate(self, args, policy, tracks, mode='eval', settings=None):
        IL = self.IL
        settings = settings if settings is not None else IL.EVAL_SETTINGS
        lost = os.environ.get('F1_LOC_LOST') == '1'      # lost_eval sets it around its evaluations
        key = self._key(tracks, mode, settings, lost)
        cache = getattr(self, 'cache', {})
        if key in cache:
            res = cache.pop(key)
        else:
            t0 = time.time()
            res = self._run(policy, [(list(tracks), mode, tuple(settings), lost)])[0]
            self.last_time = time.time() - t0
            print(f'[gpu eval {mode}{" lost" if lost else ""}] {len(res)} episodes in {self.last_time:.1f} s', flush=True)
        succ = float(np.mean([r[1] for r in res]))
        held = [r[1] for r in res if IL.HOLDOUT in r[0]]
        if held:
            print(f'      held-out tracks ({IL.HOLDOUT}, never trained on): success {np.mean(held)*100:.1f}% '
                  f'| training geometries: {np.mean([r[1] for r in res if IL.HOLDOUT not in r[0]])*100:.1f}%', flush=True)
        fast = [r for r in res if r[0].endswith(f'@{settings[0][0]:g}/{settings[0][1]}') and r[1]]
        lap = float(np.mean([r[2] for r in fast])) if fast else float('nan')
        return succ, lap, res

    def _run(self, policy, groups):
        '''groups: [(tracks, mode, settings, lost)] -> list of IL.evaluate result rows per group, all in one batch'''
        jobs, spans = [], []
        for tracks, mode, settings, lost in groups:
            g = [(p, 7 + i, cap[i % len(cap)] if isinstance(cap, (tuple, list)) else cap, start, mode, lost)
                 for cap, start in settings for i, p in enumerate(sorted(tracks))]
            if not g:
                raise ValueError('evaluation needs at least one track and setting')
            spans.append((len(jobs), len(jobs) + len(g)))
            jobs += g
        n = len(jobs)
        if self.actor_device.type == 'cpu':
            return self._run_cpu_actor(policy, groups, jobs, spans)
        # one batch per distinct job list, kept for the whole run: every round of a PPO run has the same jobs, so its
        # environment and recorded graph are reused (a CUDA graph with a registered generator is never freed: recording
        # one per evaluation leaked ~20 MB per round)
        sig = tuple(jobs)
        if not hasattr(self, '_loops'):
            self._loops = {}
        L = self._loops.get(sig)
        dt = torch.float64 if np.result_type(np.float32, np.asarray(policy[1]).dtype, np.asarray(policy[2]).dtype) == np.float64 \
            else torch.float32
        if L is None or L['dt'] != dt:
            L = self._loops[sig] = self._new_loop(policy, n, dt)
        env, dev = L['env'], self.device
        L['actor'].load_state_dict({k: torch.as_tensor(np.asarray(v)) if not torch.is_tensor(v) else v.detach()
                                    for k, v in policy[0].items()})
        L['mean'].copy_(torch.as_tensor(np.asarray(policy[1]), dtype=dt))
        L['std'].copy_(torch.sqrt(torch.as_tensor(np.asarray(policy[2]), dtype=dt) + 1e-8))
        L['gen'].manual_seed(7)          # the same per-step noise stream for every model (as the CPU's seed per run)
        self._reset_groups(env, groups, jobs, spans, L['obs'])
        for k in ('alive',):
            L[k].fill_(True)
        for k in ('ok', 't_end', 'jit_sum', 'prev_steer', 'n_steer'):
            L[k].zero_()
        L['metr'].sums.zero_()
        L['metr'].ema.zero_()
        validate = torch.distributions.Distribution._validate_args
        torch.distributions.Distribution.set_default_validate_args(False)   # Normal's check syncs: not in a graph
        try:
            k = 0
            while True:
                if L['graph'] is not None:
                    L['graph'].replay()
                elif L['warm'] < 2:                          # warm-up steps (real steps) on a side stream
                    st = torch.cuda.Stream(dev)
                    st.wait_stream(torch.cuda.current_stream(dev))
                    with torch.cuda.stream(st):
                        L['one']()
                    torch.cuda.current_stream(dev).wait_stream(st)
                    L['warm'] += 1
                else:
                    graph = torch.cuda.CUDAGraph()
                    graph.register_generator_state(L['gen'])
                    with torch.cuda.graph(graph):
                        L['one']()
                    graph.replay()
                    L['graph'] = graph
                k += 1
                if k % 64 == 0 and not bool(L['alive'].any()):
                    break
        finally:
            torch.distributions.Distribution.set_default_validate_args(validate)
        okc, tc = L['ok'].cpu().numpy(), L['t_end'].cpu().numpy()
        jit = (L['jit_sum'] / (L['n_steer'] - 1).clamp(min=1)).cpu().numpy()
        ms = L['metr'].result()
        res = [(f'{os.path.basename(p)[:-4]}@{cap:g}/{start}', bool(okc[i]), float(tc[i]), float(jit[i]), ms[i])
               for i, (p, _, cap, start, _, _) in enumerate(jobs)]
        return [res[a:b] for a, b in spans]

    def _new_loop(self, policy, n, dt):
        '''environment, policy copy, buffers and the step function of one batch of jobs (recorded as a graph later)'''
        from utils.gpu_env import GpuVecEnv
        dev = self.device
        env = GpuVecEnv(self.args, self.bank.paths, n, device=dev, sim_mode='eval', obs_noise=self.obs_noise, seed=7,
                        env_cfg=None, lidar_dtype=self.lidar_dtype, bank=self.bank, auto_reset=False, verbose=False)
        L = dict(env=env, gen=env.gen, actor=self._actor(policy[0]), dt=dt, graph=None, warm=0,
                 mean=torch.zeros(len(policy[1]), dtype=dt, device=dev), std=torch.ones(len(policy[2]), dtype=dt, device=dev),
                 obs=torch.zeros(n, env.obs_dim, dtype=torch.float32, device=dev), alive=torch.ones(n, dtype=torch.bool, device=dev),
                 ok=torch.zeros(n, dtype=torch.bool, device=dev), t_end=torch.zeros(n, dtype=torch.float64, device=dev),
                 jit_sum=torch.zeros(n, dtype=torch.float64, device=dev), prev_steer=torch.zeros(n, dtype=torch.float64, device=dev),
                 n_steer=torch.zeros(n, dtype=torch.float64, device=dev), metr=_PhaseMetrics(env))
        actor, metr, obs_buf, alive, ok, t_end = L['actor'], L['metr'], L['obs'], L['alive'], L['ok'], L['t_end']
        jit_sum, prev_steer, n_steer, mean, std = L['jit_sum'], L['prev_steer'], L['n_steer'], L['mean'], L['std']

        def one():
            '''policy (mean action) + simulator step + phase metrics + episode bookkeeping, all in place'''
            with torch.no_grad():
                x = ((obs_buf.to(dt) - mean) / std).float()
                act = actor(x).loc
            steer = act[:, 0].double() * env.max_steer
            jit_sum.add_(torch.where(alive & (n_steer > 0), (steer - prev_steer).abs(), torch.zeros_like(steer)))
            prev_steer.copy_(torch.where(alive, steer, prev_steer))
            n_steer.add_(alive.double())
            env._act.copy_(act)
            out = env._step_body()
            obs_buf.copy_(out['obs'])
            metr.update(alive, act)
            end = out['term'] | out['trunc']
            done = end & alive
            ok.copy_(ok | (done & out['info']['success']))
            t_end.copy_(torch.where(done, env.time_acc[env.k], t_end))
            alive.copy_(alive & ~end)
        L['one'] = one
        return L

    def _reset_groups(self, env, groups, jobs, spans, obs):
        '''reset each group with its own sim_mode (eval / worst: the episode draws) and localization (lost or not), the
        CPU episodes' own start pose / noise draws; the step itself treats eval and worst alike'''
        draws = [cpu_episode_draws(seed, p, start, self.obs_cfg, self.s2r, mode, self.obs_noise)
                 for p, seed, cap, start, mode, lost in jobs]
        for (a, b), (_, mode, _, lost) in zip(spans, groups):
            sub, d = jobs[a:b], draws[a:b]
            opts = dict(track=[self.index[os.path.abspath(j[0])] for j in sub], poses=np.array([x['pose'] for x in d]),
                        cap=np.array([j[2] for j in sub], np.float64))
            if self.obs_noise:
                opts.update(speed_scale=np.array([x['speed_scale'] for x in d]), noise_k=np.array([x['noise_k'] for x in d]),
                            rot_beams=np.array([x['rot_beams'] for x in d]), loc_off=np.stack([x['loc_off'] for x in d]))
            env.sim_mode, env.force_loc_lost = mode, lost
            o, _ = env._reset_body(torch.arange(a, b, device=self.device), None, opts, exact=True)
            obs[a:b] = o
        env.sim_mode, env.force_loc_lost = 'eval', False

    def _run_cpu_actor(self, policy, groups, jobs, spans):
        '''parity mode: the actor on the CPU one row at a time like eval_worker (no graph; a batched matmul differs ~1e-7)'''
        from utils.gpu_env import GpuVecEnv
        n, dev = len(jobs), self.device
        env = GpuVecEnv(self.args, self.bank.paths, n, device=dev, sim_mode='eval', obs_noise=self.obs_noise, seed=7,
                        env_cfg=None, lidar_dtype=self.lidar_dtype, bank=self.bank, auto_reset=False, verbose=False)
        obs = torch.zeros(n, env.obs_dim, dtype=torch.float32, device=dev)
        self._reset_groups(env, groups, jobs, spans, obs)
        actor = self._actor(policy[0])
        dt = torch.float64 if np.result_type(np.float32, np.asarray(policy[1]).dtype, np.asarray(policy[2]).dtype) == np.float64 \
            else torch.float32
        mean = torch.as_tensor(np.asarray(policy[1]), dtype=dt, device=dev)
        std = torch.sqrt(torch.as_tensor(np.asarray(policy[2]), dtype=dt, device=dev) + 1e-8)
        alive = torch.ones(n, dtype=torch.bool, device=dev)
        ok = torch.zeros(n, dtype=torch.bool, device=dev)
        t_end = torch.zeros(n, dtype=torch.float64, device=dev)
        jit_sum = torch.zeros(n, dtype=torch.float64, device=dev)
        prev_steer = torch.zeros(n, dtype=torch.float64, device=dev)
        n_steer = torch.zeros(n, dtype=torch.float64, device=dev)
        metr = _PhaseMetrics(env, exact=True)
        k = 0
        while True:
            with torch.no_grad():
                xc = ((obs.to(dt) - mean) / std).float().cpu()
                act = torch.cat([actor(xc[i:i + 1]).loc for i in range(n)]).to(dev)
            steer = act[:, 0].double() * env.max_steer
            jit_sum += torch.where(alive & (n_steer > 0), (steer - prev_steer).abs(), torch.zeros_like(steer))
            prev_steer, n_steer = torch.where(alive, steer, prev_steer), n_steer + alive.double()
            obs, r, term, trunc, info = env.step(act)
            metr.update(alive, act)
            done = (term | trunc) & alive
            ok |= done & info['success']
            t_end = torch.where(done, env.time_acc[env.k], t_end)
            alive &= ~(term | trunc)
            k += 1
            if k % 32 == 0 and not bool(alive.any()):
                break
        okc, tc = ok.cpu().numpy(), t_end.cpu().numpy()
        jit = (jit_sum / (n_steer - 1).clamp(min=1)).cpu().numpy()
        ms = metr.result()
        res = [(f'{os.path.basename(p)[:-4]}@{cap:g}/{start}', bool(okc[i]), float(tc[i]), float(jit[i]), ms[i])
               for i, (p, _, cap, start, _, _) in enumerate(jobs)]
        env.close()
        return [res[a:b] for a, b in spans]


class _PhaseMetrics:
    '''utils.driving_metrics.DrivingMetrics for all envs at once (the race-line geometry with its projection hint)'''
    PHASES = ('hairpin', 'entry', 'exit', 'straight', 'other')

    def __init__(self, env, exact=False):
        self.env = env
        self.exact = exact                    # exact=False: no host sync per step (search misses counted in env.nn_miss)
        n = env.N
        self.sums = torch.zeros(n, 5, 6, dtype=torch.float64, device=env.device)
        self.ema = torch.zeros(n, dtype=torch.float64, device=env.device)
        b = env.bank
        self.off_past = torch.as_tensor([.5, 1., 2.], dtype=torch.float64, device=env.device)
        self.off_ahead = torch.as_tensor([0., .5, 1., 2.], dtype=torch.float64, device=env.device)
        self.b = b

    def update(self, alive, act):
        env, b = self.env, self.b
        g = env._line_geometry(env.state, exact=self.exact)
        tid, j = env.tid, env.hint
        n, ds = b.pv_n[tid], b.pv_ds[tid]
        ip = (j[:, None] - torch.round(self.off_past[None] / ds[:, None]).long()) % n[:, None]
        ia = (j[:, None] + torch.round(self.off_ahead[None] / ds[:, None]).long()) % n[:, None]
        past = b.pv_k[tid[:, None], ip].abs().amax(1)
        future = b.pv_k[tid[:, None], ia].abs().amax(1)
        cur = g['curvature'].abs()
        phase = torch.where(cur > .45, 0, torch.where(future > .45, 1, torch.where(past > .45, 2, torch.where(future < .08, 3, 4))))
        steer = act[:, 0].double() * env.max_steer
        self.ema.copy_(torch.where(alive, self.ema + (steer - self.ema) * min(1., env.dt / .5), self.ema))
        v = env.state[:, 3]
        row = torch.stack([torch.ones_like(v), v, g['lateral'] ** 2, g['heading'] ** 2, (steer - self.ema) ** 2,
                           torch.full_like(v, env.dt)], 1) * alive.double()[:, None]
        self.sums.scatter_add_(1, phase[:, None, None].expand(-1, 1, 6), row[:, None])

    def result(self):
        from utils.driving_metrics import DrivingMetrics
        S = self.sums.cpu().numpy()
        out = []
        for r_env in S:
            out.append({key: dict(protocol=DrivingMetrics.PROTOCOL, samples=int(r[0]), speed=float(r[1] / r[0]),
                                  lateral_rms=float(np.sqrt(r[2] / r[0])), heading_rms=float(np.sqrt(r[3] / r[0])),
                                  steer_weave_rms=float(np.sqrt(r[4] / r[0])), seconds=float(r[5]))
                        for key, r in zip(self.PHASES, r_env) if r[0] > 0})
        return out
