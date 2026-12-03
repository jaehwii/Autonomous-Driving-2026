'''
    PPO rollouts on the GPU simulator (utils/gpu_env.py) for train_ppo_s2r.py --gpu_envs N.

    GpuRollout replaces the AsyncVectorEnv of CPU workers: same set_attr / call('set_track_weights') interface, and
    rollout() + advantages() produce what the CPU loop of train_ppo_s2r.main builds from numpy (B, reward-component
    sums, done_stats, tstat, priv_rms / ret_rms updates, GAE, the flat training tensors), with everything on the GPU:
    actor / critic forward, observation normalization, the (T, N, ...) buffer, episode bookkeeping.

    Per-step semantics follow the CPU loop line by line (see the comments); the differences are listed in
    tools_gpu/README of the commit message: done_stats keeps the last 200 finished episodes of each rollout (only the
    last 200 are ever read), episodes are ordered by (step, env) like the CPU loop's (step, worker) order.
'''
import copy
import os

import numpy as np
import torch


# ------------------------------------------------------------------ CPU copies for checkpoints / exports / eval workers
def cpu_state(obj):
    '''state dict / optimizer state / nested containers with every tensor moved to the CPU (no-op on CPU tensors)'''
    if torch.is_tensor(obj):
        return obj.detach().cpu()
    if isinstance(obj, dict):
        return type(obj)((k, cpu_state(v)) for k, v in obj.items())
    if isinstance(obj, (list, tuple)):
        return type(obj)(cpu_state(v) for v in obj)
    return obj


def cpu_module(m):
    '''a CPU copy of a module (torch.save(actor) exports must load on the car without CUDA)'''
    return copy.deepcopy(m).cpu() if next(m.parameters()).is_cuda else m


def to_device(device, modules, optimizers):
    '''move modules in place (the optimizers keep their parameter objects) and their optimizer state along'''
    for m in modules:
        if m is not None:
            m.to(device)
    for o in optimizers:
        if o is not None:
            o.load_state_dict(o.state_dict())          # casts the moment buffers to the parameters' device


class TorchRMS:
    '''utils.vectorize.RunningMeanStd moments on the GPU; synced into the numpy object (same formulas)'''

    def __init__(self, rms, device):
        self.rms = rms
        self.device = device
        self.mean = torch.as_tensor(np.asarray(rms.mean, np.float64), device=device)
        self.var = torch.as_tensor(np.asarray(rms.var, np.float64), device=device)
        self.count = float(rms.count)

    def update(self, x):
        x = x.reshape(-1, self.mean.shape[0]).double()
        bm, bv, bc = x.mean(0), x.var(0, unbiased=False), x.shape[0]
        if self.count >= self.rms.limit_cnt:
            return
        delta = bm - self.mean
        tot = self.count + bc
        self.mean = self.mean + delta * bc / tot
        m2 = self.var * self.count + bv * bc + delta ** 2 * (self.count * bc / tot)
        self.var = m2 / tot
        self.count = tot

    def sync(self):
        self.rms.mean = self.mean.cpu().numpy()
        self.rms.var = self.var.cpu().numpy()
        self.rms.count = self.count


def normalizer(rms, device):
    '''(mean, std) float32 tensors of a frozen RunningMeanStd: (obs - mean) / sqrt(var + 1e-8) as numpy does it'''
    mean = torch.as_tensor(np.asarray(rms.mean, np.float32), device=device)
    std = torch.sqrt(torch.as_tensor(np.asarray(rms.var, np.float32), device=device) + 1e-8)
    return mean, std


class GpuRollout:
    '''the rollout side of train_ppo_s2r for --gpu_envs N (N envs x --gpu_horizon T steps per update)'''

    def __init__(self, args, env_cfg, device='cuda'):
        from utils.gpu_env import GpuVecEnv, training_families
        self.args = args
        self.device = torch.device(device)
        self.N, self.T = int(args.gpu_envs), int(args.gpu_horizon)
        dtype = getattr(torch, args.gpu_lidar)
        if args.get('training_mix'):
            fams, shares, _ = training_families(args)
            tracks = None
        else:
            from train_ppo_s2r import training_tracks
            fams, shares = None, None
            tracks = training_tracks(args.open_train_share > 0, args.real_tracks, args.short_share > 0)
        self.env = GpuVecEnv(args, tracks, self.N, device=self.device, sim_mode='train', obs_noise=True,
                             seed=args.seed * 1000, families=fams, family_shares=shares, env_cfg=env_cfg,
                             lidar_dtype=dtype, bank_cache=args.gpu_bank_cache or None)
        print(f'[gpu envs] {self.N} envs x {self.T} steps = {self.N * self.T} steps per update; families '
              f'{self.env.family_alloc}; {self.env.bank.T} tracks ({self.env.bank.memory_bytes() / 2**20:.0f} MiB)', flush=True)
        self.env.warmup()
        self.names = [os.path.basename(p) for p in self.env.track_files]
        self.open_track = torch.as_tensor(['maps_open_train' in p for p in self.env.track_files], device=self.device)
        obs, info = self.env.reset(seed=args.seed)
        self.obs, self.priv = obs, info['privileged']
        dev, N = self.device, self.N
        self.ep_ret = torch.zeros(N, dtype=torch.float64, device=dev)
        self.ep_len = torch.zeros(N, dtype=torch.int64, device=dev)
        self.ep_speed = torch.zeros(N, dtype=torch.float64, device=dev)
        self.disc_ret = torch.zeros(N, dtype=torch.float64, device=dev)
        self.B = None
        self.episodes_ended = 0

    # ---- AsyncVectorEnv-like interface used by train_ppo_s2r
    def set_attr(self, name, value):
        if getattr(self.env, name, None) != value:
            self.env.set_attr(name, value)
            if not self.env._graphs:           # a baked-in constant changed (not COLLISION_COST / LINE_COST, which are
                self.env.warmup()              # updated inside the graphs): record the reset graphs now, not mid-rollout

    def call(self, name, *a, **k):
        return getattr(self.env, name)(*a, **k)

    def close(self):
        self.env.close()

    # ---- rollout
    def _buffers(self, D, P):
        T, N, dev = self.T, self.N, self.device
        f32 = lambda *s: torch.zeros(T, N, *s, dtype=torch.float32, device=dev)
        b = lambda: torch.zeros(T, N, dtype=torch.bool, device=dev)
        self.B = dict(obs=f32(D), priv=f32(P), act=f32(2), logp=f32(), rew=torch.zeros(T, N, dtype=torch.float64, device=dev),
                      done=b(), fail=b(), nobs=f32(D), npriv=f32(P),
                      # finished-episode records (valid where done)
                      e_ret=torch.zeros(T, N, dtype=torch.float64, device=dev), e_len=torch.zeros(T, N, dtype=torch.int64, device=dev),
                      e_laps=torch.zeros(T, N, dtype=torch.int64, device=dev), e_succ=b(), e_stuck=b(), e_hard=b(),
                      e_track=torch.zeros(T, N, dtype=torch.int64, device=dev),
                      e_speed=torch.zeros(T, N, dtype=torch.float64, device=dev))

    def rollout(self, actor, rms, ret_rms, crash_cost, use_ccritic, reward_keys, done_stats, tstat):
        '''
            the `for _ in range(T)` loop of train_ppo_s2r.main. Returns (B with numpy 'priv' for the log, comp sums).
            Updates ret_rms (every step, as the CPU loop), done_stats (last 200 episodes) and tstat in place.
        '''
        a_ = self.args
        env, T, N = self.env, self.T, self.N
        mean, std = normalizer(rms, self.device)
        if self.B is None:
            self._buffers(self.obs.shape[1], self.priv.shape[1])
        B = self.B
        tret = TorchRMS(ret_rms, self.device)
        comp = {k: torch.zeros((), dtype=torch.float64, device=self.device) for k in reward_keys}
        for t in range(T):
            obs, priv = self.obs, self.priv
            with torch.no_grad():
                dist = actor((obs - mean) / std)
                a = dist.sample()
                logp = dist.log_prob(a).sum(-1)
            nobs, rew, term, trunc, info = env.step(a.clamp(-1, 1))
            done = term | trunc
            succ = info['success'] & done              # final_info['success'] of finished episodes
            fail = term & ~trunc & ~succ               # only a crash cuts the value
            for k in reward_keys:                       # final_info of finished = this step's components (pre-reset)
                comp[k] += info[k].sum()
            self.ep_speed += priv[:, 2].double()
            B['e_ret'][t] = self.ep_ret + rew
            B['e_len'][t] = self.ep_len + 1
            B['e_laps'][t] = info['lap_count']
            B['e_succ'][t], B['e_stuck'][t], B['e_hard'][t] = succ, info['stuck'], info['hard']
            B['e_track'][t] = info['track_id']
            B['e_speed'][t] = self.ep_speed / (self.ep_len + 1).double()
            self.disc_ret = self.disc_ret * a_.gamma + ((rew + crash_cost * fail.double()) if use_ccritic else rew)
            tret.update(self.disc_ret[:, None])
            self.disc_ret = torch.where(done, torch.zeros_like(self.disc_ret), self.disc_ret)
            B['obs'][t], B['priv'][t], B['act'][t], B['logp'][t] = obs, priv, a, logp
            B['rew'][t], B['done'][t], B['fail'][t] = rew, done, fail
            B['nobs'][t], B['npriv'][t] = info['final_obs'], info['final_privileged']     # autoreset: the real final state
            self.ep_ret = torch.where(done, torch.zeros_like(self.ep_ret), self.ep_ret + rew)
            self.ep_len = torch.where(done, torch.zeros_like(self.ep_len), self.ep_len + 1)
            self.ep_speed = torch.where(done, torch.zeros_like(self.ep_speed), self.ep_speed)
            self.obs, self.priv = nobs, info['privileged']
        tret.sync()
        self._episodes(done_stats, tstat)
        return {'priv': B['priv'].cpu().numpy()}, {k: float(v) for k, v in comp.items()}

    def _episodes(self, done_stats, tstat):
        '''done_stats rows and the decayed per-track [episodes, failures] of tstat, in (step, env) order'''
        B = self.B
        d = B['done'].reshape(-1)
        self.episodes_ended = int(d.sum())
        if not self.episodes_ended:
            return
        sel = lambda k: B[k].reshape(-1)[d].cpu().numpy()
        ret, ln, laps, succ, stuck, hard, track, speed = (sel(k) for k in ('e_ret', 'e_len', 'e_laps', 'e_succ', 'e_stuck',
                                                                          'e_hard', 'e_track', 'e_speed'))
        crash = sel('fail')
        is_open = self.open_track.cpu().numpy()[track]
        n = len(ret)
        for i in range(max(0, n - 200), n):            # only the last 200 are ever read (log, resume)
            done_stats.append(dict(ret=float(ret[i]), len=int(ln[i]), laps=int(laps[i]), crash=bool(crash[i]),
                                   success=bool(succ[i]), stuck=bool(stuck[i]), hard=bool(hard[i]), open=bool(is_open[i]),
                                   speed=float(speed[i])))
        # tstat: v = (0.9 v + 1, 0.9 v + fail) per episode of the track, in order -> closed form per track
        fail = (~succ.astype(bool)).astype(np.float64)
        order = np.arange(n)
        for t_id in np.unique(track):
            m = track == t_id
            k = int(m.sum())
            w = 0.9 ** (k - 1 - np.arange(k))          # weight of each of its episodes after the later ones
            name = self.names[int(t_id)]
            v = tstat.setdefault(name, [0.0, 0.0])
            v[0] = 0.9 ** k * v[0] + float(w.sum())
            v[1] = 0.9 ** k * v[1] + float((w * fail[order[m]]).sum())

    # ---- GAE and the flat training tensors (the block after the rollout in train_ppo_s2r.main)
    def advantages(self, critic, ccritic, rms, priv_rms, ret_rms, crash_cost, preview_on):
        a_ = self.args
        B, T, N = self.B, self.T, self.N
        P = B['priv'].shape[-1]
        tpriv = TorchRMS(priv_rms, self.device)
        tpriv.update(B['priv'].reshape(-1, P))
        tpriv.sync()
        mean, std = normalizer(rms, self.device)
        pmean, pstd = normalizer(priv_rms, self.device)
        r_scale = float(np.sqrt(ret_rms.var[0] + 1e-8)) if a_.ret_norm else 1.0
        fail = B['fail'].double()
        rew_n = ((B['rew'] + crash_cost * fail) if ccritic is not None else B['rew']) / r_scale

        def value(o, pr, net):
            x = torch.cat([(o - mean) / std, (pr - pmean) / pstd], -1)
            with torch.no_grad():
                return torch.cat([net(c).squeeze(-1) for c in x.reshape(-1, x.shape[-1]).split(65536)]).reshape(T, N).double()

        def gae(r, V, Vn):
            adv = torch.zeros(T, N, dtype=torch.float64, device=self.device)
            last = torch.zeros(N, dtype=torch.float64, device=self.device)
            for t in reversed(range(T)):
                delta = r[t] + a_.gamma * (1.0 - fail[t]) * Vn[t] - V[t]
                last = delta + a_.gamma * a_.gae * (1.0 - B['done'][t].double()) * last
                adv[t] = last
            return adv
        V, Vn = value(B['obs'], B['priv'], critic), value(B['nobs'], B['npriv'], critic)
        adv = gae(rew_n, V, Vn)
        ret = adv + V
        ev = float(1.0 - (ret - V).var(unbiased=False) / (ret.var(unbiased=False) + 1e-8))
        evc, RC = float('nan'), None
        if ccritic is not None:
            Vc, Vcn = value(B['obs'], B['priv'], ccritic), value(B['nobs'], B['npriv'], ccritic)
            advc = gae(fail, Vc, Vcn)
            retc = advc + Vc
            evc = float(1.0 - (retc - Vc).var(unbiased=False) / (retc.var(unbiased=False) + 1e-8))
            RC = retc.reshape(-1).float()
            adv = adv - (crash_cost / r_scale) * advc
        flat = lambda x: x.reshape(T * N, *x.shape[2:]).float()
        S = flat((B['obs'] - mean) / std)
        BCM = (flat(B['obs'][..., -1:])[:, 0] > 0.5).float() if (a_.bc_lost_off and preview_on) else None
        C = torch.cat([S, flat((B['priv'] - pmean) / pstd)], -1)
        A, LP, R = flat(B['act']), flat(B['logp']), flat(ret)
        ADV = flat(adv)
        ADV = (ADV - ADV.mean()) / (ADV.std() + 1e-8)
        return dict(r_scale=r_scale, ev=ev, evc=evc, RC=RC, S=S, BCM=BCM, C=C, A=A, LP=LP, R=R, ADV=ADV)
