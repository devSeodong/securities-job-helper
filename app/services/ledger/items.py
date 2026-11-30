"""중심 장부의 줄(resume_items). 장부 AI 가 문단을 읽고 이력서 표준표 줄을 바로 쓴다.

- 경험인 줄은 이야기(experiences)를 exp_id 로 잇는다. 이야기가 없는 줄(학력·자격·어학·병역 …)은 칸만.
- 앱이 옮긴 줄(auto)은 화면을 열 때마다 새로 쓰이므로 고치지 않고, 같은 줄로 보이는 AI 줄(같은 「…명」)을 둔다.
  화면(resume.items)이 둘을 한 줄로 합친다.
- 동생이 고친 줄(user)은 빈 칸만 채운다. 지운 줄(hidden)은 건드리지 않는다.
"""

from __future__ import annotations

import json
import sqlite3

from app.services.profile.resume_catalog import SECTIONS

EXTRA = "추가 경험"
SUMMARY_ROWS = 400   # 장부 요약에 넣는 칸 줄 수 상한

# 묶음의 대분류 → 「내 경험」 분류. 분류 AI 를 따로 부르지 않는다.
GROUP_CATEGORY = {
    "경력사항": "경력·인턴", "업무성과·경력기술": "경력·인턴",
    "학력사항": "학교·학회", "연구실적·논문·지식재산권": "학교·학회",
    "사회경험·교내외 활동": "동아리·대외활동", "어학·외국어·해외경험": "동아리·대외활동",
    "수상경력": "공모전·수상",
    "자격증·면허·공인시험": "자격·어학·교육", "교육이수·훈련": "자격·어학·교육",
    "프로젝트·수행과제": "개인 프로젝트", "포트폴리오·외부활동 실적": "개인 프로젝트",
    "컴퓨터활용·직무역량·보유기술": "개인 프로젝트",
}
SECTION_CATEGORY = {
    "아르바이트": "아르바이트", "학회·연구회": "학교·학회", "교내활동": "학교·학회", "학생회": "학교·학회",
    "팀 프로젝트": "학교·학회", "교육 프로젝트": "학교·학회", "캡스톤디자인": "학교·학회", "현장실습": "경력·인턴",
    "공모전 참가": "공모전·수상", "해커톤 참가": "공모전·수상", "경진대회 참가": "공모전·수상",
    "실무 프로젝트": "경력·인턴", "외주 프로젝트": "경력·인턴",
}


def category_of(section: str | None) -> str | None:
    if not section or section not in SECTIONS or section == EXTRA:   # 추가 경험은 아직 묶음을 모르는 것
        return None
    return SECTION_CATEGORY.get(section) or GROUP_CATEGORY.get(SECTIONS[section].group) or "기타"


def clean(section: str, data: dict) -> dict:
    return {c: str(data.get(c) or "").strip()[:500] for c in SECTIONS[section].cols}


def key(section: str, data: dict) -> str:
    from app.services.profile.resume import _key
    return _key(section, data)


def summary_rows(conn: sqlite3.Connection) -> list[dict]:
    """장부 요약의 R 줄: 이야기 없는 줄(숨긴 줄 빼고)."""
    out = []
    for r in conn.execute("SELECT id, section, data_json FROM resume_items WHERE exp_id IS NULL AND source != 'hidden' "
                          "ORDER BY section, pos, id LIMIT ?", (SUMMARY_ROWS,)):
        if r["section"] in SECTIONS:
            out.append({"id": r["id"], "section": r["section"], "data": json.loads(r["data_json"] or "{}")})
    return out


def section_of(conn: sqlite3.Connection, exp_id: int) -> str | None:
    r = conn.execute("SELECT section FROM resume_items WHERE exp_id = ? AND source != 'hidden' ORDER BY id LIMIT 1",
                     (exp_id,)).fetchone()
    return r[0] if r else None


def _insert(conn, section: str, data: dict, exp_id: int | None) -> int:
    pos = conn.execute("SELECT COALESCE(MAX(pos), 0) + 1 FROM resume_items WHERE section = ?", (section,)).fetchone()[0]
    return conn.execute("INSERT INTO resume_items(section, pos, data_json, source, exp_id) VALUES (?, ?, ?, 'ai', ?)",
                        (section, pos, json.dumps(data, ensure_ascii=False), exp_id)).lastrowid


def fill(conn: sqlite3.Connection, item_id: int, fields: dict) -> int:
    """줄의 빈 칸만 채운다. 앱이 옮긴 줄(auto)이면 같은 줄로 합쳐질 AI 줄에 둔다. 쓴 줄 id 를 돌려준다."""
    r = conn.execute("SELECT id, section, data_json, source, exp_id FROM resume_items WHERE id = ?", (item_id,)).fetchone()
    if r is None or r["source"] == "hidden":
        return item_id
    sec = r["section"]
    data = json.loads(r["data_json"] or "{}")
    new = {c: v for c, v in clean(sec, fields).items() if v and not data.get(c)}
    if r["source"] == "auto":
        twin = clean(sec, data) | new
        k = key(sec, twin)
        for t in conn.execute("SELECT id, data_json FROM resume_items WHERE section = ? AND source = 'ai' AND exp_id IS NULL",
                              (sec,)):
            if key(sec, json.loads(t["data_json"] or "{}")) == k:
                return fill(conn, t["id"], twin)
        return _insert(conn, sec, twin, None)
    if new:
        conn.execute("UPDATE resume_items SET data_json = ?, updated_at = datetime('now') WHERE id = ?",
                     (json.dumps(clean(sec, data | new), ensure_ascii=False), item_id))
    return item_id


def add(conn: sqlite3.Connection, section: str, fields: dict, exp_id: int | None = None) -> int | None:
    """새 줄. 같은 묶음에 같은 줄(같은 「…명」)이 이미 있으면 그 줄의 빈 칸을 채운다."""
    if section not in SECTIONS:
        return None
    data = clean(section, fields)
    if not any(data.values()):
        if exp_id is None:
            return None
    else:
        k = key(section, data)
        for r in conn.execute("SELECT id, data_json, exp_id, source FROM resume_items WHERE section = ? AND source != 'hidden'",
                              (section,)):
            if (r["exp_id"] or None) == exp_id and key(section, json.loads(r["data_json"] or "{}")) == k:
                return fill(conn, r["id"], data)
    return _insert(conn, section, data, exp_id)


def for_story(conn: sqlite3.Connection, exp_id: int, section: str | None, fields: dict) -> int | None:
    """경험 카드의 줄. 없으면 만들고(묶음을 모르면 추가 경험), 있으면 빈 칸만 채운다."""
    r = conn.execute("SELECT id, source FROM resume_items WHERE exp_id = ? ORDER BY id LIMIT 1", (exp_id,)).fetchone()
    if r is not None:
        return r["id"] if r["source"] == "hidden" else fill(conn, r["id"], fields)
    if not section or section not in SECTIONS:
        section = EXTRA
        fields = story_fields(conn, exp_id) | {k: v for k, v in fields.items() if v}
    return add(conn, section, fields, exp_id)


def story_fields(conn: sqlite3.Connection, exp_id: int) -> dict:
    """묶음을 모르는 경험 카드 → 추가 경험 칸."""
    from app.services.profile.resume import _split_period
    e = conn.execute("SELECT title, period, role, situation, action, result, category FROM experiences WHERE id = ?",
                     (exp_id,)).fetchone()
    if e is None:
        return {}
    start, end = _split_period(e["period"] or "")
    return {"경험명": e["title"], "유형": e["category"] or "", "시작일": start, "종료일": end, "기관": "",
            "역할": (e["role"] or "")[:200], "내용": (e["action"] or e["situation"] or "")[:400],
            "성과": (e["result"] or "")[:300]}


def place_orphans(conn: sqlite3.Connection) -> int:
    """줄이 없는 경험 카드를 「추가 경험」에 넣는다(누락 0). AI 호출 없음."""
    rows = conn.execute("SELECT id FROM experiences WHERE status != 'removed' AND id NOT IN "
                        "(SELECT exp_id FROM resume_items WHERE exp_id IS NOT NULL)").fetchall()
    for r in rows:
        for_story(conn, r["id"], None, {})
    return len(rows)


def link(conn: sqlite3.Connection, item_id: int, text_hash: str) -> None:
    conn.execute("INSERT OR IGNORE INTO item_sources(item_id, text_hash) VALUES (?, ?)", (item_id, text_hash))


def sync_categories(conn: sqlite3.Connection) -> int:
    """분류가 없는 경험 카드에 줄의 묶음으로 분류를 붙인다. 동생이 고른 분류는 그대로."""
    n = 0
    for r in conn.execute("SELECT id FROM experiences WHERE category IS NULL").fetchall():
        if cat := category_of(section_of(conn, r["id"])):
            conn.execute("UPDATE experiences SET category = ? WHERE id = ?", (cat, r["id"]))
            n += 1
    return n


def reset(conn: sqlite3.Connection) -> None:
    """모든 문단을 새로 읽게 판정을 지운다. 경험 카드·동생이 고친 줄은 그대로, AI 가 만든 칸 줄만 다시 만든다."""
    conn.execute("DELETE FROM para_verdicts")
    conn.execute("DELETE FROM item_sources")
    conn.execute("DELETE FROM resume_items WHERE source = 'ai' AND exp_id IS NULL")
    conn.execute("DELETE FROM resume_items WHERE source = 'ai' AND exp_id IS NOT NULL AND id NOT IN "
                 "(SELECT MIN(id) FROM resume_items WHERE exp_id IS NOT NULL GROUP BY exp_id)")   # 카드마다 줄 하나
    conn.commit()


def dedupe(conn: sqlite3.Connection) -> int:
    """같은 묶음에 같은 줄(같은 「…명」, 대소문자·띄어쓰기 무시)인 칸 줄(AI 가 쓴 것, 이야기 없음)을 하나로 합친다.
    빈 칸은 서로 채우고, 근거 문단은 남는 줄로 옮긴다. 합친 줄 수를 돌려준다."""
    rows = conn.execute("SELECT id, section, data_json FROM resume_items WHERE source = 'ai' AND exp_id IS NULL "
                        "ORDER BY id").fetchall()
    first: dict[str, tuple[int, str, dict]] = {}
    gone = 0
    for r in rows:
        if r["section"] not in SECTIONS:
            continue
        data = json.loads(r["data_json"] or "{}")
        k = key(r["section"], data)
        if k.endswith(":"):   # 값이 없는 줄은 묶지 않는다
            continue
        if k not in first:
            first[k] = (r["id"], r["section"], data)
            continue
        keep, sec, kd = first[k]
        merged = clean(sec, {c: kd.get(c) or data.get(c) for c in SECTIONS[sec].cols})
        conn.execute("UPDATE resume_items SET data_json = ? WHERE id = ?", (json.dumps(merged, ensure_ascii=False), keep))
        first[k] = (keep, sec, merged)
        conn.execute("INSERT OR IGNORE INTO item_sources(item_id, text_hash) SELECT ?, text_hash FROM item_sources "
                     "WHERE item_id = ?", (keep, r["id"]))
        conn.execute("DELETE FROM item_sources WHERE item_id = ?", (r["id"],))
        conn.execute("UPDATE para_verdicts SET item_id = ? WHERE item_id = ?", (keep, r["id"]))
        conn.execute("DELETE FROM resume_items WHERE id = ?", (r["id"],))
        gone += 1
    return gone
