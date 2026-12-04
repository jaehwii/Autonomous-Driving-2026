# run_1204_1715: p39 + PF, ramp 4 -> 8, link re-adjusted so offset 0.5 drives straight (user), full servo range, left gain 1.155
- 130 m, wall contact at 45 s (lap 2-3, cap ~4.5-5.0) in the left turn at the end of the lower straight, map (14.3, -3.3):
  4.7 m/s on the straight, braked to 2.7 while steering +0.29 -> +0.46, front 0.14 m at 108.8 s.
- Weaving: steering RMS 0.176 rad (1504: 0.105), steering rate 0.96 rad/s (0.66), full lock 23.7 % (5 %).
  Localization 89.8 % (5 losses, around (15.8..17.4, -2.6..-0.6), the weaving section); 1504: 100 %.
- Curvature per servo command (loc yaw rate / speed, 1-4.5 m/s), left side weaker in the middle since the link changes:
  cmd +0.22: 1504 0.46 1/m, 1616 0.23, 1715 0.19;  +0.38: 1.01 / 0.55 / 0.83;  right side unchanged (-0.22: -0.37 / -0.35 / -0.29).
  -> the new linkage geometry gives less wheel angle per servo step on the left until near the end: the model's left
  turns come late and small, it adds more steering -> left-corner contacts (1605, 1616, 1715 all in left turns) and weaving.
