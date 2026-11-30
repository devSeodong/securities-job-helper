"""경험 카드 분류. 「내 경험」을 분류별로 묶어 한눈에 보이게 한다.

분류는 따로 AI 를 부르지 않고 중심 장부 줄의 묶음(직장경력·동아리 …)에서 정한다(ledger/items.category_of).
동생이 상세 화면에서 바꾼 분류는 그대로 둔다.
"""

from __future__ import annotations

import sqlite3

CATEGORIES = ["경력·인턴", "아르바이트", "학교·학회", "동아리·대외활동", "공모전·수상", "자격·어학·교육", "개인 프로젝트", "기타"]


def uncategorized(conn: sqlite3.Connection) -> list[tuple[int, str]]:
    return [(r[0], r[1]) for r in conn.execute(
        "SELECT id, title, card_text FROM experiences WHERE category IS NULL AND status != 'removed' ORDER BY id")]


def set_category(conn: sqlite3.Connection, exp_id: int, category: str) -> None:
    if category not in CATEGORIES:
        raise ValueError(category)
    conn.execute("UPDATE experiences SET category = ? WHERE id = ?", (category, exp_id))
    conn.commit()


def grouped(experiences: list[dict]) -> list[dict]:
    """화면용: 분류 순서대로 묶고, 분류 안 된 카드는 맨 뒤 「아직 안 나눔」."""
    groups = {c: [] for c in CATEGORIES}
    rest = []
    for e in experiences:
        (groups[e["category"]] if e.get("category") in groups else rest).append(e)
    out = [{"name": c, "exps": items, "todo": sum(1 for e in items if e["missing"] or e["open_conflicts"])}
           for c, items in groups.items() if items]
    if rest:
        out.append({"name": "아직 안 나눔", "exps": rest, "todo": sum(1 for e in rest if e["missing"] or e["open_conflicts"])})
    return out
