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


# 「내 경험」 분류에 이야기 없이도 보여 줄 이력 묶음. 경력기술·보유기술·포트폴리오처럼 경험의 속성인 묶음은 뺀다
RECORD_GROUPS = {"학력사항", "경력사항", "사회경험·교내외 활동", "어학·외국어·해외경험", "수상경력",
                 "자격증·면허·공인시험", "교육이수·훈련", "프로젝트·수행과제", "연구실적·논문·지식재산권"}


def records(conn: sqlite3.Connection, experiences: list[dict]) -> dict[str, list[dict]]:
    """분류마다 경험 카드로는 안 보이는 이력 줄: 이야기 없는 줄(학교·자격증)과, 다른 분류 카드에 묶인 줄(SSAFY 카드의 수상).
    이력서 항목 화면과 같은 줄(같은 이력을 앱·AI 가 따로 적은 줄은 하나)을 쓰고, 이름 칸이 빈 조각은 안 보인다. AI 없음."""
    from app.services.ledger.items import NOT_STORY, category_of
    from app.services.profile import resume
    from app.services.profile.identity import nameless
    from app.services.profile.resume_catalog import SECTIONS
    cards = {e["id"]: e for e in experiences}
    out: dict[str, list[dict]] = {}
    for sec, rows in resume.items(conn).items():
        cat = category_of(sec)
        if SECTIONS[sec].group not in RECORD_GROUPS or sec in NOT_STORY or cat is None:
            continue
        for x in rows:
            card = cards.get(x["_exp"])
            if x["_source"] == "hidden" or nameless(sec, x) or (card and card.get("category") == cat):
                continue
            out.setdefault(cat, []).append({
                "id": x["_id"], "section": sec, "name": _name(sec, x), "period": _period(sec, x), "star": x["_star"],
                "detail": _detail(sec, x), "exp_id": card["id"] if card else None, "exp_title": card["title"] if card else "",
            })
    for rows in out.values():
        rows.sort(key=lambda r: r["period"], reverse=True)
    return out


def _name(sec: str, row: dict) -> str:
    from app.services.profile.resume_catalog import SECTIONS
    return next((row[c] for c in SECTIONS[sec].cols if c.endswith("명") and row.get(c)), "")


def _period(sec: str, row: dict) -> str:
    from app.services.profile.resume_catalog import SECTIONS
    dates = [row[c] for c in SECTIONS[sec].cols if c.endswith(("일", "일자", "기간")) and c != "유효기간" and row.get(c)]
    return " ~ ".join(dates[:2])


def _detail(sec: str, row: dict) -> str:
    """이름 옆 한 줄: 기관·등급·점수·전공처럼 짧은 칸 둘."""
    from app.services.profile.resume_catalog import SECTIONS
    keys = ("대회", "기관", "등급", "점수", "전공", "학위", "직무", "부서")
    vals = [row[c] for c in SECTIONS[sec].cols if any(k in c for k in keys) and row.get(c) and len(str(row[c])) <= 30]
    return " · ".join(dict.fromkeys(vals[:2]))


def grouped(experiences: list[dict], records: dict[str, list[dict]] | None = None) -> list[dict]:
    """화면용: 분류 순서대로 묶고(카드 + 그 분류의 이력 줄), 분류 안 된 카드는 맨 뒤 「아직 안 나눔」."""
    records = records or {}
    groups = {c: [] for c in CATEGORIES}
    rest = []
    for e in experiences:
        (groups[e["category"]] if e.get("category") in groups else rest).append(e)
    out = [{"name": c, "exps": items, "records": records.get(c, []),
            "todo": sum(1 for e in items if e["missing"] or e["open_conflicts"])}
           for c, items in groups.items() if items or records.get(c)]
    if rest:
        out.append({"name": "아직 안 나눔", "exps": rest, "records": [],
                    "todo": sum(1 for e in rest if e["missing"] or e["open_conflicts"])})
    return out
