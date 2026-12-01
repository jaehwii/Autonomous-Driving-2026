#!/usr/bin/env python3
'''
Closed-loop comparison of race lines on the same maps (12/01): every candidate .npz is the source track with only
its `raceline` replaced (tools/mintime_raceline.py, Codex candidates, ...). The env builds the expert's speed
table and the policy's preview from that line, so this measures what the line does for both drivers.

    python3 tools/eval_raceline_1201.py --set NAME=dir_or_npz ... [--models expert ppo_s2r/2570] [--seeds 3]
           [--caps 8 5] [--modes eval worst] [--out report.json]

A set maps track file names to candidate files: a directory (matched by file name) or one .npz (one track).
The first set is the reference. Expert settings come from configs/task/f1tenth_preview_1126.yaml (the PPO25
config: speed table a_lat 6.0 = 0.8155 x mu 0.75 g, accel 2.9, brake 3.7, v_max 8), same as the policy.
'''
import argparse
import glob
import json
import multiprocessing as mp
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, 'src/f1tenth')
os.environ.setdefault('F1_TASK_CONFIG', 'configs/task/f1tenth_preview_1126.yaml')


def run(job):
    os.chdir(SRC)
    sys.path.insert(0, SRC)
    import compare_models as CM
    setname, track, path, model, cap, mode, k = job
    r = CM.run((model, path, cap, 'center', mode, 2, setname, k))
    return dict(set=setname, track=track, model=model, cap=cap, mode=mode, seed=k, ok=bool(r['ok']), t=float(r['t']),
                v=float(r['v']))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--set', action='append', required=True, help='NAME=dir or NAME=file.npz (first = reference)')
    ap.add_argument('--models', nargs='+', default=['expert', 'ppo_s2r/2570'])
    ap.add_argument('--seeds', type=int, default=3)
    ap.add_argument('--caps', nargs='+', type=float, default=[8.0, 5.0])
    ap.add_argument('--modes', nargs='+', default=['eval', 'worst'])
    ap.add_argument('--workers', type=int, default=12)
    ap.add_argument('--out', default=None)
    a = ap.parse_args()
    sets = []
    for s in a.set:
        name, p = s.split('=', 1)
        p = os.path.abspath(p)
        files = {os.path.basename(f): f for f in (sorted(glob.glob(os.path.join(p, '*.npz'))) if os.path.isdir(p) else [p])}
        sets.append((name, files))
    tracks = sorted(set.intersection(*[set(f) for _, f in sets]))
    if not tracks:
        raise SystemExit('no track file name common to all sets')
    jobs = [(n, t, f[t], m, c, mo, k) for n, f in sets for t in tracks for m in a.models for c in a.caps
            for mo in a.modes for k in range(a.seeds)]
    print(f'{len(jobs)} runs: {len(sets)} sets x {len(tracks)} tracks x {a.models} x caps {a.caps} x {a.modes} x {a.seeds} seeds',
          flush=True)
    with mp.get_context('spawn').Pool(a.workers) as pool:
        res = pool.map(run, jobs, chunksize=1)
    ref = sets[0][0]
    key = lambda r: (r['track'], r['model'], r['cap'], r['mode'], r['seed'])
    refd = {key(r): r for r in res if r['set'] == ref}
    rows = []
    for m in a.models:
        for mo in a.modes:
            for c in a.caps:
                for name, _ in sets:
                    rr = [r for r in res if r['set'] == name and r['model'] == m and r['mode'] == mo and r['cap'] == c]
                    both = [(r, refd[key(r)]) for r in rr if r['ok'] and refd[key(r)]['ok']]
                    dt = [(r['t'] - q['t']) / q['t'] * 100 for r, q in both]
                    rows.append(dict(model=m, mode=mo, cap=c, set=name, ok=sum(r['ok'] for r in rr), n=len(rr),
                                     t_mean=float(np.mean([r['t'] for r in rr if r['ok']])) if any(r['ok'] for r in rr) else None,
                                     dt_pct=float(np.mean(dt)) if dt else None, paired=len(both)))
    print('\n| driver | physics | cap | line | finished | 2-lap time (mean) | vs reference, paired |')
    print('|---|---|---|---|---|---|---|')
    for r in rows:
        t = f"{r['t_mean']:.2f} s" if r['t_mean'] else '-'
        d = 'reference' if r['set'] == ref else (f"{r['dt_pct']:+.1f} % ({r['paired']})" if r['dt_pct'] is not None else '-')
        print(f"| {r['model']} | {r['mode']} | {r['cap']:g} | {r['set']} | {r['ok']}/{r['n']} | {t} | {d} |")
    if a.out:
        json.dump(dict(sets={n: f for n, f in sets}, tracks=tracks, rows=rows, runs=res), open(a.out, 'w'), indent=1)
    # per-track (expert, eval, highest cap)
    print('\nper track (expert / first model, eval physics, cap %g, mean 2-lap s):' % max(a.caps))
    for t in tracks:
        cells = []
        for name, _ in sets:
            rr = [r for r in res if r['set'] == name and r['track'] == t and r['model'] == a.models[0] and r['mode'] == 'eval'
                  and r['cap'] == max(a.caps)]
            ok = [r['t'] for r in rr if r['ok']]
            cells.append(f"{name} {np.mean(ok):.2f} ({len(ok)}/{len(rr)})" if ok else f"{name} - (0/{len(rr)})")
        print(f'  {t[:38]:38s} ' + ' | '.join(cells))


if __name__ == '__main__':
    main()
