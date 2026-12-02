#!/bin/bash
cd "$(dirname "$0")"
clr() { case "$1" in Qualify1202*) echo 0.35;; Qualifier2026Photo*) echo 0.30;; *) echo 0.45;; esac; }
rm -f forza_results.jsonl
for t in tracks/*.npz; do
  n=$(basename "$t" .npz); c=$(clr "$n")
  ( out=$(cd /tmp && MPLBACKEND=Agg OMP_NUM_THREADS=1 timeout 300 ~/venv/forza/bin/python ~/projects/raceline_ext/bench/forza_side.py ~/projects/raceline_ext/bench/$t ~/projects/raceline_ext/bench/forza/$n.csv --clr $c 2>&1 | grep -E "FORZA|Error|IQP: iteration|exceeded" | tail -2 | tr '\n' ' ' | tr '"' "'")
    j=$(~/venv/f1tenth/bin/python ourside.py check $t $c forza/$n.csv chk_forza/$n.npz 2>&1 | tail -1)
    [ -f chk_forza/$n.npz ] && ln -sf $PWD/chk_forza/$n.npz sets/forza/$n.npz
    echo "{\"track\":\"$n\",\"msg\":\"$out\",\"res\":${j:-null}}" >> forza_results.jsonl ) &
done
wait
