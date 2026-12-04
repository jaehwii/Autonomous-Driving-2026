#!/bin/bash
# TU Wien lines for LIST (clearance = family base + 0.10, CMA-ES seeded from centre line and MLTS line) into sets/wien
LIST=$(realpath $1)
cd ~/projects/raceline_ext/gen1203
S=~/projects/Autonomous-Driving-2026-codex-training/src/f1tenth/installation_1201
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
while read r; do
  case $r in
    maps_style_1203/qual/*) cl=0.40;;
    maps_real/*|maps_style_1203/q1202/*) cl=0.45;;
    *) cl=0.55;;
  esac
  printf '%s\0%s\0' "$r" "$cl"
done < $LIST | xargs -0 -n 2 -P ${2:-10} bash -c 'mkdir -p sets/a_wien/$(dirname $1); timeout 900 ~/projects/raceline_ext/bench/challengers/.venv/bin/python wien1203.py '$S'/$1 sets/a_wien/$1 --clearance $2 --init sets/a_mlts/$1 --kmax 1.05 2>/dev/null | tail -1' _
echo "== done $(date +%T)"
