# SI/PI 실습 · 손실 채널과 전원망 과도응답

합성 보드·패키지 회로로 **종단과 채널 손실이 수신기에 미치는 영향**, **디커플링 정전용량과 ESR이 다이 전압에 미치는 영향**을 비교하는 개인 학습용 Python 모델이다. [결과와 해석](RESULTS_KR.md)에서 8개 조건의 수치, 그래프 4장, 원시 배열을 볼 수 있다.

## 기존 ATE와의 연결

기존 포트 선택형 ATE 버전은 `ate-two-line-pdn-v1`이다. 기존 작업공간의 `fab_lab/ate.py`와 공개 스냅샷의 `source_snapshot/fab_lab/ate.py`를 SHA-256으로 대조했다. 기존 예제는 아래 공개 폴더에서 `python run_experiment.py --out replay`로 재실행할 수 있다. [기존 ATE 소스 스냅샷과 재현 절차](https://github.com/TRX1200/pse-process-recovery-lab/tree/bdae071e605b60f78da8d70171ce529e5479f750/experiments/daily/2026-12-14-ate-eye-jitter)

이 폴더는 설비 형상과 독립적으로 실행된다. 기존 DQ0의 보드·패키지 길이와 전파 속도를 SI에 사용했고, PI에는 기존 두 노드의 공급·연결·디커플링 회로를 사용했다. SI는 전송선의 직렬 손실과 50 Ω 기준 S-파라미터를 추가한다. PI는 복소 2포트 임피던스와 다이 부하 펄스에 따른 보드·다이 전압을 계산한다.

## 실행

Python 3.12 환경에서 저장소 루트에 있는 PowerShell로 실행한다. `--out`에는 아직 존재하지 않는 경로를 지정한다. `cases.json`에 입력과 케이스별 변경 변수가 들어 있다. 조건을 바꾸려면 별도 사본을 만들고 `--config`로 지정한다.

```powershell
py -3.12 -m venv si-pi/.venv
$python = 'si-pi/.venv/Scripts/python.exe'
& $python -m pip install -r si-pi/requirements.txt
& $python -m unittest discover -s si-pi -v
& $python si-pi/run_study.py --out si-pi/replay/full-01
& $python si-pi/run_study.py --mode si --out si-pi/replay/si-01
& $python si-pi/run_study.py --mode pi --out si-pi/replay/pi-01
```

## SI 모델

전송선 두 구간을 ABCD 행렬로 연결한다. 위상 관례는 $e^{j\omega t}$이고, 단위 길이 직렬 임피던스와 병렬 어드미턴스는 각각 $R' + j\omega L'$과 $j\omega C'$이다. 아래 첨자나 프라임 표기의 의미는 다음과 같다.

| 기호 또는 설정 | 의미와 단위 |
| --- | --- |
| $R'$, $L'$, $C'$ | 단위 길이 저항 [Ω/m], 인덕턴스 [H/m], 정전용량 [F/m] |
| $L'=Z_0/v$, $C'=1/(Z_0v)$ | 구간의 입력 특성 임피던스 $Z_0$ [Ω]와 전파 속도 $v$ [m/s]로 환산한 계수 |
| $\omega$, $j$ | 각주파수 [rad/s]와 허수 단위 |
| $S_{11}$, $S_{21}$ | 50 Ω 양단 기준에서 계산한 복소 입력 반사·순방향 전달 계수 [무차원] |
| $V_{\mathrm{RX}}/V_{\mathrm{Th}}$ | 실제 설정한 소스·부하 저항을 적용한 수신 전압 대 테브난 전압의 비 [V/V] |
| UI | 비트 1개의 시간. 8 Gb/s에서 125 ps |

소스는 0/2 V NRZ이고 10–90% 상승시간 35 ps인 1차 필터를 통과한다. 보드 24 mm와 패키지 8 mm의 모델 전파 속도는 160 mm/ns, 정렬에는 두 구간의 비행시간 200 ps를 사용한다. 시드 42로 생성한 256비트에서 양끝 16비트씩을 제외하고 224비트를 평가한다. 시간 간격은 1.953125 ps다. 고정 샘플링은 0.5 UI, 판정 전압은 0.5 V다. 아이 높이는 해당 시점에서 가장 낮은 ‘1’ 전압과 가장 높은 ‘0’ 전압의 차이다. 판정 마진은 두 전압에서 고정 문턱까지의 거리 중 작은 값이다. 산란계수는 0.1–20 GHz에서 801점, 삽입손실은 $-20\log_{10}|S_{21}|$ [dB]로 계산한다.

모델 범위는 단일 종단, 상수 직렬 저항, 손실 없는 병렬 유전체, 이상화된 접속이다. 차동 모드, 주파수 의존 도체·유전체 손실, 지터, 누화, 실제 기판 추출 및 표준 적합성 평가는 범위 밖이다. 비트 오류 수는 이 유한 패턴의 판정 결과다.

## PI 모델

보드와 다이에 공급 경로, 연결 경로, 각 노드의 직렬 RLC 디커플링 가지를 둔다. 어드미턴스 행렬 $\mathbf{Y}$ [S]를 역행렬로 변환해 복소 임피던스 행렬 $\mathbf{Z}$ [Ω]를 얻는다. 포트에 주입하는 전류를 양으로 두므로 다이가 흡수하는 부하 전류 $I_{\mathrm{sink}}$ [A]에 대한 전압 편차는 $\Delta\mathbf{V}=-\mathbf{Z}_{:,\mathrm{die}}I_{\mathrm{sink}}$ [V]다. 여기서 $\mathbf{Z}_{:,\mathrm{die}}$는 다이 포트에 대응하는 열이다.

| 설정 | 값 |
| --- | --- |
| 공급 RL | 25 mΩ, 0.80 nH |
| 보드–다이 연결 RL | 12 mΩ, 0.55 nH |
| 보드 디커플링 | 100 nF, ESR 18 mΩ, ESL 0.35 nH |
| 다이 디커플링 | 케이스별 정전용량·ESR, 공통 ESL 0.08 nH |
| 주파수 평가 | 0.1 MHz–3 GHz 로그 1,601점에 평가 대역 경계 추가. 1–500 MHz에서 $\lvert Z_{\mathrm{die,die}}\rvert\leq 0.10$ Ω 평가 |
| 다이 전류 펄스 | 20 ns에서 시작, 0.5 A, 상승 1 ns, 유지 12 ns, 하강 1 ns. 상승·하강은 raised cosine |
| 과도응답 격자 | 25 ps, 16,384샘플, 409.6 ns 기록. FFT 32,768점과 두 배 길이 비교 |

ESR은 커패시터의 등가 직렬 저항, ESL은 등가 직렬 인덕턴스다. 임피던스 기준은 학습용 설정이다. 전압 강하 크기는 다이·보드별 $\max_t[-\Delta V(t)]$다. 모델은 소신호 선형 회로이며, 이상 공급원의 교류 기준점과 집중정수 기생성분을 사용한다. 레귤레이터 제어 루프, 배치 및 DC 바이어스에 따른 디커플링 변화, 추출된 전원 평면, 물리 측정과 공정 조건은 범위 밖이다.

## 파일 및 데이터 단위

| 경로 | 내용 |
| --- | --- |
| [`model.py`](model.py), [`run_study.py`](run_study.py) | 회로 모델과 조건 실행·CSV/NPZ/PNG 생성 |
| [`test_model.py`](test_model.py) | 정합 손실 없는 지연, DC, 상호성, 수동성, 독립 노드해석 및 신호처리 테스트 |
| [`results/inputs.json`](results/inputs.json), [`results/manifest.json`](results/manifest.json) | 사용 입력, 버전, 케이스 수치, 격자, 소스·산출물 SHA-256 |
| [`results/si/`](results/si/) | SI `summary.csv`, 조건별 NPZ 및 그래프 |
| [`results/pi/`](results/pi/) | PI `summary.csv`, 조건별 NPZ 및 그래프 |

NumPy로 `np.load(path, allow_pickle=False)`를 쓰면 원시 배열을 읽을 수 있다. SI NPZ에는 `frequency_hz` [Hz], `s11`, `s21` [복소수], `loaded_v_ratio` [V/V], `time_s` [s], `source_unshaped_thevenin_v`와 `receiver_v` [V], `phase_ui` [UI], `eye_v` [V, 행은 비트, 열은 위상], `bit_indices` [0부터], `scored_bits`, `source_bits`가 있다. PI NPZ에는 `frequency_hz` [Hz], `z_ohm` [Ω, 주파수 × 출력 노드 × 주입 노드], `time_s` [s], `sink_current_a` [A], `delta_voltage_v` [V, 시간 × 노드]가 있다. 두 노드 배열의 순서는 보드, 다이다.
