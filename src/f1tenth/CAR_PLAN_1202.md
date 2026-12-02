# 12/02 실차 측정 계획: 새 모터의 가속·제동·횡가속 한계와 속도 보정

> 학습 결과·문제점·개선 방향·정밀 측정 목록: `RESULTS_1202_TRAINING.md` (12/02 18:20)

## ★ 오늘 꼭 할 것 (12/02 오후 정리, 순서대로)

| # | 할 일 | 왜 | 어디 |
|---|---|---|---|
| 1 | **예선 코스 지도 따기 (필수)** + 새 레이스 라인 만들기 | 이 코스와 변형으로 대회용 학습. 새 모델은 새 생성기 라인으로 학습됨 | 2-1절, 아래 A |
| 2 | **횡가속(코너 그립) 한계** = 후보 1순위 모델로 자동 속도 증가 | **어느 모델을 쓸지가 이 값으로 정해짐** (아래 B) | 3절, 아래 B |
| 3 | **조향 지연** (2번 기록에서 자동 계산) | 레이스 라인 조향 제한을 풀지 결정 | 3절 분석 |
| 4 | 직선 가속·제동 + 속도 보정 + **속도 제어 반응** | 시뮬레이터·속도표 값. 시뮬레이터는 가속 = 10 × (명령 − 현재 속도)라 정책이 직선에서 2 m/s²만 씀; 실차 VESC 반응이 더 빠르면 시뮬레이터를 맞춤 | 1절 (기록에서 Claude가 계산) |
| 5 | 후보 모델 예선 코스 주행 (상한 4 → 6 → 8) | 실차 랩타임과 완주 | 아래 C |
| 6 | 기록 가져와 push, 줄자·사진 | 다음 학습 (예선 변형 맵, 마찰 범위) | 5절 |

시간이 모자라면 **1 → 2 → 5 → 4** 순서. 1(예선 지도)과 2(횡가속)는 빼지 않습니다.

### A. 예선 코스 레이스 라인 (지도 딴 직후, PC 약 3분)

새 후보 모델(PPO 37–39)은 `tools/mintime_raceline.py`(최소 랩타임 생성기) 라인으로 학습했습니다. `map_session.sh --finish`가
만드는 코스 파일의 라인은 예전 방식이므로 바꿔 줍니다.
```bash
python3 tools/mintime_raceline.py src/f1tenth/installation/maps_real/Qualify1202.npz \
    src/f1tenth/installation/maps_real/Qualify1202_rev.npz --out /tmp/q1202 \
    --clearance 0.50 --a_lat 6.0 --a_acc 4.0 --a_brake 3.7          # 코스당 약 1분, 결과마다 "ok" 확인
cp /tmp/q1202/Qualify1202*.npz src/f1tenth/installation/maps_real/
python3 tools/check_track.py src/f1tenth/installation/maps_real/Qualify1202.npz --models ppo_s2r/3960 --caps 8 4 2
git add -f maps/run_1202_* src/f1tenth/installation/maps_real/Qualify1202* src/f1tenth_ros/f1tenth_stack/config/agent_preview*.yaml
git commit -m "map: qualifying course 12/02 (min-lap-time race line)" && git push
```
- `map_session.sh --finish Qualify1202`가 아래 후보 설정 파일(`agent_preview_p3*.yaml`)의 `course`/`map_dir`도 예선 코스로 바꿉니다.
- 시뮬레이터 확인(`check_track.py`)에서 3960이 상한 8·4·2 모두 완주하지 않으면 그 코스는 생성기 라인을 쓰지 말고(`git checkout` 으로 되돌림) Claude에게 알려 주세요.
- 생성기에서 `ok`가 아닌 코스가 있으면 같은 명령에 `--steer_share 1.10`을 붙여 다시 돌립니다.

### B. 모델 고르기: 횡가속 한계로

후보는 이 저장소에 들어 있습니다(`src/f1tenth/results/ppo_s2r/<번호>`). 시뮬레이터 공정 비교(코스 16개 × 시드 2 × 마찰 2,
`RESULTS_1201.md` 6절, Claude 브랜치 `claude/1201-mintime-raceline`)의 결과:

| 설정 (`MODEL=`) | 모델 | 언제 | 시뮬레이터 (출발 모델 대비) |
|---|---|---|---|
| `preview_p39` | **PPO 39 u60 (3960) — 1순위** | 바닥이 잘 잡힐 때: **횡가속 약 7 m/s² 이상에서 안 미끄러짐** | 63/64 완주, Practice −1.7 %, 2025 −1.0 %, 좁은 −1.5 %, 짧은 −1.5 % |
| `preview_p38` | PPO 38 u60 (3860) — 2순위 | 같은 조건, 39가 실차에서 불안할 때 | 64/64, Practice −1.1 %, 좁은 +2.5 % |
| `preview_p37` | PPO 37 u100 (37100) | **미끄러울 때: 약 7 m/s² 전에 미끄러짐** | 마찰 0.60에서도 19/20, 대신 4–7 % 느림 |

- 지난주 실차 모델(PPO21 u30) 대비 추정: Practice 정방향 약 −2 %, 역방향 약 −18 %, 2025 코스 0/3 → 4/4 완주.
- **2번 시험(자동 속도 증가)을 `MODEL=preview_p39`로 하면** 한계 측정과 1순위 모델 시험을 한 번에 합니다.
  - 미끄러지기 시작한 상한과 그 코너를 메모해 주세요. 상한 6 이전에 미끄러지면 바닥이 미끄러운 쪽 → `preview_p37`.
  - 정확한 값은 기록에서 `limits_from_log.py`로 Claude가 계산합니다.
- 세 설정 모두 PC에서 11/26 기록으로 차 노드 재생 시험을 통과했습니다(`tools/agent_replay.py`: 위치 100 %, 명령 4185개, 스텝 3–4 ms).

### C. 후보 모델 주행 (예선 코스 또는 Practice1126bL)

```bash
MODEL=preview_p39 tools/drive_session.sh          # 2번 시험 뒤에는 yaml의 speed_ramp_start: 0, speed_limit 4.0 → 6.0 → 8.0
MODEL=preview_p39 tools/drive_session.sh --loc    # 다른 터미널: 위치 OK 확인 후 TELEOP r
tools/drive_session.sh --finish
```
- 상한마다 3바퀴 이상. 벽에 닿거나 미끄러지면 그 상한과 위치를 메모하고 한 단계 내립니다.
- 예선 코스를 못 따면 Practice 코스(`Practice1126bL.npz`: 같은 코스에 새 생성기 라인, 설정 기본값)로 합니다.
- 1순위가 불안하면 `preview_p38`, 미끄러우면 `preview_p37`으로 같은 순서.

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
4. **예선 코스 변형 맵** (`tools/real_variants.py Qualify1202.npz --n 40 --out DIR`, 12/02 Practice로 시험: 변형 8개 모두 expert·3960 완주):
   딴 예선 코스에서 벽 위치를 ±5–15 cm씩 밀고(다른 차들이 부딪혀 벽이 밀리는 경우), 통로 폭과 튜브 벽의 굴곡을
   조금씩 바꾼 변형 수십–백여 개를 양방향으로 만들고, 같은 한계값으로 레이스 라인을 만듭니다. 일부는 평가 전용으로 남깁니다.
   학습 비중을 크게(예: 20–30 %) 주되, 다른 코스 계열도 섞어 한 코스에만 맞춰지지 않게 합니다.
5. **예선·2025 스타일의 새 코스** (본선은 다른 코스이므로 이쪽이 본선 대비의 중심):
   `tools/style_tracks.py gen Qualify1202.npz Course2025.npz --n 100 --out DIR` — 두 코스의 구조 통계(길이, 통로 폭,
   직선 비율·최장 직선, 100 m당 90° 코너·헤어핀·S자, 곡률)를 재고, 좁은 코스 생성기로 그 통계에 가까운 새 레이아웃만
   남깁니다(5개 중 1개는 평가 전용). 12/02 2025 기준 시험: 10개 중 10개 통과, 3960 완주. 한계: 미로형(직각 격자) 레이아웃만
   만들 수 있어 Practice 같은 둥근 타원형은 맞추지 못함 → 예선 코스가 그런 모양이면 생성기를 넓힙니다.
6. 학습 구성(안): 예선 스타일 새 코스 + 2025 스타일 + 예선 변형(벽 이동) + 기존 계열. 평가는 예선 코스 자체, 스타일 평가 전용
   코스, 기존 평가 세트로 따로 봅니다(본선 대비는 스타일 평가 전용 코스 점수).
7. 결과를 가지고 학습 방향을 같이 정합니다.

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
