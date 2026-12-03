"""보정 계산 — 파일을 읽고 쓰지 않는 계산만 (api 가 가져다 쓰는 곳).

값을 받아 결과를 돌려주기만 한다. 설정 파일(구멍 파일 · growth.yaml · crops.yaml) · 보정 저장소 읽기/쓰기는
바깥 코드가 맡는다:
    이 PC        : crop_monitor.studio.core (yaml 파일), crop_monitor.calibration.store (config/stereo)
    서버(api)     : Supabase 큐브별 저장

    holes : 구멍 자동 찾기 · AI 로 다듬기 · 격자 ↔ 구멍 위치 · 사진 판단 점수 · 식물 O/X 표
    calib : 체커보드 보정 (사진 쌍 바이트 → npz 바이트 · 보고서 · 확인 그림 · 이력 항목)

의존: numpy, OpenCV, PyYAML 만. ultralytics · torch · FastAPI · langgraph · anthropic 을 불러오지 않는다
(tests/test_calc.py 가 확인).

값 형식 (대시보드 · Supabase 표가 이 형식을 기준으로 함 — 바꾸지 말 것)
    구멍 위치  : {"R1C1": [x, y], ...}  사진 크기 대비 정규화 좌표 (0~1, 소수 4자리)
    식물 표    : [["X", "O", ...], ...]  행마다 한 줄 (growth.yaml layout.plants 와 같음), 또는 {"R1C1": True, ...}
    격자       : {"cx", "cy", "px", "py", "theta", "offsets": {"R1C1": [dx, dy]}}  원본 사진 px, theta 라디안
    보정 이력  : {"id", "created", "source", "method", "baseline_mm", "rect_dy_median_px", ...}
                 (config/stereo/history/<id>.json 과 같은 항목 — calib.history_entry)
"""
