#!/bin/bash
# 12/04: MLTS with per-side curvature (left 1.05 = R 0.95 m from the 12/03 car runs, right 1.30) for every training track.
#   gen_asym.sh LIST SET DELTA     clearance = family base + DELTA; tracks without a line are retried at -0.05
set -u
LIST=$(realpath $1); SET=$2; DELTA=$3
cd ~/projects/raceline_ext/wt1201
S=~/projects/Autonomous-Driving-2026-codex-training/src/f1tenth/installation_1201
G=~/projects/raceline_ext/gen1203
O=$G/sets/$SET; L=$G/logs_$SET; mkdir -p $L
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
run() {  # dir clearance files...
  d=$1; cl=$2; shift 2; mkdir -p $O/$d; name=${d//\//_}_$cl
  echo "== $d clearance $cl n $# $(date +%T)"
  ~/venv/mlts/bin/python tools/mlts_raceline.py "$@" --out $O/$d --clearance $cl --kmax_left 1.05 --kmax_right 1.30 --a_brake 3.0 --workers 10 > $L/$name.log 2>&1
  cp $O/$d/report.json $L/$name.report.json; rm -f $O/$d/report.json; tail -1 $L/$name.log
}
for d in $(xargs -n1 dirname < $LIST | sort -u); do
  case $d in
    maps_style_1203/qual/*) base=0.40;;
    maps_real/Qualify1202_variants|maps_real) base=0.35;;
    *) base=0.45;;
  esac
  cl=$(python3 -c "print(round($base+$DELTA,2))")
  run $d $cl $(grep "^$d/[^/]*$" $LIST | sed "s|^|$S/|")
  miss=$(~/venv/mlts/bin/python -c "
import numpy as np,sys
for r in open('$LIST'):
    r=r.strip()
    if not r.startswith('$d/') or '/' in r[len('$d/'):]: continue
    z=np.load('$O/'+r,allow_pickle=True)
    if str(z.get('raceline_source',''))!='mlts_1203': print('$S/'+r)")
  [ -n "$miss" ] && run $d $(python3 -c "print(round($cl-0.05,2))") $miss
done
echo "== done $(date +%T)"
