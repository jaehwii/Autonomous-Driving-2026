#!/bin/bash
# MLTS for the tracks in LIST with clearance = family base + DELTA, curvature limit KMAX, into sets/SET
#   gen_level.sh LIST SET DELTA KMAX
set -u
LIST=$(realpath $1); SET=$2; DELTA=$3; KMAX=$4
cd ~/projects/raceline_ext/wt1201
S=~/projects/Autonomous-Driving-2026-codex-training/src/f1tenth/installation_1201
O=~/projects/raceline_ext/gen1203/sets/$SET
L=~/projects/raceline_ext/gen1203/logs_$SET; mkdir -p $L
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
for d in $(xargs -n1 dirname < $LIST | sort -u); do
  case $d in
    maps_style_1203/qual/*) base=0.30;;
    maps_real/Qualify1202_variants|maps_style_1203/q1202/*|maps_real) base=0.35;;
    *) base=0.45;;
  esac
  cl=$(python3 -c "print(round($base+$DELTA,2))")
  files=$(grep "^$d/[^/]*$" $LIST | sed "s|^|$S/|")
  mkdir -p $O/$d; name=${d//\//_}
  echo "== $d clearance $cl kmax $KMAX n $(echo $files | wc -w) $(date +%T)"
  ~/venv/mlts/bin/python tools/mlts_raceline.py $files --out $O/$d --clearance $cl --kmax $KMAX --a_brake 3.0 --workers 10 > $L/$name.log 2>&1
  tail -1 $L/$name.log
done
echo "== done $(date +%T)"
