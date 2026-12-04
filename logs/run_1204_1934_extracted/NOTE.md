# run_1204_1934: RMA, ramp 6 -> 8, slew 6 / 9 + jerk 40, servo range 0.04-0.92
- 158 m, 0 contacts (stopped by the operator), localization 98.2 %. VESC fault 4 three times (3.5 / min).
- Full lock (servo end) 0.0 % of the time -> the faults are NOT from the servo straining at its end (servo theory dropped).
- Fault rate by the decel slew limit (RMA runs): none 3.7 / min (1723); 6 / 6: 0.9 (1731); 6 / 4: 0 (1741, 64 s);
  6 / 6 + jerk 40: 0 (1838, 124 s); 6 / 10 + jerk 40: 1.6 (1848); 6 / 9 + jerk 40: 1.8, 2.4, 3.5 (1900, 1927, 1934).
  -> decel limit 6 or lower keeps the VESC on. The command slope 0.5 s before each fault is small (-0.1..-2.9 m/s^2),
  so a fault follows the harder braking a little later, not the brake request itself.
- Back to: servo 0.0-1.0, slew 6 / 6 + jerk 40.
