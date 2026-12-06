#!/usr/bin/env python3
'''
Particle-filter variants on car logs against the offline reference of tools/pf_gt_reference.py (12/05).
Runs tools/pf_offline_eval.run (the car's timing: Jetson cost per particle, pose moved on by odometry) and reports
besides its metrics:
    badfit        valid poses where < 50 % of the scan lies within 15 cm of a map wall
    err_p50/p95   distance to the reference [m] (valid poses, where a reference exists)
    wrong05/1     share of the time the pose is VALID and > 0.5 / 1.0 m off (what puts the car into a wall)

    python3 tools/pf_eval_gt.py --logs logs/run_1204_2304_extracted ... --variants '{"new": {}, "old": {"inject_odom": 0,
        "confirm_path": 0, "stuck_test": false}}' --seeds 0 1 2 --out /tmp/pfeval --gt-dir logs/pf_gt
'''
import sys, os, json, numpy as np, importlib
WT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(WT, 'tools'))
import pf_offline_eval as E
GT_DIR = os.environ.get('PF_GT_DIR', 'logs/pf_gt')
# Jetson time of one filter step at 1000 particles [ms] (pf_offline_eval: 41 ms, 12/03-12/04 logs). Faster code: scale it
# by the PC time ratio, e.g. PF_JETSON_MS=20.5 for a step that takes half the PC time.
if os.environ.get('PF_JETSON_MS'):
    E.JETSON_MS_PER_PARTICLE = float(os.environ['PF_JETSON_MS']) / 1000.0
from scipy.spatial import cKDTree
import loc_test as LT
_orig_load = LT.load_log
def _load(log, t0, t1, _o=_orig_load):
    R, ts, ang, od = _o(log, t0, t1)
    tau = float(os.environ.get('ODOM_SHIFT', '0'))
    if tau:
        import pandas as pd
        from utils.localizer import wrap
        d = pd.read_csv(f'{log}/driving.csv'); d = d[np.isfinite(d['x']) & np.isfinite(d['y']) & np.isfinite(d['yaw'])]
        yaw = np.unwrap(d['yaw'].values); tq = ts + tau
        od = np.column_stack([np.interp(tq, d['t'], d['x']), np.interp(tq, d['t'], d['y']), wrap(np.interp(tq, d['t'], yaw))])
    return R, ts, ang, od
LT.load_log = _load
E.LT.load_log = _load

def fit_metrics(log, rows, every=4):
    R, ts, ang, od = LT.load_log(log, rows[0, 0] - 0.01, rows[-1, 0] + 0.01)
    from utils.localizer import read_map, transform
    pts, _, _ = read_map(E.MAP)
    tree = fit_metrics.tree if hasattr(fit_metrics, 'tree') else cKDTree(pts)
    fit_metrics.tree = tree
    idx = np.searchsorted(ts, rows[::every, 0])
    out = []
    for j, k in zip(range(0, len(rows), every), idx):
        if k >= len(ts) or rows[j, 5] <= 0:
            out.append(np.nan); continue
        r = R[k]; ok = np.isfinite(r) & (r > 0.1) & (r < 8.0)
        x, y = 0.13 + r[ok] * np.cos(ang[ok]), r[ok] * np.sin(ang[ok])
        p = rows[j, 2:5]
        d, _ = tree.query(transform(np.column_stack([x, y]), p), distance_upper_bound=0.15)
        out.append(np.isfinite(d).mean() if len(d) else np.nan)
    return np.array(out), rows[::every]

def evaluate(log, ov, seed, t0=-np.inf, t1=np.inf, every_scan=False):
    rows, steps = E.run(log, 'v', dict(ov, seed=seed), t0, t1, every_scan=every_scan or os.environ.get('EVERY') == '1')
    m = E.metrics(rows, steps, None)
    fit, rr = fit_metrics(log, rows)
    v = rr[:, 5] > 0
    f = fit[v]
    m['fit_p50'] = float(np.nanmedian(f))
    m['badfit'] = float(np.nanmean(f < 0.5))          # valid but the scan does not fit the map: wrong pose
    m['badfit_fast'] = float(np.nanmean(f[rr[v, 1] > 4] < 0.5)) if (rr[v, 1] > 4).any() else np.nan
    r = os.path.basename(log)[9:13]
    gp = f'{GT_DIR}/{os.path.basename(log)[4:13]}_b.npy'
    if not os.path.exists(gp):
        gp = f'{GT_DIR}/{r}_b.npy'
    if os.path.exists(gp):
        g = np.load(gp)
        k = np.clip(np.searchsorted(g[:, 0], rows[:, 0]), 0, len(g) - 1)
        use = (g[k, 4] > 0) & (np.abs(g[k, 0] - rows[:, 0]) < 0.03)
        e = np.hypot(rows[:, 2] - g[k, 1], rows[:, 3] - g[k, 2])
        v = rows[:, 5] > 0
        m['err_p50'] = float(np.median(e[use & v])); m['err_p95'] = float(np.percentile(e[use & v], 95))
        m['wrong05'] = float(np.mean((e > 0.5) & v)[()] if False else np.mean(((e > 0.5) & v)[use]))   # valid AND > 0.5 m off
        m['wrong1'] = float(np.mean(((e > 1.0) & v)[use]))
        fast = use & (rows[:, 1] > 4)
        m['wrong05_fast'] = float(np.mean(((e > 0.5) & v)[fast])) if fast.any() else np.nan
    return m, rows

if __name__ == '__main__':
    import argparse, multiprocessing as mp
    ap = argparse.ArgumentParser()
    ap.add_argument('--logs', nargs='+'); ap.add_argument('--variants', required=True)  # json dict name->overrides
    ap.add_argument('--seeds', type=int, nargs='+', default=[0, 1, 2]); ap.add_argument('--procs', type=int, default=8)
    ap.add_argument('--out', required=True)
    ap.add_argument('--gt-dir', default=None)
    a = ap.parse_args()
    if a.gt_dir:
        GT_DIR = a.gt_dir
    V = json.loads(open(a.variants).read()) if os.path.exists(a.variants) else json.loads(a.variants)
    jobs = [(l, vn, s) for vn in V for l in a.logs for s in a.seeds]
    def job(j):
        l, vn, s = j
        m, rows = evaluate(l, V[vn], s)
        np.save(os.path.join(a.out, f'{os.path.basename(l)[4:13]}_{vn}_{s}.npy'), rows)
        return (l, vn, s, m)
    os.makedirs(a.out, exist_ok=True)
    with mp.Pool(a.procs) as pool:
        res = pool.map(job, jobs, chunksize=1)
    json.dump([(os.path.basename(l), vn, s, m) for l, vn, s, m in res], open(os.path.join(a.out, 'res.json'), 'w'), indent=0)
    keys = ['valid', 'jumps', 'stuck', 'lag_p10', 'badfit', 'err_p50', 'err_p95', 'wrong05', 'wrong1', 'wrong05_fast']
    for vn in V:
        print(f'== {vn}')
        for l in a.logs:
            ms = [m for L, v, s, m in res if L == l and v == vn]
            print(f'  {os.path.basename(l)[4:13]} ' + ' '.join(f'{k} {np.nanmean([x.get(k,np.nan) for x in ms]):.3f}' for k in keys))
        ms = [m for L, v, s, m in res if v == vn]
        print('  ALL       ' + ' '.join(f'{k} {np.nanmean([x.get(k,np.nan) for x in ms]):.3f}' for k in keys), flush=True)
