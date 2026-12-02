'''
Speed table with combined (friction-ellipse) limits (12/03). Kept out of utils/raceline.py on purpose: that file is
part of the track generator signature (utils/track_gen.generator_signature), editing it marks every generated track
as stale.

speed(xy, ..., combined=False) = utils.raceline.speed_profile (independent limits: full braking and acceleration at
the cornering limit). combined=True: the longitudinal limit shrinks with the lateral acceleration in use,
a_x = a * sqrt(1 - (v^2 k / a_lat)^2), as the MLTS race lines (tools/mlts_raceline.py) assume.
'''
import numpy as np
from numba import njit


def speed(xy, v_min, v_max, a_lat, a_acc, a_brake, combined=False):
    from utils.raceline import speed_profile, curvature_smooth
    if not combined:
        return speed_profile(xy, v_min, v_max, a_lat, a_acc, a_brake)
    k = np.abs(curvature_smooth(xy))
    v = np.clip(np.sqrt(a_lat / (k + 1e-6)), v_min, v_max)
    seg = np.linalg.norm(np.roll(xy, -1, axis=0) - xy, axis=1)
    return np.maximum(_passes_combined(v, seg, k, a_lat, a_acc, a_brake), v_min)


@njit(cache=True)
def _passes_combined(v, seg, k, a_lat, a_acc, a_brake):
    n = len(v)
    floor = 0.1                                    # keep 10 % of the longitudinal limit at the lateral limit
    for _ in range(3):
        for i in range(n - 1, -1, -1):            # braking (from the next point's speed)
            j = (i + 1) % n
            r = min(1.0, v[j] * v[j] * k[j] / a_lat)
            a = a_brake * max(floor, np.sqrt(max(0.0, 1.0 - r * r)))
            v[i] = min(v[i], np.sqrt(v[j] ** 2 + 2.0 * a * seg[i]))
        for i in range(n):                        # acceleration (from the previous point's speed)
            j = (i - 1) % n
            r = min(1.0, v[j] * v[j] * k[j] / a_lat)
            a = a_acc * max(floor, np.sqrt(max(0.0, 1.0 - r * r)))
            v[i] = min(v[i], np.sqrt(v[j] ** 2 + 2.0 * a * seg[j]))
    return v
