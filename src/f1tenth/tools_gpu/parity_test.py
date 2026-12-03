'''
    Parity of the GPU simulator (utils/gpu_env.py) against the CPU training simulator (utils/env.py F1Wrapper).
    Run from src/f1tenth with the GPU venv:

        /home/daehyeok/venv/f1tenth-gpu/bin/python -m tools_gpu.parity_test              # deterministic + noise
        /home/daehyeok/venv/f1tenth-gpu/bin/python -m tools_gpu.parity_test --only det    # deterministic only

    1. deterministic: sim_mode eval, obs noise off, the same start pose and the same action sequence on both. The
       actions are those of the PPO 39 u60 policy (results/ppo_s2r/39w60) driving the CPU env (2 laps or crash).
       Per step: vehicle state, the 88 lidar bins, the full observation, reward (+ components), privileged vector;
       and the steps of collision / laps / success. Lidar in float64 (exact mode) and float32 (fast mode).
    2. statistical (noise on, sim_mode train): per-episode draws (sim2real, noise scales, speed cap, start mode)
       and per-step noise terms (lidar range noise / spikes / dropout, speed reading, localization error) of
       both simulators, compared by mean / std / quantiles.
    3. reference lap of the lap bonus: table interpolation vs the exact CPU value.

    Config = the planned PPO run (results/ppo_s2r/48/backup/f1tenth.yaml + configs/task/dynamic.yaml, reward
    options of results/ppo_s2r/48/backup/ppo_args.yaml via train_ppo_s2r.env_config).
'''
import argparse
import os
import sys
import time

import numpy as np
import torch

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'installation'))
os.environ.setdefault('F1_TRACK_DIR', os.path.join(HERE, 'installation_1201', 'maps_gen'))

from ruamel.yaml import YAML          # noqa: E402
from easydict import EasyDict         # noqa: E402

R = 'installation_1201'
TRACKS = [f'{R}/maps_real/Practice1126b.npz', f'{R}/maps_hall/Course2025_s57_w3025.npz', f'{R}/maps_real/Qualify1202.npz',
          f'{R}/maps_hall/Hall1000_s85_w1000.npz', f'{R}/maps_hall/Hall2003_rev_s90_w2003.npz']
RUN = 'results/ppo_s2r/48/backup'
MODEL = 'results/ppo_s2r/39w60'


def load_config(seed=0):
    args = EasyDict(YAML().load(open(f'{RUN}/f1tenth.yaml')))
    args.update(EasyDict(YAML().load(open('configs/task/dynamic.yaml'))))
    args.seed = seed
    return args


def ppo_env_cfg(args):
    from train_ppo_s2r import env_config
    ppo = EasyDict(YAML().load(open(f'{RUN}/ppo_args.yaml')))
    ppo.real_tracks = list(args.get('training_real_tracks', []))
    cfg = env_config(ppo)
    return {k: v for k, v in cfg.items() if k not in ('open_train', 'real_train', 'short_train')}


def start_pose(path, i=None):
    with np.load(path) as z:
        cl = np.asarray(z['centerline'], np.float32).astype(np.float64)
    n = len(cl)
    i = n // 7 if i is None else i
    t = cl[(i + 1) % n] - cl[i - 1]
    return np.array([[cl[i, 0], cl[i, 1], float(np.arctan2(t[1], t[0]))]])


def cpu_env(args, cfg, path, obs_noise=False, sim_mode='eval'):
    import train_il_s2r as IL
    from utils.env import F1Wrapper
    env = F1Wrapper(args, IL.MAPS, obs_noise=obs_noise, sim_mode=sim_mode, tracks=[path])
    for k, v in cfg.items():
        if k == 'uncapped_prob':
            env.sl_cfg['uncapped_prob'] = v
        else:
            setattr(env, k, v)
    return env


def load_policy(obs_dim):
    from utils.vectorize import RunningMeanStd
    rms = RunningMeanStd('agent_obs', obs_dim)
    rms.load(f'{MODEL}/sim2real', required=True)
    actor = torch.load(f'{MODEL}/sim2real/actor.pt', map_location='cpu', weights_only=False)
    actor.eval()
    return actor, rms


def drive_cpu(args, cfg, path, max_steps):
    '''39w60 (mean action) on the CPU env, eval / no noise. Returns the per-step record.'''
    env = cpu_env(args, cfg, path)
    actor, rms = load_policy(args.obs_dim)
    pose = start_pose(path)
    obs, info = env.reset(options={'track': os.path.abspath(path), 'poses': pose})
    rec = dict(obs=[obs], priv=[info['privileged']], state=[env.vehicle_state()], scan=[np.asarray(info['obs_dict']['scans'][0])],
               act=[], rew=[], comps=[], term=[], trunc=[], laps=[], coll=[], succ=[], s=[env.position_frenet[0]])
    t0 = time.time()
    for _ in range(max_steps):
        with torch.no_grad():
            a = actor(torch.as_tensor(rms.normalize(obs), dtype=torch.float32)).loc.numpy()
        obs, r, term, trunc, info = env.step(a)
        rec['act'].append(np.asarray(a, np.float32))
        rec['obs'].append(obs); rec['priv'].append(info['privileged']); rec['state'].append(env.vehicle_state())
        rec['scan'].append(np.asarray(info['obs_dict']['scans'][0])); rec['rew'].append(r)
        rec['comps'].append({k: float(info.get(k, 0.0)) for k in COMP_KEYS})
        rec['term'].append(term); rec['trunc'].append(trunc); rec['laps'].append(info['lap_count'])
        rec['coll'].append(bool(env.collision)); rec['succ'].append(bool(info['success'])); rec['s'].append(env.position_frenet[0])
        if term or trunc:
            break
    rec['cpu_time'] = time.time() - t0
    rec['pose'] = pose
    return {k: (np.asarray(v) if k not in ('comps', 'cpu_time', 'pose') else v) for k, v in rec.items()}


COMP_KEYS = ('forward_reward', 'collision_cost', 'steer_cost', 'straight_cost', 'straight_heading_cost', 'time_cost',
             'wall_cost', 'lat_cost', 'lat_acc_reward', 'bay_cost', 'line_cost', 'deficit_cost', 'lap_bonus')


def replay_gpu(args, cfg, recs, lidar_dtype, device='cuda', use_graphs=True):
    from utils.gpu_env import GpuVecEnv
    env = GpuVecEnv(args, TRACKS, len(TRACKS), device=device, sim_mode='eval', obs_noise=False, env_cfg=cfg,
                    lidar_dtype=lidar_dtype, auto_reset=False, ref_lap_exact=True, verbose=False, use_graphs=use_graphs)
    poses = np.concatenate([r['pose'] for r in recs])
    obs, info = env.reset(options={'track': list(range(len(TRACKS))), 'poses': poses})
    T = max(len(r['act']) for r in recs)
    out = dict(obs=[obs.cpu().numpy()], priv=[info['privileged'].cpu().numpy()], state=[env.state.cpu().numpy()],
               scan=[env.scan.float().cpu().numpy()], rew=[], comps=[], term=[], trunc=[], laps=[], coll=[], succ=[],
               s=[env.s.cpu().numpy()])
    for t in range(T):
        a = np.stack([r['act'][t] if t < len(r['act']) else np.zeros(2, np.float32) for r in recs])
        obs, rew, term, trunc, info = env.step(torch.as_tensor(a, device=device))
        out['obs'].append(obs.cpu().numpy()); out['priv'].append(info['privileged'].cpu().numpy())
        out['state'].append(env.state.cpu().numpy()); out['scan'].append(env.scan.float().cpu().numpy())
        out['rew'].append(rew.cpu().numpy())
        out['comps'].append({k: info[k].cpu().numpy() for k in COMP_KEYS})
        out['term'].append(term.cpu().numpy()); out['trunc'].append(trunc.cpu().numpy())
        out['laps'].append(info['lap_count'].cpu().numpy()); out['coll'].append(env.collision.cpu().numpy())
        out['succ'].append(info['success'].cpu().numpy()); out['s'].append(env.s.cpu().numpy())
    out['nn_miss'] = int(env.nn_miss)
    return out


def first(x):
    w = np.where(np.asarray(x))[0]
    return int(w[0]) if len(w) else -1


def lap_steps(laps):
    laps = np.asarray(laps)
    return [int(i) for i in np.where(np.diff(np.concatenate([[0], laps])) > 0)[0]]


def compare(rec, gpu, e):
    '''per-step errors for env e. Returns a dict of (max, median) per quantity and event steps'''
    n = len(rec['act'])
    T1 = n + 1                     # reset + steps
    g = {k: np.stack([x[e] for x in gpu[k][:T1]]) for k in ('obs', 'priv', 'state', 'scan', 's')}
    g_rew = np.array([x[e] for x in gpu['rew'][:n]])
    res = {}

    def stat(name, a, b):
        err = np.abs(np.asarray(a, np.float64) - np.asarray(b, np.float64))
        err = err.reshape(len(err), -1).max(1)
        res[name] = (float(err.max()), float(np.median(err)), float(np.mean(err == 0)))
    st_c = rec['state'].copy(); st_g = g['state'].copy()
    dyaw = (st_c[:, 4] - st_g[:, 4] + np.pi) % (2 * np.pi) - np.pi
    st_c[:, 4] = 0; st_g[:, 4] = dyaw
    stat('state', st_c, st_g)
    stat('pos_xy', rec['state'][:, :2], g['state'][:, :2])
    stat('speed', rec['state'][:, 3], g['state'][:, 3])
    stat('scan_1080', rec['scan'], g['scan'])
    stat('lidar_bins', rec['obs'][:, :88], g['obs'][:, :88])
    stat('obs_all', rec['obs'], g['obs'])
    stat('preview', rec['obs'][:, 114:], g['obs'][:, 114:])
    stat('privileged', rec['priv'], g['priv'])
    stat('frenet_s', rec['s'], g['s'])
    stat('reward', rec['rew'], g_rew)
    for k in COMP_KEYS:
        stat('r.' + k, [c[k] for c in rec['comps']], [x[k][e] for x in gpu['comps'][:n]])
    ev = dict(cpu_end=n, cpu_coll=first(rec['coll']), gpu_coll=first([x[e] for x in gpu['coll'][:n]]),
              cpu_laps=lap_steps(rec['laps']), gpu_laps=lap_steps([x[e] for x in gpu['laps'][:n]]),
              cpu_succ=first(rec['succ']), gpu_succ=first([x[e] for x in gpu['succ'][:n]]),
              cpu_done=first(np.asarray(rec['term']) | np.asarray(rec['trunc'])),
              gpu_done=first([x[e] | y[e] for x, y in zip(gpu['term'][:n], gpu['trunc'][:n])]))
    return res, ev


def deterministic(args, cfg, max_steps, cache=None):
    import pickle
    if cache and os.path.exists(cache):
        with open(cache, 'rb') as f:
            recs = pickle.load(f)
    else:
        recs = [drive_cpu(args, cfg, p, max_steps) for p in TRACKS]
        if cache:
            with open(cache, 'wb') as f:
                pickle.dump(recs, f)
    for p, r in zip(TRACKS, recs):
        print(f'[cpu] {os.path.basename(p)}: {len(r["act"])} steps, laps {r["laps"][-1]}, success {r["succ"][-1]}, '
              f'collision {r["coll"][-1]}, {r["cpu_time"]:.1f} s', flush=True)
    tables = {}
    for name, dt in (('lidar float64', torch.float64), ('lidar float32', torch.float32)):
        gpu = replay_gpu(args, cfg, recs, dt)
        print(f'\n=== deterministic replay, {name} (CUDA graphs; nearest-search misses without fallback: {gpu["nn_miss"]}) ===')
        for e, p in enumerate(TRACKS):
            res, ev = compare(recs[e], gpu, e)
            tables[(name, os.path.basename(p))] = (res, ev)
            print(f'-- {os.path.basename(p)}  events {ev}')
            for k, (mx, med, ex) in res.items():
                print(f'   {k:22s} max {mx:10.3g}  median {med:10.3g}  exact {ex:6.1%}')
    return tables


# --------------------------------------------------------------------------------------- statistics with noise
def noise_stats_cpu(args, cfg, episodes, steps):
    import train_il_s2r as IL  # noqa: F401
    from utils.lidar import add_scan_noise  # noqa: F401
    env = cpu_env(args, cfg, TRACKS[0], obs_noise=True, sim_mode='train')
    env.HARD_PROB = cfg.get('HARD_PROB', 0.0)
    rows, steps_rows = [], []
    for ep in range(episodes):
        obs, info = env.reset()
        rows.append(dict(mu=env.params['mu'], a_acc=env.a_acc, a_brake=env.a_brake, gain=env.params.get('speed_gain', np.nan),
                         steer_delay=env.steer_delay_steps, speed_delay=env.speed_delay_steps, lmax=env.steer_left_max,
                         rmax=env.steer_right_max, scale_l=env.steer_scale[0], scale_r=env.steer_scale[1],
                         cmd_scale=env.speed_cmd_scale, cap=env.speed_cap, speed_scale=env.speed_scale,
                         noise_std=env.lidar_override['noise_std'], rot=env.lidar_override['rotation_beams'],
                         hard=float(env.hard), lost_ep=float(env.loc_noise.lost_ep), full_lost=float(env.loc_noise.full_lost)))
        for t in range(steps):
            obs, r, term, trunc, info = env.step(np.array([0.0, -0.6], np.float32))
            st = env.vehicle_state()
            clean = np.asarray(info['obs_dict']['scans'][0])
            steps_rows.append(dict(speed_err=obs[88] - float(np.clip(st[3] / env.speed_cmd_scale, 0, 9)),
                                   valid=obs[-1], bins_min=float(obs[:88].min())))
            if term or trunc:
                break
    return rows, steps_rows


def noise_stats_gpu(args, cfg, n_env, steps, device='cuda'):
    from utils.gpu_env import GpuVecEnv
    env = GpuVecEnv(args, [TRACKS[0]], n_env, device=device, sim_mode='train', obs_noise=True, env_cfg=cfg, auto_reset=False,
                    verbose=False)
    obs, _ = env.reset()
    rows = dict(mu=env.mu, a_acc=env.a_acc, a_brake=env.a_brake, gain=env.speed_gain, steer_delay=env.steer_delay.double(),
                speed_delay=env.speed_delay.double(), lmax=env.steer_left_max, rmax=env.steer_right_max, scale_l=env.scale_l,
                scale_r=env.scale_r, cmd_scale=env.speed_cmd_scale, cap=env.speed_cap, speed_scale=env.speed_scale,
                noise_std=env.lidar_noise['noise_std'], rot=env.rot_beams.double(), hard=env.hard.double(),
                lost_ep=env.lost_ep.double(), full_lost=env.full_lost.double())
    rows = {k: v.cpu().numpy().copy() for k, v in rows.items()}
    se, valid = [], []
    alive = torch.ones(n_env, dtype=torch.bool, device=device)
    for t in range(steps):
        obs, r, term, trunc, info = env.step(torch.tensor([[0.0, -0.6]], device=device).expand(n_env, 2))
        sp = (env.state[:, 3] / env.speed_cmd_scale).clamp(0, 9)
        se.append((obs[:, 88].double() - sp)[alive].cpu().numpy())
        valid.append(obs[alive, -1].cpu().numpy())
        alive &= ~(term | trunc)
    return rows, dict(speed_err=np.concatenate(se), valid=np.concatenate(valid))


def scan_noise_check(args, cfg, n=4000):
    '''
        lidar noise + binning: the GPU env's own observation code (GpuVecEnv._observe, noise scale 1, no mount
        rotation) and utils.lidar.add_scan_noise + process_scan on the same clean 1080-beam scans (real scans of
        the CPU drive). Returns the per-bin difference (noisy bin - clean bin) of both.
    '''
    import pickle  # noqa: F401
    from utils.gpu_env import GpuVecEnv
    from utils.observation import get_obs_config
    from utils.lidar import add_scan_noise, process_scan
    lid = get_obs_config(args)['lidar']
    rng = np.random.default_rng(0)
    env = GpuVecEnv(args, [TRACKS[0]], n, sim_mode='train', obs_noise=True, env_cfg=cfg, auto_reset=False, verbose=False,
                    use_graphs=False)
    env.reset(seed=0)
    # clean scans from the simulator itself (the reset poses)
    clean = env.scan.float().cpu().numpy()
    env.rot_beams.zero_()
    for k in env.lidar_noise:
        env.lidar_noise[k].fill_(float(lid[k]))
    gpu_bins = env._observe(env._all, None, True)[:, :88].cpu().numpy()
    ov = dict(noise_std=lid['noise_std'], dropout_prob=lid['dropout_prob'], spike_short_prob=lid['spike_short_prob'],
              spike_long_prob=lid['spike_long_prob'], rotation_beams=0)
    cpu_bins = np.stack([process_scan(add_scan_noise(c, rng, **{**lid, **ov}), **lid) for c in clean])
    clean_bins = np.stack([process_scan(c, **lid) for c in clean])
    return gpu_bins - clean_bins, cpu_bins - clean_bins


def statistics(args, cfg, episodes, steps):
    print('\n=== statistical check (sim_mode train, noise on), CPU episodes vs GPU envs ===')
    t = time.time()
    rows, srows = noise_stats_cpu(args, cfg, episodes, steps)
    print(f'[cpu] {episodes} episodes in {time.time() - t:.1f} s')
    g_rows, g_steps = noise_stats_gpu(args, cfg, 4096, steps)
    keys = list(rows[0].keys())
    print(f'{"quantity":14s} {"cpu mean":>10s} {"gpu mean":>10s} {"cpu std":>9s} {"gpu std":>9s} {"cpu p5":>8s} {"gpu p5":>8s} {"cpu p95":>8s} {"gpu p95":>8s}')
    for k in keys:
        c = np.array([r[k] for r in rows], np.float64)
        g = g_rows[k]
        c, g = c[np.isfinite(c)], g[np.isfinite(g)]
        print(f'{k:14s} {c.mean():10.4f} {g.mean():10.4f} {c.std():9.4f} {g.std():9.4f} {np.quantile(c, .05):8.3f} '
              f'{np.quantile(g, .05):8.3f} {np.quantile(c, .95):8.3f} {np.quantile(g, .95):8.3f}')
    c = np.array([r['speed_err'] for r in srows]); g = g_steps['speed_err']
    print(f'{"speed reading err":14s} {c.mean():10.4f} {g.mean():10.4f} {c.std():9.4f} {g.std():9.4f}')
    c = np.array([r['valid'] for r in srows]); g = g_steps['valid']
    print(f'{"preview valid":14s} {c.mean():10.4f} {g.mean():10.4f}')
    # lidar noise + binning on identical clean scans, through each simulator's own code
    g, c = scan_noise_check(args, cfg)
    for name, f in (('bin err mean', np.mean), ('bin err std', np.std),
                    ('|err| p50', lambda d: np.quantile(np.abs(d), 0.5)), ('|err| p99', lambda d: np.quantile(np.abs(d), 0.99)),
                    ('err < -0.1 rate', lambda d: np.mean(d < -0.1)), ('err > 0.1 rate', lambda d: np.mean(d > 0.1))):
        print(f'lidar bins {name:16s} cpu {f(c):9.5f}   gpu {f(g):9.5f}')


def ref_lap_check(args, cfg, n=400):
    from utils.gpu_env import GpuVecEnv
    from utils.training_mix import groups_for  # noqa: F401
    env = GpuVecEnv(args, TRACKS, 64, sim_mode='train', obs_noise=True, env_cfg=cfg, auto_reset=False, verbose=False)
    env.reset()
    rng = np.random.default_rng(0)
    tid = torch.as_tensor(rng.integers(len(TRACKS), size=n), device='cuda')
    mu = torch.as_tensor(rng.uniform(0.75, 0.75 * 1.15, n), device='cuda')
    a = torch.as_tensor(rng.uniform(3.5, 4.6, n), device='cuda')
    cap = torch.as_tensor(np.where(rng.random(n) < 0.5, 8.0, rng.uniform(4, 8, n)), device='cuda')
    approx = env.bank.ref_lap(tid, mu, a, cap).cpu().numpy()
    env.ref_lap_exact = True
    exact = env._ref_lap(tid, mu, a, cap).cpu().numpy()
    err = np.abs(approx - exact)
    print(f'\n=== reference lap (lap bonus): table vs exact, {n} random draws: max {err.max():.4f} s, median '
          f'{np.median(err):.5f} s (lap bonus error = 20 x 1.12 x this)')


# --------------------------------------------------------------------------------------- closed loop, noise on
def _closed_cpu(job):
    path, seed, mode = job
    torch.set_num_threads(1)
    args = load_config(seed)
    cfg = ppo_env_cfg(args)
    env = cpu_env(args, cfg, path, obs_noise=True, sim_mode=mode)
    env.start_mode = 'center'
    env.HARD_PROB = 0.0
    actor, rms = load_policy(args.obs_dim)
    obs, _ = env.reset(options={'track': os.path.abspath(path)})
    done, steps = False, 0
    while not done:
        with torch.no_grad():
            a = actor(torch.as_tensor(rms.normalize(obs), dtype=torch.float32)).loc.numpy()
        obs, r, term, trunc, info = env.step(a)
        done = term or trunc
        steps += 1
    return dict(success=bool(env.success), time=float(env.elapsed), laps=len(env.lap_times), steps=steps)


def closed_loop(args, cfg, episodes, n_gpu, mode='eval'):
    '''39w60 (mean action) closed loop with noise: success rate and 2-lap time, CPU episodes vs GPU envs'''
    import multiprocessing as mp
    from utils.gpu_env import GpuVecEnv
    actor, rms = load_policy(args.obs_dim)
    actor = actor.cuda()
    mean = torch.as_tensor(rms.mean, device='cuda'); std = torch.sqrt(torch.as_tensor(rms.var, device='cuda') + 1e-8)
    print(f'\n=== closed loop, 39w60 mean action, sim_mode {mode}, noise on, start on the centerline, cap 8 ===')
    for path in TRACKS[:3]:
        t = time.time()
        with mp.get_context('spawn').Pool(8) as pool:
            cpu = pool.map(_closed_cpu, [(path, 100 + i, mode) for i in range(episodes)])
        t_cpu = time.time() - t
        env = GpuVecEnv(args, [path], n_gpu, sim_mode=mode, obs_noise=True, env_cfg=cfg, auto_reset=False, verbose=False, seed=7)
        env.start_mode = 'center'
        env.HARD_PROB = 0.0
        obs, _ = env.reset()
        alive = torch.ones(n_gpu, dtype=torch.bool, device='cuda')
        succ = torch.zeros(n_gpu, dtype=torch.bool, device='cuda')
        tend = torch.zeros(n_gpu, dtype=torch.float64, device='cuda')
        k = 0
        t = time.time()
        while bool(alive.any()):
            with torch.no_grad():
                a = actor(((obs - mean) / std).float()).loc
            obs, r, term, trunc, info = env.step(a)
            k += 1
            d = (term | trunc) & alive
            succ |= d & info['success']
            tend = torch.where(d, env.time_acc[env.k], tend)
            alive &= ~d
        t_gpu = time.time() - t
        cs = np.array([c['success'] for c in cpu]); ct = np.array([c['time'] for c in cpu])
        gs = succ.cpu().numpy(); gt = tend.cpu().numpy()
        f = lambda x: f'{np.mean(x):.2f} +- {np.std(x):.2f}' if len(x) else '-'
        print(f'{os.path.basename(path):26s} CPU {len(cs)} eps: success {cs.mean():.2f}, 2-lap time {f(ct[cs])} s ({t_cpu:.0f} s)  |  '
              f'GPU {n_gpu} envs: success {gs.mean():.2f}, 2-lap time {f(gt[gs])} s ({t_gpu:.0f} s)', flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--only', choices=['det', 'stat', 'ref', 'closed'], default=None)
    ap.add_argument('--closed_episodes', type=int, default=24)
    ap.add_argument('--max_steps', type=int, default=4000)
    ap.add_argument('--episodes', type=int, default=300)
    ap.add_argument('--cache', default=None, help='pickle of the CPU drives (reused when it exists)')
    a = ap.parse_args()
    args = load_config()
    cfg = ppo_env_cfg(args)
    print('reward / env options:', cfg)
    if a.only in (None, 'det'):
        deterministic(args, cfg, a.max_steps, a.cache)
    if a.only in (None, 'ref'):
        ref_lap_check(args, cfg)
    if a.only in (None, 'stat'):
        statistics(args, cfg, a.episodes, 40)
    if a.only in (None, 'closed'):
        closed_loop(args, cfg, a.closed_episodes, 512)


if __name__ == '__main__':
    main()
