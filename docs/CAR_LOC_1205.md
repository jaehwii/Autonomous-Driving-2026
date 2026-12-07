# 12/05 위치추정 개선: 실차에서 쓰는 법 (어느 PC에서든)

위치추정이 어떻게 동작하는지 전체 설명은 [`docs/LOCALIZATION_OVERVIEW.md`](LOCALIZATION_OVERVIEW.md)에 있습니다.

브랜치: **`claude/1205-car-next`** (다음 주행용, `claude/1205-loc-improve` + VESC 펄스 제한 A/B). 차 브랜치 `gpu-sim-car` 위에 아래를 더했습니다.
1. **`loc_async`**: 위치추정을 별도 스레드에서 돌려, 정책이 매 스캔(초당 40번, 시뮬레이터와 같음) 돕니다.
   - 켜기 전에는 정책이 위치추정을 기다려서 초당 23–26번만 돌았습니다.
2. **파티클 필터 개선**: a3 0.25, 멈춤 감지 스캔 비교, 오도메트리 쪽 파티클 5 %, 재인식 1 m 검증.
   - 오프라인 결과: 유효인데 1 m 넘게 틀림 5.2 → 2.1 %
   - 자세한 내용: `src/f1tenth/LOCALIZATION_PF_1205.md`
3. **(12/07) 계산 속도**: ICP의 최근접 벽 찾기를 미리 계산한 격자로 교체.
   - PC 3.0 → 1.9 ms, Jetson 추정 41 → 26 ms, 위치추정 주기 24 → 38 Hz
   - 오프라인 결과: 1 m 넘게 틀림 2.5 → 1.6 %
   - 차에서 agent 탭 로그의 위치추정 스텝 시간(`step ... ms`)이 25 ms 근처인지 확인해 주세요. 30 ms를 넘으면 알려 주세요.
4. **(12/07) 진행 방향 제약**: 코스를 거꾸로 보는 위치 후보의 점수를 1/100로 낮춥니다.
   - 헤어핀 구역에서 옆 통로를 거꾸로 달리는 것으로 착각하는 경우가 남은 오류의 54 %였습니다.
   - 오프라인 결과: 1 m 넘게 틀림 1.6 → 0.9 %, 0.5 m 넘게 틀림 2.6 → 1.8 %, 유효 87.9 → 89.1 %
   - 달리는 방향은 시작할 때 차가 보는 방향으로 정해집니다(`_rev` 코스도 자동). 충돌 뒤 실제로 돌아선 경우를 위해 완전히 막지는 않습니다.
5. **(12/07) 스캔 묶음 비교**: 최근 2.4 m 동안의 스캔 4장을 바퀴 오도메트리로 현재 위치 뒤에 이어 붙여, 그것들도 맵 벽에 맞는지 확인합니다. 0.45초 정도 계속 안 맞으면 위치를 무효로 하고 다시 찾습니다.
   - 스캔 한 장은 비슷한 다른 곳이나 차가 박힌 벽에도 잘 맞지만, 지나온 몇 m(직전 코너)는 맞지 않습니다.
   - 오프라인 결과: 1 m 넘게 틀림 0.91 → 0.18 %, 0.5 m 넘게 틀림 1.84 → 0.58 %
   - 달리는 중 유효 비율은 97.4 → 96.9 %로 거의 그대로입니다. 벽에 박혀 바퀴만 돌 때는 유효를 대부분 끄고(85 → 42 %), 그때 틀린 위치를 내보내던 시간은 11.1 → 1.6 %로 줄었습니다.
   - 계산 시간 약 +8 % (Jetson 추정 약 29 ms)

## 1. 받기 (처음 쓰는 PC)
```bash
cd ~/Autonomous-Driving-2026        # 저장소 위치
git fetch origin
git checkout claude/1205-car-next
git pull
```

## 2. 달리기 (설정 수정 없이 바로)
아래 차 설정에는 이미 `loc_async: true`가 들어 있습니다: `agent_preview_rma9.yaml`, `agent_preview_rma_next.yaml`, `agent_preview_p39.yaml`, `agent_preview_p39ramp.yaml`, `agent_preview_p39fb.yaml`. 위치추정 개선은 코드 기본값이라 설정에 넣을 것이 없습니다.
```bash
MODEL=preview_rma9 tools/drive_session.sh       # RMA9 (12/04 차 설정)
MODEL=preview_p39ramp tools/drive_session.sh    # p39 랩마다 속도 올리기
MODEL=preview_rma_next tools/drive_session.sh   # 다음 RMA 모델 (조향 배율 1.0, 새 모델 전용)
tools/drive_session.sh --finish                  # 끝: 정지 + 로그 받기 + 평가
```
- `drive_session.sh`가 지금 브랜치를 GitHub에 올립니다.
- 차의 `git pull`이 이 커밋에 못 미치면, 이 PC에서 SSH로 직접 밀어 넣고 차의 브랜치를 앞으로 당깁니다(`tools/deploy_car.sh`). 이 브랜치는 `gpu-sim-car`에서 이어지므로 그대로 진행됩니다.
- 빌드는 따로 필요 없습니다. 바뀐 것은 yaml과 파이썬 코드입니다. 차에서 예전 코드가 돌면 `tools/deploy_car.sh --build`를 한 번 실행합니다.

## 2-1. VESC 고장 4 A/B (펄스 제한, 같은 배터리에서 번갈아)
위치추정 개선은 두 설정 모두에 들어 있습니다. 두 설정의 차이는 저속 펄스 제한 하나입니다(감속 6 + jerk 40은 12/04와 같이 둘 다 켬).
```bash
MODEL=preview_rma9_nopulse tools/drive_session.sh   # 펄스 제한 끔
MODEL=preview_rma9_pulse tools/drive_session.sh     # 펄스 제한 켬 (2.0-4.4 m/s 구간의 짧은 가속->감속을 평평하게)
python3 tools/pulse_ab.py logs/run_..._extracted:off logs/run_..._extracted:on   # 고장 4 횟수/위치, 랩타임
```
- 시뮬레이터: 제한 구간 안의 가속->감속 128 -> 8회, 완주율 같음, 랩 +0.3-0.6 s (2랩).
- 켜는 쪽이 고장이 확실히 줄면, 새 모델 설정(`agent_preview_rma_next.yaml`)에도 `pulse_cap: true`를 넣고 학습 시뮬레이터에도 같은 함수를 넣습니다.

## 3. 주행 중 볼 것
- 정책이 초당 40번 가까이 도는지 (agent 탭 로그, `tools/eval_drive.py` 결과)
- (14, −3) 코너, 헤어핀에서 위치가 튀거나 멈추지 않는지 (`--loc` 창)
- 위치가 "유효하지 않음"이라 LiDAR 전용 모델로 넘어가는 시간이 너무 길지 않은지

## 4. 문제가 생기면 하나씩 끄기
차 설정 yaml의 `agent_node.ros__parameters` 아래에 한 줄씩 넣습니다. 빌드 없이 다음 실행부터 적용됩니다.

| 증상 | 넣을 줄 |
|---|---|
| 정책 주기나 지연이 이상함 | `loc_async: false` (예전 방식) |
| 유효 시간이 너무 짧음 (LiDAR 모델이 너무 오래 운전) | `pf_confirm_path: 0.0` |
| 위치가 이상하게 튐 | `pf_inject_odom: 0.0`, `pf_stuck_test: 'false'` |
| 차를 코스 반대로 돌려 세운 뒤 위치를 못 잡음 | `pf_dir_prior: 'false'` (따옴표 필요) |
| 달리는 중에 위치가 자주 무효가 됨 | `pf_ms_check: 'false'` (따옴표 필요) |

agent 탭 시작 로그의 `[preview] particle filter {...}` 줄에서 실제로 적용된 값을 확인할 수 있습니다.

## 5. 오프라인 재검증 (PC, 학습 없음)
```bash
PY=~/venv/f1tenth/bin/python   # numpy, pandas, scipy 있는 파이썬
# 새 로그의 기준 위치 만들기 (logs/pf_gt/ 에 저장, 12/02-12/04 로그 13개는 이미 있음)
$PY tools/pf_gt_reference.py logs/run_MMDD_HHMM_extracted --out logs/pf_gt
# 새 설정 vs 이전 설정
$PY tools/pf_eval_gt.py --logs logs/run_MMDD_HHMM_extracted --seeds 0 1 2 --out /tmp/pfeval --gt-dir logs/pf_gt \
  --variants '{"new": {"n_particles": 1000}, "old": {"n_particles": 1000, "inject_odom": 0, "confirm_path": 0, "stuck_test": false, "dir_prior": false, "ms_check": false}}'
```
핵심 지표는 `wrong1`입니다. 위치가 유효로 표시되는데 실제로는 1 m 넘게 틀린 시간의 비율이고, 이 상태에서 벽에 박힙니다.
