#!/bin/bash
# resume: remaining families, only files without an MLTS line yet
set -u
cd ~/projects/raceline_ext/wt1201
I=~/projects/Autonomous-Driving-2026-codex-training/src/f1tenth/installation_1203
L=~/projects/raceline_ext/gen1203/logs
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
for f in maps_gen maps_open_train maps_open_test/big maps_short maps_hall; do
  name=${f//\//_}
  todo=$(~/venv/mlts/bin/python -c "
import numpy as np,glob,sys
for p in sorted(glob.glob('$I/$f/*.npz')):
    z=np.load(p,allow_pickle=True)
    if str(z.get('raceline_source',''))!='mlts_1203': print(p)")
  n=$(echo "$todo" | grep -c npz)
  echo "== $name clearance 0.45 todo $n $(date +%T)"
  [ "$n" -eq 0 ] && continue
  ~/venv/mlts/bin/python tools/mlts_raceline.py $todo --out $I/$f --clearance 0.45 --a_brake 3.0 --workers 12 > $L/$name.log 2>&1
  cp $I/$f/report.json $L/$name.report.json; tail -1 $L/$name.log
done
echo "== done $(date +%T)"
