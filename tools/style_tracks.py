#!/usr/bin/env python3
'''
Courses in the STYLE of reference courses (the qualifying course, the 2025 course): new layouts, not copies, so the
policy is trained / evaluated on what the final (a different, unseen layout) is likely to look like.

    python3 tools/style_tracks.py stats REF.npz [REF2.npz ...]                  # style numbers of courses
    python3 tools/style_tracks.py gen REF.npz [REF2.npz ...] --n 60 --out DIR [--seed 0] [--tol 1.0] [--name Qstyle]

Style numbers (from the centerline, curvature smoothed over 1 m, and the corridor widths):
  length; corridor width p10 / p50 / p90; share of the lap on straights (|k| < 0.2 /m); longest straight;
  90-degree corners (60-140 deg) and hairpins (> 140 deg) per 100 m; S-bends (opposite corners < 1.5 m apart)
  per 100 m; p95 curvature.
gen: the hall generator (utils/track_hall.py: spanning-tree maze of corridors, rounded corners, bent tubes, one
tube wall between neighbouring corridors) with its knobs (corridor pitch, hall grid, lap length, straight
preference, corner rounding, tube warp) drawn around the reference values; a layout is kept only if its style
numbers are within --tol (in units of the spread below) of ANY reference, so the set covers each reference style.
Both directions. Every 5th course goes to <DIR>/eval (held out), the rest to <DIR>/train. Then give them the
min-lap-time race line (tools/mintime_raceline.py) like the other families.
'''
import argparse
import glob
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, 'src/f1tenth'), os.path.join(ROOT, 'src/f1tenth/installation')]

KEYS = ('length', 'w10', 'w50', 'w90', 'straight_share', 'longest_straight', 'c90_per100', 'hairpin_per100',
        's_per100', 'k95')
# spread used to compare styles (one unit of "distance" per key)
SCALE = dict(length=20.0, w10=0.15, w50=0.2, w90=0.4, straight_share=0.12, longest_straight=4.0, c90_per100=4.0,
             hairpin_per100=3.0, s_per100=3.0, k95=0.4)


def style(center, wl, wr):
    from scipy import ndimage
    c = np.asarray(center, float)
    seg = np.linalg.norm(np.diff(np.vstack([c, c[:1]]), axis=0), axis=1)
    ds = float(np.median(seg))
    L = float(seg.sum())
    t = np.roll(c, -1, 0) - np.roll(c, 1, 0)
    h = np.unwrap(np.arctan2(t[:, 1], t[:, 0]))
    dh = np.diff(np.r_[h, h[0] + (h[-1] - h[0]) + (h[1] - h[0])])[:len(c)]
    dh = (dh + np.pi) % (2 * np.pi) - np.pi
    k = ndimage.uniform_filter1d(dh / ds, size=max(int(1.0 / ds), 1), mode='wrap')
    w = np.asarray(wl) + np.asarray(wr)
    turn = np.abs(k) > 0.2
    # straights: runs of not-turning (circular)
    runs, cur = [], 0.0
    order = np.r_[np.arange(np.argmax(turn) if turn.any() else 0, len(c)), np.arange(0, np.argmax(turn) if turn.any() else 0)]
    for i in order:
        if turn[i]:
            if cur > 0:
                runs.append(cur)
            cur = 0.0
        else:
            cur += ds
    if cur > 0:
        runs.append(cur)
    # corners: runs of turning, total heading change and sign
    lab, n = ndimage.label(turn)
    if n > 1 and turn[0] and turn[-1]:
        lab[lab == lab[-1]] = lab[0]
    corners = []
    for j in np.unique(lab[lab > 0]):
        idx = np.where(lab == j)[0]
        ang = float(np.sum(k[idx]) * ds)
        corners.append((idx.min(), idx.max(), ang))
    corners.sort()
    big = [cn for cn in corners if abs(cn[2]) > np.radians(25)]
    c90 = sum(np.radians(60) <= abs(a) <= np.radians(140) for _, _, a in big)
    hp = sum(abs(a) > np.radians(140) for _, _, a in big)
    s = 0
    for (a0, a1, aa), (b0, b1, bb) in zip(big, big[1:] + big[:1]):
        gap = ((b0 - a1) % len(c)) * ds
        if np.sign(aa) != np.sign(bb) and gap < 1.5:
            s += 1
    per = 100.0 / L
    return dict(length=L, w10=float(np.percentile(w, 10)), w50=float(np.median(w)), w90=float(np.percentile(w, 90)),
                straight_share=float(1 - turn.mean()), longest_straight=float(max(runs) if runs else 0.0),
                c90_per100=c90 * per, hairpin_per100=hp * per, s_per100=s * per, k95=float(np.percentile(np.abs(k), 95)))


def style_of(path):
    z = np.load(path, allow_pickle=True)
    return style(z['centerline'], z['w_left'], z['w_right'])


def dist(a, b):
    return float(np.sqrt(np.mean([((a[k] - b[k]) / SCALE[k]) ** 2 for k in KEYS])))


def fmt(st):
    return (f"{st['length']:5.1f} m | width {st['w10']:.2f}/{st['w50']:.2f}/{st['w90']:.2f} m | straight "
            f"{st['straight_share'] * 100:3.0f} % (longest {st['longest_straight']:4.1f} m) | per 100 m: 90deg "
            f"{st['c90_per100']:4.1f} hairpin {st['hairpin_per100']:4.1f} S {st['s_per100']:4.1f} | k95 {st['k95']:.2f}")


def gen_one(TH, tg, rng, ref, seed):
    '''one hall layout with knobs drawn around the reference style'''
    from utils.raceline import resample_closed
    pitch_ref = float(np.clip(ref['w50'] + 0.5, 1.4, 2.8))          # corridor + one tube wall (hall_course: width ~ pitch - wall)
    pitch = rng.uniform(0.9, 1.1) * pitch_ref
    lo, hi = 0.75 * ref['length'], 1.25 * ref['length']
    for _ in range(400):
        a, b = int(rng.integers(2, 7)), int(rng.integers(2, 7))
        if max(a, b) > 2.5 * min(a, b) or not lo <= 4 * a * b * pitch <= hi * 1.1:
            continue
        straight = float(np.clip(rng.normal(0.4 + ref['straight_share'], 0.12), 0.3, 0.95))
        loop = TH._tree_loop(a, b, TH._spanning_tree(a, b, rng, straight=straight))
        if loop is None:
            continue
        dense = TH._fillet(TH._corners(np.array(loop, float) * pitch), rng.uniform(0.8, 1.3), 0.05)
        dense = TH._warp(dense, rng, amp=(0.10, 0.30))
        if ref['c90_per100'] < 2.0:
            # flowing style (qualifier 12/02: no 90-degree corners, hairpins and S-bends only): smooth the maze loop
            # along its length so corner pairs merge into hairpins / S-bends instead of square 90-degree turns
            from scipy.ndimage import gaussian_filter1d
            sig = rng.uniform(0.4, 1.0) / 0.05
            dense = np.column_stack([gaussian_filter1d(dense[:, k], sig, mode='wrap') for k in (0, 1)])
        center, length = resample_closed(dense, tg.DENSE_DS)
        if lo <= length <= hi:
            return center, pitch
    return None, None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', choices=('stats', 'gen'))
    ap.add_argument('refs', nargs='+')
    ap.add_argument('--n', type=int, default=60, help='courses to keep (each in both directions)')
    ap.add_argument('--out', default=None)
    ap.add_argument('--seed', type=int, default=0)
    ap.add_argument('--tol', type=float, default=1.0, help='max style distance to the nearest reference')
    ap.add_argument('--name', default='Style', help='name prefix (letters / digits)')
    ap.add_argument('--max_tries', type=int, default=4000)
    a = ap.parse_args()
    refs = {os.path.basename(p)[:-4]: style_of(p) for p in a.refs}
    for n, st in refs.items():
        print(f'[ref] {n:28s} {fmt(st)}')
    if a.mode == 'stats':
        return
    import utils.track_gen as tg
    import utils.track_hall as TH
    rng = np.random.default_rng(a.seed)
    os.makedirs(f'{a.out}/train', exist_ok=True)
    os.makedirs(f'{a.out}/eval', exist_ok=True)
    kept, tries, log = 0, 0, []
    names = list(refs)
    while kept < a.n and tries < a.max_tries:
        tries += 1
        ref_name = names[tries % len(names)]
        center, pitch = gen_one(TH, tg, rng, refs[ref_name], a.seed * 100000 + tries)
        if center is None:
            continue
        seed = a.seed * 100000 + tries
        v = TH.hall_course(center, pitch, np.random.default_rng(seed + 7919), f'{a.name}{seed}', seed, False)
        if v is None:
            continue
        st = style(v['centerline'], v['w_left'], v['w_right'])
        d = {n: dist(st, r) for n, r in refs.items()}
        best = min(d, key=d.get)
        if d[best] > a.tol:
            continue
        vr = TH.hall_course(center, pitch, np.random.default_rng(seed + 7919), f'{a.name}{seed}', seed, True)
        if vr is None:
            continue
        split = 'eval' if kept % 5 == 4 else 'train'
        for vv in (v, vr):
            tg.save_variant(vv, f'{a.out}/{split}')
        kept += 1
        log.append(dict(name=v['name'], split=split, nearest=best, distance=d[best], **st))
        print(f'[{split}] {v["name"]:26s} ~{best} ({d[best]:.2f}) {fmt(st)}', flush=True)
    json.dump(dict(refs=refs, courses=log), open(f'{a.out}/style.json', 'w'), indent=1)
    print(f'[done] {kept} courses (x2 directions) in {tries} draws -> {a.out}/train, {a.out}/eval; {a.out}/style.json')


if __name__ == '__main__':
    main()
