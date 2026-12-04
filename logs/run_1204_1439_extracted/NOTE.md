# 12/04 runs (1421 RMA 5.0->8.0, 1425 RMA cap 3.0, 1436 p39 4.0->8.0, 1439 p39 3.0->8.0): car does not track speed
- All 4 runs, both models: odom > command + 1 m/s 14-23 % of auto time (max +6.3 m/s: cmd 2.2 -> 6.2 m/s, cmd 3.4 -> 5.3 m/s
  for 2 s), and in corners at cmd 1.5 the car crawls at 0.5-0.9 m/s while the current winds up 8 -> 20 A, then surges.
- 12/03 runs before the VESC re-tune (1633, 1651): 0 % overshoot > 1 m/s, max +0.7 m/s.
- Cause: speed PID changed in the 12/03 17:50 re-tune (Kp 0.006 -> 0.0009, Ki 0.006 -> 0.0005, Kd 0.0002 -> 0.0001).
  Too weak to track/brake: slow integrator windup then overshoot. FOC re-measurement (fixed fault 4) is a separate change.
- No VESC faults, battery 15.9-16.6 V. Bags were not closed (no metadata), extracted fine.
