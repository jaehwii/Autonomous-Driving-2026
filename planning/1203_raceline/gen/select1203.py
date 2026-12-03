'''Per-track line choice (12/03): MLTS first, then conservative MLTS, then TU Wien, then the stored (12/01) line.
A candidate is ranked by expert finishes (eval, then worst) over the seeds; ties go to the earlier one in that order,
except that the stored line beats MLTS on a tie when it is > 0.5 % faster (paired, runs both finish) like the 12/01 gate.

    python3 select1203.py res.json [res2.json ...] [--apply DEST_ROOT] [--out choice.json]
'''
import argparse
import collections
import json
import os
import shutil

import numpy as np

ORDER = ('mlts', 'mlts_c', 'mlts_cc', 'wien', 'stored')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('results', nargs='+')
    ap.add_argument('--apply', default=None, help='copy the chosen file over DEST_ROOT/<rel>')
    ap.add_argument('--out', default=None)
    ap.add_argument('--no_time_rule', action='store_true', help='equal finishes: always the MLTS-family line (no 0.5 %% rule)')
    ap.add_argument('--fallback_list', default=None, help='write tracks where MLTS is not chosen / not clean here')
    a = ap.parse_args()
    roots, runs = {}, {}
    for f in a.results:
        d = json.load(open(f))
        roots.update(d['roots'])
        for r in d['runs']:
            runs[(r['which'], r['rel'], r['mode'], r['seed'])] = r
    by = collections.defaultdict(lambda: collections.defaultdict(list))
    for (w, rel, m, s), r in runs.items():
        by[rel][w].append(r)
    rows = []
    for rel in sorted(by):
        cand = {}
        for w in ORDER:
            rr = by[rel].get(w)
            if rr:
                cand[w] = dict(eval=sum(r['ok'] for r in rr if r['mode'] == 'eval'),
                               worst=sum(r['ok'] for r in rr if r['mode'] == 'worst'),
                               n=sum(r['mode'] == 'eval' for r in rr),
                               t={(r['mode'], r['seed']): r['t'] for r in rr if r['ok']})
        score = lambda w: (cand[w]['eval'], cand[w]['worst'])
        best = max(cand, key=lambda w: (score(w), -ORDER.index(w)))
        dt = None
        if 'mlts' in cand and 'stored' in cand:
            both = set(cand['mlts']['t']) & set(cand['stored']['t'])
            if both:
                dt = float(np.mean([cand['mlts']['t'][k] / cand['stored']['t'][k] - 1 for k in both]) * 100)
            if not a.no_time_rule and best == 'mlts' and score('stored') == score('mlts') and dt is not None and dt > 0.5:
                best = 'stored'
        clean = 'mlts' in cand and cand['mlts']['eval'] == cand['mlts']['n'] and \
            all(score('mlts') >= score(w) for w in cand)
        rows.append(dict(rel=rel, choice=best, mlts_vs_stored_pct=dt, mlts_clean=clean,
                         **{f'{w}_{m}': cand[w][m] for w in cand for m in ('eval', 'worst')}))
    fam = lambda r: os.path.dirname(r)
    print(f'{"family":34s} {"n":>4s} ' + ' '.join(f'{w:>7s}' for w in ORDER) + '   finishes eval/worst (chosen | stored)')
    for f in sorted({fam(r['rel']) for r in rows}):
        rr = [r for r in rows if fam(r['rel']) == f]
        cnt = collections.Counter(r['choice'] for r in rr)
        ce = sum(r[f"{r['choice']}_eval"] for r in rr); cw = sum(r[f"{r['choice']}_worst"] for r in rr)
        se = sum(r.get('stored_eval', 0) for r in rr); sw = sum(r.get('stored_worst', 0) for r in rr)
        print(f'{f:34s} {len(rr):4d} ' + ' '.join(f'{cnt.get(w, 0):7d}' for w in ORDER) + f'   {ce}/{cw} | {se}/{sw}')
    cnt = collections.Counter(r['choice'] for r in rows)
    print('total', len(rows), dict(cnt))
    dts = [r['mlts_vs_stored_pct'] for r in rows if r['choice'] == 'mlts' and r['mlts_vs_stored_pct'] is not None]
    if dts:
        print(f'MLTS chosen: mean {np.mean(dts):+.2f} % 2-lap time vs stored (median {np.median(dts):+.2f} %)')
    if a.fallback_list:
        with open(a.fallback_list, 'w') as fp:
            fp.writelines(r['rel'] + '\n' for r in rows if not r['mlts_clean'])
    if a.apply:
        dest = os.path.abspath(os.path.expanduser(a.apply))
        n = 0
        for r in rows:
            src = os.path.join(roots[r['choice']], r['rel'])
            dst = os.path.join(dest, r['rel'])
            if os.path.abspath(src) != os.path.abspath(dst):
                shutil.copy(src, dst)
                n += 1
        print(f'[apply] {n} files copied into {dest}')
    if a.out:
        json.dump(rows, open(a.out, 'w'), indent=1)


if __name__ == '__main__':
    main()
