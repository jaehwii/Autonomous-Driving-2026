# run_1204_1940: RMA, ramp 6 -> 8, slew 6 / 8 + jerk 40, servo 0.0-1.0
- 291 m, 0 contacts (stopped by the operator), top 8.25 m/s, localization 96.6 %.
- VESC fault 4 three times (2.0 / min): 59.9 s (17.1, 0.4), 72.8 s (1.2, 0.1), 125.7 s (0.3, -2.4). All in the hairpins at
  2-3 m/s with the command hovering 1.8-3.6 m/s; motor current falls from +11..+30 A to +1..+4 A, then fault. No hard braking
  at those moments (command slope small).
- Fault rate by decel limit so far: 6 + jerk 0 / 124 s; 8 + jerk 2.0 / min; 9-10 + jerk 1.6-3.5 / min.
