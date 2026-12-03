# run_1203_1651: 12/03 plan step 3 - p39 + particle filter, per-lap ramp 4.0 -> +0.5 per lap -> 6.0
- 195 s auto, 591 m, ~10 laps, NO wall contact (stopped by the operator). Localization valid 100 % of 7791 scans, 0 lost.
- Laps (start-line passes): 20.0, 19.8, 19.4, 19.4, 19.4, 19.1, 19.4, 19.5, 19.4 s. Best 19.1 s.
- Commanded speed tops out at ~5.5 m/s from lap 3 on even with the cap at 6.0: p39 itself does not ask for more on this
  course, so cap 6.0 = cap 5.5 here (12/02 run_1202_2156 at cap 5.5: 19.3 s, with ICP).
- VESC fault 4: 0 (12/02: 2 at cap 6.5, 7 in run_1202_2146). Battery min 15.0 V.
- loc_pose 31 Hz of 40 Hz scans.
