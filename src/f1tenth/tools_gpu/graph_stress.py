'''
    Stress test of the CUDA-graph path under the weight changes of a PPO run (no training):
    LINE_COST annealed every "update", COLLISION_COST changed by crash adapt every few updates, a baked-in constant
    (TIME_COST) changed now and then (records the graphs again), with auto-resets throughout. Checks that the
    reward components follow the current weights and that memory / recorded graphs stay bounded.

        /home/daehyeok/venv/f1tenth-gpu/bin/python -m tools_gpu.graph_stress --updates 400
'''
import argparse
import os
import sys

import numpy as np
import torch

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'installation'))

from tools_gpu.parity_test import load_config, ppo_env_cfg, TRACKS   # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--updates', type=int, default=400)
    ap.add_argument('--steps', type=int, default=16)
    ap.add_argument('--n', type=int, default=512)
    ap.add_argument('--eval_every', type=int, default=10, help='a GPU evaluation round (own env + graphs) between updates')
    a = ap.parse_args()
    from utils.gpu_env import GpuVecEnv
    from utils.gpu_rollout import GpuRollout  # noqa: F401
    args = load_config()
    cfg = ppo_env_cfg(args)
    env = GpuVecEnv(args, TRACKS, a.n, env_cfg=cfg, verbose=False, seed=3)
    env.warmup()
    env.reset(seed=0)
    g = torch.Generator(device='cuda')
    g.manual_seed(0)
    crash, bad, rerec, mem0 = 5000.0, 0, 0, None
    ev = None
    if a.eval_every:
        os.environ.setdefault('F1_TASK_CONFIG', 'results/ppo_s2r/48/backup/f1tenth.yaml')
        import train_il_s2r as IL
        from utils.gpu_eval import GpuEvaluator
        from utils.vectorize import RunningMeanStd
        st = torch.load('results/imitation/17init/checkpoint/model.pt', map_location='cpu', weights_only=False)['actor']
        try:
            actor = IL.actor_from_state(st, IL.get_args([]))
        except TypeError:
            actor = IL.actor_from_state(st)
        rms = RunningMeanStd('agent_obs', args.obs_dim)
        rms.load('results/imitation/17init/sim2real', required=True)
        ev_tracks = [os.path.abspath(p) for p in TRACKS[:3]]
        ev = GpuEvaluator([ev_tracks], actor, verbose=False)
        pol = (actor.state_dict(), rms.mean.copy(), rms.var.copy())
    for u in range(a.updates):
        line = 10.0 * max(0.0, 1 - u / 120)                       # --line_cost 10 -> 0 over 120 updates
        env.set_attr('LINE_COST', line)
        if u % 7 == 6:                                             # crash adapt
            crash = min(10000.0, crash * 1.5) if (u // 7) % 2 else max(5000.0, crash * 0.8)
            env.set_attr('COLLISION_COST', crash)
        if u % 50 == 49:                                           # a baked-in constant: graphs recorded again
            env.set_attr('TIME_COST', 0.1 + 0.01 * ((u // 50) % 2))
            env.warmup()
            rerec += 1
        for _ in range(a.steps):
            act = (torch.rand(a.n, 2, generator=g, device='cuda') * 2 - 1) * torch.tensor([0.4, 1.0], device='cuda')
            o, r, te, tr, info = env.step(act)
            cc = info['collision_cost']
            hit = cc > 0
            if bool(hit.any()) and float((cc[hit] - crash).abs().max()) > 1e-9:
                bad += 1
            lc = info['line_cost']
            if line == 0 and float(lc.abs().max()) > 0:
                bad += 1
            if float(lc.max()) > env.LINE_CAP + 1e-12 or not bool(torch.isfinite(r).all()):
                bad += 1
            if abs(float(info['time_cost'][0]) - env.TIME_COST) > 1e-12:
                bad += 1
        if ev is not None and u % a.eval_every == a.eval_every - 1:
            ev.prefetch(pol, [(ev_tracks, 'eval', ((8.0, 'center'),), False), (ev_tracks, 'worst', ((5.0, 'center'),), False)])
            ev.evaluate(args, pol, ev_tracks, 'eval', ((8.0, 'center'),))
        if u == 5:
            mem0 = torch.cuda.memory_allocated()
        if u % 50 == 0 or u == a.updates - 1:
            print(f'[update {u}] LINE_COST {line:.2f} COLLISION_COST {crash:.0f} graphs {sorted(env._graphs)} '
                  f'memory {torch.cuda.memory_allocated() / 2**20:.0f} MiB (after update 5: {(mem0 or 0) / 2**20:.0f}) '
                  f'checks failed {bad}', flush=True)
    print(f'done: {a.updates} updates, {rerec} re-recordings, failed checks {bad}', flush=True)
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
