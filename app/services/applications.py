"""F-17 지원 현황(T-07): 관심 → 쓰는 중 → 검토 중 → 제출 → 결과, 제출본 보관.

- 단계는 postings.status. 답을 저장하면 쓰는 중, 검토를 돌리면 검토 중으로 앱이 올린다.
  제출은 동생이 「제출했어요」를 눌러야만 바뀐다(앱이 대신 제출하지 않는다).
- 제출을 기록하면 그때의 자소서 최신 답과 양식 작성본을 outputs/제출본/ 에 사본으로 남긴다.
  나중에 글을 고쳐도 제출본은 그대로다.
- 카드마다 다음 할 일 한 줄. AI 호출 없음.
"""

from __future__ import annotations

import re
import shutil
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from app.services.postings.store import d_day

COLUMNS = [("interest", "관심"), ("writing", "쓰는 중"), ("reviewing", "검토 중"), ("submitted", "제출 완료")]
RESULT_LABEL = {"wait": "발표 기다림", "pass": "서류 합격", "fail": "불합격", "other": "기타"}
WEEKDAY = "월화수목금토일"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _safe(s: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", s or "").strip("_")[:40] or "공고"


def _date(s: str | None) -> date | None:
    try:
        return date.fromisoformat((s or "")[:10])
    except ValueError:
        return None


def _md(d: date) -> str:
    return f"{d.month}/{d.day}"


def next_step(conn: sqlite3.Connection, p: dict) -> str:
    """카드 아래 다음 할 일 한 줄."""
    pid = p["id"]
    if p["status"] in ("submitted", "result"):
        if p["result"] and p["result"] != "wait":
            return RESULT_LABEL[p["result"]]
        return "제출본 보관됨" if p["submitted_dir"] else "제출 기록됨"
    qs = conn.execute("""SELECT q.id, q.no, q.char_limit,
                                (SELECT text FROM essay_answers a WHERE a.essay_question_id = q.id ORDER BY version DESC LIMIT 1) AS text
                         FROM essay_questions q WHERE q.posting_id = ? ORDER BY q.no, q.id""", (pid,)).fetchall()
    if not qs:
        return "자소서 문항 붙여 넣기"
    empty = [q for q in qs if not (q["text"] or "").strip()]
    if p["status"] == "reviewing":
        left = conn.execute("""SELECT COUNT(*) FROM review_issues i JOIN reviews r ON r.id = i.review_id
                               JOIN essay_answers a ON a.id = r.essay_answer_id JOIN essay_questions q ON q.id = a.essay_question_id
                               WHERE q.posting_id = ? AND r.mode = 'panel15' AND r.status = 'done'
                                 AND i.status != 'resolved' AND i.applied_version IS NULL AND i.dismissed = 0
                                 AND r.id = (SELECT MAX(r2.id) FROM reviews r2 JOIN essay_answers a2 ON a2.id = r2.essay_answer_id
                                             WHERE a2.essay_question_id = q.id AND r2.mode = 'panel15' AND r2.status = 'done')""",
                            (pid,)).fetchone()[0]
        if left:
            return f"남은 지적 {left}개 고치기"
        return "검토 끝나면 제출 기록하기" if not empty else f"자소서 {empty[0]['no']}번 쓰기"
    gaps = conn.execute("""SELECT q.no, COUNT(*) AS n FROM questions x JOIN essay_gaps g ON g.id = x.origin_id
                           JOIN essay_questions q ON q.id = g.essay_question_id
                           WHERE x.origin = 'essay' AND x.status IN ('open', 'later') AND q.posting_id = ?
                           GROUP BY q.id ORDER BY q.no LIMIT 1""", (pid,)).fetchone()
    if gaps:
        return f"질문 {gaps['n']}개 답하면 {gaps['no']}번 완성"
    if len(empty) == len(qs):
        return f"자소서 {len(qs)}문항 쓰기 시작"
    if empty:
        return f"자소서 {empty[0]['no']}번 이어 쓰기"
    return "다 썼어요. 검토해 보기"


def board(conn: sqlite3.Connection, tab: str = "all", today: date | None = None) -> dict:
    today = today or date.today()
    rows = [dict(r) for r in conn.execute("SELECT * FROM postings WHERE status != 'new' ORDER BY deadline_at IS NULL, deadline_at, id")]
    for p in rows:
        p["col"] = "submitted" if p["status"] in ("submitted", "result") else p["status"]
        p["dday_n"], p["dday"] = d_day(p["deadline_at"], today)
        p["next"] = next_step(conn, p)
        from app.services.postings.essays import done_count
        nd, nq = done_count(conn, p["id"])
        p["done"] = f"마무리 {nd}/{nq}" if nq else ""
        p["initial"] = (p["company"] or "?")[:1]
        ann = _date(p["announce_at"])
        if p["col"] == "submitted":
            p["right"] = f"{_md(ann)} 발표" if ann and p["result"] in (None, "", "wait") else (RESULT_LABEL.get(p["result"] or "", "") if p["result"] not in (None, "", "wait") else "")
            p["right_tone"] = "green" if p["result"] == "pass" else "gray"
        else:
            p["right"] = p["dday"] if p["dday_n"] is not None else ""
            p["right_tone"] = "red" if p["dday_n"] is not None and p["dday_n"] <= 5 else "gray"
    counts = {k: sum(p["col"] == k for p in rows) for k, _ in COLUMNS}
    cols = [{"key": k, "label": label, "count": counts[k],
             "cards": [p for p in rows if p["col"] == k]} for k, label in COLUMNS if tab in ("all", k)]
    week_end = today + timedelta(days=6 - today.weekday())
    due_week = sum(1 for p in rows if p["col"] != "submitted" and p["dday_n"] is not None and 0 <= p["dday_n"] <= (week_end - today).days)
    waiting = sum(1 for p in rows if p["col"] == "submitted" and p["result"] in (None, "", "wait"))
    return {"cols": cols, "tabs": [("all", "전체", len(rows))] + [(k, label.replace(" 완료", ""), counts[k]) for k, label in COLUMNS],
            "tab": tab, "total": len(rows), "active": sum(1 for p in rows if p["col"] != "submitted" or p["result"] in (None, "", "wait")),
            "due_week": due_week, "waiting": waiting, "schedule": schedule(rows, today),
            "submitted": [p for p in rows if p["col"] == "submitted"]}


def schedule(rows: list[dict], today: date, days: int = 30) -> list[dict]:
    """다가오는 마감(아직 안 낸 곳)과 발표(낸 곳)를 날짜별로."""
    by: dict[date, list[str]] = {}
    for p in rows:
        name = f"{p['company']} {p['title']}".strip()
        if p["col"] != "submitted" and (d := _date(p["deadline_at"])):
            by.setdefault(d, []).append(f"{name} 마감")
        if p["col"] == "submitted" and p["result"] in (None, "", "wait") and (d := _date(p["announce_at"])):
            by.setdefault(d, []).append(f"{name} 서류 발표")
    out = []
    for d in sorted(by):
        if today <= d <= today + timedelta(days=days):
            out.append({"date": f"{d.month}월 {d.day}일 ({WEEKDAY[d.weekday()]})", "soon": (d - today).days <= 2,
                        "text": " · ".join(by[d])})
    return out


def submit(conn: sqlite3.Connection, outputs_dir: Path, pid: int, announce_at: str = "") -> Path:
    """동생이 직접 제출한 뒤 누른다. 그때의 자소서·작성본을 제출본 폴더에 사본으로 남긴다."""
    p = conn.execute("SELECT * FROM postings WHERE id = ?", (pid,)).fetchone()
    if p is None:
        raise ValueError("공고를 찾지 못했어요.")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = outputs_dir / "제출본" / f"{_safe(p['company'])}_{_safe(p['title'])}_{stamp}"
    folder.mkdir(parents=True, exist_ok=True)
    lines = [f"# {p['company']} {p['title']}", "", f"제출 기록: {datetime.now():%Y-%m-%d %H:%M}", ""]
    for q in conn.execute("SELECT * FROM essay_questions WHERE posting_id = ? ORDER BY no, id", (pid,)):
        a = conn.execute("SELECT text, version FROM essay_answers WHERE essay_question_id = ? ORDER BY version DESC LIMIT 1",
                         (q["id"],)).fetchone()
        lines += [f"## {q['no']}. {q['text']}", ""]
        if a:
            lines += [a["text"], "", f"({len(a['text']):,}자 · {a['version']}번째 버전)", ""]
        else:
            lines += ["(답 없음)", ""]
    (folder / "자소서.md").write_text("\n".join(lines), encoding="utf-8")
    for r in conn.execute("""SELECT fr.output_path FROM fill_runs fr JOIN forms f ON f.id = fr.form_id
                             WHERE f.posting_id = ? AND fr.output_path IS NOT NULL
                               AND fr.id IN (SELECT MAX(id) FROM fill_runs GROUP BY form_id)""", (pid,)):
        src = Path(r["output_path"])
        if src.exists():
            shutil.copy2(src, folder / src.name)
    ann = _date(announce_at)
    conn.execute("UPDATE postings SET status = 'submitted', submitted_at = ?, submitted_dir = ?, announce_at = ?, result = 'wait' WHERE id = ?",
                 (_now(), str(folder), ann.isoformat() if ann else None, pid))
    conn.commit()
    return folder


def record_result(conn: sqlite3.Connection, pid: int, result: str, note: str = "", announce_at: str = "") -> None:
    if result not in RESULT_LABEL:
        raise ValueError(result)
    ann = _date(announce_at)
    conn.execute("UPDATE postings SET result = ?, result_note = ?, announce_at = COALESCE(?, announce_at), "
                 "status = CASE WHEN ? = 'wait' THEN 'submitted' ELSE 'result' END WHERE id = ?",
                 (result, note.strip() or None, ann.isoformat() if ann else None, result, pid))
    conn.commit()


def undo_submit(conn: sqlite3.Connection, pid: int) -> None:
    """잘못 누른 제출 기록만 되돌린다. 제출본 사본은 지우지 않는다."""
    conn.execute("UPDATE postings SET status = 'reviewing', submitted_at = NULL, result = NULL WHERE id = ?", (pid,))
    conn.commit()
