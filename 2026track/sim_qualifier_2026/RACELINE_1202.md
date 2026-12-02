# Qualifier2026Photo: race line and centerline (12/02)

The hand-drawn centerline (from `build_map.py`) went into the dead-end pocket at the top-right hairpin
(x 4-6, y > 21). The race line was the same line, so its tightest turn had a 0.40 m radius, which the car cannot
drive (full lock gives about 0.69 m). The old `tools/mintime_raceline.py` only moved the line sideways from
the centerline, so the line stayed in the pocket as well (15.0 s).

`tools/mintime_raceline.py` now measures from a reference taken from the map: the shortest wall-clear loop.
It then optimizes again around its own best line. With `--recenter` it also writes a corridor-middle centerline.
The pocket is removed from the line, and from progress, starts and the bay cost.

    python3 tools/mintime_raceline.py 2026track/sim_qualifier_2026/Qualifier2026Photo.npz --out OUT --clearance 0.30 --recenter
    (same for Qualifier2026Photo_rev.npz)

The map scale is from the photo and not measured. The narrowest part is 0.88 m wide, so a 0.45 m clearance
is impossible here. The race line uses 0.30 m: 0.15 m from the car body to the wall.

| | lap plan | centerline |
|---|---|---|
| hand line (as built) | 17.7 s | 70.7 m, into the pocket |
| old algorithm | 15.0 s | same |
| new algorithm | 14.07 s (rev 14.06 s) | 66.1 m |

PPO 39 u60 (`results/ppo_s2r/3960`), sim eval conditions, 2 laps from a centerline start:
fwd 37.72 s and rev 37.42 s, both finished. With the hand line it crashed at the hairpin in both directions.
`centerline_raceline_1202.png`: red is the old centerline, yellow the new one, cyan the race line.
