#!/bin/bash
cd ~/projects/raceline_ext/gen1203
./gen_asym.sh a_stored.txt a_mlts_cc 0.20 > gen_asym_cc.log 2>&1
./gen_wien_a.sh a_stored.txt 10 > gen_wien_a.log 2>&1
~/venv/f1tenth/bin/python eval1203.py --root mlts_cc=$PWD/sets/a_mlts_cc --root wien=$PWD/sets/a_wien --rels a_stored.txt --seeds 3 --workers 26 --out a_last.json > a_last.log 2>&1
python3 select1203.py a_all.json a_fb.json a_last.json --no_time_rule --out a_choice_final.json > a_sel_final.txt 2>&1
echo "== chain2 done $(date +%T)"
