#!/bin/bash
# 12/05 race lines for the 12/04 car (6b9c1d2: left R 0.90 / right R 0.95, accel 4.3 / brake 4.5, gate sim = 12/04 car).
# MLTS -> +0.10 -> +0.20 clearance; never the old (12/01) line: a track with no MLTS line at all is left out (fail_*.txt)
cd ~/projects/raceline_ext/gen1203
PY=~/venv/f1tenth/bin/python
export GATE_CONFIG=configs/task/f1tenth_preview_1205_gate.yaml   # 12/04 car sim, older accel / brake (expert artefact)
rm -f fail_b_*.txt  # (resume-safe: generation skips finished tracks)
./gen_asym.sh all_rels.txt b_mlts 0 > gen_b.log 2>&1
echo "gen done $(date +%T) failed $(cat fail_b_mlts.txt 2>/dev/null | wc -l)"
$PY eval1203.py --root mlts=$PWD/sets/b_mlts --seeds 3 --workers 26 --out b_all.json > b_all.log 2>&1
python3 select1203.py b_all.json --no_time_rule --fallback_list b_fb.txt --out b_choice_A.json > b_sel_A.txt 2>&1
echo "fallback $(wc -l < b_fb.txt) $(date +%T)"
./gen_asym.sh b_fb.txt b_mlts_c 0.10 > gen_b_c.log 2>&1
$PY eval1203.py --root mlts_c=$PWD/sets/b_mlts_c --rels b_fb.txt --seeds 3 --workers 26 --out b_fb.json > b_fb.log 2>&1
python3 select1203.py b_all.json b_fb.json --no_time_rule --fallback_list b_left.txt --out b_choice_B.json > b_sel_B.txt 2>&1
echo "left $(wc -l < b_left.txt) $(date +%T)"
./gen_asym.sh b_left.txt b_mlts_cc 0.20 > gen_b_cc.log 2>&1
$PY eval1203.py --root mlts_cc=$PWD/sets/b_mlts_cc --rels b_left.txt --seeds 3 --workers 26 --out b_left.json > b_left.log 2>&1
python3 select1203.py b_all.json b_fb.json b_left.json --no_time_rule --out b_choice.json > b_sel.txt 2>&1
echo "== chain done $(date +%T)"
