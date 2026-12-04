# run_1204_2001: RMA, ramp 6 -> 8, slew 6 / 6 + jerk 40, servo 0.0-1.0
- 462 m in 135 s, 0 contacts (stopped by the operator), laps 16.6 17.9 16.8 16.3 16.5 16.5 18.1 s (best of the day 16.3 s).
- VESC fault 4 twice (0.9 / min): 74.2 s and 158.3 s, both at (1.3-1.4, 0.1), 2.8 m/s, steer -0.50, the same command shape
  (1.8 -> 3.6 -> 2.6 m/s), current +24..+29 A falling to ~0, then fault. Today 14 of 24 faults with a pose at this spot.
- The VESC kept reporting through each fault (no message gap, charge counters continuous): no reboot in the run.
  VESC terminal "faults" read over USB after the run: "No faults registered since startup" -> the VESC was restarted
  after the run (power cycle?), so its fault records were gone.
- Lap time vs decel limit (best lap): 6 + jerk 16.3 (2001) / 16.8 (1838); 8: 16.5; 9: 16.4 / 18.6 / 19.4; 10: 18.1; none: 18.7.
  Real braking p90 5.0-6.1 m/s^2 in every run: the car does not brake much harder than 6 anyway -> no measurable loss.
