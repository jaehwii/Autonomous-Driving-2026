#!/usr/bin/env python3
'''MLTS-point-mass (GiacomoCorradini) on our maps (py3.11 venv ~/venv/raceopt311).
    mlts_side.py REF.csv OUT.csv --clr C [--ggv ellipse|box] [--step 0.1]
REF.csv: [x, y, w_right, w_left] (bench/ourside.py ref). Point mass, G-G-V = our speed table limits
(a_lat 6.0, a_acc 4.0, a_brake 3.7, v_max 8); 'ellipse' couples ax / ay (friction ellipse), 'box' = independent
limits like our speed table.
'''
import argparse
import time

import numpy as np
import pandas as pd
from scipy.interpolate import splprep, splev

from mlts_point_mass import MLTS

ap = argparse.ArgumentParser()
ap.add_argument('ref')
ap.add_argument('out')
ap.add_argument('--clr', type=float, required=True)
ap.add_argument('--ggv', default='ellipse')
ap.add_argument('--step', type=float, default=0.1)
ap.add_argument('--smooth', type=float, default=0.02, help='spline smoothing per point [m^2]')
ap.add_argument('--a_lat', type=float, default=6.0)
ap.add_argument('--a_acc', type=float, default=4.0)
ap.add_argument('--a_brake', type=float, default=3.7)
ap.add_argument('--v_max', type=float, default=8.0)
ap.add_argument('--kmax', type=float, default=1.45, help='path curvature limit (lock 1.51 at 0.95 share; margin for the 0.5 m check)')
ap.add_argument('--margin', type=float, default=0.0)
ap.add_argument('--track', default=None, help='npz: check the true wall distance and re-solve')
ap.add_argument('--rounds', type=int, default=5)
a = ap.parse_args()
t0 = time.time()

r = np.loadtxt(a.ref, delimiter=',')
xy, wr, wl = r[:, :2], r[:, 2], r[:, 3]
# smooth periodic reference (curvilinear coordinates need a smooth mid line)
tck, u = splprep([np.r_[xy[:, 0], xy[0, 0]], np.r_[xy[:, 1], xy[0, 1]]], s=a.smooth * len(xy), per=True)
uu = np.linspace(0, 1, 4000, endpoint=False)
p = np.stack(splev(uu, tck), 1)
seg = np.linalg.norm(np.diff(np.vstack([p, p[:1]]), axis=0), axis=1)
L = seg.sum()
s_dense = np.r_[0, np.cumsum(seg)[:-1]]
n = int(round(L / 0.05))
s = np.linspace(0, L, n, endpoint=False)
uu2 = np.interp(s, s_dense, uu)
p = np.stack(splev(uu2, tck), 1)
d1 = np.stack(splev(uu2, tck, der=1), 1)
d2 = np.stack(splev(uu2, tck, der=2), 1)
theta = np.unwrap(np.arctan2(d1[:, 1], d1[:, 0]))
kappa = (d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]) / np.linalg.norm(d1, axis=1) ** 3
# widths: from the original reference, measured on our smoothed line's normals = nearest ref point (+ its offset)
from scipy.spatial import cKDTree  # noqa: E402
_, j = cKDTree(xy).query(p)
nrm = np.stack([-np.sin(theta), np.cos(theta)], 1)
off = np.sum((p - xy[j]) * nrm, 1)                      # smoothed point left of the ref point by off
WL = np.maximum(wl[j] - off, 0.05)
WR = np.maximum(wr[j] + off, 0.05)
# curvilinear singularity: n must stay below 1 / kappa on the inside
WL = np.where(kappa > 0, np.minimum(WL, 0.9 / np.maximum(kappa, 1e-6)), WL)
WR = np.where(kappa < 0, np.minimum(WR, 0.9 / np.maximum(-kappa, 1e-6)), WR)
# corridor = walls minus clearance (vehHalfWidth = clr); keep at least 2 cm of room
half = a.clr
lim_ok = WL + WR - 2 * half
print(f'L {L:.2f} m, narrowest usable width {lim_ok.min():.2f} m')
# closed: repeat first point at s = L
df = pd.DataFrame(dict(abscissa=np.r_[s, L], curvature=np.r_[kappa, kappa[0]],
                       dir_mid_line=np.r_[theta, theta[0] + (theta[-1] - theta[0] + (theta[1] - theta[0])) * 0 + 2 * np.pi * np.round((theta[-1] - theta[0]) / (2 * np.pi))],
                       x_mid_line=np.r_[p[:, 0], p[0, 0]], y_mid_line=np.r_[p[:, 1], p[0, 1]],
                       width_no_kerbs_L=np.r_[WL, WL[0]], width_no_kerbs_R=np.r_[WR, WR[0]]))
# G-G-V samples
V = np.linspace(0.0, a.v_max + 0.5, 6)
ang = np.linspace(-np.pi / 2, np.pi / 2, 37)
rows = []
for v in V:
    for t in ang:
        ay = a.a_lat * np.cos(t)
        if a.ggv == 'ellipse':
            ax = (a.a_acc if t > 0 else a.a_brake) * np.sin(t)
        else:   # box: full ax at any ay (our speed table's independent limits), rounded corners
            c, sn = np.cos(t), np.sin(t)
            k = 8
            rr = (np.abs(c) ** k + np.abs(sn) ** k) ** (-1 / k)
            ay = a.a_lat * c * rr
            ax = (a.a_acc if t > 0 else a.a_brake) * sn * rr
        rows.append((v, ax, ay))
ggv = pd.DataFrame(rows, columns=['V', 'ax', 'ay'])
veh = dict(W_total=2 * (half + a.margin), v_max=a.v_max, v_min=0.5, tau_ax=0.03, tau_ay=0.03, kappa_max=a.kmax)

# true wall distance (the normal band only approximates the corridor): shrink the band where the line comes
# closer than clr to a wall and solve again
dist = None
if a.track:
    from scipy.ndimage import distance_transform_edt
    z = np.load(a.track)
    res = float(z['resolution'])
    org = np.asarray(z['origin'][:2], float)
    dist = distance_transform_edt(z['occupancy'] > 128) * res
    Hh, Ww = dist.shape


def wall_d(q):
    ij = np.floor((q - org) / res).astype(int)
    ij[:, 0] = np.clip(ij[:, 0], 0, Ww - 1)
    ij[:, 1] = np.clip(ij[:, 1], 0, Hh - 1)
    return dist[ij[:, 1], ij[:, 0]]


for rnd in range(a.rounds):
    m = MLTS(df, veh, ggv)
    sol = m.solution(x0=[0, 0, 3.0, 0, 0], mesh=a.step,
                     ipopt_options={'ipopt.max_iter': 3000, 'ipopt.print_level': 0, 'print_time': 0})
    line = np.c_[sol['x_trj'], sol['y_trj']][:-1]
    msg = f"round {rnd}: {sol['status']} lap {sol['time'][-1]:.3f} s"
    if dist is None or not sol['success']:
        print(msg)
        break
    dd = wall_d(line)
    short = a.clr - dd
    print(msg + f", min wall distance {dd.min():.3f}")
    if short.max() <= 0.005:
        break
    # shrink the side the line is on, within +-0.4 m of each violation
    s_l, n_l = np.asarray(sol['abscissa'])[:-1], np.asarray(sol['n'])[:-1]
    for k in np.where(short > 0.005)[0]:
        sel = np.abs(((df['abscissa'].to_numpy() - s_l[k]) + L / 2) % L - L / 2) < 0.4
        col = 'width_no_kerbs_L' if n_l[k] > 0 else 'width_no_kerbs_R'
        w = df[col].to_numpy().copy()
        w[sel] = np.minimum(w[sel], np.abs(n_l[k]) + half + a.margin - short[k] - 0.01)
        w[sel] = np.maximum(w[sel], half + a.margin - 0.0)  # keep the band non-empty on this side
        df[col] = w
np.savetxt(a.out, line, delimiter=',', fmt='%.4f')
print(f"MLTS {sol['status']} lap {sol['time'][-1]:.3f} s  {time.time() - t0:.1f} s")
