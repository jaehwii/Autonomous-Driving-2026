# run_1204_1838: RMA, ramp 6 -> 7 -> 8, slew 6/6 + braking jerk 40 (new), full servo range, fresh battery
- 0 VESC faults (1723: 7, 1731: 2). Top 8.24 m/s. First contact at 109.8 s, corner (14.3, -3.0); kept driving to 198 s.
- Braking before the contact: decel p50 3.1 / p90 5.1 m/s^2 (1731 without jerk: 3.2 / 5.1), odom +0.70 above the command
  (1731: +0.60), brake current p50 -6 A, min -17 A of the -30 A limit -> the VESC speed loop brakes gently; the jerk
  limit adds ~0.1 s.
- Localization: 99.5 % valid before the contact; no losses above 4.5 m/s. The crash corner (14, -3) is the same in
  1731 / 1741 / 1838: after braking to ~2.5 m/s the pose stays at (13.8-14.0, -3.0) with a low residual (0.01-0.02) for
  1.2-1.5 s while odom moves 2-3 m and turns, then jumps to (-0.9, 0.7) -> the preview is wrong -> wall. p39 (1504)
  passed this corner 14 times with 100 % localization.
