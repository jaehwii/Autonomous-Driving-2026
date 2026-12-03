# 12/03 실차 계획: 새 위치 추정(파티클 필터) 확인 + 다음 학습용 측정

오늘은 새 학습 모델이 없습니다. 차 모델은 **p39 (PPO 39 u60)** 그대로이고, 목적은 두 가지입니다.
1. 오늘 바뀐 차 설정이 실제로 좋아졌는지 확인합니다. 가장 중요한 것은 파티클 필터 위치 추정입니다.
2. 다음 학습(실차에 맞춘 시뮬레이터)에 필요한 측정값을 모읍니다.

관련 문서
- 어제 결과: [`CAR_RESULTS_1202.md`](CAR_RESULTS_1202.md)
- 학습 결과와 계획: [`RESULTS_1202_TRAINING.md`](RESULTS_1202_TRAINING.md)
- 파티클 필터: [`LOCALIZATION_PF_1203.md`](LOCALIZATION_PF_1203.md)

---

## 0. 준비 (다른 PC에서 할 때도 같음, 10분)

```bash
git clone https://github.com/roal22377-sys/Autonomous-Driving-2026.git   # 처음이면
cd ~/Autonomous-Driving-2026 && git pull
ssh jowonjun@10.106.0.73 true                    # 차 접속 확인 (주소가 다르면 CAR_HOST=user@ip 로 지정)
```
- `tools/drive_session.sh`가 시작할 때 이 PC의 저장소를 push하고 차가 pull합니다. 그래서 이 PC에는 **GitHub push 권한**과 **차 ssh 접속**이 있어야 합니다. 받기만 하는 PC라면 `--no-deploy`를 쓰고, 차에서 직접 `cd ~/ros2_ws && git pull` 하세요.
- 분석 도구(`tools/*.py`)는 python3 + numpy / scipy / pandas / matplotlib가 필요합니다. 분석은 기록을 push해 주시면 Claude가 해도 됩니다.
- 배터리 완충, 줄자, 예비 배터리, 휴대폰(경보음 구간 메모와 영상).

### 오늘 바뀐 차 설정 (`git pull`로 모두 적용됨)

| 변경 | 파일 | 효과 | 되돌리기 |
|---|---|---|---|
| 속도 환산 3100 → **2975** | `config/vesc.yaml` | 명령 속도 = 실제 속도 (어제는 실제가 4 % 빨랐음). 같은 상한이면 어제보다 약 4 % 느림 | 3100 |
| 속도 명령 급변 완화 **6 / 10 m/s per s** | `agent_preview_p39.yaml` `speed_slew_up/down` | 배터리 경보, VESC 고장 4 감소 기대 | 둘 다 0 |
| 로컬 잃으면 **p39가 LiDAR로 계속 운전** (대체 모델 12190 끔, 멈춤 끔) | `agent_preview_p39.yaml` `fallback_name ''`, `lost_stop 0` | 12190은 예선 코스 0/42였음 | `fallback_name: ppo_s2r`, `fallback_algo_idx: 12190`, `lost_stop: 0.3` |
| **파티클 필터 위치 추정** | `agent_preview_p39.yaml` `loc_method: pf`, `pf_particles: 1000` | 어제 기록 재생: 유효 76–89 % → 93–99 % | `loc_method: icp` |

- 코스와 지도는 그대로입니다(`Qualify1202`, `maps/run_1202_1938`). 구간 상한은 직선 6.5, 커브 끔입니다(어제 마지막 설정).
- 오늘 설정 파일 두 개: `MODEL=preview_p39` = 상한 4.0 고정(1–2번), `MODEL=preview_p39ramp` = 바퀴마다 4.0 → 5.5(3번). 둘 다 파티클 필터 사용.
- 설정을 바꿨으면 commit + push 후 다시 `tools/drive_session.sh`를 실행하세요(차가 pull함).

---

## 1. 출발 + 상한 4.0 주행: 파티클 필터 기본 확인 (20분) — 가장 먼저

```bash
MODEL=preview_p39 tools/drive_session.sh          # 탭 6개: bringup / teleop / bag / status / cmd / agent
MODEL=preview_p39 tools/drive_session.sh --loc    # 다른 터미널: 위치 확인 화면 (OK / CHECK / WRONG / LOST)
```
- `agent_preview_p39.yaml`은 오늘 상한 4.0 고정입니다(`speed_limit: 4.0`, 자동 증가 끔). 그대로 쓰면 됩니다.
- 차를 출발 자리에 놓고, agent 탭 Enter → teleop `r`(출발) / `s`(정지).
- **볼 것**
  - agent 탭 첫 줄 `[preview] localization: start at ...`: 몇 초 만에 잡는지
  - 주기적으로 찍히는 `[preview] valid ...% ..., step X ms`: **스캔당 계산 시간이 25 ms보다 충분히 작아야** 합니다(PC 4 ms). 15 ms를 넘으면 `pf_particles: 600`으로 바꿉니다.
  - `localization lost: driving on LiDAR only`가 찍히는지, 어느 구간인지
- 3바퀴 이상 달린 뒤 `s` → `tools/drive_session.sh --finish`
- 비교 기준: 어제 run_1202_2042(상한 4.0)는 위치 유효 95.5 %, 396 m 무접촉이었습니다.

## 1-B. (추가) LiDAR PPO 4237 단독 주행 (15분) — 1번 다음

Codex가 예선 코스 변형으로 학습한 LiDAR 전용 모델(`results/ppo_s2r/4237`, update 240). 지도·위치 없이 LiDAR만으로 달립니다.
위치를 잃었을 때 대신 운전할 모델 후보입니다(12190은 예선 코스 0/42).
```bash
MODEL=lidar4237 tools/drive_session.sh            # 상한 4.0 (agent_lidar4237.yaml)
```
- 시뮬레이터(출발선, 3번씩): **정방향 상한 5 → 3/3, 상한 4 → 3/3**, 상한 3 → 0/3(낮은 상한에서 오히려 실패), 역방향 약함.
  어제 차는 모두 정방향으로 달렸으니 **같은 방향**으로 출발합니다.
- 상한 4.0으로 2–3바퀴. 깨끗하면 `speed_limit` 5.0으로 한 번 더. 벽에 닿으면 `s`.
- 볼 것: 헤어핀·S자에서 벽 접촉, 직선 흔들림, 랩타임(시뮬 2바퀴 약 51 s, p39는 상한 4.0에서 약 19–20 s/바퀴).
- 잘 달리면 p39 + 4237 대체 모델 설정으로 납치 시험(2번)을 합니다:
  `MODEL=preview_p39fb tools/drive_session.sh` (`agent_preview_p39fb.yaml`: 위치를 0.3 s 넘게 잃으면 4237이 운전, 다시 잡히면 p39).

## 2. 출발 위치 여러 곳 + 납치 시험 (15분)

같은 세션에서 차를 세운 상태로 합니다.
- **출발 위치 3–4곳:** 직선 한가운데(위치가 애매한 곳), 헤어핀 안, 출발선 반대 방향 등에서 agent를 다시 시작합니다(`tools/drive_session.sh --agent`). 첫 위치를 잡는 시간과 맞는지(`--loc` 화면)를 메모하세요.
- **납치 시험:** 상한 3–4로 달리다 `s`, 차를 들어 코스의 다른 곳(5 m 이상)에 놓고 `r`. 파티클 필터가 새 위치를 스스로 찾는지(`--loc`에서 LOST → OK까지 걸린 시간)를 봅니다. 기존 방식이 가장 약했던 상황입니다.
- 위치를 못 잡으면 `tools/loc_gui.py`로 대충 클릭하면 그 주변에서 다시 찾습니다(MAP_TOOL.md).

## 3. 바퀴마다 상한 올리기: 고속 위치 추정 + 시뮬레이터 비교 (20분)

어제 run_1202_2156과 같은 시험입니다. 설정 파일 `agent_preview_p39ramp.yaml`(바퀴마다 4.0 → +0.5 → 5.5, 나머지는 p39와 같음):
```bash
MODEL=preview_p39ramp tools/drive_session.sh
MODEL=preview_p39ramp tools/drive_session.sh --loc
```
- 5.5까지인 이유: p39는 상한 5.5부터 왼쪽 S자 헤어핀에서 충돌했습니다(어제 2번).
- 어제는 상한 6.0에서 위치 80 %, 6.5에서 40 %로 떨어졌습니다. 오늘은 5.5까지만 올리고, 위치가 깨끗하면 `agent_preview_p39ramp.yaml`의 `speed_ramp_max`를 6.5로 바꿔 위치 추정만 확인합니다(헤어핀 충돌 위험 → 상한이 오른 바퀴에서는 `s` 준비).
- **볼 것:** 상한별 위치 유효율, 경보음(구간과 횟수 메모), 고장 4(기록에서 확인), 벽 접촉
- 이 주행 기록으로 Claude가 같은 모델과 상한으로 시뮬레이터를 돌려 랩타임, 구간 속도, 헤어핀 진입 속도를 비교합니다(시뮬레이터 보정 검증).

## 4. 직선 가속·제동 + 속도 환산 확인 (30분)

평평한 벽을 향한 직선이 필요합니다(5 m/s 시험은 약 13 m).
```bash
tools/drive_session.sh --speed 2 3 4 5        # 마지막 탭에서 속도마다 Enter (s = 건너뛰기, q = 끝)
tools/drive_session.sh --finish --speed       # 정지 + 기록 + tools/speed_analysis.py
```
- 속도마다 2–3번 합니다.
- **볼 것**
  - `true speed = X x odom`: 오늘 2975로 고쳤으니 **1.00 근처**여야 합니다(어제 1.042).
  - `accel_wall` / `brake_wall`: 벽 거리로 잰 가속·제동입니다.
  - **제동:** 어제 기록에서는 큰 감속 명령 때 모터 전류가 거의 0이 되어 관성으로만 줄었습니다(1.2–2.2 m/s²). 오늘 같은지 확인하는 것이 시뮬레이터 제동 값과 헤어핀 앞 제동에 직접 영향을 줍니다.

## 5. 최대 조향 원선회: 고속 언더스티어 (20분)

```bash
tools/drive_session.sh --circle               # 한 조향으로 속도 사다리 (조향, 그립, 실제 속도)
tools/drive_session.sh --finish --circle      # 정지 + 기록 + tools/circle_analysis.py
tools/drive_session.sh --circle radius        # 최대 조향 좌·우 저속 원 (회전 반경, 줄자)
```
- 가능하면 최대 조향으로 **1.2 → 2.0 → 3.0 m/s**에서 원의 지름을 재 주세요(좌·우 각각, 줄자 또는 바닥 표시).
- 이유: 어제 "2 m/s에서 반경 0.95 m"는 코스 주행에서 추정한 값이라 정확하지 않아 시뮬레이터에 넣지 못했습니다. 넣으면 헤어핀 진입 속도 학습이 정확해집니다.

## 6. 조향 지연과 조향 속도 (15분)

**차에서** 실행합니다(PC에서 `ssh -t jowonjun@10.106.0.73 '~/ros2_ws/tools/steer_test.sh'`).
```bash
tools/steer_test.sh                    # 1.5 m/s, +-0.3 rad 계단, 공간 필요
tools/steer_test.sh --stand            # 바퀴를 들고: 서보 지연만 (느린 화면 영상으로 읽음)
```
- 레이스 라인 조향 제한(지금 서보 속도의 70 %)을 풀지 정하는 근거입니다. 어제 측정은 0.12 s였습니다.

## 7. (시간이 남으면) 배터리 경보 A·B 비교 (10분)

같은 직선 구간에서 가속을 몇 번 반복합니다.
- 급변 완화 켬(`speed_slew_up: 6.0`, `speed_slew_down: 10.0`)과 끔(둘 다 0)으로 각각 합니다.
- 경보음 횟수를 메모해 주세요. 고장 4는 기록에서 Claude가 셉니다.
- 어제는 배터리를 바꿔도 울렸으니, 완화 기능의 효과를 보는 시험입니다.

---

## 끝나면 (필수)

```bash
tools/drive_session.sh --fetch-all run_1203                      # 차에만 남은 기록 모두 가져오기 (bag 추출 포함)
git add -f logs/run_1203_*_extracted && git commit -m "car 12/03 logs" && git push
```
- 이 문서 맨 아래 "기록" 표를 채워서 같이 push해 주세요.
- 주행마다 남길 메모: 목적(1–7번 중 몇 번), 상한, 위치를 잃은 것 같은 구간, 경보음 위치와 횟수, 벽 접촉, 모터 온도나 냄새 이상
- Claude가 할 일:
  - 파티클 필터의 차 실측 유효율과 계산 시간
  - 시뮬레이터와 실차 비교
  - 언더스티어, 제동, 조향 지연 측정값을 시뮬레이터 보정에 반영
  - 정리해서 `CAR_RESULTS_1203.md`

## 시간이 모자라면
**1 → 1-B → 3 → 4 → 5** 순서로 하세요. 1과 3이 위치 추정, 4와 5가 다음 학습 보정용입니다. 2, 6, 7은 생략해도 됩니다.

## 안전
- VESC 보호 설정(전류 한계 등)은 바꾸지 않습니다.
- 위치 추정이 틀린 곳을 맞다고 믿는 경우가 드물게 있을 수 있습니다(재생 시험에서 기록당 0–2번, 직선에서 약 1 m 뒤처짐). 상한을 올린 바퀴에서는 TELEOP `s`를 누를 준비를 해 주세요.
- 벽에 닿거나 미끄러지면 `s` → 상한을 한 단계 내립니다.

## 기록 (차에서 채워 주세요)

| 항목 | 값 |
|---|---|
| 파티클 필터 스캔당 계산 시간 (`step X ms`) | |
| 상한 4.0 주행 위치 유효율 / 벽 접촉 | |
| 출발 위치별 첫 위치 잡는 시간 | |
| 납치 시험: 다시 찾은 시간 | |
| 상한별 위치 유효율 (4.0 / 4.5 / 5.0 / 5.5) | |
| 경보음 (급변 완화 켬 / 끔) | |
| 최대 조향 원 지름 (1.2 / 2.0 / 3.0 m/s, 좌·우) | |
