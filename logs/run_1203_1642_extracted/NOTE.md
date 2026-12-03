# run_1203_1642: 12/03 plan step 1-B - LiDAR-only PPO 4237 alone, cap 4.0 (no map, no localization)
- 87 s auto, 208 m (~3.6 laps), NO wall contact, stopped by the operator. Closest side wall 0.19 m, front 0.38 m.
- Mean 2.40 m/s (p39 with the particle filter: 2.75 m/s in run_1203_1633) -> about 24-25 s per lap vs 21.5 s for p39.
- Steering calmer than p39 (RMS 0.070 vs 0.104 rad). Battery 15.8 -> 15.2 V, no VESC fault.
- First LiDAR-only model to drive Qualify1202 cleanly (12190 / IL 11 etc. 0/42 in the sim) -> candidate fallback
  (agent_preview_p39fb.yaml).
