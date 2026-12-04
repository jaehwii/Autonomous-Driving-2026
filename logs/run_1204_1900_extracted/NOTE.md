# run_1204_1900: RMA, ramp 6 -> 8, slew 6 / 9 + braking jerk 40, PF stuck check (new), full servo range (servo 0.0-1.0)
- 227 m, 0 wall contacts (stopped by the operator), top 8.23 m/s, localization 98.4 %.
- The (14, -3) corner: 3 passes at 4.8-5.5 m/s entry, loc moved with odom (4.8 / 4.8, 5.0 / 4.7, 4.9 / 4.8 m in 1.5 s), valid 100 %.
- VESC fault 4 twice: 79.5 s (17.5, -1.4) steer +0.50, motor current +16 -> -14 A; 125.0 s (1.4, 0.1) steer -0.50,
  +27 -> -6 A. Duty normal (0.09-0.20), battery 15.9-16.0 V: no real over current in the 50 Hz data.
- All runs today: 12 of 13 fault-4 events had the steering at a servo end (|steer| = 0.50, servo 0.0 / 1.0) within
  0.3 s before; the servo is there 20-26 % of the time in the RMA runs. Before servo_min 0.06 -> 0.0 (1504, 1605):
  0 faults, servo end 0-3 % of the time. -> suspect: the servo stalls against the wheel's mechanical stop, its
  current through the VESC 5 V servo supply disturbs the VESC (current-sense spike -> fault 4).
