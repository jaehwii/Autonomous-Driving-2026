#!/usr/bin/env python3
'''
Replay of tools/rma_drive_record.py at real speed, one panel per policy (CPU only):

    /usr/bin/python3 tools/rma_drive_view.py /tmp/drive.npz [--speed 1.0] [--save drive.mp4]

LiDAR beams (every 16th), path colored by speed, the car as an arrow; each car stops at its own end (finish / crash).
'''
import argparse
import math
import os
import sys

import matplotlib
matplotlib.use('Agg' if '--save' in sys.argv else 'TkAgg')
import matplotlib.pyplot as plt
from matplotlib.animation import FFMpegWriter, FuncAnimation
from matplotlib.collections import LineCollection
import numpy as np

ap = argparse.ArgumentParser()
ap.add_argument('rec')
ap.add_argument('--speed', type=float, default=1.0, help='playback speed (1 = real time)')
ap.add_argument('--save', default='', help='write one pass to this video file (ffmpeg) instead of opening a window')
ap.add_argument('--title', default='', help='heading above the panels')
a = ap.parse_args()
R = np.load(a.rec, allow_pickle=False)
names, outcome, end = list(R['names']), list(R['outcome']), R['end']
xy, yaw, v, scan, laps, t = R['xy'], R['yaw'], R['v'], R['scan'].astype(np.float32), R['laps'], R['t']
dt, fov = float(R['dt']), float(R['fov'])
T, n = v.shape
with np.load(str(R['track'])) as z:
    occ, res, org = z['occupancy'], float(z['resolution']), z['origin']
    rl = z['raceline']
ext = [org[0], org[0] + occ.shape[1] * res, org[1], org[1] + occ.shape[0] * res]
beam_ang = -fov / 2 + np.arange(scan.shape[2]) * (fov / (1080 - 1)) * 4
aspect = (ext[3] - ext[2]) / (ext[1] - ext[0])
fig, axes = plt.subplots(1, n, figsize=(7.5 * n, min(7.5 * aspect, 9.0) + 1.6))
axes = np.atleast_1d(axes)
fig.canvas.manager.set_window_title(f'{os.path.basename(str(R["track"]))} ({R["mode"]})')
dyn = []
for j, ax in enumerate(axes):
    ax.imshow(occ > 128, extent=ext, origin='lower', cmap='gray', vmin=0, vmax=1, interpolation='nearest')
    ax.plot(np.r_[rl[:, 0], rl[0, 0]], np.r_[rl[:, 1], rl[0, 1]], color='tab:blue', lw=0.6, alpha=0.5)
    ax.set_aspect('equal'); ax.set_xticks([]); ax.set_yticks([])
    ax.set_title(f'{names[j]}: {outcome[j]}', fontsize=11)
frame = {'i': 0}
steps_per_frame = max(1, int(round(0.04 * a.speed / dt)))


def update(_):
    for d in dyn:
        d.remove()
    dyn.clear()
    i = frame['i']
    for j, ax in enumerate(axes):
        k = min(i, int(end[j]))
        p = xy[:k + 1, j]
        if len(p) > 1:
            segs = np.stack([p[:-1], p[1:]], 1)
            lc = LineCollection(segs, cmap='turbo', norm=plt.Normalize(0, 8), linewidths=2)
            lc.set_array(v[1:k + 1, j])
            dyn.append(ax.add_collection(lc))
        x, y, th = xy[k, j, 0], xy[k, j, 1], yaw[k, j]
        lx, ly = x + 0.17 * math.cos(th), y + 0.17 * math.sin(th)
        r = np.minimum(scan[k, j], 10.0)
        sel = slice(None, None, 4)
        ex, ey = lx + r[sel] * np.cos(th + beam_ang[sel]), ly + r[sel] * np.sin(th + beam_ang[sel])
        dyn.append(ax.add_collection(LineCollection(np.stack([np.stack([np.full_like(ex, lx), np.full_like(ey, ly)], 1),
                                                               np.stack([ex, ey], 1)], 1), colors='orange', linewidths=0.4, alpha=0.5)))
        dyn.append(ax.arrow(x, y, 0.5 * math.cos(th), 0.5 * math.sin(th), width=0.1, color='red', length_includes_head=True))
        state = '' if k < int(end[j]) else ('  FINISHED' if 'finished' in outcome[j] else '  CRASH' if 'crash' in outcome[j] else '  STOP')
        dyn.append(ax.text(0.01, 0.99, f't {t[k, j]:5.1f} s   {v[k, j]:4.1f} m/s   lap {int(laps[k, j]) + (0 if state else 1)}{state}',
                           transform=ax.transAxes, va='top', fontsize=11, color='black',
                           bbox=dict(facecolor='white', alpha=0.8, edgecolor='none')))
    frame['i'] = i + steps_per_frame
    if frame['i'] > int(end.max()) + int(2.0 / dt):      # 2 s pause, then replay
        frame['i'] = 0
    return dyn


if a.title:
    fig.suptitle(a.title, fontsize=13)
plt.tight_layout(rect=(0, 0.15, 1, 0.94 if a.title else 1))
cax = fig.add_axes((0.35, 0.09, 0.3, 0.025))
fig.colorbar(plt.cm.ScalarMappable(norm=plt.Normalize(0, 8), cmap='turbo'), cax=cax, orientation='horizontal',
             label='speed [m/s]')
frame_s = steps_per_frame * dt / a.speed          # wall-clock seconds per frame (real time at --speed 1)
if a.save:
    n_frames = (int(end.max()) + int(2.0 / dt)) // steps_per_frame + 1
    anim = FuncAnimation(fig, update, frames=n_frames, cache_frame_data=False)
    anim.save(a.save, writer=FFMpegWriter(fps=1.0 / frame_s, bitrate=4000), dpi=120)
    print(f'saved {a.save} ({n_frames} frames, {1.0 / frame_s:.1f} fps)')
else:
    anim = FuncAnimation(fig, update, interval=1000 * frame_s, cache_frame_data=False)
    plt.show()
