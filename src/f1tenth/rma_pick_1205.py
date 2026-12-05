#!/usr/bin/env python3
'''12/05 main run: pick the better of two stage-1 runs from their last evaluation (train_log.pkl).
Rule: higher mean success (eval sets) by more than 0.5 point wins; otherwise the lower summed time over the eval sets.
Prints: "<run> <crash cost at the end>"; details to stderr.'''
import pickle, sys
rows = {}
for run in sys.argv[1:]:
    L = pickle.load(open(f'{run}/train_log.pkl', 'rb'))
    ev = [r for r in L if 'score' in r]
    rows[run] = (ev[-1], L[-1]['crash_cost'])
for run, (r, cc) in rows.items():
    t = sum(v[1] for v in r['eval'].values())
    print(f'{run}: {r["total"] / 1e6:.0f} M, mean success {r["score"] * 100:.2f} %, summed time {t:.1f} s, crash cost {cc:.0f} | '
          + ', '.join(f'{k} {v[0] * 100:.1f}% {v[1]:.1f}s' for k, v in r['eval'].items()), file=sys.stderr)
(a, (ra, ca)), (b, (rb, cb)) = list(rows.items())[:2]
if abs(ra['score'] - rb['score']) > 0.005:
    w = a if ra['score'] > rb['score'] else b
else:
    w = a if sum(v[1] for v in ra['eval'].values()) <= sum(v[1] for v in rb['eval'].values()) else b
print(w, rows[w][1])
