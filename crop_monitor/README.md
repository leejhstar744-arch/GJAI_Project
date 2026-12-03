# 작물 모니터링 파이프라인 (LangGraph)

천장 카메라 2대(CL, CR)와 작물 ID를 입력받아 작물별 모듈로 **생장 단계**와 **잎 이상 상태**를 판정하고, 두 카메라 스테레오로 **높이**를 측정해 트레이 칸별 보고서를 만듭니다.

## 폴더

저장소 전체 구성(`frontend/`, `api/`, `models/`, AWS 자동 반영)은 최상위 `README.md` 를 보세요.

| 폴더 | 내용 |
|---|---|
| `crop_monitor/` (이 폴더) | 작물 분석 파이프라인 (`config/`, `scripts/`, `src/`, `tests/`, `secrets/`, `data/`, `web/`(보정 스튜디오 화면), `docs/`(설명서 PDF), `pyproject.toml`) |
| `../models/growth/` | 생장 단계 모델 (봉오리 검출·FastSAM·등급 분류, `vlm_examples/`) |
| `../models/disease/` | 잎 이상 모델 (잎 탐지·상태 분류, `states.json`) |

> 아래 설명의 명령과 `config/`, `scripts/`, `data/`, `secrets/`, `out/`, `tests/` 경로는 모두 **`crop_monitor/` 기준**입니다. 먼저 `cd crop_monitor` 하세요.
> 모델은 설정 파일에서 `../models/...` 로 가리킵니다.

```
preprocess ─┬─(작물 등록됨)─┬─ growth_stage ─┐  생장 단계 (작물별 모듈)
(이미지 읽기) │               ├─ disease ──────┼─ merge ─ report
            │               └─ height ───────┘  잎 이상 (작물별 모듈) / 높이 (공통)
            └─(미등록 작물)── unknown_crop
```

> **2026-11-27 추가**
> - **구멍(화분) 위치 자동 찾기**: 실행마다 사진에서 트레이 격자를 찾아 구멍 12개 위치를 정함 (트레이·카메라가 움직여도 됨)
> - **빈 화분 판정**: 채도 조건 추가 (검은 덮개 = 무채색, 흙 = 갈색) → 11/27 사진 3세트 36칸 모두 맞음.
>   11/30 식물이 자라 사진 판단이 흔들려 **식물 위치 고정 표(`presence.method: fixed`)** 로 바꿈 — 사진 판단은 경고용
> - **스테레오 보정 관리 (A 체커보드 재보정 + B 자동 미세 조정)**: 실행 중 세로 어긋남을 B 로 자동 보정, 이력 · 되돌리기, `calib_manager.py`
>
> 아래 "보정 관리", "구멍 위치 자동 찾기" 참고.

## 모듈

| 모듈 | 원본 | 위치 | 하는 일 |
|---|---|---|---|
| 높이 (공통) | helpai-Height `stereo_pair.py` | `modules/height/`, `calibration/` | 정렬 → SGBM 시차 → 거리(cm) → 기준면(RANSAC) 대비 높이 지도. 세로 어긋남이 크면 자동 미세 조정(B) 후 다시 계산 |
| 장미 생장 단계 | helpai-Rose_Growth `rose_pipeline` | `modules/rose_growth/` | 구멍 위치 자동 찾기 → 빈 화분 판정 → 트레이 칸 나누기 → 봉오리 검출(YOLOv8m) → 등급 분류(YOLO26m-cls, 확신 0.8 미만은 Claude 가 다시 판단 = cascade) → Claude 검수·누락 추가 |
| 장미 이상 상태 | helpai-Rose_Disease `leafdx` (`rose_leaf_colab_keyfile.ipynb`) | `modules/rose_disease/` | 잎 탐지 → 잎별 상태 분류 → VLM 재확인 (켜져 있음) |

각 모듈의 원본 코드는 거의 그대로 두고, `adapter.py` 가 그래프와 연결합니다. 원본에서 바꾼 곳은 경로 기준(프로젝트 루트)과 API 키 위치(`secrets/`)뿐입니다.

**병합 기준은 트레이 칸(R1C1 ~ R3C4)** 입니다.
- 생장 단계: 칸별 최종 등급 (두 카메라 중 높은 등급)
- 높이: 스테레오 왼쪽 카메라에서 그 칸 식물 마스크 영역의 상위 5% 높이
- 잎 이상: 카메라별 잎 박스 중심이 그 카메라의 칸 식물 마스크 안에 있으면 그 칸의 잎

**판정** (`config/rules/A.yaml`): 칸마다 정상 · 주의 · 위험을 정하고, 종합 상태는 가장 나쁜 칸 (빈 칸 제외).
- 주의: 이상 잎 1장 이상, UNKNOWN(판단 보류) 잎이 있음, 또는 높이가 단계별 정상 범위 밖
- 위험: 한 칸의 이상 잎이 `critical_leaf_count`(3) 이상. 두 카메라가 같은 잎을 찍을 수 있어 **카메라별로 센 값 중 큰 값**을 씀
- VLM 재확인 판정을 잎 상태에 반영한 뒤 판정합니다 (`alerts.vlm_apply`, `[]` 이면 참고용으로만 저장)
  - `FALSE_ALARM`(모델은 병, VLM 은 정상) → 정상(FRESH)
  - `MISSED`(모델은 정상, VLM 은 병) · `OTHER_CLASS`(둘 다 병, 종류가 다름) → VLM 이 본 병
  - `NOT_A_LEAF`(잎이 아님) → 판정에서 뺌

## 설치

```powershell
uv sync
uv sync --extra web     # 보정 스튜디오(React 화면 + FastAPI 서버)까지. 화면 빌드에 Node.js LTS 필요
```

## API 키 (Claude)

`secrets/ANTHROPIC_API_KEY` 파일에 키 한 줄(`sk-ant-...`)을 넣으세요. 메모장에서 `.txt` 가 붙어도 됩니다. 이 폴더는 git 에 올라가지 않습니다.

- 생장 단계: 키가 있으면 원본 설정대로 Claude 검수·누락 추가를 쓰고, 등급은 `cls_backend: cascade` 로 YOLO26m-cls 확신이 `cascade_below`(0.8) 미만인 봉오리만 Claude 가 다시 정합니다 (`yolo` 로 바꾸면 YOLO 만). 키가 없으면 그 단계를 끄고 YOLO 결과만 씁니다 (보고서 경고에 표시). Claude 에게는 `models/growth/vlm_examples/<클래스>/` 의 예시 사진(not_bud, grade_one ~ grade_four 각 3장)을 함께 보냅니다 (`vlm.examples_per_class: 3`).
- 잎 이상 VLM 재확인: **켜져 있습니다** (`config/crops.yaml` 의 `disease.vlm.enabled`). 이상 · UNKNOWN 잎 전부와 정상 잎 5장을 사진마다 최대 40장까지 Claude 에게 다시 묻습니다. 장미 샘플 1회 약 $0.28. 키가 없으면 이 모듈이 실패하니 `enabled: false` 로 끄세요. VLM 의 판정 · 증상 · 이유는 `crop_data.json` 에 저장되고, VLM 판정으로 상태가 바뀐 잎은 보고서의 "VLM 재확인으로 바뀐 잎" 표에 나옵니다 (모델 판정과 함께). 보고서의 "잎 상태" 칸은 VLM 반영 후 개수입니다 (VLM 적용 전 개수는 `crop_data.json` 의 `model_counts`).

## 실행

```powershell
uv run python scripts/run.py --crop A --CL data/samples/rose_CL.jpg --CR data/samples/rose_CR.jpg --out out/run
```

`--out` 을 주면 `out/run/<시각>/` 에 `report.md`, `crop_data.json`, 모듈별 시각화(`growth/`, `disease/`, `height/`)가 저장됩니다.
구멍 자동 찾기 확인 그림은 `growth/holes_<카메라>.jpg` 입니다.

사진 파일 대신 **카메라 API 의 최신 동시 촬영 쌍**으로 실행할 수도 있습니다 (`config/crops.yaml` 의 `camera_api`, 토큰은 `LEAFDX_API_TOKEN` 또는 `secrets/SMARTCUBE_API_TOKEN`).

```powershell
uv run python scripts/run.py --crop A --from-api --out out/run
uv run python scripts/run.py --crop A --from-api --since 2026-11-29T10:00 --out out/run
```

받은 사진은 결과 폴더(`--out` 이 없으면 `out/api_inputs/<시각>/`)에 `input_CL.jpg`, `input_CR.jpg`, `input_api.json`(쌍 번호 · 촬영 시각)으로 남습니다. `--from-api` 와 `--CL/--CR` 는 함께 쓸 수 없고, `--since` 는 `--from-api` 와만 씁니다. 최근 3일 안에서 가장 새 쌍을 씁니다.

### 높이 모듈 켜기 · 끄기
`config/crops.yaml` 의 `height.enabled: false` 면 높이 모듈을 건너뜁니다 (높이 계산 · 보정 파일 확인 · 자동 미세 조정 B 모두 안 함).
칸별 높이는 "-", 높이 범위 판정은 하지 않고, 보고서 "실행 모듈" 에 `높이 끔` 으로 나옵니다 (실패는 `높이 X`).
설정을 바꾸지 않고 이번 실행만 바꾸려면 `--no-height` / `--height`:

```powershell
uv run python scripts/run.py --crop A --from-api --no-height --out out/run
```

## 설정 파일

| 파일 | 내용 |
|---|---|
| `config/crops.yaml` | 카메라 이름·스테레오 좌우, 높이 모듈 설정, 보정 관리(`height.autocalib`), 카메라 API(`camera_api`), 작물 레지스트리 |
| `config/rules/A.yaml` | 장미 등급 라벨·정상 높이 범위, 잎 이상 유형별 심각도, 경고 기준, VLM 판정 반영 (`vlm_apply`) |
| `config/rose/growth.yaml`, `holes_CL.yaml`, `holes_CR.yaml` | 생장 단계 원본 설정 (트레이 배치, 구멍 자동 찾기 `holes_auto`, 빈 화분 판정, 검출·등급·Claude 검수). `holes_<카메라>.yaml` 은 카메라별 저장된 구멍 좌표 (자동 찾기 실패 때 사용, 출발점 · 간격 기준). 12/1 에 `holes.yaml` 한 파일에서 나눔 |
| `config/rose/disease.json` | 잎 이상 원본 설정 (잎 탐지·분류 임계값) |
| `config/stereo/stereo_calib.npz` | 지금 쓰는 스테레오 보정. 2026-11-30 실제 체커보드 21쌍으로 재보정 (간격 36.5mm, 줄자 58cm 기준). 처음 보정은 2026-11-11 체커보드 33쌍 (간격 33.3mm) |
| `config/stereo/history/` | 보정 이력 (`current.json` = 지금 버전). 지금은 11/30 A `20261130T130852_A`. 40mm 로 맞춘 `20261130T114817_A`, 11/27 B, 처음 보정도 남아 있어 `calib_manager.py rollback --to <ID>` 로 되돌릴 수 있음 |

자주 바꾸는 값

| 하고 싶은 것 | 파일 | 항목 |
|---|---|---|
| 잎 분류 모델 바꾸기 | `config/crops.yaml` | `disease.cls_weights` (지금 `leaf_cls_yolov8m_du.pt`) |
| 잎 이상 VLM 켜기 · 끄기 | `config/crops.yaml` | `disease.vlm.enabled` |
| 생장 등급을 누가 정하나 | `config/rose/growth.yaml` | `grading.detector.cls_backend` (`cascade` 지금 / `yolo` / `vlm`), `cascade_below` (0.8) |
| 빈 화분 판정 방식 | `config/rose/growth.yaml` | `presence.method` — 지금 `fixed` (아래 표대로). `dark_cover` = 사진으로 판단 |
| 빈 화분 사진 판단 기준 | `config/rose/growth.yaml` | `presence.dark_v_max` (110), `presence.dark_s_max` (100), `presence.empty_ratio` (0.275) — 구멍 원 안에서 명도 110 이하·채도 100 이하인 픽셀 비율의 두 카메라 평균이 이 값 이상이면 빈 칸. `fixed` 일 때는 표와 다르면 보고서에 경고 |
| 구멍 위치 자동 · 고정 | `config/rose/growth.yaml` | `holes_auto.mode` (지금 `fixed` = 저장된 위치 그대로 / `auto` = 실행마다 밝기로 찾음), 통과 기준 `holes_auto.min_score` (1.25), 사진 밖 띠 `holes_auto.off_image_dark` (true), 원 크기 `radius_ratio` (0.25) |
| 구멍 위치 Claude 로 다듬기 (점검용) | `config/rose/growth.yaml` | `holes_vlm` (model, effort), 실행: `find_holes.py --vlm [--write]` |
| 높이 모듈 켜기 · 끄기 | `config/crops.yaml` | `height.enabled` (true / false), 이번 실행만: `run.py --no-height` / `--height` |
| 실행 중 자동 보정(B) 켜기 · 끄기 | `config/crops.yaml` | `height.autocalib.in_pipeline` |
| 식물 있는 칸 (지금 사용) | `config/rose/growth.yaml` | `layout.plants` (O / X, 지금 `XOXO / OXOX / XOXO`, R2C2 유리 용기 = X). **화분을 옮기면 고칠 것** |
| 위험 기준 · 심각도 | `config/rules/A.yaml` | `alerts.critical_leaf_count`, `anomalies.<유형>.severity` |

### 스테레오 좌우 주의

2026-11-30 재보정에서 `stereo_calib.npz` 의 왼쪽 = **CUBE001-C1 = CL** 로 나와 `cameras.stereo_left: CL` 로 바꿨습니다 (시차 +70px).
11/11 보정 때는 CR(C2) 이 왼쪽이었습니다 — 11/27 사진에서 "좌우 바뀜" 으로 나온 것과 같은 변화입니다.
보고서에 "정렬 후 세로 어긋남" 경고가 나오면 카메라가 움직였거나 좌우가 바뀐 것이니 다시 보정하세요.

## 보정 관리 (A 체커보드 재보정 + B 자동 미세 조정)

```
실행마다 상태 확인 (세로 어긋남)
   정상 ≤ 2px ─────────────────────────────▶ 그대로
   어긋남 ──▶ B 자동 미세 조정 ── 검증 통과 ──▶ 새 버전 저장·교체, 높이 다시 계산
                                 └ 실패 ─────▶ 보고서에 "체커보드 재보정(A) 필요" 안내
   좌우 바뀜 (시차 음수) ─────────────────────▶ cameras.stereo_left/right 바꾸라고 안내
```

| | A. 체커보드 재보정 | B. 자동 미세 조정 |
|---|---|---|
| 고치는 것 | 렌즈 특성(K, D) + 두 카메라 자세 전부 + 간격 | 오른쪽 카메라가 **제자리에서 돈 양**만 (렌즈 특성·간격은 A 값 유지) |
| 필요한 것 | 체커보드를 여러 위치·각도로 동시 촬영 (6쌍 이상) | 평소 작물 사진 쌍 (사람 손 필요 없음) |
| 언제 | 설치, 해상도·렌즈 변경, B 실패 | 카메라가 살짝 밀렸을 때 (파이프라인이 자동으로) |

**B 가 맞추는 회전과 못 맞추는 회전**
- 끄덕임(간격 축 둘레)·기울어짐(광축 둘레)은 세로 어긋남으로 바로 보여서 사진만으로 맞춥니다.
- 좌우 돌아감(세로 축 둘레, yaw)은 세로 어긋남에 거의 안 보이고 **거리만** 바꿉니다 (1° ≈ 시차 11px).
  세 회전을 한꺼번에 풀면 세로 어긋남은 0 이 되지만 큐브 거리가 56.7cm → 82cm 로 틀어지는 것을 확인했습니다.
  그래서 좌우 돌아감은 **거리 기준**(보정이 맞을 때 잰 트레이 거리, 또는 줄자 실측)이 있을 때만 그 거리에 맞춥니다.
  → A 를 한 직후 `set-reference` 로 기준을 기록해 두세요.

**보정 이력**: `config/stereo/history/` 에 버전(id, 출처 A/B/initial, 세로 어긋남, 거리 기준)이 쌓이고,
지금 쓰는 파일은 그대로 `config/stereo/stereo_calib.npz` 입니다. 언제든 `rollback` 으로 되돌립니다.

```powershell
uv run python scripts/height/calib_manager.py status
uv run python scripts/height/calib_manager.py check --pair data/samples/rose_CL.jpg data/samples/rose_CR.jpg
uv run python scripts/height/calib_manager.py auto --pair data/samples/rose_CL.jpg data/samples/rose_CR.jpg --dry-run
uv run python scripts/height/calib_manager.py auto --from-api --n 3
uv run python scripts/height/calib_manager.py checkerboard --since 2026-11-27T10:00 --square 24.2
uv run python scripts/height/calib_manager.py checkerboard --zip 체커보드.zip --square 24.2
uv run python scripts/height/calib_manager.py checkerboard --dir out/calib_20261130 --square 24.2 --keep-intrinsics --baseline-mm 36.5
uv run python scripts/height/calib_manager.py set-reference --from-api --n 1
uv run python scripts/height/calib_manager.py rollback
```

- `--pair CL.jpg CR.jpg` 는 파이프라인 카메라 이름 순서입니다. 스테레오 좌우는 `cameras.stereo_left/right` 로 자동 배치됩니다.
- `--from-api` 는 스마트큐브 서버에서 두 ESP32-CAM 의 동시 촬영(pair) 사진을 받습니다 (`config/crops.yaml` 의 `camera_api`).
  토큰은 환경 변수 `LEAFDX_API_TOKEN` 또는 `secrets/SMARTCUBE_API_TOKEN` 파일 (git 에 안 올라감).
- A 의 사진은 세 가지로 넣습니다: `--since`(API 에서 받기), `--dir`(L_NN.jpg / R_NN.jpg 폴더), `--zip`(체커보드 사진 ZIP).
  `--zip` 은 압축을 풀고 (`calibration/zip_pairs.py`)
  - 카메라: 파일 이름(없으면 폴더 이름)의 카메라 SN(`CUBE001-C1`), `CL`/`CR`, `C1`/`C2`, `left`/`right`, `L`/`R` 로 판정 → `stereo_left` 카메라가 L
  - 짝: ① 사이드카 `<이름>.json` 의 `request_id` ② 카메라 표시만 다른 같은 이름 (`CL_03.jpg` ↔ `CR_03.jpg`, `left/01.jpg` ↔ `right/01.jpg`) ③ 이름 속 촬영 시각(`20261129_163544…`)이 2초 안
  - 짝 결과 요약이 출력되고(`--verbose` 면 쌍별 목록), 짝이 6쌍 미만이면 이유(카메라를 모르는 사진 / 짝 없는 사진 예시)와 함께 멈춥니다. 좌우가 반대로 붙어도 계산에서 바로잡습니다.
- 확인 그림(평행화 전후 + 가로선)은 `out/calib/<시각>/` 에 저장됩니다.
- 테스트는 운영 중 바뀌는 보정 대신 처음 보정의 복사본(`tests/data/stereo_calib_ref.npz`)을 씁니다.
- 설정: `config/crops.yaml` 의 `height.autocalib` (파이프라인 안 자동 실행 `in_pipeline`, 기준값, B 검증 기준).
- A 는 원본 도구(`collect_pairs.py`, `stereo_calibrate.py`)를 그대로 실행하고, 결과를 검증(세로 어긋남 ≤ 1.5px,
  쌍 6개 이상, 간격 변화 10% 이내, 렌즈를 새로 계산했으면 초점거리 변화 20% 이내)한 뒤 이력에 넣습니다. 실패하면 이유를 알려 주고 지금 보정은 그대로 둡니다.
- `--keep-intrinsics`: 렌즈 특성(K, D)을 지금 보정 값으로 고정하고 쌍마다 solvePnP 로 두 카메라 자세만 계산합니다 (`stereo_calibrate.py --intrinsics`).
  보드를 바닥에 눕혀서만 찍으면 초점거리가 틀리게 나오기 때문입니다 (11/30: 604px → 72px). 렌즈까지 새로 계산하려면 보드를 30° 정도 기울인 사진도 찍으세요.
- `--baseline-mm`: 계산된 카메라 간격이 이 값이 되도록 칸 크기를 비례로 바꿔 한 번 더 계산합니다 (간격 변화 검사 생략).
  거리는 간격에 비례하므로 **줄자로 잰 카메라 → 바닥 거리에 맞는 간격**을 넣는 것이 가장 정확합니다.
  이력에 `baseline_from_photos_mm`(사진 값), `baseline_forced_mm`, `square_effective_mm`(계산에 쓴 칸)이 남습니다.

### 2026-11-30 실제 체커보드 A
- 사진: 카메라 서버의 체커보드 동시 촬영 중 보드가 두 사진 모두에서 잡힌 21쌍 (`out/calib_20261130`, 칸 24.2mm, L = CUBE001-C1).
- 보드를 눕혀만 찍어 렌즈를 새로 계산하면 실패 → `--keep-intrinsics` 로 세로 어긋남 0.073px.
- 칸 24.2mm 로는 간격 35mm, 직접 잰 간격은 40mm 로 서로 맞지 않아, 줄자로 잰 카메라 → 바닥 **58cm** 에 맞춰 `--baseline-mm 36.5`
  (바닥 보드 계산 거리 57.8 ~ 58.0cm). 11/29 트레이 사진 세로 어긋남 0.35px.
- 다음: 트레이 사진으로 `set-reference --from-api` 기록, 높이를 아는 물체로 확인. `data/samples` 장미 사진은 예전 배치라 새 보정과 맞지 않습니다.

## 구멍 위치 자동 찾기

트레이 직사각형 + 3×4 격자를 사진에 통째로 맞춥니다: 트레이 안은 어둡고, 바깥 띠는 밝은(은색 반사판) 쪽으로.
잎·꽃·전선(채도 높은 픽셀)은 점수에서 빼므로 화분이 잎에 가려도 찾습니다. 설정은 `config/rose/growth.yaml` 의 `holes_auto`.

- 구멍 위치 파일은 카메라마다 하나: `growth.yaml` 의 `holes_file: {CL: config/rose/holes_CL.yaml, CR: config/rose/holes_CR.yaml}` (12/1 에 `holes.yaml` 에서 나눔, 값은 11/11 배치 그대로).
  예전처럼 `holes_file: config/rose/holes.yaml` 한 파일(`{CL: .., CR: ..}`)도 됩니다. 아래의 `holes.yaml` = 이 카메라별 파일.
- **지금은 `mode: fixed`** (12/1): 실행마다 찾지 않고 `holes_CL.yaml` / `holes_CR.yaml` 을 그대로 씁니다. 이 두 파일은 12/1 `find_holes.py --vlm` 결과
  (`out/holes/20261201_144648`, 실제 화분과 평균 16~17px). 트레이 · 카메라를 옮기면 `--from-api --vlm` 으로 다시 정해 저장하세요.
  fixed 에서는 '트레이·카메라 이동' 경고와 `growth/holes_<카메라>.jpg` 가 나오지 않으니, 옮긴 뒤에는 `growth/<시각>/vis_<카메라>.jpg` 의 칸 원을 확인하세요.
- `mode: auto` 이면 실행마다 찾아서 쓰고, 실패하면 `holes.yaml` 로 대신하며 보고서에 경고합니다.
- `holes.yaml` 과 간격의 25% 넘게 다르면 "트레이·카메라가 움직였음" 경고 (자동 위치는 계속 사용).
- 확인 그림: `out/run/<시각>/growth/holes_<카메라>.jpg` (빨강 = 트레이 테두리, 청록 = 구멍).
- 가정: R1C1 = 사진 왼쪽 위. 트레이를 180° 돌려 넣으면 칸 번호가 바뀌니 트레이에 방향 표시를 해 두세요.
- 간격 잡기: 트레이 한쪽 바깥이 검은 전선·벽이면 밝기만으로는 그 변 위치가 정해지지 않아 간격이 작게 잡힐 수 있습니다
  (CL2/CR2 에서 가로 간격 5% 작음 → 4열 원이 화분 왼쪽으로 빠짐). 그래서 `holes.yaml` 간격과 다를수록 점수를 깎습니다
  (`pitch_prior_weight: 3.0`, 세로/가로 비 1 에서 벗어남은 `aspect_weight: 0.5`).
  **카메라 높이를 바꾸면** 간격 자체가 바뀌므로 `pitch_prior_weight: 0` 으로 `find_holes.py --write` 를 실행해 `holes.yaml` 을 새로 만든 뒤 3.0 으로 되돌리세요.
- 사진 밖으로 나간 띠: 바깥 띠가 사진 밖으로 나가면 그 부분을 '밝지 않음'으로 셉니다 (`off_image_dark: true`, 12/1).
  예전처럼 빼고 세면 격자를 사진 가장자리 밖으로 밀어 나쁜 변(전선 · 팬 앞)을 피하는 쪽이 점수가 높아져, 12/1 CL 이
  0.6칸 왼쪽으로 밀렸습니다 (R1C1 이 트레이 밖 투명 컵 위). 점수가 조금씩 낮아져 통과 기준 `min_score` 를 1.4 → 1.25 로.
- **한계 (12/1)**: 잎이 무성하고 투명 컵 · 유리 용기 · 페트병이 놓인 트레이는 "안은 어둡고 바깥은 밝다" 가 맞지 않아,
  맞는 위치의 점수가 틀린 위치보다 낮게 나옵니다. 12/1 CL3/CR3 실제 화분 중심과의 평균 거리(화분 간격 약 260px):

  | | `off_image_dark: false` (예전) | `true` (지금) | `find_holes.py --vlm` |
  |---|---|---|---|
  | CL | 155px (0.6칸) | 51px | 16px |
  | CR | 37px | 104px (0.4칸) | 17px |

  `off_image_dark` 는 CL 을 고치지만 CR 은 오히려 나빠집니다 (처음에 'CR 도 바로잡음' 이라고 했던 것은 잘못 본 것).
  이런 트레이는 **`--vlm` 으로 위치를 정해 저장하고 `holes_auto.mode: fixed`** 로 쓰는 것을 권합니다.
- `--vlm` (Claude 로 다듬기, `rose_pipeline/hole_vlm.py`): 밝기로 찾은 격자(실패하면 저장된 위치)에서 출발해 후보 격자 9개씩
  3단계(이동 · 간격 → 좌우 · 위아래 → 미세)로 그림을 보여 주고 가장 잘 맞는 번호를 고르게 합니다. 좌표는 코드가 만들고 Claude 는 고르기만.
  카메라마다 요청 3번 (12/1 CL3/CR3: 6번에 입력 약 5.3만 토큰). 파이프라인 실행 때는 쓰지 않는 점검용입니다.
  결과: `out/holes/<시각>/holes_<카메라>_vlm.jpg`(확인 그림), `vlm_<카메라>/`(후보 그림, 고른 것은 `_pick`), `vlm_<카메라>.json`(단계별 답 · 위치).
  설정은 `growth.yaml` 의 `holes_vlm` (model, effort medium). 확인용 샘플 `data/samples/CL3.jpg`, `CR3.jpg`.

```powershell
uv run python scripts/rose_growth/find_holes.py --CL data/samples/CL1.jpg --CR data/samples/CR1.jpg
uv run python scripts/rose_growth/find_holes.py --CL ... --CR ... --write     # 성공한 카메라 파일만 갱신 (이전 파일 백업)
uv run python scripts/rose_growth/find_holes.py --CL data/samples/CL3.jpg --write   # holes_CL.yaml 만 갱신
uv run python scripts/rose_growth/find_holes.py --from-api --vlm               # Claude 로 다듬기 → 확인 그림 보기 (요금 발생)
uv run python scripts/rose_growth/find_holes.py --from-api --vlm --write       # 다듬은 위치로 저장 (이전 파일 .bak)
```

### 2026-11-27 사진(CL1, CR1)로 확인한 것
- 구멍: 두 카메라 모두 찾음. `holes.yaml` 보다 간격의 약 40% 어긋나 있었음 (트레이·카메라 이동).
  자동 위치로 바꾸자 빈 화분 판정 오류가 6칸 → 3칸. 남은 3칸은 흙이 많이 보이는 식물 칸을 '어두움 = 빈 칸' 으로 본 것.
- 빈 화분 판정: 검은 덮개는 무채색, 흙은 갈색 기운이 있어 `presence.dark_s_max`(채도 조건)를 추가.
  `dark_v_max 110 / dark_s_max 100 / empty_ratio 0.25`, 원 반지름 `radius_ratio 0.25` 로 사진 3세트 36칸 모두 맞음
  (식물 칸 최고 0.22, 빈 칸 최저 0.28. 예전 100 / 채도 조건 없음 / 0.30 은 0.44 와 0.40 으로 겹침.
  간격 보정 후 원이 화분에 정확히 맞자 반지름 0.3 은 흙·화분 벽까지 덮어 0.25 / 0.26 으로 거의 붙어서 0.25 로 줄임).
- 보정: 그때 좌우(CR = 왼쪽)로는 시차가 음수, 바꾸면 세로 어긋남 36px → **좌우가 바뀌었고 카메라도 크게 움직임**.
  `calib_manager.py check` 가 이것을 "좌우 바뀜" 으로 알려 줬고, 11/30 체커보드 재보정(A)으로 해결 (위 "2026-11-30 실제 체커보드 A").

### 2026-11-30 API 사진으로 확인한 것 — 빈 화분 판정을 고정 표로
- 몇 분 간격 실행 3번에서 식물 수가 6 · 3 · 4 로 흔들림. 식물이 크게 자라 흙이 넓게 보이는 식물 칸
  (R1C4 0.51~0.57, R2C1 0.26~0.44, R3C2 0.33~0.34)이 잎에 덮인 빈 칸(R2C4 0.37~0.43)보다 어둡게 나옴.
- 명도 · 채도 · 원 반지름 · 기준을 모두 바꿔 봐도 사진 5세트 58칸 중 최소 5칸 틀림 → 기준값만으로는 못 맞춤.
  `empty_ratio` 는 0.25 → 0.275 (예전 36칸 그대로, 11/30 은 7칸 → 5칸 틀림).
- 그래서 `presence.method: fixed` 로 `layout.plants` 표를 그대로 씀. 사진 판단은 계속 계산해 표와 다르면
  보고서 "처리 경고" 에 `생장 단계: 식물 위치 R1C4: 고정 설정은 식물, 사진 판단은 빈 구멍 (점수 0.51)` 처럼 남김.
  11/30 사진 2쌍 모두 식물 6칸(R1C2, R1C4, R2C1, R2C3, R3C2, R3C4)으로 맞음. R2C2(유리 용기)는 매번 경고가 나옴.

## 보정 스튜디오 (구멍 위치 · 식물 위치 표 · 높이 모듈 · 높이 보정 A)

사진 위에서 구멍 원을 끌어 옮기고, 칸마다 식물 O/X 를 바꿔 저장하는 화면입니다. 높이 모듈 켜기 · 끄기와 높이 보정 A(체커보드)도 여기서 합니다.
화면은 React(`web/`), 서버는 FastAPI(`src/crop_monitor/web/`) — 명령 하나로 둘 다 켜집니다.

> **팀원 PC 용 도구입니다. 서버(Lumiela/helpai `langgraph` · `main`)에 올릴 때는 web 폴더를 빼고 올리세요** —
> `web/`, `src/crop_monitor/web/`, `tests/test_web_*.py`, `pyproject.toml` · `uv.lock` 의 web 패키지 변경.
> 그래서 서버 저장소에는 아래 `crop-studio` 명령이 없습니다. 서버의 보정 기능은 `crop_monitor.calc`(아래 "서버(api)에서 쓰는 계산 함수")를 씁니다.

```powershell
uv run --extra web crop-studio --open                                    # 브라우저 http://localhost:8000
uv run --extra web crop-studio --sandbox out/studio_sandbox --open       # 연습 모드 (설정 복사본에 저장, 실제 설정은 그대로)
```

- 처음 실행하거나 `web/` 화면 코드가 바뀌었으면 시작 전에 화면을 자동으로 빌드합니다 (`npm ci` 처음 한 번 + `npm run build`, Node.js LTS 필요).
  `--build always` = 항상 다시 빌드, `--build never` = 빌드하지 않음. Node.js 가 없으면 예전에 빌드한 화면을 쓰거나, 없으면 첫 화면에 설치 방법을 보여 줍니다.
- 연습 모드: `--sandbox-reset` 을 붙이면 복사본을 지우고 실제 설정에서 다시 복사합니다. 화면 위에 주황 띠가 나옵니다.
- 다른 컴퓨터에서 열려면 `--host 0.0.0.0` (로그인 기능이 아직 없으니 같은 내부망에서만).
- 화면 테마 A · B · C 는 오른쪽 위에서 고릅니다 (브라우저에 기억).

| 할 일 | 방법 |
|---|---|
| 사진 고르기 | 왼쪽 "사진": 실행 결과 폴더(`out/run/<시각>`), 샘플, "카메라 서버 최신 사진 받기" |
| 한 칸 옮기기 | 사진의 원을 끌기 (칸별 미세 이동으로 남음) |
| 격자 전체 옮기기 | Shift + 원 끌기, 또는 왼쪽 "격자" 숫자 (가운데 x · y, 가로 · 세로 간격, 회전) |
| 식물 O/X | 원을 클릭(끌지 않음) 또는 오른쪽 "트레이 칸" 타일 누르기 (두 카메라 공통) |
| 자동으로 맞추기 | "밝기로 자동 찾기"(요금 없음) / "Claude 로 다듬기"(`find_holes --vlm` 과 같음, 카메라마다 요청 3번 — 요금 확인 체크 필요). 결과는 화면에만 반영, 저장은 따로 |
| 되돌리기 | 왼쪽 "실행 취소" · "다시 실행" (Ctrl+Z · Ctrl+Y). 저장 뒤에는 `.bak` 파일 |
| 저장 | 오른쪽 "바뀐 것" → "구멍 위치 저장" → `holes_CL.yaml` · `holes_CR.yaml` (옮긴 카메라만), "식물 위치 표 저장" → `growth.yaml` 의 `layout.plants` 세 줄만 (주석 그대로). 이전 파일은 `.bak` |
| 높이 모듈 켜기 · 끄기 | "높이 모듈" 카드 스위치 → "높이 설정 저장" (`config/crops.yaml` 의 `height.enabled` 한 줄만, 이전 파일 `.bak`) |
| 높이 보정 A (체커보드) | "높이 보정 A" 펼치기 → 사진(카메라 서버 · ZIP · 폴더), 칸 크기, 렌즈 값 고정, 거리 맞추기(줄자 cm · 간격 mm · 사진 값) → "A 실행" → 결과 확인(세로 어긋남 · 간격 · 쌍 수 · 바닥 보드 거리 · 평행화 그림) → "적용" 을 눌러야 교체. 이력 표와 되돌리기, 적용 뒤 "거리 기준 기록" |

- 원 옆 숫자 = 빈 화분 사진 판단 점수(어두운 픽셀 비율). 주황 테두리 · ⚠ = 사진 판단과 표가 다른 칸.
- "바뀐 것" 에 카메라별 구멍 이동(평균 · 최대 px)과 바뀐 O/X 가 나옵니다. 저장해야 다음 파이프라인 실행부터 적용.
- 화면을 연 뒤 다른 곳(다른 창 · 손으로 고친 파일)에서 같은 파일이 바뀌었으면 저장하지 않고 "다시 읽기" 를 안내합니다 (파일 버전 확인).
- 높이 보정 A: 계산은 `checkerboard.run(activate=False)` 로 이력에만 저장하고, 화면에서 "적용" 해야 `stereo_calib.npz` 가 바뀝니다.
  "줄자 거리" 를 고르면 1차 계산(사진 간격)으로 가장 먼 보드(바닥 보드) 거리를 재고, 줄자 값에 맞게 간격을 비례로 정해 2차 계산합니다
  (`checkerboard.run_with_tape` — 1차 계산도 이력에 '사용 안 함' 으로 남음). 계산 폴더 `out/calib_A/<시각>/` (모은 사진 `pairs/`, 평행화 그림).
- 코드
  - 화면: `web/src/` (`App.tsx`, `components/`, 원 계산 `geometry.ts` 는 서버와 같은 식)
  - 서버 주소: `src/crop_monitor/web/app.py` (API 목록은 파일 맨 위), 서버 쪽 일: `service.py`, 화면 빌드 확인: `build.py`
  - 계산 (파일과 무관): `src/crop_monitor/calc/` (아래)
  - 이 PC 의 파일 저장: `src/crop_monitor/studio/core.py` (yaml), 높이 보정 A 실행 · 이력 저장: `studio/calib_a.py`, `calibration/checkerboard.py`
- 화면 개발: 서버를 `crop-studio --reload` 로 켜고 `web/` 에서 `npm run dev` → http://localhost:5173 (고치면 바로 반영, `/api` 는 8000 으로 전달).

### 서버(api)에서 쓰는 계산 함수 — `crop_monitor.calc`

보정 스튜디오의 계산만 떼어 낸 곳입니다. **값을 받아 결과를 돌려주기만 하고 파일을 읽거나 쓰지 않습니다.**
저장은 바깥 코드가 맡습니다 (이 PC: `studio/core.py` · `calibration/store.py`, 서버: api 가 Supabase 큐브별 저장).
numpy · OpenCV · PyYAML 만 쓰고 ultralytics · torch · FastAPI · langgraph · anthropic 을 불러오지 않습니다 (`tests/test_calc.py` 가 확인).

| 함수 | 받는 것 | 돌려주는 것 |
|---|---|---|
| `holes.find_holes(image, rows, cols, prior, settings)` | 사진(바이트 또는 배열), 행 · 열, 이전 구멍 위치, `holes_auto` 값 | `{ok, score, reason, holes, grid, shift_ratio}` |
| `holes.refine_holes(image, rows, cols, ask, grid= 또는 holes=)` | 사진, 출발 격자 또는 구멍 위치, **AI 호출 함수 `ask`** | `{holes, grid, picks, hints, usage}` |
| `holes.layout_check(images, holes, rows, cols, presence, radius_ratio, plants)` | 카메라별 사진 · 구멍 위치, 식물 표 | 칸별 사진 판단 점수 · 원 · 표와 다른 칸 |
| `holes.plants_dict` / `plants_table` | 식물 O/X 표 ↔ `{칸: True/False}` | |
| `calib.calibrate_checkerboard(pairs, square_mm, current=, ...)` | 체커보드 사진 쌍 바이트, 칸 크기, 지금 보정 npz 바이트 | `CalibResult(ok, reason, npz 바이트, report, meta, rectified_jpg, distances)` |
| `calib.calibrate_checkerboard_tape(pairs, tape_cm, ...)` | 위 + 줄자로 잰 카메라 → 바닥 거리 | (2차 결과, 정보) |
| `calib.pairs_from_zip(zip_bytes, serials, left, right)` | 체커보드 사진 ZIP 바이트 | 사진 쌍 · 짝 맞추기 요약 |
| `calib.history_entry(npz, meta, parent=)` | 보정 결과 | 보정 이력 항목 (`config/stereo/history/<id>.json` 과 같은 형식) |

- **AI 호출 `ask(system, parts, schema) -> 답 dict`**: `parts` 는 `{"type": "text", "text"}` · `{"type": "image", "jpeg": 바이트}` 목록이라 특정 AI 회사 형식이 아닙니다.
  서버는 Gemini 클라이언트로 이 함수를 만들어 넘기면 됩니다. Claude 모양 클라이언트(anthropic SDK, `anthropic_gemini`)는 `holes.client_ask(client, model, effort)` 로 감쌉니다.
- **값 형식 (바꾸지 말 것)**: 구멍 위치 `{"R1C1": [x, y]}` 정규화 좌표(소수 4자리), 식물 표 `[["X","O",...],...]`, 격자 `{cx, cy, px, py, theta, offsets}`, 보정 이력 항목(`id`, `created`, `source`, `method`, `baseline_mm`, `rect_dy_median_px`, ...).
- 체커보드 계산은 원본 도구 `scripts/height/stereo_calibrate.py` 를 임시 폴더 안에서 실행합니다. api 에 넣을 때 이 파일도 같이 두고 `script=` 또는 환경 변수 `CROP_MONITOR_STEREO_CALIBRATE` 로 위치를 알려 주세요.

## 작물 추가 (작물 N)

1. `src/crop_monitor/modules/<모듈>/adapter.py` 작성 — `run(images, spec, out_dir) -> (결과, 경고)` (장미 어댑터와 같은 출력 형식)
2. `config/crops.yaml` 에 작물 항목 추가 (`growth.module`, `disease.module`)
3. `config/rules/N.yaml` 작성

그래프 코드는 수정하지 않습니다.

## 테스트

```powershell
uv run pytest                  # 전체 52개 (실제 모델로 그래프 실행 포함, 약 4분. 키가 있으면 Claude 요금 발생)
uv run pytest -m "not slow"    # 빠른 테스트만
```
