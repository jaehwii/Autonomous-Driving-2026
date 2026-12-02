# run_1202_2156: p39 per-lap ramp 4.0 -> +0.5 per lap (Qualify1202, no zone caps)
| lap | cap | lap time | v max | accel | brake | VESC fault events | loc valid |
|---|---|---|---|---|---|---|---|
| 1 | 4.5 | 20.1 s | 4.5 | +3.8 | -5.8 | 0 | 90 % |
| 2 | 5.0 | 20.3 s | 4.9 | +4.1 | - | 0 | 79 % |
| 3 | 5.5 | 19.3 s | 5.4 | +4.3 | -5.8 | 0 | 98 % |
| 4 | 6.0 | 26.0 s | 5.6 | +3.5 | -4.9 | 0 | 80 % |
| 5 | 6.5 | 41.4 s | 6.0 | +0.5 | -2.1 | 2 | 40 % -> crash |
- Previous run run_1202_2146 (straight 6.5 / curve 5.0): 7 fault-4 events at 5.0-5.5 m/s (accelerating -> braking), each 3 s of no torque.
- Battery 16.4 -> 15.0 V over the evening; fault onset speed moved down as the pack drained (less voltage headroom).
- VESC reports temp_fet / temp_motor = 0 (no sensor data): motor temperature not in the log.
- Localization degrades with speed (98 % at cap 5.5 -> 40 % at 6.5): scan motion distortion not compensated.
Safe cap today: 5.5.
