'''Expert closed loop on track sets (12/03 gate): every track under each root, cap 8, 2 laps, centre start,
physics eval + worst, seeds 0..S-1, task config f1tenth_preview_1203.yaml (12/02 car sim + friction-ellipse speeds).

    ~/venv/f1tenth/bin/python eval1203.py --root stored=DIR --root mlts=DIR [--rels list.txt] [--seeds 1] --out res.json
Results are appended per run to res.json.part (a restart skips runs already done).
'''
import argparse
import glob
import json
import multiprocessing as mp
import os
import sys

SRC = os.path.expanduser('~/projects/raceline_ext/wt1201/src/f1tenth')
os.environ['F1_TASK_CONFIG'] = os.environ.get('GATE_CONFIG', 'configs/task/f1tenth_preview_1203.yaml')
START = os.environ.get('GATE_START', 'center')
FAMS = ('maps_gen', 'maps_open_train', 'maps_open_test/big', 'maps_short', 'maps_hall', 'maps_real',
        'maps_real/Qualify1202_variants', 'maps_style_1203/q1202/train', 'maps_style_1203/q1202/eval',
        'maps_style_1203/qual/train', 'maps_style_1203/qual/eval', 'maps_style_1203/c2025/train',
        'maps_style_1203/c2025/eval')


def run(job):
    os.chdir(SRC)
    sys.path.insert(0, SRC)
    import compare_models as CM
    which, rel, path, mode, seed = job
    try:
        r = CM.run(('expert', path, 8.0, START, mode, 2, which, seed))
        return dict(which=which, rel=rel, mode=mode, seed=seed, ok=bool(r['ok']), t=float(r['t']))
    except Exception as e:
        return dict(which=which, rel=rel, mode=mode, seed=seed, ok=False, t=0.0, error=repr(e))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--root', action='append', required=True, help='name=dir')
    ap.add_argument('--rels', default=None, help='file with relative track paths (default: all FAMS under the first root)')
    ap.add_argument('--seeds', type=int, default=1)
    ap.add_argument('--first_seed', type=int, default=0)
    ap.add_argument('--modes', default='eval,worst')
    ap.add_argument('--workers', type=int, default=14)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    roots = dict(r.split('=', 1) for r in a.root)
    roots = {k: os.path.abspath(os.path.expanduser(v)) for k, v in roots.items()}
    first = next(iter(roots.values()))
    if a.rels:
        rels = [l.strip() for l in open(a.rels) if l.strip()]
    else:
        rels = sorted(os.path.relpath(p, first) for f in FAMS for p in glob.glob(os.path.join(first, f, '*.npz')))
    part = a.out + '.part'
    done = {}
    if os.path.exists(part):
        for l in open(part):
            r = json.loads(l)
            done[(r['which'], r['rel'], r['mode'], r['seed'])] = r
    jobs = [(w, r, os.path.join(root, r), m, s) for r in rels for w, root in roots.items()
            for m in a.modes.split(',') for s in range(a.first_seed, a.first_seed + a.seeds)
            if (w, r, m, s) not in done and os.path.exists(os.path.join(root, r))]
    print(f'{len(rels)} tracks, {len(jobs)} runs to do ({len(done)} done before)', flush=True)
    res = list(done.values())
    with open(part, 'a') as fp, mp.get_context('spawn').Pool(a.workers) as pool:
        for i, r in enumerate(pool.imap_unordered(run, sorted(jobs, key=lambda j: -os.path.getsize(j[2])), chunksize=1)):
            fp.write(json.dumps(r) + '\n')
            fp.flush()
            res.append(r)
            if (i + 1) % 200 == 0:
                print(f'  {i + 1}/{len(jobs)}', flush=True)
    json.dump(dict(roots=roots, rels=rels, runs=res), open(a.out, 'w'))
    for w in roots:
        for m in a.modes.split(','):
            rr = [r for r in res if r['which'] == w and r['mode'] == m]
            print(f'  {w:8s} {m:5s}: {sum(r["ok"] for r in rr)}/{len(rr)} finished', flush=True)


if __name__ == '__main__':
    main()
