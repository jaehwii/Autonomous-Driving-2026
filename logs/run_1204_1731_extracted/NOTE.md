# run_1204_1731: RMA, PF, ramp 4 -> 8, full servo range, speed slew 6 / 6 (new)
- 415 m, top 7.93 m/s, loc 95.9 %. Ended with a wall contact at 238.9 s in the left corner (14.3, -3.0) right after
  the localization jumped (pose to (-0.8, 0.9), invalid) at 238.6 s.
- VESC fault 4: 2 (1723 without slew: 7). Both at (1.2, -0.1), 2.2-2.3 m/s, command dropping 3.4 -> 1.7 in 0.5 s
  (~3.4 m/s per s, below the 6 limit), duty jumps to -0.95 then fault. 6 of the 9 RMA faults today were at (0.9-1.5, -0.1).
- Battery at rest: 1504 16.1 V (0 faults) -> 1616 15.6 -> 1723 15.15 -> 1731 15.1 at start / 14.9 at the end; 12.0 V dip at a fault.
