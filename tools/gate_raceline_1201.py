#!/usr/bin/env python3
'''
Per-track adoption gate for new race lines (12/01): the expert drives the stored and the new line of every track
(cap 8, eval + worst physics, 1 seed, 2 laps). The new line is kept only if it finishes every run the stored line
finishes and is not slower (paired mean 2-lap time <= stored + 0.5 %); otherwise the stored line is copied back.

    python3 tools/gate_raceline_1201.py --new_root src/f1tenth/installation_1201 --old_root src/f1tenth/installation \
        [--workers 24] [--apply] [--out gate.json]
'''
import argparse
import glob
import json
import multiprocessing as mp
import os
import shutil
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, 'src/f1tenth')
os.environ.setdefault('F1_TASK_CONFIG', 'configs/task/f1tenth_preview_1201.yaml')
FAMS = ('maps_gen', 'maps_open_train', 'maps_open_test/big', 'maps_short', 'maps_hall', 'maps_real')


def run(job):
    os.chdir(SRC)
    sys.path.insert(0, SRC)
    import compare_models as CM
    which, rel, path, mode = job
    r = CM.run(('expert', path, 8.0, 'center', mode, 2, which, 0))
    return dict(which=which, rel=rel, mode=mode, ok=bool(r['ok']), t=float(r['t']))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--new_root', required=True)
    ap.add_argument('--old_root', required=True)
    ap.add_argument('--workers', type=int, default=24)
    ap.add_argument('--apply', action='store_true', help='copy the stored line back where the new one fails the gate')
    ap.add_argument('--out', default=None)
    a = ap.parse_args()
    new_root, old_root = os.path.abspath(a.new_root), os.path.abspath(a.old_root)
    rels = sorted(os.path.relpath(p, new_root) for f in FAMS for p in glob.glob(os.path.join(new_root, f, '*.npz')))
    jobs = [(w, r, os.path.join(root, r), m) for r in rels for w, root in (('stored', old_root), ('new', new_root))
            for m in ('eval', 'worst')]
    print(f'{len(rels)} tracks, {len(jobs)} expert runs', flush=True)
    with mp.get_context('spawn').Pool(a.workers) as pool:
        res = pool.map(run, sorted(jobs, key=lambda j: -os.path.getsize(j[2])), chunksize=1)
    by = {(r['which'], r['rel'], r['mode']): r for r in res}
    keep, revert, rows = [], [], []
    for rel in rels:
        okn = all(by[('new', rel, m)]['ok'] or not by[('stored', rel, m)]['ok'] for m in ('eval', 'worst'))
        both = [m for m in ('eval', 'worst') if by[('new', rel, m)]['ok'] and by[('stored', rel, m)]['ok']]
        dt = float(np.mean([(by[('new', rel, m)]['t'] / by[('stored', rel, m)]['t'] - 1) * 100 for m in both])) if both else 0.0
        good = okn and dt <= 0.5
        rows.append(dict(rel=rel, keep_new=good, dt_pct=dt, **{f'{w}_{m}_ok': by[(w, rel, m)]['ok'] for w in ('stored', 'new') for m in ('eval', 'worst')}))
        (keep if good else revert).append(rel)
    fam = lambda r: os.path.dirname(r)
    for f in FAMS:
        rr = [r for r in rows if fam(r['rel']) == f]
        if rr:
            k = [r for r in rr if r['keep_new']]
            print(f'{f:22s} {len(rr):3d} tracks: new kept {len(k):3d} (mean {np.mean([r["dt_pct"] for r in k]) if k else 0:+.1f} %), '
                  f'stored back {len(rr) - len(k):3d}')
    for w in ('stored', 'new'):
        for m in ('eval', 'worst'):
            print(f'  expert {w:6s} {m:5s}: {sum(by[(w, r, m)]["ok"] for r in rels)}/{len(rels)} finished')
    if a.apply:
        for rel in revert:
            shutil.copy(os.path.join(old_root, rel), os.path.join(new_root, rel))
        print(f'[apply] stored line copied back on {len(revert)} tracks')
    if a.out:
        json.dump(dict(rows=rows, runs=res), open(a.out, 'w'), indent=1)


if __name__ == '__main__':
    main()
