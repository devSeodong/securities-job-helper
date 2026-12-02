"""한눈에(대시보드). 장부·공고·질문에서 숫자만 모아 오늘 할 일을 보여 준다. AI 호출 없음.

이 앱의 네 가지 이유를 한 화면에서: 경험을 한눈에(분류·성과), 누락 없게(한쪽에만 있는 것·안 읽은 자료),
채우게(채울 칸·답할 질문·직무별 빈 곳), 편하게(마감 가까운 공고와 다음 할 일).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date

from app.services.applications import next_step, schedule
from app.services.postings.store import d_day

SOON_DAYS = 7      # 「이번 주」 마감
TOP = 5            # 목록은 다섯 줄까지만(늘어나도 화면이 길어지지 않게)


def _one(conn, sql: str, *args) -> int:
    try:
        return conn.execute(sql, args).fetchone()[0] or 0
    except sqlite3.Error:
        return 0


def _experiences(conn) -> dict:
    from app.services.ledger.category import CATEGORIES
    rows = [dict(r) for r in conn.execute(
        "SELECT id, title, category, missing_json, metrics FROM experiences WHERE status != 'removed' ORDER BY id")]
    for r in rows:
        try:
            r["missing"] = [m for m in json.loads(r.pop("missing_json") or "[]") if m]
        except (TypeError, ValueError):
            r["missing"] = []
    counts = {c: 0 for c in CATEGORIES}
    rest = 0
    for r in rows:
        if r["category"] in counts:
            counts[r["category"]] += 1
        else:
            rest += 1
    cats = [{"name": c, "n": n} for c, n in counts.items() if n]
    if rest:
        cats.append({"name": "아직 안 나눔", "n": rest})
    most = max((c["n"] for c in cats), default=0)
    for c in cats:
        c["pct"] = round(c["n"] * 100 / most) if most else 0
    todo = sorted((r for r in rows if r["missing"]), key=lambda r: (-len(r["missing"]), r["id"]))
    return {"total": len(rows), "cats": cats, "todo_n": len(todo), "todo": todo[:TOP],
            "metrics": sum(1 for r in rows if (r["metrics"] or "").strip())}


def _postings(conn, today: date) -> dict:
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM postings WHERE status NOT IN ('submitted', 'result') ORDER BY deadline_at IS NULL, deadline_at, id")]
    soon = []
    for p in rows:
        p["dday_n"], p["dday"] = d_day(p["deadline_at"], today)
        p["col"] = p["status"]
        if p["dday_n"] is not None and 0 <= p["dday_n"] <= SOON_DAYS:
            p["next"] = next_step(conn, p)
            soon.append(p)
    allp = [dict(r) | {"col": "submitted" if r["status"] in ("submitted", "result") else r["status"]}
            for r in conn.execute("SELECT * FROM postings WHERE status != 'new'")]
    return {"open": len(rows), "soon": soon[:TOP], "soon_n": len(soon),
            "changed": [p for p in rows if p.get("changed_at")][:TOP],
            "applying": _one(conn, "SELECT COUNT(*) FROM postings WHERE status IN ('writing', 'reviewing')"),
            "waiting": _one(conn, "SELECT COUNT(*) FROM postings WHERE status = 'submitted' AND COALESCE(result, 'wait') = 'wait'"),
            "schedule": schedule(allp, today, 14)}


def _gaps(conn) -> list[dict]:
    """관심 직무마다 더 필요한 경험 키워드 3개. 아직 안 살펴본 직무는 빈 목록."""
    try:
        from app.services.ledger import gaps
        out = []
        for g in gaps.view(conn):
            keys = [x["key"] for x in (g["result"] or {}).get("gaps", []) if x.get("key")][:3]
            out.append({"job": g["job"], "words": keys, "stale": g["stale"], "done": g["result"] is not None})
        return out
    except Exception:      # 화면은 직무 분석 때문에 깨지지 않는다
        return []


def summary(conn: sqlite3.Connection, today: date | None = None, ledger: dict | None = None) -> dict:
    today = today or date.today()
    ex = _experiences(conn)
    po = _postings(conn, today)
    try:
        from app.services.ledger import items
        one = items.one_sided(conn)["count"]
    except Exception:
        one = 0
    q_open = _one(conn, "SELECT COUNT(*) FROM questions WHERE origin IN ('experience', 'essay') AND status = 'open'")
    q_essay = _one(conn, "SELECT COUNT(*) FROM questions WHERE origin = 'essay' AND status = 'open'")
    found = _one(conn, "SELECT COUNT(*) FROM found_postings WHERE status = 'new' AND (deadline IS NULL OR deadline = '' OR substr(deadline, 1, 10) >= ?)",
                 today.isoformat())
    resume_n = _one(conn, "SELECT COUNT(*) FROM resume_items WHERE source != 'hidden'")
    files = _one(conn, "SELECT COUNT(*) FROM source_files WHERE dup_of_id IS NULL")
    led = ledger or {}

    # 지금 할 일: 급한 순서. 버튼 대신 그 일을 하는 화면으로 보낸다.
    todo = []
    if led.get("pending"):
        todo.append({"tone": "warn", "text": f"아직 장부에 안 넣은 문단이 {led['pending']:,}개 있어요",
                     "act": "왼쪽 아래 「장부 새로 정리」", "href": "/experiences"})
    elif led.get("rebuild"):
        todo.append({"tone": "warn", "text": "장부를 새 방식으로 다시 읽을 차례예요", "act": "설정에서 다시 읽기", "href": "/settings"})
    for p in po["soon"][:3]:
        todo.append({"tone": "warn" if p["dday_n"] <= 3 else "", "text": f"{p['company']} {p['title']}".strip(),
                     "badge": p["dday"], "act": p["next"], "href": f"/postings/{p['id']}"})
    if q_essay:
        todo.append({"tone": "", "text": f"자소서 초안에 필요한 답 {q_essay}개", "act": "답하러 가기", "href": "/questions"})
    if one:
        todo.append({"tone": "", "text": f"이력서와 경험 한쪽에만 있는 것 {one}개", "act": "이력서 항목에서 보기", "href": "/resume"})
    if q_open - q_essay > 0:
        todo.append({"tone": "", "text": f"경험 카드 빈 칸 질문 {q_open - q_essay}개", "act": "아는 것만 답하기", "href": "/questions"})
    if po["changed"]:
        todo.append({"tone": "", "text": f"내용이 바뀐 공고 {len(po['changed'])}개", "act": "확인하기", "href": f"/postings/{po['changed'][0]['id']}"})
    if found:
        todo.append({"tone": "", "text": f"새로 찾은 공고 {found}건", "act": "골라 저장하기", "href": "/postings/found"})

    return {"today": today, "ex": ex, "po": po, "one": one, "q_open": q_open, "q_essay": q_essay,
            "found": found, "resume_n": resume_n, "files": files, "gaps": _gaps(conn), "todo": todo,
            "empty": not files and not ex["total"] and not po["open"]}
