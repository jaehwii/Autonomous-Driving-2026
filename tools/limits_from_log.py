#!/usr/bin/env python3
'''
Acceleration / braking / cornering limits from a driving log, with the map localization (SLAM map, scan matching:
no wheel slip) fused with the wheel odometry (smooth, but wrong while the wheels spin or lock).

  speed   : wheel speed x k (k = localized / wheel speed on steady stretches = the odom calibration error) where the
            two agree; the localized speed (position slope over +-0.15 s) where they disagree (slip); localization
            jumps (scan-match slips) removed first
  a_long  : derivative of that speed (Savitzky-Golay, 0.3 s)
  a_lat   : speed x yaw rate (heading slope over +-0.15 s from the localization)
  limits  : per axis the highest SUSTAINED value (0.3 s mean) while the command asked for more (cmd > speed for
            acceleration, cmd < speed for braking); braking with a VESC fault (fault_code != 0 / current 0) is
            reported separately (cut-outs, 11/26). A value is only a LOWER bound unless the wheels slipped there
            (spin / lock = traction limit) or it stops rising with the speed cap (plateau).

    python3 tools/limits_from_log.py LOG MAP --track COURSE.npz [--t0 S --t1 S] [--png out.png] [--json out.json]
    python3 tools/limits_from_log.py --selftest

LOG: logs/<run>_extracted (scan.npz, driving.csv, sensors_core.csv), MAP: maps/<run> of the same course.
'''
import argparse
import json
import os
import sys

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(REPO, 'tools'), os.path.join(REPO, 'src/f1tenth')]
DT = 0.025                 # [s] analysis grid (40 Hz)


def window_slope(t, y, good, half, min_good=0.9):
    '''least-squares slope of y(t) over +-half seconds using only good samples (nan where < min_good of them)'''
    out = np.full(len(t), np.nan)
    n = max(1, int(round(half / DT)))
    for i in range(n, len(t) - n):
        m = good[i - n:i + n + 1]
        if m.mean() < min_good:
            continue
        tt, yy = t[i - n:i + n + 1][m], y[i - n:i + n + 1][m]
        out[i] = np.polyfit(tt - tt.mean(), yy, 1)[0]
    return out


def sustained_max(x, mask, span=0.3):
    '''highest mean of x over `span` seconds fully inside mask (0.3 s: synthetic self-test within +2 % accel, +5 % braking / -1 % cornering)'''
    n = max(1, int(round(span / DT)))
    best = np.nan
    v = np.where(mask, x, np.nan)
    for i in range(0, len(v) - n):
        w = v[i:i + n]
        if np.all(np.isfinite(w)):
            m = float(w.mean())
            best = m if not np.isfinite(best) else max(best, m)
    return best


def analyze(t, xy, yaw, good, v_odom, cmd, fault, current):
    '''all inputs on the uniform DT grid. Returns dict of series + summary'''
    from scipy.signal import savgol_filter
    # 1) localization jumps: a step far beyond what the wheel speed allows, or far from the local median path
    step = np.r_[0.0, np.linalg.norm(np.diff(xy, axis=0), axis=1)]
    vmax_step = np.maximum(np.nan_to_num(v_odom), 0.5) * DT * 2.5 + 0.05
    med = np.column_stack([np.convolve(np.pad(xy[:, k], 3, mode='edge'), np.ones(7) / 7, 'valid') for k in (0, 1)])
    resid = np.linalg.norm(xy - med, axis=1)
    good = good & (step < vmax_step) & (resid < 0.08)
    # 2) localized speed and yaw rate
    vx, vy = window_slope(t, xy[:, 0], good, 0.15), window_slope(t, xy[:, 1], good, 0.15)
    v_loc = np.hypot(vx, vy)
    r = window_slope(t, np.unwrap(yaw), good, 0.15)
    # 3) odom scale on steady stretches
    dvo = np.gradient(np.nan_to_num(v_odom), DT)
    steady = np.isfinite(v_loc) & np.isfinite(v_odom) & (v_loc > 1.0) & (np.abs(dvo) < 0.5)
    k = float(np.median(v_loc[steady] / v_odom[steady])) if steady.sum() > 40 else 1.0
    vw = k * v_odom
    # 4) slip: wheel speed and true speed disagree for >= 0.1 s, in the direction the command pushes
    #    (spin only while asking for more speed, lock only while asking for less); localization noise alone
    #    flagged seconds of "slip" in the first version (11/26 logs)
    from scipy.ndimage import binary_opening, binary_dilation
    thr = np.maximum(0.15, 0.08 * np.nan_to_num(v_loc))
    both = np.isfinite(v_loc) & np.isfinite(vw)
    run = np.ones(4, bool)
    spin = binary_opening(both & (vw > v_loc + thr) & (cmd > v_loc + 0.2), run)
    lock = binary_opening(both & (vw < v_loc - thr) & (cmd < v_loc - 0.2), run)
    spin, lock = binary_dilation(spin, iterations=3), binary_dilation(lock, iterations=3)   # cover the edges
    # localized speed on the uniform grid: short gaps (localization jumps removed) filled linearly, then smoothed;
    # gaps > 0.3 s stay unknown (smoothing the gap-compressed series shifted it in time: first version)
    fin = np.isfinite(v_loc)
    if fin.sum() > 20:
        idx = np.arange(len(t))
        last = np.maximum.accumulate(np.where(fin, idx, -10 ** 9))
        nxt = np.minimum.accumulate(np.where(fin, idx, 10 ** 9)[::-1])[::-1]
        gap = (nxt - last) * DT
        v_loc_s = savgol_filter(np.interp(idx, idx[fin], v_loc[fin]), 13, 2)
        v_loc_s[(~fin) & (gap > 0.3)] = np.nan
    else:
        v_loc_s = np.full(len(t), np.nan)
    v = np.where(spin | lock, v_loc_s, np.where(np.isfinite(vw), vw, v_loc_s))
    unknown = ~np.isfinite(v)                              # slipping with no localization: no estimate, not used
    v = np.where(unknown, np.nan_to_num(vw), v)
    a = savgol_filter(v, 13, 2, deriv=1, delta=DT)                 # 0.3 s window
    a_loc = savgol_filter(np.nan_to_num(v_loc_s), 13, 2, deriv=1, delta=DT)   # localization only (cross-check)
    # crashes: a sudden stop (> 12 m/s^2 either estimate) and the 1 s after it are no driving limits
    hit = (np.abs(a) > 12) | (np.abs(a_loc) > 12)
    crash = np.convolve(hit.astype(float), np.ones(int(1.0 / DT)), 'full')[:len(t)] > 0
    a_y = v * np.nan_to_num(r)
    ok_lat = np.isfinite(r) & (v > 1.0) & ~crash & (np.abs(a_y) < 12)
    moving = (v > 0.5) & ~crash & ~binary_dilation(unknown, iterations=6)
    flt = (fault != 0) | ((np.abs(current) < 0.05) & (np.abs(cmd - v) > 0.5))
    acc_phase = moving & np.isfinite(cmd) & (cmd > v + 0.3) & ~flt
    brk_phase = moving & np.isfinite(cmd) & (cmd < v - 0.3)
    s = {}
    s['odom_scale_k'] = k
    s['localization_used_share'] = float(good.mean())
    s['wheel_spin_s'] = float(spin.sum() * DT)
    s['wheel_lock_s'] = float(lock.sum() * DT)
    s['speed_max_mps'] = float(np.percentile(v[moving], 99.5)) if moving.any() else 0.0
    s['wheel_speed_max_mps'] = float(np.nanmax(np.where(moving, vw, np.nan))) if moving.any() else 0.0
    s['accel_sustained_max'] = sustained_max(a, acc_phase)
    s['accel_sustained_max_loc_only'] = sustained_max(a_loc, acc_phase & np.isfinite(v_loc))
    s['brake_sustained_max_loc_only'] = sustained_max(-a_loc, brk_phase & ~flt & np.isfinite(v_loc))
    s['crash_time_s'] = float(crash.sum() * DT)
    s['accel_p90_while_commanded'] = float(np.percentile(a[acc_phase], 90)) if acc_phase.sum() > 20 else np.nan
    s['brake_sustained_max'] = sustained_max(-a, brk_phase & ~flt) if (brk_phase & ~flt).any() else np.nan
    s['brake_sustained_max_during_fault'] = sustained_max(-a, brk_phase & flt) if (brk_phase & flt).any() else np.nan
    s['brake_p90_while_commanded_no_fault'] = float(np.percentile(-a[brk_phase & ~flt], 90)) if (brk_phase & ~flt).sum() > 20 else np.nan
    s['fault_time_s'] = float(flt.sum() * DT)
    s['lat_sustained_max'] = sustained_max(np.abs(a_y), ok_lat)
    s['lat_p98'] = float(np.percentile(np.abs(a_y[ok_lat]), 98)) if ok_lat.sum() > 20 else np.nan
    comb = np.hypot(a, a_y)
    s['combined_p98'] = float(np.percentile(comb[ok_lat], 98)) if ok_lat.sum() > 20 else np.nan
    # accel by speed (motor / back-EMF)
    s['accel_by_speed'] = {f'{lo}-{hi}': sustained_max(a, acc_phase & (v >= lo) & (v < hi)) for lo, hi in ((0.5, 2), (2, 4), (4, 6), (6, 9))}
    # traction-limit hints: acceleration right when the wheels started to spin / lock
    s['accel_at_spin_onset'] = float(np.median(a[np.r_[False, spin[1:] & ~spin[:-1]]])) if spin.any() else None
    s['decel_at_lock_onset'] = float(-np.median(a[np.r_[False, lock[1:] & ~lock[:-1]]])) if lock.any() else None
    series = dict(r=r, t=t, v=v, v_loc=v_loc_s, v_wheel=vw, cmd=cmd, a=a, a_y=a_y, spin=spin, lock=lock, fault=flt, good=good)
    return s, series


def load(log, map_dir, track, t0, t1, laser_x):
    import pandas as pd
    import loc_test as LT
    from utils.localizer import ScanLocalizer, course_candidates
    R, ts, ang, od = LT.load_log(log, t0, t1)
    loc = ScanLocalizer(map_dir, laser_x=laser_x)
    p0 = loc.global_init(R[0], ang, course_candidates(track), od[0])[0]
    P, V = [], []
    for i in range(len(ts)):
        p, val, _ = loc.step(R[i], ang, od[i])
        P.append(p if p is not None else (np.nan, np.nan, np.nan))
        V.append(bool(val))
    P, V = np.array(P, float), np.array(V)
    t = np.arange(ts[0], ts[-1], DT)
    interp = lambda x, y: np.interp(t, x, y)
    yaw = np.unwrap(np.where(np.isfinite(P[:, 2]), P[:, 2], 0.0))
    xy = np.column_stack([interp(ts, np.nan_to_num(P[:, 0])), interp(ts, np.nan_to_num(P[:, 1]))])
    good = np.interp(t, ts, (V & np.isfinite(P[:, 0])).astype(float)) > 0.99
    d = pd.read_csv(f'{log}/driving.csv')
    do = d[np.isfinite(d['odom_speed'])]
    v_odom = interp(do['t'], do['odom_speed'])
    dc = d[np.isfinite(d['cmd_speed'])]
    cmd = interp(dc['t'], dc['cmd_speed']) if len(dc) else np.full(len(t), np.nan)
    fault = np.zeros(len(t))
    current = np.full(len(t), 1.0)
    sc = f'{log}/sensors_core.csv'
    if os.path.exists(sc):
        c = pd.read_csv(sc)
        if 'state.fault_code' in c:
            fault = np.interp(t, c['t'], c['state.fault_code'].astype(float)) > 0.5
        if 'state.current_motor' in c:
            current = np.interp(t, c['t'], c['state.current_motor'].astype(float))
    ds = d[np.isfinite(d['cmd_steer'])] if 'cmd_steer' in d else d.iloc[:0]
    steer = interp(ds['t'], ds['cmd_steer']) if len(ds) else np.full(len(t), np.nan)
    return t, xy, interp(ts, yaw), good, v_odom, cmd, fault.astype(float), current, p0, steer


def steering_delay(t, v, r, cmd_steer, wheelbase=0.34, gains=(0.866, 1.012), lags=np.arange(0.0, 0.41, 0.025)):
    '''delay [s] from the steering command to the car's turning: the lag at which the yaw rate the command asks for
       (v tan(wheel angle) / L, wheel angle = command / calibration gain per side) best matches the measured yaw rate
       (localization heading slope). Includes servo, linkage and tire response. Returns (delay, correlation, per-lag)'''
    wheel = np.where(cmd_steer > 0, cmd_steer / gains[0], cmd_steer / gains[1])
    ok0 = np.isfinite(r) & np.isfinite(wheel) & (v > 1.0)
    out = []
    for lag in lags:
        k = int(round(lag / DT))
        want = v[:len(v) - k] * np.tan(wheel[:len(v) - k]) / wheelbase if k else v * np.tan(wheel) / wheelbase
        got = r[k:]
        m = ok0[:len(v) - k] & ok0[k:]
        out.append(float(np.corrcoef(want[m], got[m])[0, 1]) if m.sum() > 100 else np.nan)
    out = np.array(out)
    if not np.isfinite(out).any():
        return np.nan, np.nan, out
    i = int(np.nanargmax(out))
    return float(lags[i]), float(out[i]), out


def plot(series, png, title):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    s = series
    fig, ax = plt.subplots(4, 1, figsize=(14, 12), sharex=True)
    ax[0].plot(s['t'], s['v_wheel'], lw=.7, label='wheel x k')
    ax[0].plot(s['t'], s['v_loc'], lw=.7, label='localized')
    ax[0].plot(s['t'], s['v'], 'k', lw=1, label='fused')
    ax[0].plot(s['t'], s['cmd'], 'g--', lw=.7, label='command')
    ax[0].set_ylabel('m/s'); ax[0].legend(fontsize=8)
    ax[1].plot(s['t'], s['a'], lw=.8); ax[1].set_ylabel('a_long m/s^2')
    ax[1].fill_between(s['t'], -8, 8, where=s['fault'] > 0, color='r', alpha=.15, label='VESC fault / cut-out')
    ax[1].fill_between(s['t'], -8, 8, where=s['spin'] | s['lock'], color='orange', alpha=.2, label='wheel spin / lock')
    ax[1].set_ylim(-8, 8); ax[1].legend(fontsize=8)
    ax[2].plot(s['t'], s['a_y'], lw=.8); ax[2].set_ylabel('a_lat m/s^2'); ax[2].set_ylim(-9, 9)
    ax[3].plot(s['t'], s['good'].astype(float), lw=.8); ax[3].set_ylabel('localization used')
    ax[0].set_title(title)
    plt.tight_layout(); plt.savefig(png, dpi=70)


def selftest():
    '''synthetic run with known answers: 3.0 m/s^2 accel, 4.0 braking, 6 m/s^2 cornering, wheel spin and lock,
       2 cm position noise, localization jumps, odom 5 % off'''
    rng = np.random.default_rng(0)
    t = np.arange(0, 20, DT)
    a_true = np.zeros(len(t))
    a_true[(t > 1) & (t < 3)] = 3.0                      # 0 -> 6 m/s
    a_true[(t > 6) & (t < 7.5)] = -4.0                   # 6 -> 0 m/s
    a_true[(t > 9) & (t < 10.5)] = 3.0                   # -> 4.5 m/s, then a circle at 4.5 m/s, R 3.375 m (6 m/s^2)
    v_true = np.maximum(np.cumsum(a_true) * DT, 0.0)
    yaw_rate = np.where(t > 11, v_true / 3.375, 0.0)
    yaw = np.cumsum(yaw_rate) * DT
    xy = np.column_stack([np.cumsum(v_true * np.cos(yaw)) * DT, np.cumsum(v_true * np.sin(yaw)) * DT])
    xy_m = xy + rng.normal(0, 0.02, xy.shape)
    jumps = rng.choice(len(t), 12, replace=False)
    xy_m[jumps] += rng.normal(0, 0.4, (12, 2))
    v_od = v_true / 1.05
    v_od[(t > 1.2) & (t < 1.6)] *= 1.4                   # spin
    v_od[(t > 6.3) & (t < 7.0)] *= 0.4                   # lock
    cmd = np.where(a_true > 0, v_true + 2, np.where(a_true < 0, 0.0, v_true))
    s, ser = analyze(t, xy_m, yaw + rng.normal(0, 0.005, len(t)), np.ones(len(t), bool), v_od, cmd, np.zeros(len(t)),
                     np.ones(len(t)))
    checks = dict(odom_scale=(s['odom_scale_k'], 1.05, 0.03), accel=(s['accel_sustained_max'], 3.0, 0.3),
                  brake=(s['brake_sustained_max'], 4.0, 0.4), lateral=(s['lat_sustained_max'], 6.0, 0.5))
    ok = True
    for k, (got, want, tol) in checks.items():
        good = abs(got - want) <= tol
        ok &= good
        print(f'  {k:10s} got {got:.2f}  true {want:.2f}  {"ok" if good else "FAIL"}')
    print(f'  spin {s["wheel_spin_s"]:.2f} s (true 0.40), lock {s["wheel_lock_s"]:.2f} s (true 0.70)')
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('log', nargs='?')
    ap.add_argument('map', nargs='?')
    ap.add_argument('--track')
    ap.add_argument('--t0', type=float, default=-np.inf)
    ap.add_argument('--t1', type=float, default=np.inf)
    ap.add_argument('--laser_x', type=float, default=0.13)
    ap.add_argument('--png')
    ap.add_argument('--json')
    ap.add_argument('--selftest', action='store_true')
    a = ap.parse_args()
    if a.selftest:
        raise SystemExit(0 if selftest() else 1)
    t, xy, yaw, good, v_odom, cmd, fault, current, p0, steer = load(a.log, a.map, a.track, a.t0, a.t1, a.laser_x)
    if p0 is None:
        raise SystemExit('no start pose: give --t0 where the car stands on the course')
    s, ser = analyze(t, xy, yaw, good, v_odom, cmd, fault, current)
    name = os.path.basename(a.log.rstrip('/'))
    f = lambda x: '-' if x is None or not np.isfinite(x) else f'{x:.2f}'
    print(f"{name}: localization used {s['localization_used_share'] * 100:.0f} %, odom scale k {s['odom_scale_k']:.3f} "
          f"(true speed = {s['odom_scale_k']:.3f} x wheel speed), top speed {s['speed_max_mps']:.2f} m/s (wheel x k "
          f"{s['wheel_speed_max_mps']:.2f}), crash periods excluded {s['crash_time_s']:.1f} s")
    print(f"  acceleration (commanded more, no fault): sustained max {f(s['accel_sustained_max'])} (localization only "
          f"{f(s['accel_sustained_max_loc_only'])}), p90 {f(s['accel_p90_while_commanded'])} m/s^2"
          f"  | by speed: " + ', '.join(f'{k} {f(v)}' for k, v in s['accel_by_speed'].items()))
    print(f"  braking (commanded less): no fault sustained max {f(s['brake_sustained_max'])} (localization only "
          f"{f(s['brake_sustained_max_loc_only'])}), p90 {f(s['brake_p90_while_commanded_no_fault'])};"
          f" during VESC fault/cut-out {f(s['brake_sustained_max_during_fault'])} m/s^2 ({s['fault_time_s']:.1f} s of faults)")
    print(f"  cornering: sustained max {f(s['lat_sustained_max'])}, p98 {f(s['lat_p98'])} m/s^2; combined p98 {f(s['combined_p98'])}")
    print(f"  wheel spin {s['wheel_spin_s']:.2f} s (accel at onset {f(s['accel_at_spin_onset'])}), wheel lock {s['wheel_lock_s']:.2f} s "
          f"(decel at onset {f(s['decel_at_lock_onset'])})")
    dl, cc, _ = steering_delay(ser['t'], ser['v'], ser['r'], steer)
    s['steering_delay_s'], s['steering_delay_corr'] = dl, cc
    print(f"  steering delay (command -> yaw rate, best match): {f(dl)} s (correlation {f(cc)}; 11/24 car 0.12 s, sim nominal 0.12)")
    print('  note: values are LOWER bounds (what the car did) unless the wheels slipped there or they plateau over runs')
    if a.png:
        plot(ser, a.png, name)
    if a.json:
        json.dump(dict(log=name, **{k: v for k, v in s.items()}), open(a.json, 'w'), indent=1, default=float)


if __name__ == '__main__':
    main()
