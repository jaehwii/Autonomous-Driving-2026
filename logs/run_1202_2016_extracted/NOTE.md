# 12/02 20:30: Qualify1202 race line regenerated with the new taut-reference algorithm (2c4b867)
python3 tools/mintime_raceline.py Qualify1202.npz Qualify1202_rev.npz --clearance 0.35 --recenter --a_lat 6.0 --a_acc 4.0 --a_brake 3.7
-> 13.03 / 13.02 s (-1.5 / -1.8 % vs the 0.35/steer 1.10 line), kmax 1.52 (full lock 1.51; old line allowed 1.72), recentred centerline 59.4 m.
Sim p39 caps 2/4/5/6/8: new line fwd OK OK x x x, rev OK OK x x OK (5/10); old line fwd OK OK OK x x, rev OK x x OK OK (6/10).
Car: p39 at fixed cap 4.0 next (ramp off).
