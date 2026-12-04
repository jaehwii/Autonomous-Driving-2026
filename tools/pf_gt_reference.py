#!/usr/bin/env python3
'''
Offline reference poses for a car log (12/05), for scoring particle-filter variants without ground truth:
  1. the particle filter forward and time-reversed (4000 particles, every scan); where both are valid and agree
     within 0.25 m, their mean is taken as the reference;
  2. gaps up to 5 s are bridged with the wheel odometry between two reference poses (wheel speed agrees with the
     filter to 1 %), the closure error spread linearly; bridges closing worse than 0.3 m are left out.
The reference shares the filter's sensor model, so it judges gross errors (> 0.5 m), not centimetres.

    python3 tools/pf_gt_reference.py logs/run_1204_2304_extracted [...] --out logs/pf_gt
-> <out>/<MMDD_HHMM>.npy (t, x, y, yaw, agree) and <MMDD_HHMM>_b.npy (bridged; used by tools/pf_eval_gt.py)
'''
import sys, os, numpy as np
WT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(WT, 'tools'))
import pf_offline_eval as E, loc_test as LT
import pandas as pd
from utils.localizer_pf import ParticleLocalizer
from utils.localizer import wrap

def run_dir(R, ts, ang, od, init, n, seed, rev):
    import yaml
    from utils.localizer import CarPreview
    cfg = yaml.safe_load(open(os.path.join(WT, 'src/f1tenth/configs/task/f1tenth_preview.yaml')))
    pv = cfg.get('track_preview', cfg.get('preview'))
    cp = CarPreview(E.COURSE, E.MAP, pv, laser_x=0.13, lidar_pos_offset=0.17, log=lambda *x: None, method='pf',
                    n_particles=n, seed=seed)
    idx = np.arange(len(ts))[::-1] if rev else np.arange(len(ts))
    out = np.full((len(ts), 4), np.nan)
    j = 0
    while j < len(idx) and not cp.start(R[idx[j]], ang, od[idx[j]], hint=tuple(init))[0]:
        j += 1
    for k in idx[j + 1:]:
        p, v, _ = cp.loc_step(R[k], ang, od[k], -ts[k] if rev else ts[k])
        if p is not None:
            out[k] = (*p, float(v))
    return out

def reference(log, out):
    d = pd.read_csv(f'{log}/driving.csv'); a = d[d['mode'] == 'auto']
    R, ts, ang, od = LT.load_log(log, a['t'].min(), a['t'].max())
    lp = pd.read_csv(f'{log}/loc_pose.csv'); lp = lp[lp['header.frame_id'] == 'map']
    r0 = lp.iloc[min(np.searchsorted(lp.t.values, ts[0]), len(lp) - 1)]
    init = np.array([r0['pose.position.x'], r0['pose.position.y'], 2 * np.arctan2(r0['pose.orientation.z'], r0['pose.orientation.w'])])
    f = run_dir(R, ts, ang, od, init, 4000, 11, False)
    # backward from the last forward-valid pose
    kv = np.nonzero(f[:, 3] > 0)[0][-1]
    b = run_dir(R[:kv + 1], ts[:kv + 1], ang, od[:kv + 1], f[kv, :3], 4000, 12, True)
    f = f[:kv + 1]
    agree = (f[:, 3] > 0) & (b[:, 3] > 0) & (np.hypot(f[:, 0] - b[:, 0], f[:, 1] - b[:, 1]) < 0.25)
    gt = np.column_stack([ts[:kv + 1], (f[:, 0] + b[:, 0]) / 2, (f[:, 1] + b[:, 1]) / 2,
                          np.arctan2(np.sin(f[:, 2]) + np.sin(b[:, 2]), np.cos(f[:, 2]) + np.cos(b[:, 2])), agree])
    np.save(out, gt)
    print(os.path.basename(log), 'coverage', round(agree.mean(), 3), 'fwd-bwd p95 dist', round(np.nanpercentile(np.hypot(f[:,0]-b[:,0], f[:,1]-b[:,1]), 95), 3), flush=True)


import loc_test as LT  # noqa
from utils.localizer import compose, relative  # noqa


def build(log, g):
    d = pd.read_csv(f'{log}/driving.csv'); a = d[d['mode'] == 'auto']
    R, ts, ang, od = LT.load_log(log, a['t'].min(), a['t'].max())
    n = len(g); od = od[:n]; assert np.allclose(ts[:n], g[:, 0])
    gt = g[:, 1:4].copy(); ok = g[:, 4] > 0
    bad = ~ok; i = 0; nb = nf = 0
    while i < n:
        if not bad[i]: i += 1; continue
        j = i
        while j < n and bad[j]: j += 1
        if i == 0 or j >= n or (g[j, 0] - g[i - 1, 0]) > 5.0:
            i = j; continue
        a0 = i - 1
        prop = np.array([compose(gt[a0], relative(od[a0], od[k])) for k in range(a0, j + 1)])
        clo = gt[j, :2] - prop[-1, :2]
        if np.hypot(*clo) < 0.3:
            f = (np.arange(len(prop)) / (len(prop) - 1))[:, None]
            prop[:, :2] += f * clo
            gt[a0:j + 1, :2] = prop[:, :2]; gt[a0:j + 1, 2] = prop[:, 2]
            ok[a0:j + 1] = True; nf += 1
        else:
            nb += 1
        i = j
    return np.column_stack([g[:, 0], gt, ok]), nf, nb

if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('logs', nargs='+'); ap.add_argument('--out', default='logs/pf_gt')
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    for log in a.logs:
        name = os.path.basename(log.rstrip('/'))[4:13]
        p = os.path.join(a.out, f'{name}.npy')
        if not os.path.exists(p):
            reference(log, p)
        out, nf, nb = build(log, np.load(p))
        np.save(os.path.join(a.out, f'{name}_b.npy'), out)
        print(name, 'reference coverage', round(float(out[:, 4].mean()), 3), 'bridged', nf, 'left out', nb)
