"""T-04 경험 카드의 빈 칸을 질문으로 만들고, 동생의 답을 카드에 채운다.

- 경험 장부가 적어 둔 빈 칸(experiences.missing_json)마다 질문 하나. AI 를 다시 부르지 않는다.
- 같은 빈 칸으로 질문을 두 번 만들지 않는다(「잘 모르겠어요」로 닫은 것도 다시 묻지 않는다).
- 답은 개인정보를 가린 뒤 그 칸에 넣는다. 칸이 이미 차 있으면 지우지 않고 뒤에 덧붙인다.
- 「잘 모르겠어요」는 그 칸을 빈 값으로 확정하고 빈 칸 목록에서 뺀다.
- 자료를 다시 읽어 장부가 그 칸을 채웠으면 질문은 저절로 닫힌다.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from app.services.ledger.update import _rebuild_card, field_label
from app.services.profile.store import known_names
from app.services.refine.mask import mask_text

# 빈 칸 문장 → 답을 넣을 칸. 앞에서부터 먼저 맞는 것.
FIELD_WORDS: list[tuple[tuple[str, ...], str]] = [
    (("숫자", "수치", "몇 ", "몇명", "몇 명", "퍼센트", "%"), "metrics"),
    (("결과", "성과", "효과", "바뀌"), "result"),
    (("역할", "맡", "담당"), "role"),
    (("기간", "언제", "날짜", "몇 월", "연도"), "period"),
    (("상황", "배경", "계기", "왜 시작"), "situation"),
    (("한 일", "했는지", "어떻게", "행동", "방법"), "action"),
]
STEP_OF_FIELD = {"period": "did", "situation": "did", "role": "did", "action": "did",
                 "result": "result", "metrics": "result"}
STEP_ORDER = {"did": 0, "why": 1, "result": 2, "evidence": 3}
STEP_LABEL = {"did": "한 일", "why": "이유", "result": "결과", "evidence": "근거"}
WHY_WORDS = ("이유", "왜", "동기", "기준", "판단")
EVIDENCE_WORDS = ("증빙", "근거", "자료", "파일", "사진", "링크", "캡처")


def classify(missing: str) -> tuple[str, str]:
    """(field, step). field 를 못 정하면 extra."""
    if any(w in missing for w in EVIDENCE_WORDS):
        return "extra", "evidence"
    if any(w in missing for w in WHY_WORDS) and not any(w in missing for w in ("결과", "숫자")):
        return "extra", "why"
    for words, f in FIELD_WORDS:
        if any(w in missing for w in words):
            return f, STEP_OF_FIELD[f]
    return "extra", "did"


def reason_for(title: str, field: str, step: str) -> str:
    if field == "extra":
        what = {"why": "그렇게 한 이유", "evidence": "근거 자료"}.get(step, "자세한 내용")
    else:
        what = field_label(field)
    return f"「{title}」 카드에 {what}{_iga(what)} 비어 있어요. 자기소개서와 면접에서 이 경험을 쓰려면 필요해요."


def _iga(word: str) -> str:
    """받침이 있으면 「이」, 없으면 「가」."""
    ch = word[-1] if word else ""
    if "가" <= ch <= "힣":
        return "이" if (ord(ch) - 0xAC00) % 28 else "가"
    return "이"


def sync(conn: sqlite3.Connection) -> int:
    """빈 칸마다 질문을 맞춘다. 새로 만든 질문 수를 돌려준다."""
    now = datetime.now().isoformat(timespec="seconds")
    made = 0
    from app.services.profile import credentials
    exps = conn.execute("SELECT id, title, missing_json FROM experiences ORDER BY id").fetchall()
    live = set()
    for e in exps:
        for m in json.loads(e["missing_json"] or "[]"):
            if known := credentials.known_answer(conn, m, e["title"]):
                # 자료에 이미 있는 어학 성적은 묻지 않고 카드에 채운다
                _fill_extra(conn, e["id"], f"어학: {known}")
                _close_missing(conn, e["id"], m)
                _rebuild_card(conn, e["id"])
                continue
            live.add((e["id"], m))
            field, step = classify(m)
            cur = conn.execute(
                """INSERT OR IGNORE INTO questions(origin, origin_id, text, reason, step, field, missing, status, created_at)
                   VALUES ('experience', ?, ?, ?, ?, ?, ?, 'open', ?)""",
                (e["id"], m, reason_for(e["title"], field, step), step, field, m, now),
            )
            made += cur.rowcount
    # 장부가 그 칸을 채워 빈 칸 목록에서 빠진 질문은 닫는다(지우지는 않는다)
    for q in conn.execute("SELECT id, origin_id, missing FROM questions WHERE origin = 'experience' AND status IN ('open', 'later')"):
        if (q["origin_id"], q["missing"]) not in live:
            conn.execute("UPDATE questions SET status = 'answered', answer = NULL, answered_at = ? WHERE id = ?", (now, q["id"]))
    conn.commit()
    return made


def _ordered(conn, statuses: tuple[str, ...]) -> list[dict]:
    marks = ",".join("?" * len(statuses))
    rows = conn.execute(
        f"""SELECT q.*, e.title AS exp_title, e.id AS exp_id, NULL AS posting_id, NULL AS essay_no, NULL AS company
             FROM questions q JOIN experiences e ON e.id = q.origin_id
             WHERE q.origin = 'experience' AND q.status IN ({marks})
            UNION ALL
            SELECT q.*, e.title AS exp_title, e.id AS exp_id, p.id AS posting_id, eq.no AS essay_no, p.company AS company
             FROM questions q JOIN essay_gaps g ON g.id = q.origin_id
             JOIN essay_questions eq ON eq.id = g.essay_question_id JOIN postings p ON p.id = eq.posting_id
             LEFT JOIN experiences e ON e.id = g.experience_id
             WHERE q.origin = 'essay' AND q.status IN ({marks})""",
        statuses + statuses,
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        if d["origin"] == "essay":
            d["essay_label"] = f"{d['company'] or '공고'} {d['essay_no']}번 문항"
            d["essay_href"] = f"/postings/{d['posting_id']}/essays/{_essay_qid(conn, d['origin_id'])}"
        out.append(d)
    # 우선순위: 마감이 가까운 공고의 초안 질문(priority 큼) → 경험 순서 → 한 일·이유·결과·근거 순
    # 초안 질문은 AI 가 낸 순서(질문 id)대로 묻는다
    return sorted(out, key=lambda q: (-q["priority"], 0, 0, q["id"]) if q["origin"] == "essay"
                  else (-q["priority"], q["exp_id"], STEP_ORDER.get(q["step"], 9), q["id"]))


def _essay_qid(conn, gap_id: int) -> int:
    return conn.execute("SELECT essay_question_id FROM essay_gaps WHERE id = ?", (gap_id,)).fetchone()[0]


def view(conn: sqlite3.Connection, qid: int | None = None) -> dict:
    sync(conn)
    open_qs = _ordered(conn, ("open",))
    later = _ordered(conn, ("later",))
    done = conn.execute(
        "SELECT COUNT(*) FROM questions WHERE origin IN ('experience', 'essay') AND status IN ('answered', 'unknown')"
    ).fetchone()[0]
    queue = open_qs + later
    current = next((q for q in queue if q["id"] == qid), None) if qid else None
    current = current or (queue[0] if queue else None)
    total = done + len(queue)
    if current:
        current["step_label"] = STEP_LABEL.get(current["step"], "")
        f = current["field"]
        current["field_label"] = (field_label(f) if f in STEP_OF_FIELD else "보충 내용" if f == "extra" else "자소서 내용")
        current["existing"] = conn.execute(
            f"SELECT {f} FROM experiences WHERE id = ?", (current["exp_id"],)
        ).fetchone()[0] if current["exp_id"] and (f in STEP_OF_FIELD or f == "extra") else None
    return {
        "current": current,
        "next": [q for q in queue if not current or q["id"] != current["id"]][:8],
        "remaining": len(queue),
        "later": len(later),
        "done": done,
        "total": total,
        "position": done + 1 if current else total,
        "steps": [(k, STEP_LABEL[k]) for k in ("did", "why", "result", "evidence")],
    }


def _fill_extra(conn, exp_id: int, text: str) -> None:
    old = conn.execute("SELECT extra FROM experiences WHERE id = ?", (exp_id,)).fetchone()[0]
    if old and text in old:
        return
    conn.execute("UPDATE experiences SET extra = ? WHERE id = ?", (f"{old}\n{text}" if old else text, exp_id))


def _close_missing(conn, exp_id: int, missing: str) -> None:
    row = conn.execute("SELECT missing_json FROM experiences WHERE id = ?", (exp_id,)).fetchone()
    items = [m for m in json.loads(row["missing_json"] or "[]") if m != missing]
    conn.execute("UPDATE experiences SET missing_json = ? WHERE id = ?", (json.dumps(items, ensure_ascii=False), exp_id))


def answer(conn: sqlite3.Connection, qid: int, text: str) -> int:
    q = conn.execute("SELECT * FROM questions WHERE id = ? AND origin IN ('experience', 'essay')", (qid,)).fetchone()
    if q is None:
        raise KeyError(qid)
    text = text.strip()
    if not text:
        raise ValueError("빈 답")
    clean, _ = mask_text(text, known_names(conn))
    if q["origin"] == "essay":
        return _answer_essay(conn, q, clean)
    from app.services.profile import credentials
    if (test := credentials.test_in(q["missing"])) and (score := credentials.score_from_answer(test, clean)):
        credentials.add_user(conn, "lang", {"test": test, "score": score, "date": ""})   # 확인된 정보에도
    field = q["field"] if q["field"] in (*STEP_OF_FIELD, "extra") else "extra"
    old = conn.execute(f"SELECT {field} FROM experiences WHERE id = ?", (q["origin_id"],)).fetchone()[0]
    if field == "extra":
        label = {"why": "이유", "evidence": "근거"}.get(q["step"], "보충")
        clean = f"{label}: {clean}"
    new = f"{old}\n{clean}" if old else clean
    now = datetime.now().isoformat(timespec="seconds")
    conn.execute(f"UPDATE experiences SET {field} = ?, updated_at = ? WHERE id = ?", (new, now, q["origin_id"]))
    _close_missing(conn, q["origin_id"], q["missing"])
    _rebuild_card(conn, q["origin_id"])
    conn.execute("UPDATE questions SET status = 'answered', answer = ?, answered_at = ? WHERE id = ?", (clean, now, qid))
    conn.commit()
    return q["origin_id"]


def mark(conn: sqlite3.Connection, qid: int, status: str) -> None:
    """status: unknown(잘 모르겠어요 → 빈 값으로 확정) | later(나중에)"""
    q = conn.execute("SELECT * FROM questions WHERE id = ? AND origin IN ('experience', 'essay')", (qid,)).fetchone()
    if q is None:
        raise KeyError(qid)
    now = datetime.now().isoformat(timespec="seconds")
    if q["origin"] == "essay":
        if status == "unknown":
            conn.execute("UPDATE essay_gaps SET status = 'unknown' WHERE id = ?", (q["origin_id"],))
    elif status == "unknown":
        _close_missing(conn, q["origin_id"], q["missing"])
        _rebuild_card(conn, q["origin_id"])
    conn.execute("UPDATE questions SET status = ?, answered_at = ? WHERE id = ?", (status, now, qid))
    conn.commit()


def open_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM questions WHERE origin IN ('experience', 'essay') AND status = 'open'").fetchone()[0]


def _answer_essay(conn, q, clean: str) -> int:
    """자소서 초안의 빈 자리 답. 경험과 이어진 질문이면 그 경험 카드 칸에도 넣는다(다음 공고에서 다시 안 묻게)."""
    g = conn.execute("SELECT * FROM essay_gaps WHERE id = ?", (q["origin_id"],)).fetchone()
    now = datetime.now().isoformat(timespec="seconds")
    if g["experience_id"] and g["field"] in (*STEP_OF_FIELD, "extra"):
        field = g["field"]
        old = conn.execute(f"SELECT {field} FROM experiences WHERE id = ?", (g["experience_id"],)).fetchone()[0]
        add = f"{g['ask']} → {clean}" if field == "extra" else clean
        conn.execute(f"UPDATE experiences SET {field} = ?, updated_at = ? WHERE id = ?",
                     (f"{old}\n{add}" if old else add, now, g["experience_id"]))
        _rebuild_card(conn, g["experience_id"])
    conn.execute("UPDATE essay_gaps SET status = 'answered', answer = ? WHERE id = ?", (clean, g["id"]))
    conn.execute("UPDATE questions SET status = 'answered', answer = ?, answered_at = ? WHERE id = ?", (clean, now, q["id"]))
    conn.commit()
    return g["experience_id"] or 0
