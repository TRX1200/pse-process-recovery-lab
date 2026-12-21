# 실험 27 — GAA 가운데 SiGe 두께와 시트 간격

**개인 학습용 시뮬레이션. AI 에이전트가 기존 Fab Flow 재료 격자 모델을 실행했다.**

세 Si 시트 사이에서 두 번째 SiGe 희생층만 두껍게 만들면, release와 같은 코팅을 거친 뒤 첫 번째 간격에 얼마나 공간이 남을까? 두 조건에서 SiGe가 제거되면 4 nm 셀 두 개만큼 간격이 커지고, 동일한 코팅으로 큰 간격에는 빈 공간이 남을 수 있다고 예상했다. [계산 전 계획](plan.json)

예정 시각은 2026년 12월 21일 **20:00 KST**였다. 실제 계산은 **20:00:00**에 시작해 **20:00:01 KST**에 완료했다. 실험 ID `9e63b0f3ad5c480f9a8bbff584b03390`는 엔진 함수 호출을 기록한 ID다. [실행 기록](execution.json)

## 비교 조건

| 입력 | A | B |
| --- | ---: | ---: |
| 두 번째 SiGe 층 두께 | **12 nm** | **20 nm** |
| 나머지 SiGe 층 / Si 시트 | 각 12 nm / 각 8 nm | 동일 |
| 방향성 mesa 및 S/D recess | 각각 4 nm/s × 18 s, Si anchor 상한 Z 100 nm | 동일 |
| SiGe release | 등방, 2 nm/s × 14 s, 선택비 100, X 개구 폭 64 nm | 동일 |
| HfO₂ 및 TiN | 각각 40사이클, GPC 0.1 nm/cycle, 모델 노출 4와 반응계수 1 | 동일 |
| 재료 격자 / 도메인 | 4 nm / 192 × 144 × 192 nm | 동일 |

HfO₂와 TiN 모두 해석식 증착량 약 3.927 nm가 4 nm 격자의 한 차례 코팅으로 반올림된다. 각 코팅에서 상단과 6면으로 연결된 빈 셀만 접근할 수 있다. X·Y는 수평이고 Z는 위가 양이다. 난수와 물리 시간 적분 없이 공정 단계별 상태를 저장했다. [입력 A](inputs/A.json) · [입력 B](inputs/B.json)

## 결과

X=+2 nm, Y=+30 nm 열에서 비어 있는 셀 수에 4 nm를 곱했다. 간격 1은 아래·가운데 Si 시트 사이, 간격 2는 가운데·위 Si 시트 사이다. 각 조건에서 실제 시트 위치를 따라 Z 구간을 정했다.

| 단계별 빈 높이 (nm) | 간격 1 · A | 간격 1 · B | 간격 2 · A | 간격 2 · B |
| --- | ---: | ---: | ---: | ---: |
| SiGe release 직후 | 12 | 20 | 12 | 12 |
| HfO₂ 이후 | 4 | 12 | 4 | 4 |
| TiN 이후 | 0 | 4 | 0 | 0 |

TiN까지 입힌 뒤 간격 1 중심 열의 TiN 점유 높이는 **4 → 8 nm**, 남은 빈 높이는 **0 → 4 nm**였다. 이 가운데 상단과 연결된 빈 셀의 높이는 **0 → 4 nm**였다. 여기서 nm는 해당 Z 열에서 각 재료가 차지한 셀 높이의 합이다. 간격 내부 전역의 막 두께나 소자 전기적 성능과는 다른 관측량이다. [요약](data/summary.json) · [단계별 간격 CSV](data/roi_by_stage.csv) · [단계별 재료 체적](data/stage_metrics.csv)

![각 공정의 GAA 단면](figures/01_gaa_sections.png)

![간격 1 중심 열의 물질별 점유 높이](figures/02_gap1_occupancy.png)

## 검증과 한계

실행 검사 69개와 기존 Fab Flow 단위 테스트 3개를 통과했다. 단일 입력 변경, 희생층 성장 전의 동일 상태, 재실행, 재료 체적과 격자 일치, release 뒤 중심 시트 보존, 코팅 시 빈 셀만 채워지는지를 확인했다. 평면 대조군에서 같은 증착량이 한 셀로 양자화되는지도 확인했다. [실행 검사](data/validation.json) · [단위 테스트](data/unit_test_record.json)

이번 계산은 이상적 6방향 재료 격자에서의 형상 비교다. 격자 수렴과 실측 보정, 실제 전구체 수송·전하 운반 해석은 범위 밖이다. 다음에는 물리 치수를 고정하고 2 nm 격자에서 같은 간격을 비교해 남은 공간이 격자 크기에 얼마나 민감한지 확인할 수 있다.

## 재실행

```text
python -m pip install -r requirements.txt
python run_experiment.py --out replay
python -m pip install matplotlib==3.11.0
python plot_results.py --data-dir replay
```

Python 3.12 환경과 동봉된 소스 사본을 사용한다. 공개 gzip에 공정 프레임과 압축 재료 격자를 담았고, 최종 상태 NPZ 두 개는 로컬에 보관했다. 입력, 실행 환경, 소스와 파일 해시는 [manifest](manifest.json)에 있다.
