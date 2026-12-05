#!/bin/bash
# 12/05 main run (runs until stopped), after the candidate comparison on the current maps (results/cmp1205):
#   B = cmp1205/2: moving starts 0.2, C = cmp1205/3: moving starts 0.3 (both GAE 0.98, 12/04-car sim, 30 M steps from RMA9).
#   pick:  rma_pick_1205.py (mean success on the evaluation sets, then summed time)
#   main:  the winner's 30 M checkpoint continues on the NEW race-line maps (algo_idx 1), its moving-start setting +
#          car-matched localization jumps (sim_override_1204_car_main*.yaml), weak race-line / imitation pull at the start
#          (the lines changed; both decay to 0 in ~5 M steps), 1e9 steps (= until stopped), evaluation + checkpoint
#          eval<N>M.pt every 25 M, track-set rotation every 30 M.
# Usage (src/f1tenth):  ./rma_main_1205.sh TRACKSET      (e.g. .../installation_1205: the 12/05 MLTS race lines only)
#   training: every family from TRACKSET only (the first map root is an empty folder: the old `installation` lines are
#             tighter than the car can turn: hall 98 %, short 52 %, gen 29 % of the tracks have a right radius < 0.91 m)
#   evaluation: eval / worst / hall / short / open from TRACKSET (F1_TRACK_DIR), qualify (Qualify1202 fwd / rev, caps
#             8 / 6 / 5 / 4) and style (56 held-out 2025-style courses) from TRACKSET (F1_EVAL_ROOT), real = Practice1126b.
#   Logs: results/rma_main1205/
set -u
cd "$(dirname "$0")"
TS=$(realpath "${1:?track set folder}")
mkdir -p maps_none
ROOTS=$PWD/maps_none:$TS
export F1_TRACK_DIR=$TS/maps_gen F1_EVAL_ROOT=$TS
PY=/home/daehyeok/venv/f1tenth-gpu/bin/python
R=results/rma_main1205; mkdir -p "$R"
read -r WIN CC < <($PY rma_pick_1205.py results/cmp1205/2 results/cmp1205/3 2>> "$R/runs.log")
[ -f "$WIN/adapt/last.pt" ] || { echo "pick failed" | tee -a "$R/runs.log"; exit 1; }
case "${WIN##*/}" in
  2) OV=configs/task/sim_override_1204_car_main.yaml ;;
  3) OV=configs/task/sim_override_1204_car_main_ap03.yaml ;;
esac
echo "start from $WIN (crash cost $CC), $OV" | tee -a "$R/runs.log"
CMD=$($PY rma_continue_1205.py --name rma_main1205 --algo_idx 1 --maps "$ROOTS" --override "$OV" \
      --from_ckpt "$WIN/adapt/last.pt" --crash_start "$CC" --steps 1e9 --eval_every 25e6 --rotate 30e6 --map_max 150 \
      --real "$TS/maps_real/Practice1126b.npz" "$TS/maps_real/Practice1126b_rev.npz")
echo "$CMD" > "$R/cmd_1.sh"
echo "run 1 start $(date '+%m-%d %T')" | tee -a "$R/runs.log"
eval "${CMD/python /$PY }" > "$R/train_1.log" 2>&1
echo "run 1 end $(date '+%m-%d %T') exit $?" | tee -a "$R/runs.log"
