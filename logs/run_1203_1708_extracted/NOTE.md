# run_1203_1708: p39 + particle filter, per-lap ramp 5.5 -> 8.0 (stopped at cap ~7)
- 118 s auto. Laps (start-line passes): 25.3 (first, hairpin hit), 19.1, 19.3, 38.7 s (faults + hits). /drive max per lap
  5.90, 6.14, 6.26, 6.55 m/s. No lap-time gain over run_1203_1651 (cap 6.0: 19.1-19.5 s).
- VESC fault 4 (ABS over current) x3, 3 s without power each: t 131.4 (5.9 m/s), 152.6 (5.7), 170.4 (6.3); erpm 17-19k,
  each right where the speed command turns from accelerating to slowing at top speed (speed loop switches to braking).
  run_1203_1651 (commands <= 5.55 m/s): 0 faults. 12/02: faults from ~5 m/s.
- Real wall hits (car nearly stopped after): t 71.2 hairpin (16.5, -0.4) at 1.3 m/s full left lock (same hairpin as the
  end of run_1203_1633), 134.9 / 155.1 / 173.1 within 3 s after a fault (no power, no braking into the next corner),
  142.5 with the pose lost. Other < 0.13 m readings were close passes (car kept moving).
- Localization 97.9 % valid, 4 short losses (longest 0.92 s).
