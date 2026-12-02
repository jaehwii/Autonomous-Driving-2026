# 12/02–12/03 레이스 라인 알고리즘 비교와 교체 (Claude)

코드·스크립트·결과 JSON: 브랜치 `claude/1203-mlts-raceline` (`claude/1201-mintime-raceline` 8d97c33 위). 이 master 사본은 문서와 그림만. 학습은 시작하지 않았습니다.

## 결론

- **새 레이스 라인 생성기: `tools/mlts_raceline.py`** (최소 랩타임 최적제어, MLTS-point-mass + 조향 곡률 제한 + 실제 벽거리 띠).
- **expert / 프리뷰 속도표: 합성 마찰(friction ellipse) 옵션** `utils/speed_table.py`, 설정 `configs/task/f1tenth_preview_1203.yaml`.
- 12/02 실차에 맞춘 시뮬, 속도 상한 8, expert, 트랙 14개 × 시드 3:

| 라인 | 완주 | 2랩 시간 (같이 완주한 경우) |
|---|---|---|
| 기존 `mintime_raceline.py` | 30/42 | 기준 |
| ForzaETH (TUM 최소곡률 IQP) | 33/42 | −0.3 % |
| **MLTS (새 생성기)** | **42/42** | **−1.4 %** |

예선 맵 계열(Qualify1202 정·역 + 변형 5개 + 사진 예선 정·역)은 MLTS만 전부 완주(27/27)했습니다.

## 1. 기존 알고리즘의 문제

`tools/mintime_raceline.py`는 우리 속도표의 랩타임을 직접 최소화합니다. 속도표는 곡률을 **1 m 구간 평균**으로만 봐서,
1 m보다 짧은 꺾임은 계산상 거의 손해가 없습니다. 최적화가 그 꺾임을 라인에 넣었고(헤어핀에서 안쪽 벽만 따라가고 직선이 휘는 모양),
실제 차량 동역학 시뮬에서 expert가 그 꺾임을 못 따라가 충돌했습니다. 계산상 랩타임은 다른 알고리즘보다 3–5 % 빨라 보였지만 착시였습니다.

## 2. GitHub 알고리즘 비교 (`bench/`, `results/`)

| 알고리즘 | 저장소 | 결과 |
|---|---|---|
| TUM 최소곡률 / 최단거리 / IQP | TUMFTM/global_racetrajectory_optimization | 직접 연결 시 기준 통과 0/27, 좁은 코스 풀이 실패 (법선 띠 모델이 좁은 헤어핀에 안 맞음) |
| **ForzaETH 전역 계획** | ForzaETH/race_stack + ForzaETH/global_racetrajectory_optimization (2026-11) | 골격선 중심선 + watershed 경계 + TUM 최소곡률 IQP. 14/16 풀림, 2–10 s. 매끄럽지만 최소곡률이라 헤어핀 안쪽에 붙음 |
| **MLTS-point-mass** | GiacomoCorradini/MLTS-point-mass (MIT) | CasADi/IPOPT 최소 랩타임 최적제어. 원본은 조향 한계 없음 → 곡률 제약 추가 |
| ng_trajectory (CTU, 유전 알고리즘) | jara001/ng_trajectory | 우리 맵에서 후보 전부 벽 밖 판정, 최적화 진행 안 됨 |
| bayesrace / F1-Race / optimal-racing-line | | 받아서 살펴보기만 함 (2020년 코드이거나 MLTS와 같은 점질량 방식) |

폐루프 (학습 브랜치 시뮬, 1201 설정, 트랙 14개 × 시드 2, expert 완주, 상한 8 / 5): 기존 4/28 · 8/28, ForzaETH 10/28 · 10/28,
MLTS 18/28 · 16/28 (`results/cl_eval2.json`). 이 단계에서 MLTS를 고르고 아래처럼 고쳤습니다.

## 3. 새 생성기 `tools/mlts_raceline.py`

- 기준선: `mintime_raceline.taut_reference` + `centered_reference` (12/02, 막다른 구간 제거).
- 띠(코리도어): **각 법선 위에서 실제 벽거리(모든 벽, 법선 옆의 벽 모서리 포함)가 여유거리 이상인 구간**
  (`mintime_raceline.offset_bounds`). 처음에는 중심선 폭 − 여유거리를 썼는데, 벽 모서리 때문에 0.30 m까지 붙고
  사후에 띠를 좁히면 풀이 불가(예선 역방향·변형 5개 실패)가 됐습니다. 정확한 띠로 바꾼 뒤 트랙당 5–20 s, 16/16 성공.
- 마찰 타원 GGV: 횡가속 6.0 (= 프리뷰 계획 grip × grip_share), 가속 4.0, **제동 3.0** (12/02 실차 측정, sim_override_1202_real).
- **곡률 제한 1.30 (R 0.77 m)**, 안 맞는 트랙은 1.45 재시도. 1.45에서는 역방향 헤어핀에서 expert가 풀락으로도 바깥으로 밀려 충돌
  (`figures/trace_q_rev.png`, `trace_p_rev.png`). 12/02 실차 풀락 원 지름 ~1.5 m (곡률 ~1.33)와도 맞습니다.

  | 곡률 제한 | expert 완주 (16 트랙 × 3) | 랩타임 |
  |---|---|---|
  | 1.45 | 39/48 | 기준 |
  | **1.30** | **45/48** (실패 1트랙 = 1.30이 안 맞아 옛 라인 유지 → 1.45 재시도 추가 후 해결) | +0.2 % |
  | 1.20 | 40/48 | +0.5 % |
- 검사(기존과 같음): 벽 여유, 차체 모서리(0.60 × 0.30 m), 0.5 m 곡률 ≤ 1.51 × 1.05. 실패 시 옛 라인 유지.
- 출력 npz에 `raceline_v`(최적 속도)와 `raceline_source = mlts_1203` 추가.
- 환경: Python ≥ 3.10 필요 → `tools/setup_mlts_env.sh` (`~/venv/mlts`). 학습 venv(3.8)와 별개.

```
tools/setup_mlts_env.sh
~/venv/mlts/bin/python tools/mlts_raceline.py TRACKS*.npz --out DIR --clearance 0.35 --a_brake 3.0 [--recenter] [--workers 30]
```

## 4. 합성 마찰 속도표 (`utils/speed_table.py`)

기존 속도표는 코너 한계 속도에서도 가감속을 최대로 쓸 수 있다고 가정합니다. 합성 마찰은 코너에서 쓰는 횡가속만큼 가감속 한계를 줄입니다
(a_x = a · √(1 − (v²k / a_lat)²), 최소 10 %). `utils/raceline.py`는 트랙 생성기 서명에 들어가서(수정하면 전체 트랙 재생성) 별도 모듈로 뒀습니다.

- `expert_plan.combined_friction: true` → expert (`RacelinePlanner`), 기준 랩(`env._reference_lap`)
- `track_preview.plan.combined: true` → 정책 프리뷰 속도 입력. **입력 의미가 바뀌므로 기존 PPO 39와는 호환되지 않음 → IL부터 다시 학습.**
- 기본값은 꺼짐(기존 설정 동작 그대로).

같은 시뮬·라인에서 expert 완주가 기존 라인 10/42 → 30/42, MLTS 21/42 → 33/42로 올랐습니다 (`results/cl_1203_indep.json`,
`cl_1203_comb.json`). PPO 39(기존 속도표로 학습)는 라인을 바꿔도 완주 25–29/42, 랩타임 ±0.7 %로 차이가 작습니다 — 새 라인으로 학습해야 효과가 납니다.

## 5. 설정 `configs/task/f1tenth_preview_1203.yaml`

`f1tenth_preview_1201.yaml` + `sim_override_1202_real.yaml`(12/02 실차 시뮬, 매 에피소드 상한 8) + 합성 마찰(expert, 프리뷰) + 프리뷰 계획 제동 3.0.
`f1tenth_preview_1203_indep.yaml`은 평가 전용(같은 시뮬, 기존 속도표).

## 6. 사진 예선 맵 실패 원인 (12/02 질문 2번)

1201 설정 시뮬에서는 세 라인 모두 expert 0/4였지만, 12/02 실차 시뮬 + 합성 마찰에서는 MLTS 6/6(정·역), 기존 라인 5/6입니다.
남아 있던 실패는 역방향 헤어핀의 곡률 1.45 문제였고(위 3절), 곡률 1.30으로 해결됐습니다.

## 7. 다음 단계 (승인 필요)

1. 학습 트랙 전체(hall / short / regular / open / real + Qualify1202 변형 40 × 2)를 `mlts_raceline.py`로 재생성 (트랙당 5–20 s, 32코어로 30–60분).
2. expert 관문(완주율) 확인 — 실패 트랙은 기존 라인 유지 또는 제외.
3. `f1tenth_preview_1203.yaml`로 IL(DAgger) → PPO.

## 파일

- `bench/`: 비교용 스크립트 (TUM `tumside.py`·`my_iqp.py`, MLTS `mlts_side.py`, ForzaETH `forza_side.py`, 검사 `ourside.py`, 그림, expert 추적 `dbg_exp.py`)
- `results/`: 계획 랩타임(`*_results.jsonl`), 폐루프(`cl_*.json`)
- `figures/`: 라인 비교(`compare3_*.png`), 역방향 헤어핀 충돌 추적(`trace_*_rev.png`)
- 외부 저장소는 `~/projects/raceline_ext/`에 받아 두었습니다(커밋하지 않음). MLTS만 `tools/third_party/mlts_point_mass`(MIT, 곡률 제약 패치)로 포함.
