# VESC 설정 백업

## 현재 (12/03 17:51, 새 모터 튜닝 후) — `vesc6_1203_newmotor_mcconf.xml`, `vesc6_1203_appconf.xml`
VESC에서 직접 읽음: `vesc_tool_7.00 --offscreen --vescPort /dev/ttyACM0 --getMcConf ...` (읽기만). FW 4.02, HW 60.

| 항목 | 11/26 (예전 모터) | **12/03 (새 모터, 지금)** |
|---|---|---|
| 모터 R / L / λ | 8.1 mΩ / 0.85 µH / 1.111 mWb | **8.12 mΩ / 0.96 µH / 0.883 mWb** (FOC 측정 다시 함) |
| Observer gain | 8.1e8 | **1.28e9** |
| 전류 루프 Kp / Ki | 0.0017 / 16.16 | 0.0019 / 16.24 |
| 속도 PID Kp / Ki / Kd (filter) | 0.006 / 0.006 / 0.0002 (0.1) | **0.0009 / 0.0005 / 0.0001 (0.06)** |
| 속도 PID Allow Braking | on | **off** |
| 보호 설정 (전류 30 / -30 A, 배터리 60 / -20 A, Absolute Max 80 A, Slow ABS) | | **그대로** |

- 12/03 run_1203_1708의 VESC 고장 4(5.7–6.3 m/s)는 새 모터에 예전 모터의 FOC 값이 들어가 있던 것이 원인으로 보임 →
  측정을 다시 한 뒤 안정 (사용자). 자세한 내용: `src/f1tenth/CAR_RESULTS_1203.md` 4절.
- **Allow Braking off**: 속도 명령이 실제보다 낮아도 VESC가 능동 제동을 하지 않음(관성으로만 감속). 헤어핀 앞 감속과
  시뮬레이터 제동 값(`a_brake`)에 영향 → 다음 직선 가속·제동 측정(CAR_PLAN_1203 4번)으로 확인.

## 11/26 (예전 모터)

`vesc6_upenn_foc.xml`: 11/26 17:49 VESC Tool에서 저장한 **변경 전(정상) 모터 설정**. 하드웨어 VESC 6 (HW 60).

- Motor Current Max 30 A / Brake -30 A, Battery 60 / -20 A, **Absolute Max 80 A**, Slow ABS on
- Speed PID Kp 0.006, Ki 0.006, Kd 0.0002, Kd filter 0.1, Min ERPM 500, Allow Braking on

11/26 18:0x: Absolute Max를 120 A로 올린 뒤 주행 중 **모터에서 연기**. 이 파일로 되돌립니다
(VESC Tool → File → Load Motor Configuration XML → Write Motor Configuration).
보호 설정(전류 한계, Absolute Max)은 바꾸지 않습니다. 수업 매뉴얼: Motor Current Max 변경 금지.
자세한 내용: `src/f1tenth/CAR_RESULTS_1126.md` 0절, 2-5절.
