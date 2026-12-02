#!/bin/bash
# ref -> TUM (iqp, mincurv, shortest) -> our checks. Per track clearance as used for production lines.
cd "$(dirname "$0")"
F=~/venv/f1tenth/bin/python
R=~/venv/raceopt/bin/python
clr() { case "$1" in Qualify1202*) echo 0.35;; Qualifier2026Photo*) echo 0.30;; *) echo 0.45;; esac; }
mkdir -p ref tum chk
for t in tracks/*.npz; do
  n=$(basename "$t" .npz); c=$(clr "$n")
  $F ourside.py ref "$t" "$c" ref/$n.csv || continue
  w=$(python3 -c "print(2*$c)")
  for typ in mincurv_iqp mincurv shortest_path; do
    s=$(cd /tmp && OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MPLBACKEND=Agg timeout 600 $R ~/projects/raceline_ext/bench/tumside.py ~/projects/raceline_ext/bench/ref/$n.csv ~/projects/raceline_ext/bench/tum/${n}__$typ.csv --type $typ --w_veh $w 2>&1 | tail -1)
    j=$($F ourside.py check "$t" "$c" tum/${n}__$typ.csv chk/${n}__$typ.npz 2>&1 | tail -1)
    echo "{\"track\":\"$n\",\"type\":\"$typ\",\"sec\":\"$s\",\"res\":$j}"
  done
done
