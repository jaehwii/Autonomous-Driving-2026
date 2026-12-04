#!/usr/bin/env python3
'''
Equivalence check of the GPU simulator (src/f1tenth/utils/gpu_sim.py) against the CPU one (utils/env.py F1Wrapper +
f1tenth_gym), piece by piece and over whole episodes. Run from src/f1tenth with the task config of the training run:

    cd src/f1tenth
    F1_TASK_CONFIG=configs/task/f1tenth_preview_1203.yaml ~/venv/f1tenth_gpu/bin/python ../../tools/gpu_sim_check.py \
        [--device cuda] [--parts lidar dyn frenet episode dist policy] [--model results/ppo_s2r/3960]

    lidar    random poses: LiDAR ranges (laser_models.get_scan)
    dyn      random states / commands / parameters: one physics step (pid loops + RK4 of the ST model)
    frenet   random points: progress s, lateral offset, heading error (Track.cartesian_to_frenet2)
    episode  sim_mode 'eval' without noise, the same actions in both: every step's observation, reward, end flags
             and privileged state (deterministic: both simulators must give the same numbers)
    dist     sim_mode 'train': distributions of the per-episode random draws (sim2real ranges, speed caps, starts)
    policy   sim_mode 'train' with noise, a policy sampling actions: crash / success rates, speed, reward per step
'''
import argparse
import glob
import math
import os
import sys
import time

import numpy as np
import torch

HERE = os.getcwd()
sys.path[:0] = [HERE, os.path.join(HERE, 'installation')]

REWARD_DEFAULT = dict(PROGRESS_COEFF=10.0, COLLISION_COST=500.0, STEER_RATE_COST=3.0, TIME_COST=0.1, WALL_COST=5.0,
                      WALL_MARGIN=0.30, LAT_COST=2.0, LAT_GRIP_SHARE=0.8, STUCK_TIME=3.0, STUCK_DIST=0.5, BACKWARD_DIST=2.0)
REWARD_ALL = dict(REWARD_DEFAULT, STRAIGHT_STEER_COST=5.0, STRAIGHT_V_REF=4.0, BAY_COST=2.0, LINE_COST=0.5,
                  SPEED_DEFICIT_COST=0.2, LAP_BONUS=2.0, LAP_BONUS_SIGNED=True, STRAIGHT_HEADING_COST=1.0,
                  STRAIGHT_OFFSET_COST=1.0, LAT_ACC_MODE='path_normal')


def pick_tracks(n_per=2, seed=0):
    rng = np.random.default_rng(seed)
    out = []
    for d in ('maps_hall', 'maps_short', 'maps_gen', 'maps_open_train', 'maps_real'):
        fs = sorted(glob.glob(f'installation/{d}/*.npz'))
        if fs:
            out += [fs[i] for i in rng.choice(len(fs), min(n_per, len(fs)), replace=False)]
    return [os.path.abspath(p) for p in out]


def make_gpu(args, paths, n, device, mode='eval', obs_noise=False, reward=None, seed=0, bank=None):
    from utils.gpu_sim import GpuF1Env
    fam = np.zeros(n, int)
    return GpuF1Env(args, {'all': paths}, fam, n, device, reward=reward or REWARD_DEFAULT, mode=mode,
                    obs_noise=obs_noise, seed=seed, bank=bank)


def random_poses(env, tids, rng, off=0.4):
    b = env.bank
    out = []
    for t in tids:
        n = int(b.n_c[t])
        i = rng.integers(n)
        xy = b.cxy[t, :n].cpu().numpy()
        tv = xy[(i + 1) % n] - xy[i - 1]
        yaw = math.atan2(tv[1], tv[0])
        o = rng.uniform(-off, off)
        out.append([xy[i, 0] - o * math.sin(yaw), xy[i, 1] + o * math.cos(yaw), yaw + rng.uniform(-0.4, 0.4)])
    return np.array(out)


# ------------------------------------------------------------------------------------------- pieces
def check_lidar(args, env, rng, n=300):
    from utils.track_gen import to_track
    from f1tenth_gym.envs.laser_models import ScanSimulator2D
    sim = ScanSimulator2D(1080, 4.7)
    exact, maxd, worst = 0, 0.0, None
    tids = rng.integers(env.bank.n_tracks, size=n)
    poses = random_poses(env, tids, rng)
    gpu = env._scan(torch.as_tensor(tids, device=env.device), *(torch.as_tensor(poses[:, k], dtype=torch.float64, device=env.device)
                                                                 for k in range(3))).cpu().numpy()
    cur = None
    for k, t in enumerate(tids):
        if cur != t:
            sim.set_map(to_track(env.bank.paths[t]))
            cur = t
        cpu = sim.scan(poses[k], None)
        d = np.abs(cpu - gpu[k])
        exact += int((d == 0).sum())
        if d.max() > maxd:
            maxd, worst = float(d.max()), (env.bank.names[t], int(d.argmax()), float(cpu[d.argmax()]), float(gpu[k, d.argmax()]))
        cur = t
    tot = n * 1080
    print(f'[lidar] {n} poses x 1080 beams: bit-identical {exact / tot * 100:.3f} %, max |diff| {maxd:.2e} m'
          + (f' (worst {worst})' if maxd > 0 else ''))
    return maxd


def check_dyn(args, env, rng, n=20000):
    from f1tenth_gym.envs.dynamic_models import vehicle_dynamics_st, pid_accl, pid_steer
    from f1tenth_gym.envs.integrator import RK4Integrator
    P = env.P
    st = np.stack([rng.uniform(-50, 50, n), rng.uniform(-50, 50, n), rng.uniform(-0.5, 0.5, n), rng.uniform(-1.0, 8.5, n),
                   rng.uniform(0, 2 * np.pi, n), rng.uniform(-3, 3, n), rng.uniform(-0.3, 0.3, n)], 1)
    st[: n // 10, 3] = rng.uniform(0.0, 0.6, n // 10)              # around the kinematic switch
    steer, speed = rng.uniform(-0.5, 0.5, n), rng.uniform(0.0, 8.0, n)
    mu, csf = rng.uniform(0.6, 0.9, n), P['C_Sf'] * rng.uniform(0.5, 1.2, n)
    a_max, gain = rng.uniform(2.5, 4.6, n), rng.uniform(3.0, 10.0, n)
    integ = RK4Integrator()
    out = np.empty_like(st)
    for i in range(n):
        prm = dict(P, mu=mu[i], C_Sf=csf[i], a_max=a_max[i])
        acc = pid_accl(speed[i], st[i, 3], a_max[i], P['v_max'], P['v_min'], gain[i])
        sv = pid_steer(steer[i], st[i, 2], P['sv_max'])
        x = integ.integrate(f=vehicle_dynamics_st, x=st[i].copy(), u=np.array([sv, acc]), dt=env.dt, params=prm)
        if x[4] > 2 * np.pi:
            x[4] -= 2 * np.pi
        elif x[4] < 0:
            x[4] += 2 * np.pi
        out[i] = x
    T = lambda a: torch.as_tensor(a, dtype=torch.float64, device=env.device)
    g, _, _ = env.integrate(T(st), T(steer), T(speed), dict(mu=T(mu), C_Sf=T(csf), a_max=T(a_max)), T(gain))
    d = np.abs(g.cpu().numpy() - out)
    rel = d / np.maximum(np.abs(out), 1.0)
    print(f'[dyn] {n} random steps: max |diff| per state {np.array2string(d.max(0), precision=2)}, max rel {rel.max():.2e}')
    return float(rel.max())


def check_frenet(args, env, rng, n=400):
    from utils.track_gen import to_track
    tids = rng.integers(env.bank.n_tracks, size=n)
    poses = random_poses(env, tids, rng, off=0.6).astype(np.float32)
    p64 = poses.astype(np.float64)
    T = lambda a: torch.as_tensor(a, dtype=torch.float64, device=env.device)
    s, ey, ph = (q.cpu().numpy() for q in env._frenet(torch.as_tensor(tids, device=env.device), T(p64[:, 0]), T(p64[:, 1]), T(p64[:, 2])))
    ds, dey, dph = [], [], []
    cache = {}
    for k, t in enumerate(tids):
        if t not in cache:
            cache[t] = to_track(env.bank.paths[t])
        tr = cache[t]
        cs, cey, cph = tr.cartesian_to_frenet2(poses[k, 0], poses[k, 1], poses[k, 2])
        L = float(env.bank.L[t])
        dd = (s[k] - cs + L / 2) % L - L / 2
        ds.append(abs(dd)), dey.append(abs(ey[k] - cey)), dph.append(abs(ph[k] - cph))
    ds, dey, dph = map(np.array, (ds, dey, dph))
    print(f'[frenet] {n} points: |ds| median {np.median(ds):.1e} max {ds.max():.1e} m (> 1 cm: {(ds > 0.01).sum()}), '
          f'|d ey| max {dey.max():.1e} m, |d phi| max {dph.max():.1e} rad')
    return float(ds.max())


# ------------------------------------------------------------------------------------------- whole episodes
def load_policy(model_dir, device):
    from utils.vectorize import RunningMeanStd
    actor = torch.load(os.path.join(model_dir, 'sim2real', 'actor.pt'), map_location=device, weights_only=False)
    actor.eval()
    rms = RunningMeanStd('agent_obs', 132)
    rms.load(os.path.join(model_dir, 'sim2real'), required=True)
    return actor, rms


def check_episode(args, env_args, paths, device, model, reward, steps=1500, seed=3, wiggle=0.15):
    '''the same actions on both simulators (eval, no noise): compare everything every step.
    The CPU episodes run one after the other: f1tenth_gym's LiDAR simulator is a class attribute shared by every car
    of a process (the last set_map wins), so several CPU envs cannot step in one process at the same time.'''
    import train_il_s2r as IL
    from utils.env import F1Wrapper
    rng = np.random.default_rng(seed)
    n = len(paths)
    genv = make_gpu(env_args, paths, n, device, mode='eval', obs_noise=False, reward=reward)
    poses = random_poses(genv, list(range(n)), rng, off=0.2)
    actor, rms = load_policy(model, 'cpu')
    rec = []                    # per env: actions, obs, reward, term, trunc, priv
    for i, p in enumerate(paths):
        e = F1Wrapper(IL.get_args([]), IL.MAPS, obs_noise=False, sim_mode='eval', tracks=[p])
        for k, v in reward.items():
            setattr(e, k, v)
        o, inf0 = e.reset(options={'track': p, 'poses': poses[i:i + 1].copy()})
        R = dict(obs0=o, priv0=inf0['privileged'], a=[], obs=[], rew=[], te=[], tr=[], priv=[])
        for t in range(steps):
            with torch.no_grad():
                a = actor(torch.as_tensor(rms.normalize(o[None]), dtype=torch.float32)).loc.numpy()[0]
            a = np.clip(a + wiggle * np.sin(0.07 * t + i) * np.array([1.0, 0.5]), -1, 1).astype(np.float32)
            o, r, te, tr, inf = e.step(a)
            for k, v in (('a', a), ('obs', o), ('rew', r), ('te', te), ('tr', tr), ('priv', inf['privileged'])):
                R[k].append(v)
            if te or tr:
                break
        rec.append(R)
    lens = [len(R['a']) for R in rec]
    og, pg = genv.reset(tracks=torch.arange(n, device=device), poses=torch.as_tensor(poses, device=device))
    worst = dict(obs=float(np.abs(np.stack([R['obs0'] for R in rec]) - og.cpu().numpy()).max()),
                 rew=0.0, priv=float(np.abs(np.stack([R['priv0'] for R in rec]) - pg.cpu().numpy()).max()))
    first, flags_bad, n_cmp = {}, 0, 0
    for t in range(max(lens)):
        a = np.stack([R['a'][t] if t < len(R['a']) else np.zeros(2, np.float32) for R in rec])
        og, pg, rg, tg, trg, info = genv.step(torch.as_tensor(a, device=device))
        fo, fp = info['final_obs'].cpu().numpy(), info['final_priv'].cpu().numpy()
        rg, tg, trg = rg.cpu().numpy(), tg.cpu().numpy(), trg.cpu().numpy()
        for i, R in enumerate(rec):
            if t >= len(R['a']):
                continue
            n_cmp += 1
            do = np.abs(R['obs'][t] - fo[i])
            for key, val in (('obs', do.max()), ('rew', abs(R['rew'][t] - rg[i])), ('priv', np.abs(R['priv'][t] - fp[i]).max())):
                worst[key] = max(worst[key], float(val))
                if val > (1e-3 if key != 'rew' else 1e-2) and (i, key) not in first:
                    first[(i, key)] = (t, int(do.argmax()) if key == 'obs' else -1, float(val))
            if bool(R['te'][t]) != bool(tg[i]) or bool(R['tr'][t]) != bool(trg[i]):
                flags_bad += 1
                first.setdefault((i, 'flags'), (t, (R['te'][t], R['tr'][t]), (bool(tg[i]), bool(trg[i]))))
    print(f'[episode] {n} tracks, {n_cmp} compared steps (episode lengths {lens}): max |obs diff| {worst["obs"]:.2e}, '
          f'max |reward diff| {worst["rew"]:.2e}, max |priv diff| {worst["priv"]:.2e}, end-flag mismatches {flags_bad}')
    for k, v in sorted(first.items())[:12]:
        print(f'    first above tolerance: env {k[0]} ({os.path.basename(paths[k[0]])}) {k[1]}: step {v}')
    return worst, flags_bad


def check_dist(env_args, paths, device, n=4000, seed=5):
    '''per-episode random draws: CPU F1Wrapper(train) resets vs the GPU env resets'''
    import train_il_s2r as IL
    from utils.env import F1Wrapper
    e = F1Wrapper(IL.get_args([]), IL.MAPS, obs_noise=True, sim_mode='train', tracks=paths)
    rows = []
    m = min(n, 600)
    for _ in range(m):
        e.reset()
        rows.append([e.speed_cap, e.steer_delay_steps, e.speed_delay_steps, e.params['mu'], e.a_acc, e.a_brake or 0,
                     e.params.get('speed_gain', 10.0), e.steer_scale[0], e.steer_left_max, e.speed_cmd_scale,
                     e.speed_scale, e.lidar_override['noise_std'], abs(float(e.position_frenet[1])),
                     float(e.max_episode_steps), float(e.loc_noise.lost_ep) if e.loc_noise else 0.0])
    c = np.array(rows)
    g = make_gpu(env_args, paths, n, device, mode='train', obs_noise=True)
    g.reset()
    gv = torch.stack([g.speed_cap, g.steer_delay.double(), g.speed_delay.double(), g.mu, g.a_acc, g.a_brake, g.speed_gain,
                      g.scale_l, g.steer_left_max, g.speed_cmd_scale, g.speed_scale, g.n_std, g.ey.abs(),
                      g.max_steps.double(), g.lost_ep.double()], 1).cpu().numpy()
    names = ['speed_cap', 'steer_delay', 'speed_delay', 'mu', 'a_acc', 'a_brake', 'speed_gain', 'steer_scale_l',
             'steer_left_max', 'speed_cmd_scale', 'odom_scale', 'lidar_noise', '|start ey|', 'max_steps', 'lost_ep']
    print(f'[dist] {m} CPU resets vs {n} GPU resets (mean / std):')
    for k, nm in enumerate(names):
        print(f'    {nm:16s} CPU {c[:, k].mean():9.4f} / {c[:, k].std():8.4f}   GPU {gv[:, k].mean():9.4f} / {gv[:, k].std():8.4f}')


def run_policy_cpu(paths, model, reward, workers, steps, seed):
    import functools
    import gymnasium as gym
    venv = gym.vector.AsyncVectorEnv([functools.partial(_cpu_env, paths, reward, seed * 100 + i) for i in range(workers)],
                                     context='spawn')
    actor, rms = load_policy(model, 'cpu')
    obs, _ = venv.reset(seed=seed)
    stats = dict(ep=0, crash=0, success=0, stuck=0, rew=0.0, speed=0.0, steps=0)
    comp = {}
    for _ in range(steps):
        with torch.no_grad():
            a = actor(torch.as_tensor(rms.normalize(obs), dtype=torch.float32)).sample().numpy()
        obs, r, te, tr, info = venv.step(np.clip(a, -1, 1))
        stats['rew'] += float(r.sum())
        stats['steps'] += len(r)
        stats['speed'] += float(np.stack(list(info['privileged']))[:, 2].sum())
        for i in np.where(te | tr)[0]:
            fi = info['final_info'][i]
            stats['ep'] += 1
            stats['success'] += int(fi['success'])
            stats['stuck'] += int(fi['stuck'])
            stats['crash'] += int(te[i] and not fi['success'])
        done = te | tr
        for k in ('forward_reward', 'collision_cost', 'steer_cost', 'straight_cost', 'wall_cost', 'lat_cost', 'bay_cost', 'line_cost'):
            # autoreset: a finished env's step info is in final_info (info[k] is the reset's there)
            vals = [float(info['final_info'][i].get(k, 0.0)) if done[i] else float(info[k][i]) if k in info else 0.0
                    for i in range(len(r))]
            comp[k] = comp.get(k, 0.0) + sum(vals)
    venv.close()
    return stats, comp


def _cpu_env(paths, reward, seed):
    import train_il_s2r as IL
    from utils.env import F1Wrapper
    args = IL.get_args([])
    args.seed = seed
    e = F1Wrapper(args, IL.MAPS, obs_noise=True, sim_mode='train', tracks=paths)
    for k, v in reward.items():
        setattr(e, k, v)
    return e


def run_policy_gpu(env_args, paths, device, model, reward, n, steps, seed):
    g = make_gpu(env_args, paths, n, device, mode='train', obs_noise=True, reward=reward, seed=seed)
    actor, rms = load_policy(model, device)
    mean = torch.as_tensor(rms.mean, device=device, dtype=torch.float32)
    std = torch.sqrt(torch.as_tensor(rms.var, device=device, dtype=torch.float32) + 1e-8)
    obs, priv = g.reset()
    stats = dict(ep=0, crash=0, success=0, stuck=0, rew=0.0, speed=0.0, steps=0)
    comp = {}
    t0 = time.time()
    for _ in range(steps):
        with torch.no_grad():
            a = actor((obs - mean) / std).sample()
        obs, priv_next, r, te, tr, info = g.step(torch.clamp(a, -1, 1))
        done = te | tr
        stats['rew'] += float(r.sum())
        stats['steps'] += r.numel()
        stats['speed'] += float(info['final_priv'][:, 2].sum())
        stats['ep'] += int(done.sum())
        stats['success'] += int((done & info['success']).sum())
        stats['stuck'] += int((done & info['stuck']).sum())
        stats['crash'] += int((te & ~info['success']).sum())
        for k in ('forward_reward', 'collision_cost', 'steer_cost', 'straight_cost', 'wall_cost', 'lat_cost', 'bay_cost', 'line_cost'):
            comp[k] = comp.get(k, 0.0) + float(info[k].sum())
    if device.type == 'cuda':
        torch.cuda.synchronize()
    return stats, comp, stats['steps'] / (time.time() - t0)


def report_policy(tag, s, comp):
    st = max(1, s['steps'])
    ep = max(1, s['ep'])
    print(f'    {tag}: {s["steps"]} steps, {s["ep"]} episodes: crash {s["crash"] / ep * 100:.1f} % success {s["success"] / ep * 100:.1f} % '
          f'stuck {s["stuck"] / ep * 100:.1f} % | mean speed {s["speed"] / st:.3f} m/s | reward/step {s["rew"] / st:+.4f} | '
          + ' '.join(f'{k.split("_")[0]} {v / st:+.4f}' for k, v in comp.items()))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--device', default='cuda' if torch.cuda.is_available() else 'cpu')
    ap.add_argument('--parts', nargs='+', default=['lidar', 'dyn', 'frenet', 'episode', 'dist'])
    ap.add_argument('--model', default='results/ppo_s2r/3960', help='policy (sim2real/actor.pt) for episode / policy')
    ap.add_argument('--n_per', type=int, default=2, help='tracks per family')
    ap.add_argument('--cpu_workers', type=int, default=24)
    ap.add_argument('--policy_steps', type=int, default=3000)
    ap.add_argument('--gpu_envs', type=int, default=2048)
    a = ap.parse_args()
    import train_il_s2r as IL
    device = torch.device(a.device)
    env_args = IL.get_args([])
    paths = pick_tracks(a.n_per)
    print(f'[setup] {len(paths)} tracks: {[os.path.basename(p) for p in paths]}, device {device}', flush=True)
    rng = np.random.default_rng(0)
    env = make_gpu(env_args, paths, 1, device) if {'lidar', 'dyn', 'frenet'} & set(a.parts) else None
    if 'lidar' in a.parts:
        check_lidar(env_args, env, rng)
    if 'dyn' in a.parts:
        check_dyn(env_args, env, rng)
    if 'frenet' in a.parts:
        check_frenet(env_args, env, rng)
    if 'episode' in a.parts:
        for tag, rw in (('default rewards', REWARD_DEFAULT), ('every reward term', REWARD_ALL)):
            print(f'[episode] {tag}:')
            check_episode(a, env_args, paths, device, a.model, rw)
    if 'dist' in a.parts:
        check_dist(env_args, paths, device)
    if 'policy' in a.parts:
        print(f'[policy] {a.model} sampling actions, sim_mode train with noise, default rewards:', flush=True)
        t0 = time.time()
        sc, cc = run_policy_cpu(paths, a.model, REWARD_DEFAULT, a.cpu_workers, a.policy_steps, 1)
        cpu_rate = sc['steps'] / (time.time() - t0)
        sg, cg, gpu_rate = run_policy_gpu(env_args, paths, device, a.model, REWARD_DEFAULT, a.gpu_envs, a.policy_steps, 1)
        report_policy('CPU', sc, cc)
        report_policy('GPU', sg, cg)
        print(f'    throughput incl. policy: CPU {cpu_rate:.0f} steps/s ({a.cpu_workers} processes), GPU {gpu_rate:.0f} steps/s '
              f'({a.gpu_envs} envs)')


if __name__ == '__main__':
    main()
