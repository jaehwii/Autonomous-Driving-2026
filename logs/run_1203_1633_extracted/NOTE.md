# run_1203_1633: 12/03 plan step 1 - p39 cap 4.0, particle filter (car on a0bdbc1)
- 95 s auto, 250 m, laps 21.9 / 21.6 / 21.5 s (start-line passes). Localization valid 100 % of 3802 scans, 0 lost.
- loc_pose 27 Hz of 40 Hz scans (gaps median 36 ms, max 64 ms): the PF does not keep every scan on the Jetson.
- Ended stuck on the wall at (15.4, -0.6) after ~4 laps: hairpin at 2 m/s with full left lock (+0.42) - turned too wide.
- Battery alarm beeped (user). VESC: 15.73 V at rest in the run, 15.40 V min at 32 A motor / 5.8 A input -> only 0.3 V sag;
  no fault 4. Speed slew 6 / 10 m/s per s did not change the current peaks (32 A vs 33 A on 12/02): the car accelerates
  ~5 m/s^2, under the slew limit, so it neither helped nor cost lap time.
