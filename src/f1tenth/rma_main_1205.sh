#!/bin/bash
# 12/05 main run (runs until stopped): RMA9 continued on the new race-line maps, sim matched to the 12/04 car.
#   stage 1: two candidates one after the other, 50 M steps each (evaluation at 25 and 50 M)
#            1 = sim_override_1204_car_main.yaml (moving starts 0.2, A/B-verified), 2 = ..._ap03.yaml (moving starts 0.3)
#   pick:    rma_pick_1205.py (mean success on the evaluation sets, then summed time)
#   stage 2: the winner continues from its 50 M checkpoint (algo_idx 3), no race-line / imitation pull, 1e9 steps
#            (= until stopped), evaluation + checkpoint eval<N>M.pt every 25 M, track-set rotation every 30 M
# Usage (src/f1tenth):  ./rma_main_1205.sh ROOT1:ROOT2 [TRACK_DIR]     (installation-style map roots, F1_MAP_ROOTS)
#   TRACK_DIR = generated-course folder (F1_TRACK_DIR), default ROOT2/maps_gen. Logs: results/rma_main1205/
set -u
cd "$(dirname "$0")"
ROOTS=${1:?map roots ROOT1:ROOT2}
export F1_TRACK_DIR=${2:-${ROOTS##*:}/maps_gen}
PY=/home/daehyeok/venv/f1tenth-gpu/bin/python
R=results/rma_main1205; mkdir -p "$R"
OV=(configs/task/sim_override_1204_car_main.yaml configs/task/sim_override_1204_car_main_ap03.yaml)
run() {   # run IDX OPTIONS...
  local idx=$1; shift
  local cmd; cmd=$($PY rma_continue_1205.py --name rma_main1205 --algo_idx "$idx" --maps "$ROOTS" --eval_every 25e6 --rotate 30e6 "$@")
  echo "$cmd" > "$R/cmd_$idx.sh"
  echo "run $idx start $(date '+%m-%d %T')  $*" | tee -a "$R/runs.log"
  eval "${cmd/python /$PY }" > "$R/train_$idx.log" 2>&1
  echo "run $idx end $(date '+%m-%d %T') exit $?" | tee -a "$R/runs.log"
}
run 1 --override "${OV[0]}" --steps 50e6
run 2 --override "${OV[1]}" --steps 50e6
read -r WIN CC < <($PY rma_pick_1205.py "$R/1" "$R/2" 2>> "$R/runs.log")
[ -f "$WIN/adapt/last.pt" ] || { echo "pick failed" | tee -a "$R/runs.log"; exit 1; }
K=${WIN##*/}
echo "winner run $K (crash cost $CC) -> stage 2" | tee -a "$R/runs.log"
run 3 --override "${OV[$((K - 1))]}" --from_ckpt "$WIN/adapt/last.pt" --crash_start "$CC" --no_pull --steps 1e9
