# 12/02 실차 측정 계획: 새 모터의 가속·제동·횡가속 한계와 속도 보정

## 왜 재나

모터를 교체하고 속도 PID를 다시 맞췄습니다. 11/26 값은 예전 모터 기준이라 새 모터로 다시 재야 합니다.
이 값들로 **시뮬레이터, 학습 속도표, 레이스 라인**(`tools/mintime_raceline.py`)을 한 번에 맞춘 뒤 학습을 시작합니다.

| 항목 | 지금 쓰는 값 | 근거 (11/26, 예전 모터) | 내일 확인할 것 |
|---|---|---|---|
| 가속 | **4.0** m/s² | 2–4 m/s에서 5.0–5.6 유지, 바퀴 헛돎 있음 (`tools/limits_from_log.py`) | 새 모터의 가속, **4 m/s 이상**의 가속 (아직 데이터 없음) |
| 제동 | 3.7 m/s² | 3.7–6.0이지만 바퀴 잠김 5–10초/주행, VESC 고장 4(과전류)로 제동 끊김 | 바퀴 잠김과 고장 4 없이 나오는 제동, 제동 전류가 −20 ~ −30 A까지 가는지 |
| 횡가속 | 6.0 m/s² | 유지 최대 4.9–6.0, 미끄러짐 없음, 아직 증가 중(한계 아님) | **미끄러지기 시작하는 값** 또는 상한을 올려도 더 안 오르는 값 |
| 속도 보정 | `speed_to_erpm_gain` 3100 | 실제 속도가 바퀴 속도보다 3–6 % 빠름 | 새 모터에서 실제/바퀴 속도 비율 |
| 조향 지연 | 0.12 s (시뮬레이터 기준) | 11/26 기록 0.08–0.12 s (명령 → 실제 회전율이 가장 잘 맞는 시간차) | 새 모터·속도에서도 같은지 |

**조향 지연으로 레이스 라인의 조향 조건을 정합니다** (12/01 시뮬레이터 시험: 조건을 완화하면 0.6–0.8 % 더 빠르지만
완주 1/24 감소):
- 0.10 s 이하 → 완화 (`--steer_share 1.0 --rate_share 0.9`): 더 급하게 꺾는 라인
- 0.10–0.13 s → 완화하되 코스별 관문으로 완주가 떨어지는 코스만 지금 설정으로
- 0.13 s 초과 → 지금 설정 (`--steer_share 0.95 --rate_share 0.7`) 유지

**값을 정하는 규칙 (측정 뒤 Claude가 적용):** 미끄러짐이나 고장 없이 반복해서 나온 값의 약 85 %를 계획값으로 씁니다.
측정값이 한계가 아니라 하한일 때는(더 빨리 달리면 더 나올 때) 그 값 그대로를 넘지 않습니다.

---

## 0. 출발 전 (PC, 10분)

```bash
cd ~/Autonomous-Driving-2026 && git pull
ssh jowonjun@10.106.0.73 true
```
- **새 모터 정보를 이 문서 맨 아래 "기록" 표에 적어 주세요:** 모델명, VESC Motor Setup Wizard 결과(R, L, λ), 새 속도 PID(Kp, Ki, Kd), 전류 설정. 시뮬레이터에 넣을 때 필요합니다.
- VESC 보호 설정(Absolute Max, 전류 한계)은 조교와 정한 값 그대로 둡니다. 이 계획은 그 설정을 바꾸지 않습니다.
- 배터리 완충, LiDAR 수평(정면 빔이 바닥을 치면 1번 시험이 틀어짐, 11/24), 줄자.

## 1. 속도 보정 + 직선 가속·제동 (40분) — 가장 먼저

평평한 벽을 향한 직선이 필요합니다. 5 m/s 시험은 약 13 m.
```bash
tools/drive_session.sh --speed 2 3 4 5        # 마지막 탭에서 속도마다 Enter (s = 건너뛰기, q = 끝)
tools/drive_session.sh --finish --speed       # 정지 + 기록 가져오기 + tools/speed_analysis.py
```
- 속도마다 **2–3번**. 4·5 m/s는 공간이 될 때만 합니다(계획 거리가 화면에 나옴).
- 결과에서 볼 것:
  - `true speed = X x odom` → `speed_to_erpm_gain` 제안값. 3 % 넘게 다르면 `vesc.yaml`에 반영합니다(Claude가 확인 후).
  - `accel_wall`, `brake_wall`: **벽 거리로 잰 가속·제동(바퀴 미끄러짐 없음)**. `accel`·`brake`(바퀴 속도)가 이보다 크면 바퀴가 헛돌거나 잠긴 것입니다.
- 제동 때 **고장 4(과전류)**가 나는지: 결과 기록의 `sensors_core.csv` `fault_code`로 Claude가 확인합니다. 차가 제동 중 갑자기 굴러가면 메모해 주세요.

## 2. 코스 지도 확인 (0–30분)

- 코스가 11/26 `Practice1126b`와 같으면 그대로 씁니다(`agent_preview.yaml`의 `course`/`map_dir`).
- 바뀌었으면 지도를 다시 땁니다(`CAR_PLAN_1126.md` 2절): `tools/map_session.sh` → 3바퀴 → `tools/map_session.sh --finish Practice1202` → commit / push.

## 2-1. 공식 예선 코스 지도 (가능하면 최우선, 30분)

예선 코스를 딸 수 있으면 **이게 가장 중요한 데이터**입니다. 이 코스와 그 변형들로 학습합니다.
```bash
tools/map_session.sh                         # 지도용 IL 11, 2 m/s, 3바퀴 이상 (TELEOP s -> agent Enter -> r)
tools/map_session.sh --finish Qualify1202    # 지도 + 코스(양방향) + 시뮬레이터 확인
git add -f maps/run_1202_* src/f1tenth/installation/maps_real/Qualify1202* src/f1tenth_ros/f1tenth_stack/config/agent_preview*.yaml
git commit -m "map: qualifying course 12/02" && git push
```
- 확인 4가지는 `CAR_PLAN_1126.md` 2절과 같습니다(벽 한 겹, 흰 영역이 통로만, expert 완주, 줄자로 통로 폭 3–4곳).
- **줄자 값과 사진(코스 전체, 좁은 곳, 헤어핀)**을 남겨 주세요. 변형 맵의 폭 범위를 정하는 데 씁니다.
- 출발 위치(우리 차와 상대 차)도 알 수 있으면 적어 주세요. 같은 코스에서 서로 다른 지점에서 출발합니다.
- 예선 코스에서 3번 자동 속도 증가를 하면 한계 측정과 그 코스 기록을 한 번에 얻습니다(공간과 시간이 허락하면).

## 3. 코스 주행 자동 속도 증가: 횡가속·가속·제동 한계 (40분)

위치 정보 모델로 상한을 4.0에서 15초마다 0.5씩 8.0까지 올립니다(`agent_preview.yaml`: `speed_ramp_start 4.0`, `speed_ramp_step 0.5`, `speed_ramp_every 15`, `speed_ramp_max 8.0`, 11/26부터 켜져 있음).
```bash
MODEL=preview tools/drive_session.sh                 # 차를 출발 자리에 놓고 시작
MODEL=preview tools/drive_session.sh --loc           # 다른 터미널: 위치 OK 확인 후 TELEOP r
tools/drive_session.sh --finish
```
- **멈추는 기준 (TELEOP `s`):** 코너에서 차가 바깥으로 미끄러질 때, 벽에 닿을 때, 제동이 끊겨 굴러갈 때. 그때의 상한을 메모해 주세요.
- 2–3번 반복합니다(배터리 확인). 미끄러지기 시작한 상한이 같으면 그게 횡가속 한계입니다.
- **끝나면 `agent_preview.yaml`의 `speed_ramp_start`를 0으로** 바꿔야 일반 주행이 됩니다.
- 분석 (PC, Claude가 해도 됨):
  ```bash
  python3 tools/limits_from_log.py logs/run_1202_XXXX_extracted maps/run_1126_1718 \
      --track src/f1tenth/installation/maps_real/Practice1126b.npz --png limits_XXXX.png
  ```
  지도·코스는 3번에서 쓴 것으로 바꿉니다. 결과: 실제/바퀴 속도 비율, 속도별 가속, 고장 없는 제동, 횡가속, 바퀴 헛돎·잠김 시간, **조향 지연**.

## 4. (시간이 남으면) LiDAR 전용 모델 비교 (20분)

```bash
MODEL=ilppo tools/drive_session.sh        # 상한 4 → 6, 각 3바퀴
```
- 새 모터에서 11/26과 같은 상한으로 비교합니다(11/26: 상한 4 깨끗, 6에서 충돌).

## 5. 끝나면

```bash
tools/drive_session.sh --fetch-all run_1202                      # 차에만 남은 기록이 있으면 모두
git add -f logs/run_1202_*_extracted && git commit -m "car 12/02 logs" && git push
```
- 메시지에 남길 것: 각 주행의 모델·상한, 미끄러지거나 벽에 닿은 곳과 상한, 제동이 끊긴 순간, 모터 온도나 냄새 이상.

## 6. 그다음 (Claude)

1. `speed_analysis.py`(직선)와 `limits_from_log.py`(코스)로 가속·제동·횡가속·속도 보정값을 정리합니다.
2. 위 규칙으로 계획값을 정해 시뮬레이터(`sim2real.a_max`, `a_brake`, 마찰 기준과 범위 축소)와 학습 속도표를 맞춥니다.
3. 같은 값으로 모든 코스의 레이스 라인을 다시 만들고(`tools/mintime_raceline.py --a_lat --a_acc --a_brake`) 시뮬레이터로 검증합니다.
4. **예선 코스 변형 맵:** 딴 예선 코스에서 벽 위치를 ±5–15 cm씩 밀고(다른 차들이 부딪혀 벽이 밀리는 경우), 통로 폭과 튜브 벽의 굴곡을
   조금씩 바꾼 변형 수십–백여 개를 양방향으로 만들고, 같은 한계값으로 레이스 라인을 만듭니다. 일부는 평가 전용으로 남깁니다.
   학습 비중을 크게(예: 20–30 %) 주되, 다른 코스 계열도 섞어 한 코스에만 맞춰지지 않게 합니다.
5. 결과를 가지고 학습 방향을 같이 정합니다.

## 대략의 시간

| 순서 | 시간 |
|---|---|
| 0 준비 | 10분 |
| 1 직선 가속·제동·속도 보정 | 40분 |
| 2 지도 (코스가 바뀐 경우만) | 0–30분 |
| 2-1 예선 코스 지도 (가능하면) | 30분 |
| 3 자동 속도 증가 | 40분 |
| 4 LiDAR 모델 비교 (선택) | 20분 |
| 합계 | 약 1.5–2.5시간 |

시간이 부족하면 **2-1(예선 지도) → 1 → 3** 순서로 하고 나머지는 생략합니다.

## 기록 (차에서 채워 주세요)

| 항목 | 값 |
|---|---|
| 새 모터 모델 | |
| VESC wizard R / L / λ | |
| 속도 PID Kp / Ki / Kd | |
| Motor current max / brake / Absolute max | |
| 직선 시험에서 고장 4 발생 여부 | |
| 자동 속도 증가: 미끄러지기 시작한 상한 | |
