#!/usr/bin/env python3
'''TUM side (raceopt venv): REF.csv [x,y,w_r,w_l] -> race line csv with TUM's prep_track + optimizer.
    tumside.py REF.csv OUT.csv --type mincurv_iqp|mincurv|shortest_path --w_veh W --curvlim K
'''
import argparse
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.expanduser('~/projects/raceline_ext/global_racetrajectory_optimization'))
sys.path.insert(0, os.path.expanduser('~/projects/raceline_ext/bench'))
import trajectory_planning_helpers as tph  # noqa: E402
import helper_funcs_glob  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('ref')
ap.add_argument('out')
ap.add_argument('--type', default='mincurv_iqp')
ap.add_argument('--w_veh', type=float, required=True, help='width_opt: track shrunk by w_veh/2 each side')
ap.add_argument('--curvlim', type=float, default=1.51)
ap.add_argument('--step_reg', type=float, default=0.3)
ap.add_argument('--s_reg', type=float, default=10)
a = ap.parse_args()

t0 = time.time()
ref = np.loadtxt(a.ref, delimiter=',')
reftrack_interp = tph.spline_approximation.spline_approximation(track=ref, k_reg=3, s_reg=a.s_reg, stepsize_prep=0.1,
                                                                 stepsize_reg=a.step_reg, debug=False)
cl = np.vstack((reftrack_interp[:, :2], reftrack_interp[0, :2]))
cx, cy, A, normvec = tph.calc_splines.calc_splines(path=cl)


def seg_cross(p1, p2, q1, q2):
    d = lambda a, b, c: (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    return d(p1, p2, q1) * d(p1, p2, q2) < 0 and d(q1, q2, p1) * d(q1, q2, p2) < 0


# TUM needs non-crossing normals within its +-10 point horizon (tight F1TENTH hairpins violate this with the real
# corridor widths): shrink widths where normal segments cross (only shrinks the allowed corridor = conservative)
n = len(reftrack_interp)
shrunk = 0
for it in range(60):
    b1 = reftrack_interp[:, :2] + normvec * reftrack_interp[:, 2:3]
    b2 = reftrack_interp[:, :2] - normvec * reftrack_interp[:, 3:4]
    bad = set()
    for i in range(n):
        for k in range(1, 11):
            j = (i + k) % n
            if seg_cross(b1[i], b2[i], b1[j], b2[j]):
                bad.update((i, j))
    if not bad:
        break
    idx = np.array(sorted(bad))
    reftrack_interp[idx, 2:4] *= 0.9
    shrunk = len(idx)
if tph.check_normals_crossing.check_normals_crossing(track=reftrack_interp, normvec_normalized=normvec, horizon=10):
    raise SystemExit('normals still cross')
if a.type == 'mincurv_iqp':
    import my_iqp
    alpha, reftrack_interp, normvec = my_iqp.iqp_handler(
        reftrack=reftrack_interp, normvectors=normvec, A=A, kappa_bound=a.curvlim, w_veh=a.w_veh,
        print_debug=False, plot_debug=False, stepsize_interp=a.step_reg, iters_min=3, curv_error_allowed=0.01)
elif a.type == 'mincurv':
    alpha = tph.opt_min_curv.opt_min_curv(reftrack=reftrack_interp, normvectors=normvec, A=A,
                                          kappa_bound=a.curvlim, w_veh=a.w_veh, print_debug=False,
                                          plot_debug=False)[0]
elif a.type == 'shortest_path':
    alpha = tph.opt_shortest_path.opt_shortest_path(reftrack=reftrack_interp, normvectors=normvec, w_veh=a.w_veh,
                                                    print_debug=False)
else:
    raise SystemExit('type')
line = tph.create_raceline.create_raceline(refline=reftrack_interp[:, :2], normvectors=normvec, alpha=alpha,
                                           stepsize_interp=0.1)[0]
np.savetxt(a.out, line, delimiter=',', fmt='%.4f')
print(f'{time.time() - t0:.2f}')
