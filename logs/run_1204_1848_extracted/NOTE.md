# run_1204_1848: RMA, ramp 6 -> 8, slew 6 / 10 + braking jerk 40, full servo range
- VESC fault 4: 1 (85.0 s at (1.0, 0.0), 3 m/s, the same hairpin-exit spot as 6 of the earlier RMA faults; 1838: 0).
- Top 8.26 m/s. Contact at 111.1 s in the (14, -3) corner again.
- Localization on the long lower straight (loc_x 4 -> 12) vs odometry distance, per pass:
  1504 (p39, <= 6.7 m/s): -2..+6 %;  1731 / 1838 / 1848 at 7.9-8.3 m/s: -10 %, -13 %, -21 %, -11 % (loc falls behind).
  1848: 107.6-109.2 s odom 9.7 m, loc 8.1 m (1.7 m behind), brief invalid at 8.1 m/s (107.9-108.2 s); then after braking
  the pose stays at (13.7-14.3, -3.0) for 1.6 s while odom moves 3.5 m and turns -> wrong preview -> wall.
- -> fast straights (~8 m/s) make the particle filter lag; the (14, -3) corner then holds it at the wrong place.
