#!/usr/bin/env python3
'''
Side-by-side race lines on one map (12/01): stored vs candidates, colored by the expert / preview speed table
(utils/raceline.speed_profile, a_lat 6.0 / 2.9 / 3.7 / 8), with the model lap time and the wall clearance.

    python3 tools/plot_raceline_1201.py OUT.png stored=track.npz mintime=cand.npz [codex=...]
'''
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src/f1tenth'))


def main():
    out, items = sys.argv[1], [a.split('=', 1) for a in sys.argv[2:]]
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from scipy.ndimage import distance_transform_edt
    from utils.raceline import resample_closed, speed_profile, lap_time
    lim = dict(v_min=0.5, v_max=8.0, a_lat=6.0, a_acc=2.9, a_brake=3.7)
    n = len(items)
    z0 = np.load(items[0][1])
    occ, o, r = z0['occupancy'], z0['origin'], float(z0['resolution'])
    ext = [o[0], o[0] + occ.shape[1] * r, o[1], o[1] + occ.shape[0] * r]
    dist = distance_transform_edt(occ > 128) * r
    w = ext[1] - ext[0]
    h = ext[3] - ext[2]
    fig, axs = plt.subplots(1, n + 1, figsize=(min(6 * (n + 1), 26), min(6 * h / max(w, 1e-3), 12) + 1.5))
    lines = []
    for ax, (lab, f) in zip(axs, items):
        p, _ = resample_closed(np.asarray(np.load(f)['raceline'], float), 0.1)
        v = speed_profile(p, **lim)
        ij = np.clip(np.floor((p - o[:2]) / r).astype(int), 0, [occ.shape[1] - 1, occ.shape[0] - 1])
        clr = float(dist[ij[:, 1], ij[:, 0]].min())
        ax.imshow(occ, origin='lower', extent=ext, cmap='gray')
        sc = ax.scatter(p[:, 0], p[:, 1], c=v, s=3, cmap='turbo', vmin=1.5, vmax=8.0)
        ax.set_title(f'{lab}: model lap {lap_time(p, v):.2f} s\nmin wall distance {clr:.2f} m', fontsize=10)
        ax.set_aspect('equal')
        lines.append((lab, p))
    fig.colorbar(sc, ax=axs[n - 1], fraction=0.04, label='planned speed [m/s]')
    ax = axs[n]
    ax.imshow(occ, origin='lower', extent=ext, cmap='gray')
    for (lab, p), col in zip(lines, ('tab:orange', 'tab:blue', 'tab:green', 'tab:red')):
        ax.plot(p[:, 0], p[:, 1], color=col, lw=1.2, label=lab)
    ax.legend(fontsize=8)
    ax.set_title('overlay', fontsize=10)
    ax.set_aspect('equal')
    plt.tight_layout()
    plt.savefig(out, dpi=70)


if __name__ == '__main__':
    main()
