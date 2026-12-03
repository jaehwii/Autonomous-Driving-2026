'''TU Wien NURBS/CMA-ES race line for one training track (fallback when the MLTS line fails the expert gate).
Wraps bench/challengers/generate.py (Codex, 12/03): two CMA-ES runs (from the centre line and from the MLTS line),
the best line that passes the same check as mlts_raceline (walls, body corners, 0.5 m curvature) is kept.

    ~/projects/raceline_ext/bench/challengers/.venv/bin/python wien1203.py SRC.npz OUT.npz --clearance 0.45 [--init MLTS.npz]
'''
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path.home() / 'projects/raceline_ext/bench/challengers'))
import generate as G  # noqa: E402  (sets up the TUM / TU Wien / wt1201 paths)

mlts = G.mlts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('src', type=Path)
    ap.add_argument('out', type=Path)
    ap.add_argument('--clearance', type=float, required=True)
    ap.add_argument('--init', type=Path, default=None, help='npz whose raceline seeds the second run')
    ap.add_argument('--kmax', type=float, default=1.30)
    ap.add_argument('--iterations', type=int, default=500)
    a = ap.parse_args()
    src = np.load(a.src, allow_pickle=True)
    ref, _, dist, origin, res = mlts.corridor(src, a.clearance)
    from mintime_raceline import offset_bounds
    from utils.raceline import tangents_normals
    offset_bounds(ref[:, :2], tangents_normals(ref[:, :2])[1], dist, origin, res, a.clearance)
    need = float(min(a.clearance, offset_bounds.best_d.min() - res))
    inits = [(10, ref[:, :2], 'center')]
    if a.init is not None and a.init.exists():
        inits.append((20, np.load(a.init, allow_pickle=True)['raceline'][:, :2], 'mlts'))
    best, rep, t0 = None, dict(track=a.src.name, need=need, attempts=[]), time.monotonic()
    for seed, initial, label in inits:
        try:
            for i, xy in enumerate(G.wien_line(initial, src['occupancy'], origin, res, need, a.kmax, a.iterations, seed)):
                if not np.isfinite(xy).all():
                    continue
                r, p = mlts.check(xy, dist, origin, res, a.clearance, need, G.LIMITS)
                r.update(detail=label, iteration=min((i + 1) * 50, a.iterations))
                rep['attempts'].append(r)
                if r['feasible'] and (best is None or r['lap_s_combined'] < best[0]['lap_s_combined']):
                    best = r, p
        except Exception as e:
            rep['attempts'].append(dict(detail=label, error=repr(e)))
    rep['seconds'] = time.monotonic() - t0
    rep['best'] = best[0] if best else None
    if best:
        d = {k: src[k] for k in src.files if k not in ('raceline_v', 'raceline_source')}
        d.update(raceline=best[1].astype(np.float32), raceline_source='wien_1203')
        a.out.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(a.out, **d)
    a.out.with_suffix('.json').write_text(json.dumps(rep, indent=1, default=float))
    print(a.src.name, 'ok' if best else 'FAILED', round(rep['seconds'], 1), 's', flush=True)


if __name__ == '__main__':
    main()
