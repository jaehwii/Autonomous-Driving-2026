# run_1202_2054: p39 ramp 5.0 -> 8.0 on Qualify1202 (taut-reference race line) — about 12 wall contacts in 115 s
- Left S hairpin (86.9, 123.2 s): localization correct (93-100 % fit, valid), entered at 3.4-3.5 m/s -> full lock, crash.
  Same as both grip tests at cap 5.5; at cap 4.0 the same model drove 396 m clean (run_1202_2042). The plan's hairpin speed ~2 m/s.
- Right hairpin (114-143 s): fit 57-90 %, valid/lost alternating; speed too high as well.
- 139-173 s: mostly lost -> LiDAR fallback PPO 12190 drove; in the sim it finishes 0/6 on Qualify1202.
- Race line: sim p39 new (taut) line fails fwd caps >= 5 at ~7 s, old (0.35/steer 1.10) line finishes cap 5 fwd; both fail 6/8.
Next: cap 4.0-4.5 for now, slower / stop-and-search fallback on this course; train p39 on Qualify1202 + variants for caps 5-8.
