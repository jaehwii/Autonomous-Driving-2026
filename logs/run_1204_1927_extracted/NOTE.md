# run_1204_1927: RMA, ramp 6 -> 8, slew 6 / 9 + jerk 40, PF stuck check, servo range 0.02-0.96 (new)
- 232 m, 0 wall contacts (stopped by the operator), top 8.18 m/s, localization 95.6 %.
- VESC fault 4 three times: 76.1 s (17.5, -1.3) steer +0.46; 88.8 s (1.3, 0.0) steer -0.48; 114.7 s (17.6, -0.8) steer +0.46.
  All at the new servo limits (0.96 / 0.02), in the two hairpins, 2-3 m/s, at the end of a short push (current +16..+28 A
  falling to 0..+7 A, erpm dipping 600-1400 within ~0.1 s, then fault). Logged current never above 28 A, duty 0.1-0.17,
  battery 15.8 V. Steering at |steer| >= 0.45: 31.9 % of the time.
- Today 15 of 16 fault-4 events had the servo at the end of its range within 0.3 s. The new limits did not remove them:
  either the servo still strains at 0.96 / 0.02 (1st range check: left stopped turning after 0.90), or the cause is the
  full-lock hairpin itself (tire scrub at full lock and low speed -> load spike). Next: bench A/B (wheels up, RPM steps
  with the servo at center vs at full lock).
