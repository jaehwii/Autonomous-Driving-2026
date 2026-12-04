# run_1204_2304: RMA, fixed cap 8.0 (no ramp), slew 6 / 6 + braking jerk 40, servo 0.0-1.0, VESC: braking on, motor re-detected (R 8.26 mOhm, L 0.83 uH, flux 0.934 mWb)
- 116 s auto (83.1-199.8 s), top 8.27 m/s, localization 94.3 % (10 short losses, longest 1.67 s).
- Wall contact flag at 122.8 s on the top straight (5.6, 1.2) at 4.4 m/s, 3 % of the segment: a brief scrape, the car kept driving.
- VESC fault 4 while driving: **1** (189.2 s, left hairpin (1.1, -2.1), 2.0 m/s, steer +0.35, motor current around 0 A, then -24 A).
  Right before it the localization jumped to (12.9, 2.6) and back (invalid 188.9-189.5 s). 3 s motor off while coasting at ~2 m/s,
  so the operator did not notice it.
- VESC fault record read on the car over SSH right after the run (logs/vesc_faults_1204_end.txt): 8 ABS_OVER_CURRENT since the
  VESC powered up at ~22:53 (car rebooted then). Only 1 falls inside this log; the other 7 are from before the run (bench / setup).
  All 8 have the same signature: duty -0.95 at +6100..+8600 erpm, current -121..-178 A, 15.4-15.7 V, 22 C
  -> the sensorless observer loses the rotor angle and drives full reverse voltage; same as run 2023 and the bench tests.
