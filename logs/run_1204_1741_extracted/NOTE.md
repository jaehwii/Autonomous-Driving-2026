# run_1204_1741: RMA, PF, ramp 6.0 -> +1.0 -> 8.0, slew up 6 / down 4, full servo range
- 109 m, top 7.91 m/s, 0 VESC faults (30 s only). Wall contact at 100.3 s in the left corner (14.3, -3.0) right after the
  localization jumped to (-0.9, 0.7) at 100.1 s -- same corner and same jump as run_1204_1731.
- Braking (odom > 3.5 m/s, decel > 1.5): real decel p50 3.5 / p90 4.9 m/s^2, odom 0.6 m/s above the command, motor current
  p50 -4 A (min -15 A; brake limit -30 A). Same in 1723 / 1731 (3.1 / 4.7-4.9, +0.6, -5..-6 A): the VESC speed loop brakes
  gently; the slew limit (4) adds on top of it. 12/03 1651 (p39): +0.22 above the command.
- Battery ~14.9 V.
