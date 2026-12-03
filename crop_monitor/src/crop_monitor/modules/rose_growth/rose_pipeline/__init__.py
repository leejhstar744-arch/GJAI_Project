"""미니 장미 생장 단계 판단 파이프라인.

1단계 (각각의 미니 장미 구분): 카메라 이미지 → 칸(R행C열)별 식물 세그멘테이션
2단계 (생장 단계 판단): 꽃봉오리 검출 → 식물별 최고 등급

RosePipeline 등은 처음 쓸 때 불러옴 (검출 모델 패키지). hole_finder · hole_vlm · layout · presence 만 쓰는 곳은
이 폴더를 import 해도 무거운 패키지를 불러오지 않는다.
"""

__all__ = ["RosePipeline", "CellResult", "PipelineResult"]


def __getattr__(name):
    if name in __all__:
        from . import pipeline
        return getattr(pipeline, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
