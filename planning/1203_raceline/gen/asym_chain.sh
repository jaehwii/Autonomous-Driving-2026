#!/bin/bash
# after per-side generation: gate MLTS vs old line (12/04 sim: left lock 0.39, understeer-compensated expert), then
# conservative MLTS (+0.10) for the tracks MLTS does not finish cleanly, then select
cd ~/projects/raceline_ext/gen1203
I=~/projects/Autonomous-Driving-2026-codex-training/src/f1tenth
until grep -q "== done" gen_asym.log; do sleep 60; done
~/venv/f1tenth/bin/python eval1203.py --root stored=$I/installation_1201 --root mlts=$PWD/sets/a_mlts --seeds 3 --workers 26 --out a_all.json > a_all.log 2>&1
python3 select1203.py a_all.json --no_time_rule --fallback_list a_fb.txt --out a_choice_A.json > a_sel_A.txt 2>&1
echo "fallback $(wc -l < a_fb.txt) $(date +%T)"
./gen_asym.sh a_fb.txt a_mlts_c 0.10 > gen_asym_c.log 2>&1
~/venv/f1tenth/bin/python eval1203.py --root mlts_c=$PWD/sets/a_mlts_c --rels a_fb.txt --seeds 3 --workers 26 --out a_fb.json > a_fb.log 2>&1
python3 select1203.py a_all.json a_fb.json --no_time_rule --fallback_list a_left.txt --out a_choice.json > a_sel.txt 2>&1
echo "== chain done $(date +%T)"
