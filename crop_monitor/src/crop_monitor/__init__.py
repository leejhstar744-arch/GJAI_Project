"""천장 스테레오 카메라 기반 작물 모니터링 파이프라인.

build_graph 는 처음 쓸 때 불러옴 (langgraph 등 무거운 패키지). 그래서 crop_monitor.calc 처럼
가벼운 계산 모듈만 쓰는 곳(api)은 import crop_monitor 만으로 langgraph 를 불러오지 않는다.
"""

__all__ = ["build_graph"]


def __getattr__(name):
    if name == "build_graph":
        from crop_monitor.graph import build_graph
        return build_graph
    raise AttributeError(f"module 'crop_monitor' has no attribute {name!r}")
