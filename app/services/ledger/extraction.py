"""AI 응답 → 저장 단계 입력. DB 접근이나 동일성 판단은 하지 않는다.

여러 사실/이력은 그대로 유지하고 객체가 아닌 응답·잘못된 컨테이너만 제거한다.
경험 연결은 links, 문단 누락 재검토는 audit가 담당한다.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Batch:
    rows: tuple[dict, ...]
    row_updates: tuple[dict, ...]
    stories: tuple[dict, ...]
    story_updates: tuple[dict, ...]
    blocks: tuple[dict, ...]


def _records(data, key):
    value = data.get(key)
    return tuple(dict(x) for x in value if isinstance(x, dict)) if isinstance(value, list) else ()


def parse(data) -> Batch:
    data = data if isinstance(data, dict) else {}
    return Batch(_records(data, "row_new"), _records(data, "row_updates"), _records(data, "exp_new"),
                 _records(data, "exp_updates"), _records(data, "blocks"))
