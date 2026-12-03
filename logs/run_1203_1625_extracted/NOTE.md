# run_1203_1625: INVALID test - the car ran the 12/02 code (b972e06)
The car's git pull hung silently and deploy_car.sh reported the PC's commit. ICP localization, 12190 fallback, per-lap
ramp: lost the pose at the first right hairpin, 12190 pushed against the wall. Fixed in deploy_car.sh (a0bdbc1:
checks the car's commit, pushes over SSH).
