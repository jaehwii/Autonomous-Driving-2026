#!/usr/bin/env python3
'''Our side of the TUM comparison (f1tenth venv).
  ref   TRACK.npz CLR OUT.csv      -> TUM reference [x, y, w_tr_right, w_tr_left] from the map (taut + recentred)
  check TRACK.npz CLR LINE.csv OUT.npz -> production checks (speed-table lap, clearance, body, curvature) + npz with
                                          the raceline replaced (for the closed-loop evaluator)
'''
import json
import os
import sys

import numpy as np

A = os.path.expanduser('~/Autonomous-Driving-2026')
sys.path.insert(0, os.path.join(A, 'tools'))
sys.path.insert(0, os.path.join(A, 'src/f1tenth'))
import mintime_raceline as M  # noqa: E402

LIM = dict(M.LIMITS, a_acc=4.0)   # = configs/task/f1tenth_preview_1201.yaml (training speed table)


def ref(track, clr, out):
    from scipy.ndimage import distance_transform_edt
    from utils.raceline import resample_closed
    z = np.load(track)
    res = float(z['resolution'])
    org = np.asarray(z['origin'][:2], float)
    dist = distance_transform_edt(z['occupancy'] > 128) * res
    taut = M.taut_reference(resample_closed(z['centerline'].astype(float), 0.1)[0], dist, org, res, clr)
    c, wl, wr = M.centered_reference(taut, dist, org, res)
    k = int(np.argmin(np.sum((c - z['centerline'][0]) ** 2, 1)))
    c, wl, wr = np.roll(c, -k, 0), np.roll(wl, -k), np.roll(wr, -k)
    np.savetxt(out, np.c_[c, wr, wl], delimiter=',', header='x_m,y_m,w_tr_right_m,w_tr_left_m', fmt='%.4f')


def check(track, clr, line_csv, out):
    z = np.load(track)
    xy = np.loadtxt(line_csv, delimiter=',')[:, :2]
    prob = M.Problem(z, clr, LIM, reference=None)
    r, p = prob.check(xy)
    need = prob.clear_need
    tol = prob.res / 2
    r['feasible'] = bool(r['clearance_m'] >= need - tol and r['body_clearance_m'] >= need - 0.15 - tol
                         and r['max_curv'] <= prob.kmax * 1.05)
    r['clearance_needed'] = need
    d = {k: z[k] for k in z.files}
    d['raceline'] = p.astype(np.float32)
    np.savez_compressed(out, **d)
    print(json.dumps(r))


if __name__ == '__main__':
    if sys.argv[1] == 'ref':
        ref(sys.argv[2], float(sys.argv[3]), sys.argv[4])
    else:
        check(sys.argv[2], float(sys.argv[3]), sys.argv[4], sys.argv[5])
