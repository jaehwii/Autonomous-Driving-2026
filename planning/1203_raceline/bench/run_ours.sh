#!/bin/bash
cd "$(dirname "$0")"
clr() { case "$1" in Qualify1202*) echo 0.35;; Qualifier2026Photo*) echo 0.30;; *) echo 0.45;; esac; }
for t in tracks/*.npz; do
  n=$(basename "$t" .npz); c=$(clr "$n")
  ( s=$(date +%s); OMP_NUM_THREADS=1 ~/venv/f1tenth/bin/python ~/Autonomous-Driving-2026/tools/mintime_raceline.py "$t" --out ours/$n --clearance $c --a_acc 4.0 > ours/$n.log 2>&1; echo "$n $(( $(date +%s)-s ))" >> ours/times.txt ) &
done
wait
