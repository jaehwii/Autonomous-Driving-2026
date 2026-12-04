#!/usr/bin/env python3
'''
Record policies driving one course on the GPU simulator (side by side, same start), for tools/rma_drive_view.py.
Run from src/f1tenth with the GPU environment:

    F1_TRACK_DIR=$PWD/installation_1201/maps_gen ~/venv/f1tenth_gpu/bin/python ../../tools/rma_drive_record.py \
        --track installation_1201/maps_real/Qualify1202.npz \
        --policy p39=results/ppo_s2r/39w60 --policy student=results/rma/3/student/last.pt --out /tmp/drive.npz

policy: <results dir with sim2real/actor.pt> (observation-only policy) | <RMA student checkpoint .pt> (pi + phi with
history) | <RMA teacher checkpoint .pt> (pi + mu with the true episode parameters). sim_mode eval (nominal car) or
worst, observation noise on, deterministic actions, speed cap 8, centerline start; until every car finished --laps
laps, crashed or hit the time limit.
'''
import argparse
import os
import sys

import numpy as np
import torch

HERE = os.getcwd()
sys.path[:0] = [HERE, os.path.join(HERE, 'installation')]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--track', required=True)
    ap.add_argument('--policy', action='append', required=True, help='name=path (repeat)')
    ap.add_argument('--il', default='imitation/17init', help='observation normalizer (results/<il>/sim2real)')
    ap.add_argument('--task_config', default='results/rma/3/backup/f1tenth.yaml',
                    help='simulator / observation config of the run (train_ppo_s2r writes the merged one to backup/)')
    ap.add_argument('--mode', default='eval', choices=('eval', 'worst'))
    ap.add_argument('--cap', type=float, default=8.0)
    ap.add_argument('--seed', type=int, default=7)
    ap.add_argument('--out', default='/tmp/drive.npz')
    ap.add_argument('--device', default='cuda', help='cpu runs the torch fallback of the simulator (no Triton)')
    a = ap.parse_args()
    os.environ['F1_TASK_CONFIG'] = a.task_config
    import train_il_s2r as IL
    from utils.gpu_sim import GpuF1Env
    from utils.vectorize import RunningMeanStd
    from utils.rma_nets import Encoder, Adaptation        # noqa: F401 (checkpoints pickled these classes)
    import __main__
    __main__.Encoder, __main__.Adaptation = Encoder, Adaptation
    dev = torch.device(a.device)
    args = IL.get_args([])
    rms = RunningMeanStd('agent_obs', args.obs_dim)
    rms.load(f'results/{a.il}/sim2real', required=True)
    m = torch.as_tensor(rms.mean, dtype=torch.float32, device=dev)
    sd = torch.sqrt(torch.as_tensor(rms.var, dtype=torch.float32, device=dev) + 1e-8)
    norm = lambda o: (o - m) / sd
    names, pols = [], []
    for spec in a.policy:
        name, path = spec.split('=', 1)
        names.append(name)
        if path.endswith('.pt'):
            ck = torch.load(path, map_location='cpu', weights_only=False)
            base = ck['base_module'].to(dev).eval()
            if 'phi' in ck:
                phi = Adaptation(args.obs_dim + 2, ck['z_dim'], ck['hist']).to(dev).eval()
                phi.load_state_dict(ck['phi'])
                pols.append(('student', base, phi, ck['hist']))
            else:
                enc = Encoder(13, ck['z_dim']).to(dev).eval()
                enc.load_state_dict(ck['enc'])
                pols.append(('teacher', base, enc, 0))
        else:
            actor = torch.load(f'{path}/sim2real/actor.pt', map_location='cpu', weights_only=False).to(dev).eval()
            pols.append(('plain', actor, None, 0))
    n = len(pols)
    track = os.path.abspath(a.track)
    env = GpuF1Env(args, {'all': [track]}, np.zeros(n, int), n, dev, reward={}, mode=a.mode, obs_noise=True, seed=a.seed)
    env.fixed_cap[:] = a.cap
    obs, _ = env.reset(tracks=torch.zeros(n, dtype=torch.long, device=dev), start_modes=torch.zeros(n, dtype=torch.long, device=dev))
    # the same start pose for every car
    st0 = env.state[0].clone()
    env.state[:] = st0
    obs, _ = env.reset(tracks=torch.zeros(n, dtype=torch.long, device=dev),
                       poses=st0[[0, 1, 4]].unsqueeze(0).repeat(n, 1))
    H = max([p[3] for p in pols] + [1])
    hist = torch.zeros(n, H, args.obs_dim + 2, dtype=torch.float32, device=dev)
    done = torch.zeros(n, dtype=torch.bool, device=dev)
    rec = dict(xy=[], yaw=[], v=[], steer=[], scan=[], laps=[], t=[])
    outcome = [''] * n
    end = np.full(n, -1)
    for step in range(int(env.max_steps.max()) + 5):
        acts = []
        with torch.no_grad():
            for i, (kind, base, aux, h) in enumerate(pols):
                o = norm(obs[i:i + 1])
                if kind == 'plain':
                    acts.append(base(o).mean)
                elif kind == 'teacher':
                    acts.append(base(torch.cat([o, aux(env.extrinsics(torch.tensor([i], device=dev)))], -1)).mean)
                else:
                    acts.append(base(torch.cat([o, aux(hist[i:i + 1, -h:])], -1)).mean)
        act = torch.cat(acts)
        st = env.state.clone()
        lx = st[:, 0] + env.P['lidar_pos_offset'] * torch.cos(st[:, 4])
        ly = st[:, 1] + env.P['lidar_pos_offset'] * torch.sin(st[:, 4])
        scan = env._scan(env.tid, lx, ly, st[:, 4])
        rec['xy'].append(st[:, :2].cpu().numpy())
        rec['yaw'].append(st[:, 4].cpu().numpy())
        rec['v'].append(st[:, 3].cpu().numpy())
        rec['steer'].append(st[:, 2].cpu().numpy())
        rec['scan'].append(scan[:, ::4].half().cpu().numpy())
        rec['laps'].append(env.n_laps.cpu().numpy())
        rec['t'].append(env.elapsed.cpu().numpy())
        obs2, _, _, te, tr, info = env.step(act)
        hist = torch.cat([hist[:, 1:], torch.cat([norm(obs), act], 1)[:, None]], 1)
        for i in range(n):
            if not done[i] and (te[i] or tr[i]):
                end[i] = step
                outcome[i] = ('finished %d laps in %.2f s' % (int(info['lap_count'][i]), float(info['elapsed'][i])) if info['success'][i]
                              else ('crashed' if te[i] else 'time limit') + ' at %.1f s' % float(info['elapsed'][i]))
        done |= te | tr
        obs = obs2
        if bool(done.all()):
            break
    out = {k: np.stack(v) for k, v in rec.items()}
    end[end < 0] = len(out['t']) - 1
    np.savez_compressed(a.out, names=np.array(names), outcome=np.array(outcome), end=end, track=track, mode=a.mode, dt=env.dt,
                        fov=env.FOV, **out)
    for nm, oc in zip(names, outcome):
        print(f'{nm}: {oc}')
    print(f'saved {a.out} ({len(out["t"])} steps)')


if __name__ == '__main__':
    main()
