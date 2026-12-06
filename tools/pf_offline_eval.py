#!/usr/bin/env python3
'''
Particle-filter variants on recorded car drives, with the car's timing (12/05).

The car runs the filter on the newest scan whenever the previous step is done (inline: the policy waits; loc_async:
the policy runs at every scan with the newest pose moved on by the odometry). A step's cost on the Jetson is
modelled as JETSON_MS_PER_PARTICLE * particles (41 ms at 1000 particles, 12/03-12/04 logs), so fewer particles
also means more scans processed. Metrics per variant (no ground truth on the car):

    valid       share of scans with a valid pose (policy's view, pose age <= 0.25 s)
    jumps       valid poses that moved > 0.4 m more than the odometry between two consecutive processed scans
    lag p10     displacement of the pose / odometry path over 0.5 s windows at > 5 m/s (1.0 = keeps up)
    ref err     distance to a reference run (3000 particles, every scan, no cost) at the policy's scans: p50 / p95
    stuck       stuck-check triggers

    python3 tools/pf_offline_eval.py LOG [LOG ...] --variants base p600 p400 ... [--t0 --t1] [--out DIR]
LOG: logs/run_<...>_extracted (scan.npz, driving.csv, loc_pose.csv of the same course map maps/run_1202_1938).
'''
import argparse
import json
import os
import sys

import numpy as np
import pandas as pd
import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(REPO, 'src/f1tenth'), os.path.join(REPO, 'tools')]
from utils.localizer import CarPreview, wrap  # noqa: E402
import loc_test as LT  # noqa: E402

JETSON_MS_PER_PARTICLE = 0.041
COURSE = os.path.join(REPO, 'src/f1tenth/installation/maps_real/Qualify1202.npz')
MAP = os.path.join(REPO, 'maps/run_1202_1938')
VARIANTS = {
    'base': dict(n_particles=1000),
    'p600': dict(n_particles=600),
    'p400': dict(n_particles=400),
    'p600_b40': dict(n_particles=600, n_beams=40),
    'p400_b40': dict(n_particles=400, n_beams=40),
    'base_a3x2': dict(n_particles=1000, a3=1.0),
    'p600_a3x2': dict(n_particles=600, a3=1.0),
    'p600_deskew': dict(n_particles=600, pf_deskew=True),
    'ref': dict(n_particles=3000),
    # (12/05) odom yaw: VESC odom turns by v tan(steer_cmd) / L, the car ~0.72-0.83 of that (12/03-12/04 PF poses);
    # the filter draws a per-particle factor from yaw_scale above yaw_scale_v (default 0.45-1.1 above 1.5 m/s)
    'ys_narrow': dict(n_particles=1000, yaw_scale=(0.6, 0.95)),
    'ys_fixed': dict(n_particles=1000, yaw_scale=(0.72, 0.84)),
    'ys_narrow_v05': dict(n_particles=1000, yaw_scale=(0.6, 0.95), yaw_scale_v=0.5),
    'p400_ys_narrow': dict(n_particles=400, yaw_scale=(0.6, 0.95)),
    # along-track motion noise halved (wheel speed agrees with the PF to 1 %, 12/03-12/04): less drift on straights
    'a3_half': dict(n_particles=1000, a3=0.25),
    'p400_a3_half': dict(n_particles=400, a3=0.25),
}


def run(log, name, ov, t0, t1, every_scan=False):
    cfg = yaml.safe_load(open(os.path.join(REPO, 'src/f1tenth/configs/task/f1tenth_preview.yaml')))
    pv = cfg.get('track_preview', cfg.get('preview'))
    d = pd.read_csv(f'{log}/driving.csv')
    a = d[d['mode'] == 'auto']
    R, ts, ang, od = LT.load_log(log, max(t0, a['t'].min()), min(t1, a['t'].max()))
    spd = np.interp(ts, a['t'], a['odom_speed'].ffill().fillna(0))
    lp = pd.read_csv(f'{log}/loc_pose.csv')
    lp = lp[lp['header.frame_id'] == 'map']
    r0 = lp.iloc[min(np.searchsorted(lp.t.values, ts[0]), len(lp) - 1)]
    hint = (r0['pose.position.x'], r0['pose.position.y'], 2 * np.arctan2(r0['pose.orientation.z'], r0['pose.orientation.w']))
    n = int(ov.get('n_particles', 1000))
    kw = {k: v for k, v in ov.items() if k != 'n_particles'}
    cp = CarPreview(COURSE, MAP, pv, laser_x=0.13, lidar_pos_offset=0.17, log=lambda *x: None, method='pf',
                    n_particles=n, **kw)
    np.random.seed(1)
    k0 = 0
    while k0 < len(ts) and not cp.start(R[k0], ang, od[k0], hint=hint)[0]:
        k0 += 1
    cost = 0.0 if every_scan else JETSON_MS_PER_PARTICLE * n / 1000.0
    # (12/05) the car's loc_async worker (agent_node.locWorker): when it is free it takes the newest scan that has
    # arrived (older waiting ones are dropped) -- a scan that came in during a step starts as soon as the step ends.
    # (Before: the next scan after the step ended, i.e. every other scan at 26-50 ms steps: rate underestimated.)
    free_at, pending = -np.inf, None
    done, results = None, []                     # results: (result, completion time) in completion order
    rows, steps = [], []

    def process(k, start):
        pose, valid, info = cp.loc_step(R[k], ang, od[k], float(ts[k]))
        res = (None if pose is None else np.array(pose, float), bool(valid), od[k], ts[k], bool(info.get('stuck')))
        steps.append((ts[k], *(res[0] if res[0] is not None else (np.nan,) * 3), res[1], *od[k], res[4]))
        results.append((res, start + cost))
        return start + cost

    for k in range(k0 + 1, len(ts)):
        if pending is not None and free_at <= ts[k]:
            free_at = process(pending, max(free_at, ts[pending]))
            pending = None
        if free_at <= ts[k]:
            free_at = process(k, ts[k])
        else:
            pending = k
        while results and results[0][1] <= ts[k]:
            done = results.pop(0)[0]
        if done is None or done[0] is None:
            continue
        p = cp.propagate(done[0], done[2], od[k])
        age = ts[k] - done[3]
        rows.append((ts[k], spd[k], *p, done[1] and age <= 0.25, age))
    return np.array(rows, float), np.array(steps, float)


def metrics(rows, steps, ref=None):
    m = {}
    m['valid'] = float(rows[:, 5].mean()) if len(rows) else 0.0
    m['age_ms'] = float(np.median(rows[:, 6]) * 1000)
    m['rate_hz'] = float(len(steps) / max(steps[-1, 0] - steps[0, 0], 1e-3))
    v = steps[:, 4] > 0
    dp = np.hypot(np.diff(steps[:, 1]), np.diff(steps[:, 2]))
    do = np.hypot(np.diff(steps[:, 5]), np.diff(steps[:, 6]))
    both = v[1:] & v[:-1]
    m['jumps'] = int(((dp - do) > 0.4)[both].sum())
    m['stuck'] = int(steps[:, 8].sum())
    # lag over 0.5 s windows at speed (odom speed from the policy rows)
    t, x, y = steps[:, 0], steps[:, 1], steps[:, 2]
    ox, oy = steps[:, 5], steps[:, 6]
    sp = np.interp(t, rows[:, 0], rows[:, 1])
    ratios = []
    j = 0
    for i in range(len(t)):
        while j < len(t) and t[j] < t[i] + 0.5:
            j += 1
        if j >= len(t):
            break
        if sp[i] > 5.0 and v[i] and v[j - 1]:
            path = np.sum(np.hypot(np.diff(ox[i:j]), np.diff(oy[i:j])))
            if path > 1.0:
                ratios.append(np.hypot(x[j - 1] - x[i], y[j - 1] - y[i]) / path)
    m['lag_p10'] = float(np.percentile(ratios, 10)) if ratios else float('nan')
    m['lag_p50'] = float(np.percentile(ratios, 50)) if ratios else float('nan')
    if ref is not None:
        rx = np.interp(rows[:, 0], ref[:, 0], ref[:, 2])
        ry = np.interp(rows[:, 0], ref[:, 0], ref[:, 3])
        rv = np.interp(rows[:, 0], ref[:, 0], ref[:, 5]) > 0.99
        e = np.hypot(rows[:, 2] - rx, rows[:, 3] - ry)[rv & (rows[:, 5] > 0)]
        m['ref_p50_cm'] = float(np.median(e) * 100) if len(e) else float('nan')
        m['ref_p95_cm'] = float(np.percentile(e, 95) * 100) if len(e) else float('nan')
        m['ref_gt1m'] = float(np.mean(e > 1.0)) if len(e) else float('nan')
    return m


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('logs', nargs='+')
    ap.add_argument('--variants', nargs='+', default=['base', 'p600', 'p400'])
    ap.add_argument('--t0', type=float, default=-np.inf)
    ap.add_argument('--t1', type=float, default=np.inf)
    ap.add_argument('--seeds', type=int, nargs='+', default=[0], help='particle-filter seeds; metrics averaged')
    ap.add_argument('--out', default=None, help='write the reference / variant tracks and metrics here (npz / json)')
    a = ap.parse_args()
    out = {}
    for log in a.logs:
        name = os.path.basename(log.rstrip('/'))
        ref_path = os.path.join(a.out, f'{name}_ref.npy') if a.out else None
        if ref_path and os.path.exists(ref_path):
            ref = np.load(ref_path)
        else:
            ref, _ = run(log, 'ref', VARIANTS['ref'], a.t0, a.t1, every_scan=True)
            if ref_path:
                os.makedirs(a.out, exist_ok=True)
                np.save(ref_path, ref)
        for vn in a.variants:
            ms = []
            for sd in a.seeds:
                rows, steps = run(log, vn, dict(VARIANTS[vn], seed=sd), a.t0, a.t1)
                ms.append(metrics(rows, steps, ref))
            m = {k: float(np.nanmean([x[k] for x in ms])) for k in ms[0]}
            m['jumps'], m['stuck'] = int(round(m['jumps'])), int(round(m['stuck']))
            out[f'{name}/{vn}'] = m
            print(f'{name:22s} {vn:12s} valid {m["valid"]*100:5.1f}%  rate {m["rate_hz"]:4.1f} Hz  age {m["age_ms"]:3.0f} ms  '
                  f'jumps {m["jumps"]:3d}  stuck {m["stuck"]:3d}  lag p10/p50 {m["lag_p10"]:.2f}/{m["lag_p50"]:.2f}  '
                  f'ref err p50 {m.get("ref_p50_cm", float("nan")):5.1f} cm p95 {m.get("ref_p95_cm", float("nan")):6.1f} cm '
                  f'>1 m {m.get("ref_gt1m", float("nan"))*100:4.1f}%', flush=True)
    if a.out:
        with open(os.path.join(a.out, 'metrics.json'), 'w') as f:
            json.dump(out, f, indent=1)


if __name__ == '__main__':
    main()
