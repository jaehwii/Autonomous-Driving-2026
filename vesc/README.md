# VESC 설정 백업

## 현재 (12/03 17:55, 새 모터 튜닝 후; 17:51에 읽은 뒤 Allow Braking만 다시 켬) — `vesc6_1203_newmotor_mcconf.xml`, `vesc6_1203_appconf.xml`
VESC에서 직접 읽음: `vesc_tool_7.00 --offscreen --vescPort /dev/ttyACM0 --getMcConf ...` (읽기만). FW 4.02, HW 60.

| 항목 | 11/26 (예전 모터) | **12/03 (새 모터, 지금)** |
|---|---|---|
| 모터 R / L / λ | 8.1 mΩ / 0.85 µH / 1.111 mWb | **8.12 mΩ / 0.96 µH / 0.883 mWb** (FOC 측정 다시 함) |
| Observer gain | 8.1e8 | **1.28e9** |
| 전류 루프 Kp / Ki | 0.0017 / 16.16 | 0.0019 / 16.24 |
| 속도 PID Kp / Ki / Kd (filter) | 0.006 / 0.006 / 0.0002 (0.1) | **0.0009 / 0.0005 / 0.0001 (0.06)** |
| 속도 PID Allow Braking | on | on (17:51에는 off였다가 다시 켬) |
| 보호 설정 (전류 30 / -30 A, 배터리 60 / -20 A, Absolute Max 80 A, Slow ABS) | | **그대로** |

- 12/03 run_1203_1708의 VESC 고장 4(5.7–6.3 m/s)는 새 모터에 예전 모터의 FOC 값이 들어가 있던 것이 원인으로 보임 →
  측정을 다시 한 뒤 안정 (사용자). 자세한 내용: `src/f1tenth/CAR_RESULTS_1203.md` 4절.
- 11/26 이후 그대로인데 확인할 것 (보호를 올리는 것이 아님):
  - `si_battery_cells` 3: 배터리는 4셀(완충 약 16.8 V). VESC Tool 배터리 잔량 표시용이라 주행 제어에는 영향 없음.
  - `l_battery_cut_start` 10 V / `l_battery_cut_end` 8 V: 4셀이면 셀당 2.5 / 2.0 V로, 배터리를 지나치게 방전시킬 수 있음.
- 속도 PID Kp가 0.006 → 0.0009로 낮아져 속도 명령을 따라가는 반응이 달라짐 → 직선 가속·제동 측정(CAR_PLAN_1203 4번)으로 확인.

## 11/26 (예전 모터)

`vesc6_upenn_foc.xml`: 11/26 17:49 VESC Tool에서 저장한 **변경 전(정상) 모터 설정**. 하드웨어 VESC 6 (HW 60).

- Motor Current Max 30 A / Brake -30 A, Battery 60 / -20 A, **Absolute Max 80 A**, Slow ABS on
- Speed PID Kp 0.006, Ki 0.006, Kd 0.0002, Kd filter 0.1, Min ERPM 500, Allow Braking on

11/26 18:0x: Absolute Max를 120 A로 올린 뒤 주행 중 **모터에서 연기**. 이 파일로 되돌립니다
(VESC Tool → File → Load Motor Configuration XML → Write Motor Configuration).
보호 설정(전류 한계, Absolute Max)은 바꾸지 않습니다. 수업 매뉴얼: Motor Current Max 변경 금지.
자세한 내용: `src/f1tenth/CAR_RESULTS_1126.md` 0절, 2-5절.

## 12/04 17:55 (read from the VESC): `vesc6_1204_mcconf.xml`, `vesc6_1204_appconf.xml`
- Speed PID back to the 11/26 values (user, 12/04 morning): Kp 0.006, Ki 0.006, Kd 0.0002, Kd filter 0.1, min ERPM 500,
  braking on. The 12/03 values (0.0009 / 0.0005 / 0.0001) gave crawling in corners then 4-6 m/s surges (run_1204_1421-1439).
- FOC detected again: R 7.8 mOhm, L 0.88 uH, flux 0.880 mWb, observer 1.29e9, current Kp 0.0018 / Ki 15.6 (12/03: 8.12 / 0.96 / 0.883 / 1.28e9).
- Protection unchanged: motor current +30 / -30 A, battery +60 / -20 A, absolute max 80 A, battery cut 10 / 8 V, cells 3 (battery is 4S).
- Braking in the RMA runs (1723-1741): motor current only -4 A median / -15..-18 A min while the car runs 0.6 m/s above
  the command -> next: try speed Kp 0.008, 0.010 with the straight speed test (drive_session.sh --speed), protection unchanged.

## 12/04 21:38 (read from the original VESC, serial 301, off the car on USB only): `vesc6_1204_2138_*.xml`
- Bench: speed step 9000 -> 6000 erpm faults (ABS over current) every time; brake current 5 A / 10 A alone faults too;
  PID changes (Kd 0, Kp 0.004) did not help -> not the speed PID. Fault record on the car (logs/vesc_faults_1204_2014.txt):
  -126 A, duty -0.95 at +4131 erpm.
- FOC detected again: R 7.82 mOhm, L 0.86 uH, flux 1.009 mWb, observer gain 9.82e8 (17:55: 7.8 / 0.88 / 0.880 / 1.29e9).
- **Allow Braking is OFF** (set for a bench test) -- must be ON before driving (no braking otherwise).
- PID 0.006 / 0.006 / 0.0002 and the protection limits unchanged; app config unchanged.
- PC could not enumerate the VESC (USB error -71) while it was wired in the car; off the car (USB only) it connected.
