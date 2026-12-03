'''
    GPU evaluation (utils/gpu_eval.py) vs the CPU evaluation (train_il_s2r.evaluate / eval_worker) on the same jobs.

        /home/daehyeok/venv/f1tenth-gpu/bin/python -m tools_gpu.eval_parity --model imitation/17init --noise on
        /home/daehyeok/venv/f1tenth-gpu/bin/python -m tools_gpu.eval_parity --model ppo_s2r/39w60 --noise off --sets eval

    noise on : the real evaluation (IL.evaluate, its worker pool) vs GpuEvaluator. Start poses, noise levels, mount
               rotation and the first localization offset are the CPU episode's own draws; the per-step noise is not
               (other generator), so the per-run outcomes agree statistically, the rates within sampling error.
    noise off: deterministic on both sides (eval_worker with obs_noise False, GpuEvaluator(obs_noise=False)): the
               per-run outcome and time are expected to match exactly; with --actor_cpu the GPU evaluation runs the
               actor on the CPU like the workers (bit-identical actions), otherwise cuBLAS vs CPU float32 sums.
    Track sets as train_ppo_s2r builds them (config: results/ppo_s2r/48/backup/f1tenth.yaml + the 12/02 sim override).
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
os.environ.setdefault('F1_TASK_CONFIG', 'results/ppo_s2r/48/backup/f1tenth.yaml')


def track_sets(args):
    import glob
    import train_il_s2r as IL
    from eval_open_space import TEST_DIR
    from utils.track_short import short_tracks
    from utils.training_mix import hall_split
    from utils.track_gen import variant_map
    eval_tracks = sorted([t for t in IL.list_variants(IL.MAPS) if variant_map(t) in IL.EVAL_MAPS
                          and (IL.HOLDOUT in t or os.path.basename(t)[:-4] in [m + s for m in IL.EVAL_MAPS for s in ('', '_rev')])])[:44]
    real = [os.path.abspath(t) for t in args.get('training_real_tracks', [])]
    real += [os.path.abspath(f'installation_1201/maps_real/{n}.npz') for n in ('Qualify1202', 'Qualify1202_rev')]
    low = (2.0, 2.5, 3.0, 3.5, 4.0)
    return dict(
        eval=(eval_tracks, 'eval', tuple(IL.EVAL_SETTINGS) + ((low, 'center'),)),
        worst=(eval_tracks, 'worst', IL.EVAL_SETTINGS),
        open=(sorted(glob.glob(os.path.join(TEST_DIR, 'big', '*.npz'))), 'eval', ((5.0, 'center'), (8.0, 'center'))),
        short=(short_tracks(holdout=True), 'eval', IL.SHORT_SETTINGS),
        hall=(hall_split()[1], 'eval', ((8.0, 'center'), (4.0, 'center'))),
        real=(real, 'eval', ((8.0, 'center'), (4.0, 'center'))),
        lost_short=(short_tracks(holdout=True), 'eval', IL.SHORT_SETTINGS),
        lost_eval=(eval_tracks, 'eval', ((5.0, 'center'),)))


def _worker_nonoise(job):
    '''train_il_s2r.eval_worker with obs_noise False (deterministic)'''
    import random
    import train_il_s2r as IL
    from utils.env import F1Wrapper
    path, policy, mode, seed, cap, start = job
    torch.set_num_threads(1)
    np.random.seed(seed)
    random.seed(seed)
    args = IL.get_args([])
    args.seed = seed
    env = F1Wrapper(args, IL.MAPS, obs_noise=False, sim_mode=mode, tracks=[path])
    env.fixed_speed_cap = cap
    env.start_mode = start
    try:
        actor = IL.actor_from_state(policy[0], args)
    except TypeError:
        actor = IL.actor_from_state(policy[0])
    actor.eval()
    mean, std = policy[1], np.sqrt(policy[2] + 1e-8)
    obs, info = env.reset(options={'track': path})
    done = False
    while not done:
        with torch.no_grad():
            act = actor(torch.as_tensor((obs - mean) / std, dtype=torch.float32)).loc.numpy()
        obs, r, term, trunc, info = env.step(act)
        done = term or trunc
    return (f'{os.path.basename(path)[:-4]}@{cap:g}/{start}', bool(env.success), float(env.elapsed))


def cpu_eval(args, policy, tracks, mode, settings, noise, workers):
    import train_il_s2r as IL
    if noise:
        a = IL.get_args([])
        a.workers = workers
        a.eval_workers = workers
        return IL.evaluate(a, policy, tracks, mode, settings=settings)[2]
    pol = IL.portable_policy(policy)
    jobs = [(p, pol, mode, 7 + i, cap[i % len(cap)] if isinstance(cap, (tuple, list)) else cap, start)
            for cap, start in settings for i, p in enumerate(sorted(tracks))]
    return IL.run_pool(_worker_nonoise, jobs, workers, len(jobs), 'eval (no noise)', 'episodes')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--model', default='imitation/17init')
    ap.add_argument('--noise', choices=('on', 'off'), default='on')
    ap.add_argument('--sets', nargs='+', default=['eval', 'worst', 'open', 'short', 'hall', 'real', 'lost_short', 'lost_eval'])
    ap.add_argument('--workers', type=int, default=12)
    ap.add_argument('--actor_cpu', action='store_true', help='GPU evaluation with the actor on the CPU')
    ap.add_argument('--max_tracks', type=int, default=0, help='> 0: only the first tracks of each set')
    ap.add_argument('--out', default=None, help='pickle of all results')
    ap.add_argument('--round', type=int, default=1, help='1: all sets as one GPU batch (as train_ppo_s2r --gpu_eval)')
    ap.add_argument('--gpu_only', action='store_true', help='skip the CPU evaluation (GPU timing only)')
    a = ap.parse_args()
    if a.actor_cpu:
        torch.set_num_threads(1)                   # as the eval workers
    import train_il_s2r as IL
    from utils.gpu_eval import GpuEvaluator
    from utils.vectorize import RunningMeanStd
    args = IL.get_args([])
    d = f'results/{a.model}'
    sd = torch.load(f'{d}/checkpoint/model.pt', map_location='cpu', weights_only=False)['actor'] if os.path.exists(
        f'{d}/checkpoint/model.pt') else torch.load(f'{d}/sim2real/actor.pt', map_location='cpu', weights_only=False).state_dict()
    try:
        actor = IL.actor_from_state(sd, args)
    except TypeError:
        actor = IL.actor_from_state(sd)
    rms = RunningMeanStd('agent_obs', args.obs_dim)
    rms.load(f'{d}/sim2real', required=True)
    policy = (actor.state_dict(), rms.mean.copy(), rms.var.copy())
    sets = track_sets(args)
    sets = {k: v for k, v in sets.items() if k in a.sets}
    if a.max_tracks:
        sets = {k: (v[0][:a.max_tracks],) + v[1:] for k, v in sets.items()}
    ev = GpuEvaluator([v[0] for v in sets.values()], actor, obs_noise=a.noise == 'on', bank_cache='results/gpu_bank_cache',
                      actor_device='cpu' if a.actor_cpu else None)
    rows, out = [], {}
    if a.round:
        # the whole round as one GPU batch (train_ppo_s2r eval_round); the evaluate() calls below take its results
        ev.prefetch(policy, [(t, m, st, n.startswith('lost')) for n, (t, m, st) in sets.items()])
        t_round = ev.last_time
    for name, (tracks, mode, settings) in sets.items():
        lost = name.startswith('lost')
        if lost:
            os.environ['F1_LOC_LOST'] = '1'
        try:
            t = time.time()
            g = ev.evaluate(args, policy, tracks, mode, settings)[2]
            tg = time.time() - t
            t = time.time()
            c = g if a.gpu_only else cpu_eval(args, policy, tracks, mode, settings, a.noise == 'on', a.workers)
            tc = time.time() - t
        finally:
            os.environ.pop('F1_LOC_LOST', None)
        out[name] = (c, g)
        cd, gd = {r[0]: r for r in c}, {r[0]: r for r in g}
        keys = sorted(cd)
        assert set(keys) == set(gd), name
        same = np.mean([cd[k][1] == gd[k][1] for k in keys])
        both = [k for k in keys if cd[k][1] and gd[k][1]]
        dt = np.array([gd[k][2] - cd[k][2] for k in both]) if both else np.array([np.nan])
        lap = lambda dd: np.mean([dd[k][2] for k in keys if dd[k][1] and k.endswith(f'@{settings[0][0]:g}/{settings[0][1]}')] or [np.nan])
        rows.append((name, mode, len(keys), np.mean([cd[k][1] for k in keys]), np.mean([gd[k][1] for k in keys]), same,
                     lap(cd), lap(gd), float(np.nanmax(np.abs(dt))), float(np.nanmedian(np.abs(dt))), tc, tg))
        print(f'[{name}] cpu {rows[-1][3]*100:.1f}% gpu {rows[-1][4]*100:.1f}% same outcome {same*100:.1f}% | '
              f'lap cpu {rows[-1][6]:.2f} gpu {rows[-1][7]:.2f} | time diff on both-finished max {rows[-1][8]:.3f} median '
              f'{rows[-1][9]:.3f} s | wall cpu {tc:.0f}s gpu {tg:.0f}s', flush=True)
        diff = [k for k in keys if cd[k][1] != gd[k][1]]
        if diff:
            print('   differing runs: ' + ', '.join(f'{k} cpu {"ok" if cd[k][1] else "x"}/{cd[k][2]:.1f}s gpu '
                                                  f'{"ok" if gd[k][1] else "x"}/{gd[k][2]:.1f}s' for k in diff[:12]), flush=True)
    print(f'\n### {a.model}, noise {a.noise}{" (actor on CPU)" if a.actor_cpu else ""}'
          + (f' | GPU round as one batch: {t_round:.0f} s for all sets' if a.round else ''))
    print('| set | mode | runs | CPU success | GPU success | same outcome | CPU lap | GPU lap | |dt| max | |dt| median | CPU s | GPU s |')
    print('|---|---|---|---|---|---|---|---|---|---|---|---|')
    for r in rows:
        print(f'| {r[0]} | {r[1]} | {r[2]} | {r[3]*100:.1f}% | {r[4]*100:.1f}% | {r[5]*100:.1f}% | {r[6]:.2f} | {r[7]:.2f} | '
              f'{r[8]:.3f} | {r[9]:.3f} | {r[10]:.0f} | {r[11]:.0f} |')
    if a.out:
        import pickle
        with open(a.out, 'wb') as f:
            pickle.dump(out, f)


if __name__ == '__main__':
    main()
