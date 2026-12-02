#!/bin/bash
cd "$(dirname "$0")"
clr() { case "$1" in Qualify1202*) echo 0.35;; Qualifier2026Photo*) echo 0.30;; *) echo 0.45;; esac; }
mkdir -p mlts chk_mlts
for t in tracks/*.npz; do
  n=$(basename "$t" .npz); c=$(clr "$n")
  for g in ellipse box; do
    ( out=$(OMP_NUM_THREADS=1 timeout 900 ~/venv/raceopt311/bin/python mlts_side.py ref/$n.csv mlts/${n}__$g.csv --clr $c --ggv $g --track $t 2>&1 | grep -E "^MLTS|Error" | tail -1)
      j=$(~/venv/f1tenth/bin/python ourside.py check $t $c mlts/${n}__$g.csv chk_mlts/${n}__$g.npz 2>&1 | tail -1)
      echo "{\"track\":\"$n\",\"type\":\"mlts_$g\",\"msg\":\"$out\",\"res\":$j}" >> mlts_results.jsonl ) &
  done
done
wait
