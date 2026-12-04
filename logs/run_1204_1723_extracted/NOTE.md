# run_1204_1723: RMA (results/rma/9 eval302M), PF, ramp 4 -> 8, full servo range, offset 0.5
- 338 m, 0 wall contacts (stopped by the operator), loc 97.6 %, top 7.61 m/s. Steering RMS 0.125 (p39 1715: 0.176).
- VESC fault 4 (over current) 7 times, 3 s each: 84.2 104.0 122.7 131.4 142.9 162.7 171.1 s. All at 2-3 m/s (erpm 6-9k)
  when the command drops after a short push (e.g. 3.4 -> 1.4 m/s in 0.5 s). Just before each: motor current reverses to
  -12..-68 A and duty jumps to +0.95 or -0.87..-0.94 (normal at this speed: 0.1-0.2) -> the controller loses the rotor
  (FOC observer) on the drive -> brake switch, current spikes, fault 4.
- Command steps: RMA p99 19.5 m/s per s; p39 runs 8.7-10.8. Faults per run today: p39 1504 0, 1605 0, 1715 0, 1616 a few;
  RMA 1723 7. RMA was trained with the speed slew limit 6 / 10 m/s per s (results/rma/9/backup/f1tenth.yaml), the car
  config has it off (7a3787d).
- Battery 15.0 V at rest by the end (13.0 V dip during a fault).
