"""경험 카드 분류. 「내 경험」을 분류별로 묶어 한눈에 보이게 한다.

분류가 없는 카드만 모아 AI 1번(제목과 카드 앞부분, 가린 글만). 프롬프트를 바꾸면 VERSION 을 올린다.
"""

from __future__ import annotations

import sqlite3

from app.services.llm.client import complete_json, pick_provider

VERSION = "category-v1"
CATEGORIES = ["경력·인턴", "아르바이트", "학교·학회", "동아리·대외활동", "공모전·수상", "자격·어학·교육", "개인 프로젝트", "기타"]
SNIPPET = 160


def uncategorized(conn: sqlite3.Connection) -> list[tuple[int, str]]:
    return [(r[0], f"{r[1]} | {(r[2] or '').strip()[:SNIPPET]}".replace("\n", " ")) for r in conn.execute(
        "SELECT id, title, card_text FROM experiences WHERE category IS NULL AND status != 'removed' ORDER BY id")]


def build_prompt(cards: list[tuple[int, str]]) -> str:
    body = "\n".join(f"E{i} | {t}" for i, t in cards)
    return f"""너는 취업 준비생의 경험 카드를 분류하는 정리 담당이야.
아래 경험마다 분류를 하나씩 골라. 분류는 이 중에서만: {", ".join(CATEGORIES)}
- 회사·기관에서 일한 것(정규·계약·인턴·현장실습)은 경력·인턴, 시간제 일은 아르바이트.
- 수업 과제·팀 프로젝트·학회·연구·교내 활동은 학교·학회.
- 공모전·대회는 수상 여부와 상관없이 공모전·수상.
- 혼자 한 공부·투자·개발·블로그 등은 개인 프로젝트.
모든 E번호를 한 번씩 답해. 답은 JSON 하나만: {{"E3": "학교·학회", "E5": "경력·인턴"}}

경험
{body}"""


def classify(conn: sqlite3.Connection, provider=None) -> int:
    """분류 없는 카드를 AI 1번으로 나눈다. 나눈 개수를 돌려준다."""
    cards = uncategorized(conn)
    if not cards:
        return 0
    provider = provider or pick_provider(conn, "category")
    data = complete_json(conn, provider, "exp_category", VERSION, build_prompt(cards))
    n = 0
    for i, _ in cards:
        c = data.get(f"E{i}") if isinstance(data, dict) else None
        if c not in CATEGORIES:
            continue
        conn.execute("UPDATE experiences SET category = ? WHERE id = ?", (c, i))
        n += 1
    conn.commit()
    return n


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
