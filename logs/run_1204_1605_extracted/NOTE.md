# run_1204_1605: p39 + PF, ramp 4.0 -> 8.0, servo link re-adjusted, steering offset 0.5 (straight)
- 274 m, wall contact at 94 s (lap 5) in the left corner at the end of the longest straight, map (1.7, 2.1).
- Speed tracking normal (braking lag same as 1504 / 12/03: odom - cmd +0.3 mean while braking; no PID problem).
- Turning at near-full lock (loc yaw rate, 1-2.5 m/s): left radius 1.01 m (cmd 0.431), right 0.98 m -- same as 1504
  (left 0.99 m at cmd 0.405) and 12/03 (1.00 m). The link change gave no extra left turn: p39 never commands more than
  max_steer 0.5 x gain 0.866 = 0.433 (servo 0.933 now; servo 1.0 is unused).
- Crash pass vs earlier passes at x = 2.6 (turn-in): same speed (4.08 m/s, as 1504 laps 6-8) but y 2.06 vs 1.70 in
  1504, i.e. 0.36 m closer to the outer (right) wall; at x = 4.15 it was 5.31 m/s (1504 max 4.45 there), cmd 4.62.
  On the straight the car sat at y 2.0-2.3 (1504: 1.6-2.1). Ran wide, front-right contact at heading 120 deg.
