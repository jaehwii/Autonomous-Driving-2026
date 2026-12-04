# run_1204_1616: p39 + PF, ramp 4.0 -> 8.0, full servo range (steer_gain_left 1.155 -> servo 1.0, servo_min 0.0), offset 0.5
- 187 m to the first contact (205.6 s, lap 4, cap ~5.0-5.5, straight top 5.1 m/s), then hits at 225 s (5.5 m/s top) and 261 s
  (5.9) in the same left corner at the end of the longest straight, map (1.7-2.0, 2.1); scrapes in the hairpin (0, -0.5) /
  (-0.9, -2.2) at full lock, 1.3-1.4 m/s, pushing on the wall 5-6 s. Localization lost after the 261 s hit.
- Full-lock radius from localization (vs 1504, old link, gain 1.0): left 1.2-1.8 m/s 0.85 m (0.90), 1.8-2.5 m/s 1.02 (1.06);
  right 0.76 / 1.03 (0.76 / 1.11). Below 1.2 m/s 0.68-0.70 in both. -> about 5 % tighter on the left, right unchanged.
  Radius grows with speed (0.7 m < 1.2 m/s -> 1.0 m at 2 m/s -> 1.3-2.1 m at 3 m/s): the corners are grip-limited, not angle-limited.
- Steering RMS 0.129 rad and full lock 23.5 % of the time (1504: 0.105 / 5 %).
- Same corner as 1605: on the long straight the car runs ~0.25 m further right (x = 8: y 1.4-1.5 vs 1.15-1.4 in 1504) and turns
  in 0.35 m wider (x = 2.6: y 2.06 vs 1.70) since the link / offset change. 1504 passed this corner with 6.2 m/s straights.
