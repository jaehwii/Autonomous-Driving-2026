#!/usr/bin/env python3
'''
Live view of a train_rma_gpu.py run (CPU only, reads the files the trainer writes once per iteration):

    /usr/bin/python3 tools/rma_live_view.py src/f1tenth/results/rma/1
    (any Python with numpy + matplotlib + Tk; the uv Python of ~/venv/f1tenth_gpu has no working Tk)

top:    episode success / crash / stuck rate, mean episode speed and progress reward, KL / learning rate / critic EV,
        throughput; evaluation results as markers
bottom: one car of every track family, its last rollout replayed at real speed (path colored by speed)
'''
import json
import math
import os
import sys
import time

import matplotlib
matplotlib.use('TkAgg')
import matplotlib.pyplot as plt
from matplotlib.animation import FuncAnimation
import numpy as np

RUN = sys.argv[1] if len(sys.argv) > 1 else 'src/f1tenth/results/rma/1'
LIVE = os.path.join(RUN, 'live')
_tracks = {}


def track_img(path):
    '''free-space image of a track (downsampled to <= 700 px) and its extent'''
    if path not in _tracks:
        with np.load(path) as z:
            occ, res, org = z['occupancy'], float(z['resolution']), z['origin']
            cl = np.asarray(z['centerline'])
        k = max(1, int(math.ceil(max(occ.shape) / 700)))
        img = occ[::k, ::k] > 128
        ext = [org[0], org[0] + occ.shape[1] * res, org[1], org[1] + occ.shape[0] * res]
        _tracks[path] = (img, ext, cl)
    return _tracks[path]


def load():
    try:
        with open(os.path.join(LIVE, 'status.json')) as f:
            st = json.load(f)
        with np.load(os.path.join(LIVE, 'traj.npz'), allow_pickle=False) as z:
            tr = {k: z[k] for k in z.files}
        return st, tr
    except Exception:
        return None, None


fig = plt.figure(figsize=(16, 9))
fig.canvas.manager.set_window_title(f'RMA live: {RUN}')
gs = fig.add_gridspec(2, 4, height_ratios=[1, 1.25])
ax_ep, ax_rw, ax_opt, ax_sps = (fig.add_subplot(gs[0, i]) for i in range(4))
car_axes = [fig.add_subplot(gs[1, i]) for i in range(4)]
state = dict(mtime=0.0, st=None, tr=None, frame=0, artists=[])


def draw_curves(st):
    rows = st.get('rows', [])
    if not rows:
        return
    x = np.array([r['total'] for r in rows]) / 1e6
    g = lambda k: np.array([np.nan if r.get(k) is None else r[k] for r in rows], float)
    for ax in (ax_ep, ax_rw, ax_opt, ax_sps):
        ax.clear()
        ax.grid(alpha=0.3)
        ax.set_xlabel('env steps [M]')
    ax_ep.plot(x, g('success') * 100, label='success')
    ax_ep.plot(x, g('crash') * 100, label='crash')
    ax_ep.plot(x, g('stuck') * 100, label='stuck')
    ev = [(r['total'] / 1e6, r['eval']) for r in rows if r.get('eval')]
    for xe, e in ev:
        sc = np.mean([v[0] for v in e.values()]) * 100
        ax_ep.plot([xe], [sc], 'k*', ms=10)
    ax_ep.set_title('training episodes [%]  (* = eval mean success)')
    ax_ep.set_ylim(0, 100)
    ax_ep.legend(fontsize=8, loc='lower left')
    ax_rw.plot(x, g('speed'), label='mean speed [m/s]')
    if any(r.get('vmax') is not None for r in rows):
        ax_rw.plot(x, g('vmax'), label='episode top speed (mean)')
        ax_rw.plot(x, g('vmax_p90'), label='episode top speed (p90)')
        ax_rw.axhline(8.0, color='k', ls=':', lw=0.8)
    ax_rw.plot(x, g('prog'), label='progress reward / step')
    ax_rw.plot(x, g('laps'), label='laps / episode')
    ax_rw.set_title('speed / progress')
    ax_rw.legend(fontsize=8, loc='lower right')
    ax_opt.plot(x, g('kl') * 100, label='KL x100')
    ax_opt.plot(x, g('ev'), label='critic EV')
    ax_opt.plot(x, g('evc'), label='crash critic EV')
    ax2 = ax_opt.twinx()
    ax2.semilogy(x, g('lr'), 'k:', label='lr')
    ax2.set_ylabel('lr', fontsize=8)
    ax_opt.set_title('optimization')
    ax_opt.legend(fontsize=8, loc='upper left')
    ax_sps.plot(x, g('sps') / 1e3)
    ax_sps.set_title('throughput [k steps/s] (rollout + update)')
    last = rows[-1]
    txt = (f"it {last['it']}/{st.get('n_iters')}  {last['total'] / 1e6:.0f} M steps  |  best {st.get('best')} "
           f"({(st.get('best_score') or 0) * 100:.1f}%)  |  {'critic warm-up' if last.get('warm') else 'actor training'}")
    if ev:
        e = ev[-1][1]
        txt += '  |  last eval: ' + ', '.join(f'{k} {v[0] * 100:.0f}%' for k, v in e.items())
    fig.suptitle(txt, fontsize=10)


def setup_cars(tr):
    for a in state['artists']:
        try:
            a.remove()
        except Exception:
            pass
    state['artists'] = []
    n = tr['xy'].shape[1]
    paths = [str(p) for p in tr['paths']]
    for j, ax in enumerate(car_axes):
        ax.clear()
        ax.set_aspect('equal')
        ax.set_xticks([])
        ax.set_yticks([])
        if j >= n:
            ax.axis('off')
            continue
        tids = tr['tid'][:, j]
        img, ext, cl = track_img(paths[int(tids[-1])])
        ax.imshow(img, extent=ext, origin='lower', cmap='gray', vmin=0, vmax=1, interpolation='nearest')
        ax.plot(cl[:, 0], cl[:, 1], color='tab:blue', lw=0.4, alpha=0.4)
        ax.set_title(f"{tr['family'][j]}: {os.path.basename(paths[int(tids[-1])])[:-4]}", fontsize=8)
    state['frame'] = 0


def update(_):
    try:
        m = os.path.getmtime(os.path.join(LIVE, 'traj.npz'))
    except OSError:
        m = 0.0
    if m != state['mtime']:
        st, tr = load()
        if st is not None:
            state['mtime'], state['st'], state['tr'] = m, st, tr
            draw_curves(st)
            setup_cars(tr)
    tr = state['tr']
    if tr is None:
        return []
    T, n = tr['xy'].shape[:2]
    f = state['frame'] % T
    for a in state['artists']:
        a.remove()
    state['artists'] = []
    for j, ax in enumerate(car_axes[:n]):
        tid = tr['tid'][:, j]
        seg = slice(max(0, f - 200), f + 1)
        same = tid[seg] == tid[f]            # an episode restart inside the window: draw the current track's part only
        xy = tr['xy'][seg][same, j]
        v = tr['v'][seg][same, j]
        if len(xy) > 1:
            sc = ax.scatter(xy[:, 0], xy[:, 1], c=v, s=3, cmap='turbo', vmin=0, vmax=8)
            state['artists'].append(sc)
        x, y, yaw = tr['xy'][f, j, 0], tr['xy'][f, j, 1], tr['yaw'][f, j]
        car = ax.arrow(x, y, 0.6 * math.cos(yaw), 0.6 * math.sin(yaw), width=0.12, color='red', length_includes_head=True)
        state['artists'].append(car)
        img, ext, _ = track_img(str(tr['paths'][int(tid[f])]))
        span = max(ext[1] - ext[0], ext[3] - ext[2])
        if span > 40:                         # big tracks: follow the car
            ax.set_xlim(x - 10, x + 10)
            ax.set_ylim(y - 10, y + 10)
        else:
            ax.set_xlim(ext[0], ext[1])
            ax.set_ylim(ext[2], ext[3])
        txt = ax.text(0.02, 0.02, f'{tr["v"][f, j]:.1f} m/s', transform=ax.transAxes, fontsize=8, color='red')
        state['artists'].append(txt)
    state['frame'] += 2                       # 2 steps of 25 ms per 50 ms frame = real time
    return state['artists']


anim = FuncAnimation(fig, update, interval=50, cache_frame_data=False)
plt.tight_layout(rect=(0, 0, 1, 0.96))
plt.show()
