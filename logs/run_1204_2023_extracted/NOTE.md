# run_1204_2023: RMA, ramp 6 -> 8, slew 6 / 4 + jerk 40, servo 0.0-1.0
- 709 m in 207 s, 0 contacts (stopped by the operator), localization 99.3 %, top 8.31 m/s.
- Laps 16.4 16.8 17.0 19.8 17.3 17.2 16.9 17.0 17.1 17.1 17.5 s (decel 6, run 2001: 16.3-16.8 without the fault laps).
- (1.3, 0.1) spot passed 12 times, 0 faults there (decel 6: 2 of 12).
- One VESC fault 4 at 181.9 s, (17.7, -0.7) right hairpin, steer +0.50, 2 m/s, gentle decel (command 2.5 -> 1.6 m/s over
  1 s), motor current -3..+1 A (near zero), erpm 6900 -> 4600, then fault.
- VESC terminal "faults" right after the run (logs/vesc_faults_1204_2014.txt): ABS_OVER_CURRENT, current -126.4 A
  (filtered -78.7), duty -0.95, +4131 erpm, 14.22 V, 33.5 C. Full reverse voltage while turning forward -> the sensorless
  FOC observer lost the rotor angle at low speed / near-zero current (foc_observer_type 0 = Ortega original,
  observer gain 1.29e9, gain at min duty 0.3, openloop 1200 erpm, sensorless).
