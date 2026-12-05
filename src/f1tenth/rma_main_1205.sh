#!/bin/bash
# 12/05 overnight main run: two RMA9 continuations one after the other on the new race-line maps.
#   run 1 (algo_idx 1): sim_override_1204_car_main.yaml      moving starts 0.2 (A/B-verified) + GAE 0.98 + car PF jumps
#   run 2 (algo_idx 2): sim_override_1204_car_main_ap03.yaml same, moving starts 0.3
# Both: 150 M steps, evaluation + checkpoint (eval<N>M.pt) every 25 M, track-set rotation every 30 M.
# Usage (src/f1tenth):  ./rma_main_1205.sh ROOT1:ROOT2 [TRACK_DIR]     (installation-style map roots, F1_MAP_ROOTS)
#   TRACK_DIR = generated-course folder (F1_TRACK_DIR), default ROOT2/maps_gen
set -u
cd "$(dirname "$0")"
ROOTS=${1:?map roots ROOT1:ROOT2}
TRACK_DIR=${2:-${ROOTS##*:}/maps_gen}
PY=/home/daehyeok/venv/f1tenth-gpu/bin/python
OUT=results/rma_main1205; mkdir -p "$OUT"
export F1_TRACK_DIR="$TRACK_DIR"
for run in "1 configs/task/sim_override_1204_car_main.yaml" "2 configs/task/sim_override_1204_car_main_ap03.yaml"; do
  set -- $run
  CMD=$($PY rma_continue_1205.py --name rma_main1205 --algo_idx "$1" --override "$2" --maps "$ROOTS" \
        --steps 150e6 --eval_every 25e6 --rotate 30e6)
  echo "run $1 start $(date '+%m-%d %T')  $2" | tee -a "$OUT/runs.log"
  echo "$CMD" > "$OUT/cmd_$1.sh"
  eval "${CMD/python /$PY }" > "$OUT/train_$1.log" 2>&1
  echo "run $1 end $(date '+%m-%d %T') exit $?" | tee -a "$OUT/runs.log"
done
