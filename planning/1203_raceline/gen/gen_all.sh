#!/bin/bash
# MLTS race lines for the whole training set, in place in installation_1203 (copy of installation_1201)
set -u
cd ~/projects/raceline_ext/wt1201
I=~/projects/Autonomous-Driving-2026-codex-training/src/f1tenth/installation_1203
L=~/projects/raceline_ext/gen1203/logs; mkdir -p $L
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
run() { name=$1; cl=$2; dir=$3; shift 3
  echo "== $name clearance $cl $(date +%T)"
  ~/venv/mlts/bin/python tools/mlts_raceline.py "$@" --out $dir --clearance $cl --a_brake 3.0 --workers 16 > $L/$name.log 2>&1
  cp $dir/report.json $L/$name.report.json; tail -1 $L/$name.log; }
run real_practice 0.45 $I/maps_real $I/maps_real/Practice*.npz
run real_qualify 0.35 $I/maps_real $I/maps_real/Qualify1202*.npz
run qvariants 0.35 $I/maps_real/Qualify1202_variants $I/maps_real/Qualify1202_variants/*.npz
for s in train eval; do
  run style_q1202_$s 0.35 $I/maps_style_1203/q1202/$s $I/maps_style_1203/q1202/$s/*.npz
  run style_qual_$s 0.30 $I/maps_style_1203/qual/$s $I/maps_style_1203/qual/$s/*.npz
  run style_c2025_$s 0.45 $I/maps_style_1203/c2025/$s $I/maps_style_1203/c2025/$s/*.npz
done
for f in maps_gen maps_open_train maps_open_test/big maps_short maps_hall; do
  run ${f//\//_} 0.45 $I/$f $I/$f/*.npz
done
echo "== done $(date +%T)"
