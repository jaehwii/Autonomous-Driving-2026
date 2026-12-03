'''
    Throughput of the GPU simulator (utils/gpu_env.py) with the full training track set of the planned PPO run
    (training_mix families, sim_mode train, noise on, auto-reset), random actions. Run from src/f1tenth:

        /home/daehyeok/venv/f1tenth-gpu/bin/python -m tools_gpu.benchmark --n 256 1024 4096
        /home/daehyeok/venv/f1tenth-gpu/bin/python -m tools_gpu.benchmark --device cpu --n 64 256 --tracks small

    Reference: train_ppo_s2r.py with 20 CPU worker processes runs ~4000 env steps / s in its rollouts.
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

from tools_gpu.parity_test import load_config, ppo_env_cfg, TRACKS   # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--n', type=int, nargs='+', default=[256, 1024, 4096])
    ap.add_argument('--device', default='cuda')
    ap.add_argument('--steps', type=int, default=200)
    ap.add_argument('--tracks', choices=['train', 'small'], default='train')
    ap.add_argument('--lidar', choices=['float64', 'float32'], nargs='+', default=['float64', 'float32'])
    ap.add_argument('--cache', default=os.path.join(HERE, 'results', 'gpu_bank_cache'), help='TrackBank cache directory')
    ap.add_argument('--cpu_ref', type=int, default=0, help='also time this many steps of one CPU F1Wrapper (same config)')
    a = ap.parse_args()
    from utils.gpu_env import GpuVecEnv, TrackBank, training_families
    args = load_config()
    cfg = ppo_env_cfg(args)
    dev = torch.device(a.device)
    t0 = time.time()
    if a.tracks == 'train':
        fams, shares, base_w = training_families(args)
        tracks = [p for f in fams for p in fams[f]]
    else:
        fams, shares, base_w = None, None, None
        tracks = [os.path.abspath(p) for p in TRACKS]
    probe = GpuVecEnv(args, tracks, 8, device=dev, families=fams, family_shares=shares, env_cfg=cfg, verbose=True) \
        if fams is None else None
    if fams is not None:
        # bank once (shared by every run); env construction with the families
        from utils.preview import get_preview_config  # noqa: F401
        e0 = GpuVecEnv(args, tracks, max(a.n), device=dev, families=fams, family_shares=shares, env_cfg=cfg, verbose=True,
                       bank_cache=a.cache)
        bank = e0.bank
        del e0
    else:
        bank = probe.bank
    t_bank = time.time() - t0
    mem_bank = bank.memory_bytes() / 2 ** 20
    print(f'[bank] {bank.T} tracks, {bank.cells / 1e6:.1f} M cells, {mem_bank:.0f} MiB on {dev}, built in {t_bank:.0f} s', flush=True)
    rows = []
    for lid in a.lidar:
        for n in a.n:
            if dev.type == 'cuda':
                torch.cuda.empty_cache()
                torch.cuda.reset_peak_memory_stats()
            env = GpuVecEnv(args, tracks, n, device=dev, families=fams, family_shares=shares, env_cfg=cfg, bank=bank,
                            lidar_dtype=getattr(torch, lid), verbose=False)
            if base_w is not None:
                env.set_track_weights(base_w, 1.0)
            env.reset(seed=0)
            env.warmup()
            g = torch.Generator(device=dev); g.manual_seed(0)
            act = lambda: (torch.rand(n, 2, generator=g, device=dev) * 2 - 1) * torch.tensor([0.3, 1.0], device=dev) + \
                torch.tensor([0.0, 0.2], device=dev)
            for _ in range(20):
                env.step(act())
            if dev.type == 'cuda':
                torch.cuda.synchronize()
            t = time.time()
            dones = 0
            for _ in range(a.steps):
                o, r, te, tr, info = env.step(act())
                dones += int((te | tr).sum())
            if dev.type == 'cuda':
                torch.cuda.synchronize()
            el = time.time() - t
            peak = torch.cuda.max_memory_allocated() / 2 ** 20 if dev.type == 'cuda' else float('nan')
            sps = n * a.steps / el
            rows.append((lid, n, sps, el / a.steps * 1e3, peak, dones))
            print(f'[{dev.type} lidar {lid}] N={n:5d}: {sps:10.0f} env steps/s, {el / a.steps * 1e3:7.1f} ms/step, '
                  f'peak memory {peak:7.0f} MiB (bank {mem_bank:.0f}), episodes ended {dones}', flush=True)
            env.close()
            del env, o, r, te, tr, info
            import gc
            gc.collect()
            if dev.type == 'cuda':
                torch.cuda.empty_cache()
    if a.cpu_ref:
        from tools_gpu.parity_test import cpu_env
        env = cpu_env(args, cfg, TRACKS[0], obs_noise=True, sim_mode='train')
        env.reset()
        rng = np.random.default_rng(0)
        t = time.time()
        for _ in range(a.cpu_ref):
            o, r, te, tr, info = env.step(np.array([rng.uniform(-0.3, 0.3), rng.uniform(-0.8, 0.5)], np.float32))
            if te or tr:
                env.reset()
        el = time.time() - t
        print(f'[cpu F1Wrapper, one process] {a.cpu_ref / el:.0f} env steps/s (machine load: {os.getloadavg()[0]:.0f})')
    print('\n| lidar | N | env steps/s | ms / step | peak GPU MiB | x 20-worker CPU (4000/s) |')
    print('|---|---|---|---|---|---|')
    for lid, n, sps, ms, peak, _ in rows:
        print(f'| {lid} | {n} | {sps:,.0f} | {ms:.1f} | {peak:,.0f} | {sps / 4000:.1f} |')


if __name__ == '__main__':
    main()
