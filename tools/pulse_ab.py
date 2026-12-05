#!/usr/bin/env python3
'''
(12/05) VESC fault-4 A/B check of the low-speed pulse cap (config/agent_preview_rma9_pulse.yaml vs _nopulse.yaml).
For each car log: autonomous time / distance, VESC fault 4 onsets (where, inside a capped zone or not), drive -> brake
switches at low speed (motor current > +8 A, then < -3 A within 0.5 s, below 4.4 m/s) inside / outside the capped
zones, and flying lap times from the localization (race-line index wrapping). Totals per label at the end.

    python3 tools/pulse_ab.py logs/run_1206_1510_extracted:off logs/run_1206_1515_extracted:on ...
                              [--config src/f1tenth_ros/f1tenth_stack/config/agent_preview_rma9_pulse.yaml]

LOG[:label]: a tools/bag_extract.py folder (sensors_core.csv + driving.csv); label defaults to the folder name.
The course and the race-line speed plan come from the config (course) and the model's backup f1tenth.yaml (plan).
'''
import argparse
import os
import sys

import numpy as np
import pandas as pd

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src/f1tenth'))
ERPM_PER_MPS = 2975.0          # car erpm gain (fixed since 12/03)


def load_zones(config):
    from ruamel.yaml import YAML
    from utils.preview import TrackPreview, get_preview_config
    from utils.observation import pulse_cap_profile
    p = dict(YAML().load(open(config))['agent_node']['ros__parameters'])
    ckpt = p.get('rma_ckpt')
    backup = os.path.join(REPO, 'src/f1tenth', os.path.dirname(os.path.dirname(ckpt)), 'backup/f1tenth.yaml') if ckpt \
        else os.path.join(REPO, 'src/f1tenth/results', p['name'], str(p['algo_idx']), 'backup/f1tenth.yaml')
    args = dict(YAML().load(open(backup)))
    tp = TrackPreview(np.load(os.path.join(REPO, p['course']))['raceline'], get_preview_config(args))
    cap = pulse_cap_profile(tp.v, tp.ds, float(p.get('pulse_v_low', 4.4)), float(p.get('pulse_len', 5.0)))
    return tp, np.isfinite(cap)


def analyze(log, tp, zone):
    s = pd.read_csv(os.path.join(log, 'sensors_core.csv'))
    d = pd.read_csv(os.path.join(log, 'driving.csv'))
    auto = d[d['mode'].astype(str).str.startswith('auto')]
    t, e, cur, f = (s.t.values, s['state.speed'].values, s['state.current_motor'].values, s['state.fault_code'].values)
    if len(auto):
        a0, a1 = auto.t.min(), auto.t.max()
    else:
        a0, a1 = t[0], t[-1]
    ins = (t >= a0) & (t <= a1)
    dist = float(np.sum(np.abs(e[1:][ins[1:]]) / ERPM_PER_MPS * np.diff(t)[ins[1:]]))
    dv = d[d.loc_valid == 1]

    def where(tq):
        if not len(dv):
            return None, None
        k = int(np.argmin(np.abs(dv.t.values - tq)))
        if abs(dv.t.values[k] - tq) > 0.2:
            return None, None
        i = tp.project(dv.loc_x.values[k], dv.loc_y.values[k])
        return i, bool(zone[(i - np.arange(0, 11)) % tp.n].any())      # zone or up to 1 m behind it

    fon = t[np.where((f[1:] == 4) & (f[:-1] == 0))[0] + 1]
    fon = fon[(fon >= a0) & (fon <= a1)]
    faults = [where(x) for x in fon]
    # low-speed drive -> brake switches
    Is = np.convolve(cur, np.ones(3) / 3, 'same')
    sw = []
    i, n = 1, len(t)
    while i < n:
        if Is[i - 1] > 8 and f[i] == 0 and a0 <= t[i] <= a1:
            j = i
            while j < n and t[j] - t[i] < 0.5 and Is[j] > -3 and f[j] == 0:
                j += 1
            if j < n and t[j] - t[i] < 0.5 and e[j] / ERPM_PER_MPS < 4.4:
                sw.append((t[j], where(t[j])[1], bool(np.any((fon > t[i]) & (fon < t[j] + 0.4)))))
                i = j + 25
                continue
        i += 1
    # flying laps: race-line index wraps while localized
    laps = []
    if len(dv):
        idx = np.array([tp.project(x, y) for x, y in zip(dv.loc_x.values, dv.loc_y.values)])
        tt = dv.t.values
        wraps = tt[1:][(idx[:-1] > 0.8 * tp.n) & (idx[1:] < 0.2 * tp.n)]
        wraps = wraps[(wraps >= a0) & (wraps <= a1)]
        laps = np.diff(wraps)
        if len(laps):                       # a localization jump can fake a wrap: drop laps far off the median
            laps = laps[(laps > 0.7 * np.median(laps)) & (laps < 1.5 * np.median(laps))]
        laps = list(laps)
    return dict(time=a1 - a0, dist=dist, faults=faults, switches=sw, laps=laps, fault_t=list(fon))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('logs', nargs='+')
    ap.add_argument('--config', default=os.path.join(REPO, 'src/f1tenth_ros/f1tenth_stack/config/agent_preview_rma9_pulse.yaml'))
    a = ap.parse_args()
    tp, zone = load_zones(a.config)
    print(f'course {tp.L:.1f} m, capped zones {zone.sum() * tp.ds:.1f} m\n')
    tot = {}
    for item in a.logs:
        log, _, lab = item.partition(':')
        lab = lab or os.path.basename(log.rstrip('/'))
        r = analyze(log, tp, zone)
        fz = sum(1 for _, z in r['faults'] if z)
        fo = sum(1 for _, z in r['faults'] if z is False)
        fu = sum(1 for _, z in r['faults'] if z is None)
        swz = [x for x in r['switches'] if x[1]]
        swo = [x for x in r['switches'] if x[1] is False]
        laps = np.array(r['laps'])
        print(f"{os.path.basename(log.rstrip('/'))} [{lab}]: {r['time']:.0f} s, {r['dist']:.0f} m | fault 4: {len(r['faults'])} "
              f"(zone {fz}, outside {fo}, no pose {fu}) at t {', '.join(f'{x:.1f}' for x in r['fault_t'])} | "
              f"low-speed drive->brake: zone {len(swz)}, outside {len(swo)} | laps {len(laps)}"
              + (f", median {np.median(laps):.2f} s, best {laps.min():.2f} s" if len(laps) else ''))
        T = tot.setdefault(lab, dict(time=0, dist=0, f=0, fz=0, swz=0, swo=0, laps=[]))
        T['time'] += r['time']; T['dist'] += r['dist']; T['f'] += len(r['faults']); T['fz'] += fz
        T['swz'] += len(swz); T['swo'] += len(swo); T['laps'] += list(laps)
    print('\n== totals')
    for lab, T in tot.items():
        L = np.array(T['laps'])
        print(f"[{lab}] {T['time']:.0f} s, {T['dist']:.0f} m: fault 4 {T['f']} ({T['f'] / max(T['dist'], 1) * 1000:.1f} per km, "
              f"{T['fz']} in the zones) | low-speed drive->brake zone {T['swz']}, outside {T['swo']} | laps {len(L)}"
              + (f", median {np.median(L):.2f} s, best {L.min():.2f} s" if len(L) else ''))


if __name__ == '__main__':
    main()
