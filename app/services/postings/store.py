"""F-07 공고 직접 추가(주소·붙여넣기), F-08 같은 주소 묶기·본문 변경 표시, F-09 요건 카드, T-02·T-03 화면 데이터."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import date, datetime

from app.services.llm.client import LLMError, complete_json, pick_provider
from app.services.postings import card as card_mod
from app.services.postings.fetch import FetchError, canonical, fetch

STATUS_LABEL = {"new": "새 공고", "interest": "관심", "writing": "쓰는 중", "reviewing": "검토 중",
                "submitted": "제출", "result": "결과"}
SUBMIT_LABEL = {"web": "웹 지원", "hwp": "한글(HWP) 양식", "hwpx": "한글(HWPX) 양식", "docx": "워드 양식", "email": "이메일 제출"}
MIN_PASTE = 80


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def body_hash(text: str) -> str:
    return hashlib.sha256(" ".join(text.split()).encode("utf-8")).hexdigest()


def add_posting(conn: sqlite3.Connection, url: str = "", text: str = "", ocr=None,
                transport=None, provider=None, ocr_used: bool = False) -> tuple[int, str]:
    """(공고 id, 화면에 보일 문장). 실패하면 FetchError."""
    url, text = (url or "").strip(), (text or "").strip()
    curl, title = None, ""
    if url:
        curl = canonical(url)
        row = conn.execute("SELECT id FROM postings WHERE canonical_url = ?", (curl,)).fetchone()
        if row:
            return row["id"], "이미 넣은 공고예요."
    if text:
        if len(text) < MIN_PASTE:
            raise FetchError("공고 본문이 너무 짧아요. 자격·문항이 있는 부분까지 붙여 넣어 주세요.")
        added_by = "paste"
    elif url:
        f = fetch(curl, ocr=ocr, transport=transport)
        text, title, ocr_used, added_by = f.text, f.title, f.ocr_used, "url"
    else:
        raise FetchError("공고 주소나 본문을 넣어 주세요.")
    h = body_hash(text)
    dup = conn.execute("SELECT id FROM postings WHERE body_hash = ?", (h,)).fetchone()
    if dup:
        if curl:
            conn.execute("INSERT OR IGNORE INTO posting_sources(posting_id, source, url, fetched_at) VALUES (?, 'direct', ?, ?)",
                         (dup["id"], curl, _now()))
            conn.commit()
        return dup["id"], "같은 내용의 공고가 이미 있어요."
    first = next((ln for ln in text.splitlines() if ln.strip()), "")[:80]
    cur = conn.execute(
        """INSERT INTO postings(company, title, canonical_url, body_hash, body_text, added_by, ocr_used,
                                status, fetched_at, created_at)
           VALUES ('', ?, ?, ?, ?, ?, ?, 'new', ?, ?)""",
        (title or first or "제목 없는 공고", curl, h, text, added_by, int(ocr_used), _now(), _now()),
    )
    pid = cur.lastrowid
    if curl:
        conn.execute("INSERT OR IGNORE INTO posting_sources(posting_id, source, url, fetched_at) VALUES (?, 'direct', ?, ?)",
                     (pid, curl, _now()))
    conn.commit()
    ok = make_card(conn, pid, provider)
    msg = "공고를 넣고 요건 카드를 만들었어요." if ok else "공고를 넣었어요. 요건 카드는 AI를 연결한 뒤 만들 수 있어요."
    n_roles = len(card_mod.load(conn, pid).get("roles") or []) if ok else 0
    if n_roles:
        msg += f" 이 공고엔 직무가 {n_roles}개 있어요. 지원할 직무를 골라 주세요."
    if ocr_used:
        msg += " 공고 이미지는 글자 인식으로 읽었으니 원문과 한 번 비교해 주세요."
    return pid, msg


def make_card(conn: sqlite3.Connection, pid: int, provider=None) -> bool:
    p = conn.execute("SELECT * FROM postings WHERE id = ?", (pid,)).fetchone()
    have = conn.execute("SELECT body_hash, card_json FROM requirement_cards WHERE posting_id = ?", (pid,)).fetchone()
    if have and have[0] == p["body_hash"] and json.loads(have[1]).get("_v") == card_mod.VERSION:
        return True   # 본문도 정리 방식도 그대로면 AI 를 다시 부르지 않는다(예전 카드는 「다시 만들기」 때 직무 나누기를 더함)
    try:
        provider = provider or pick_provider(conn, "posting")
        data = card_mod.clean_card(complete_json(conn, provider, "posting", card_mod.VERSION,
                                                 card_mod.build_prompt(p["body_text"] or "")))
        data["_v"] = card_mod.VERSION
        user = json.loads(have[1]).get("_user") if have else None
        if user:      # 동생이 고친 칸은 카드를 다시 만들어도 그대로
            data.update(user)
            data["_user"] = user
    except LLMError as e:
        conn.execute("UPDATE postings SET card_error = ? WHERE id = ?", (str(e), pid))
        conn.commit()
        return False
    conn.execute(
        """INSERT INTO requirement_cards(posting_id, body_hash, card_json, tokens, model) VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(posting_id) DO UPDATE SET body_hash = excluded.body_hash, card_json = excluded.card_json,
             tokens = excluded.tokens, model = excluded.model, created_at = datetime('now')""",
        (pid, p["body_hash"], json.dumps(data, ensure_ascii=False), len(p["body_text"] or "") // 2,
         f"{provider.name}:{provider.model}"),
    )
    conn.execute(
        """UPDATE postings SET company = COALESCE(NULLIF(?, ''), company), title = COALESCE(NULLIF(?, ''), title),
               job_family = NULLIF(?, ''), employment_type = NULLIF(?, ''), deadline_at = ?, submit_method = ?,
               card_error = NULL WHERE id = ?""",
        (data["company"], data["title"], data["job_family"], data["employment_type"], data["deadline"],
         data["submit_method"], pid),
    )
    roles = [r["name"] for r in data["roles"]]
    if p["role"] and p["role"] in roles:      # 공고를 다시 읽어도 고른 직무는 그대로
        conn.execute("UPDATE postings SET job_family = ? WHERE id = ?", (p["role"], pid))
    elif p["role"]:
        conn.execute("UPDATE postings SET role = NULL WHERE id = ?", (pid,))
    _sync_essay_questions(conn, pid, data["essay_questions"])
    conn.commit()
    return True


CARD_EDIT_TEXT = ("company", "title", "job_family", "employment_type", "deadline", "summary")
CARD_EDIT_LIST = ("duties", "qualifications", "preferred", "process", "documents", "keywords")


def edit_card(conn: sqlite3.Connection, pid: int, form: dict) -> str:
    """요건 카드 직접 고치기. 목록 칸은 한 줄에 하나. 고친 칸은 `_user` 에 남겨 카드를 다시 만들어도 지키고,
    카드가 아직 없으면(AI 연결 전) 고친 값으로 카드를 만든다."""
    p = conn.execute("SELECT * FROM postings WHERE id = ?", (pid,)).fetchone()
    if p is None:
        raise KeyError(pid)
    have = conn.execute("SELECT card_json FROM requirement_cards WHERE posting_id = ?", (pid,)).fetchone()
    card = json.loads(have[0]) if have else card_mod.clean_card({})
    user = dict(card.get("_user") or {})
    changed = []
    for k in CARD_EDIT_TEXT + CARD_EDIT_LIST:
        if k not in form:
            continue
        raw = str(form[k] or "")
        if k in CARD_EDIT_LIST:
            v = [ln.strip().lstrip("-•·*").strip() for ln in raw.splitlines()]
            v = list(dict.fromkeys(x for x in v if x))
        elif k == "deadline":
            v = card_mod.norm_deadline(raw) if raw.strip() else None
        else:
            v = raw.strip()
        if v != card.get(k):
            card[k] = user[k] = v
            changed.append(k)
    if not changed:
        return "바뀐 곳이 없어요."
    card["_user"] = user
    conn.execute(
        """INSERT INTO requirement_cards(posting_id, body_hash, card_json, tokens, model) VALUES (?, ?, ?, 0, 'user')
           ON CONFLICT(posting_id) DO UPDATE SET card_json = excluded.card_json""",
        (pid, p["body_hash"] or "", json.dumps(card, ensure_ascii=False)))
    sets = {"company": card.get("company") or p["company"] or "", "title": card.get("title") or p["title"],
            "employment_type": card.get("employment_type") or None, "deadline_at": card.get("deadline")}
    if not p["role"]:
        sets["job_family"] = card.get("job_family") or None
    conn.execute(f"UPDATE postings SET {', '.join(f'{k} = ?' for k in sets)}, card_error = NULL WHERE id = ?", (*sets.values(), pid))
    conn.commit()
    return "요건 카드를 고쳤어요. 공고를 다시 읽어도 고친 칸은 그대로 둬요."


def set_role(conn: sqlite3.Connection, pid: int, role: str) -> str:
    """지원할 직무 고르기. 빈 값이면 「공고 전체」로 되돌린다."""
    import json as _json
    c = conn.execute("SELECT card_json FROM requirement_cards WHERE posting_id = ?", (pid,)).fetchone()
    roles = {r["name"]: r for r in (_json.loads(c[0]).get("roles") if c else []) or []}
    if role and role not in roles:
        raise ValueError(role)
    card = _json.loads(c[0]) if c else {}
    conn.execute("UPDATE postings SET role = ?, job_family = ? WHERE id = ?",
                 (role or None, role or (card.get("job_family") or None), pid))
    conn.commit()
    return f"「{role}」 직무로 지원해요. 초안·검토는 이 직무 요건으로 해요." if role else "직무 선택을 풀었어요."


def _sync_essay_questions(conn, pid: int, qs: list[dict]) -> None:
    """이미 답을 쓰기 시작한 문항은 지우지 않는다. 새 문항만 더하고, 답 없는 옛 문항은 정리한다."""
    old = {r["text"]: r for r in conn.execute(
        "SELECT * FROM essay_questions WHERE posting_id = ? AND source = 'card'", (pid,))}
    pasted = {r[0] for r in conn.execute("SELECT text FROM essay_questions WHERE posting_id = ? AND source = 'paste'", (pid,))}
    new_texts = {q["text"] for q in qs}
    for text, r in old.items():
        used = conn.execute("SELECT 1 FROM essay_answers WHERE essay_question_id = ? LIMIT 1", (r["id"],)).fetchone()
        if text not in new_texts and not used:
            conn.execute("DELETE FROM essay_questions WHERE id = ?", (r["id"],))
    for q in qs:
        if q["text"] in pasted:
            continue
        if q["text"] in old:
            conn.execute("UPDATE essay_questions SET no = ?, char_limit = ? WHERE id = ?",
                         (q["no"], q["char_limit"], old[q["text"]]["id"]))
        else:
            conn.execute("INSERT INTO essay_questions(posting_id, no, text, char_limit) VALUES (?, ?, ?, ?)",
                         (pid, q["no"], q["text"], q["char_limit"]))


_Q_START = re.compile(r"^\s*(?:\[?\s*(?:문항|질문|Q)\s*\.?\s*(\d{1,2})\s*\]?|(\d{1,2})\s*[.)]|\(\s*(\d{1,2})\s*\))\s*[.:)\]]?\s*", re.I)
_LIMIT = re.compile(r"(?:최대\s*|최소\s*\d[\d,]*\s*자\s*[~-]\s*)?(\d{1,2},?\d{3}|\d{2,4})\s*자(?:\s*(?:이내|이하|내외|까지))?")


def parse_essays(text: str) -> list[dict]:
    """지원서 화면에서 복사한 문항 글을 번호·문항·글자 수로 나눈다. 번호가 없으면 빈 줄로 나눈다."""
    lines = [ln.rstrip() for ln in (text or "").splitlines()]
    blocks: list[list[str]] = []
    numbered = any(_Q_START.match(ln) for ln in lines if ln.strip())
    for ln in lines:
        if not ln.strip():
            if not numbered and blocks and blocks[-1]:
                blocks.append([])
            continue
        if (numbered and _Q_START.match(ln)) or not blocks:
            blocks.append([])
        blocks[-1].append(ln.strip())
    out = []
    for b in blocks:
        joined = " ".join(b).strip()
        if not joined:
            continue
        m = _Q_START.match(joined)
        body = joined[m.end():].strip() if m else joined
        lims = _LIMIT.findall(body)
        limit = int(lims[-1].replace(",", "")) if lims else None
        body = re.sub(r"\s*[(\[]?\s*최소\s*\d[\d,]*\s*자\s*[~-]\s*(?:최대\s*)?\d[\d,]*\s*자\s*[)\]]?\s*$", "", body).strip()
        body = re.sub(r"\s*[(\[]\s*(?:최대\s*)?\d[\d,]*\s*자[^)\]]*[)\]]\s*$", "", body).strip()
        body = re.sub(r"\s*[(\[]?\s*\d[\d,]*\s*/\s*\d[\d,]*\s*(?:자|byte|bytes)?\s*[)\]]?\s*$", "", body).strip()
        if len(body) >= 5:
            out.append({"text": body, "char_limit": limit})
    return out


def add_essays(conn: sqlite3.Connection, pid: int, text: str) -> int:
    """동생이 붙여 넣은 자소서 문항을 더한다. 이미 있는 문항(같은 글)은 글자 수만 고친다. 더한 개수를 돌려준다."""
    if conn.execute("SELECT 1 FROM postings WHERE id = ?", (pid,)).fetchone() is None:
        raise KeyError(pid)
    qs = parse_essays(text)
    if not qs:
        raise ValueError("문항을 찾지 못했어요. 문항마다 번호를 붙이거나 빈 줄로 나눠서 붙여 넣어 주세요.")
    have = {r["text"]: r["id"] for r in conn.execute("SELECT id, text FROM essay_questions WHERE posting_id = ?", (pid,))}
    n = conn.execute("SELECT COALESCE(MAX(no), 0) FROM essay_questions WHERE posting_id = ?", (pid,)).fetchone()[0]
    added = 0
    for q in qs:
        if q["text"] in have:
            if q["char_limit"]:
                conn.execute("UPDATE essay_questions SET char_limit = ? WHERE id = ?", (q["char_limit"], have[q["text"]]))
            continue
        n += 1
        conn.execute("INSERT INTO essay_questions(posting_id, no, text, char_limit, source) VALUES (?, ?, ?, ?, 'paste')",
                     (pid, n, q["text"], q["char_limit"]))
        added += 1
    conn.commit()
    return added


def remove_essay(conn: sqlite3.Connection, pid: int, qid: int) -> bool:
    """답을 쓰기 시작한 문항은 지우지 않는다."""
    if conn.execute("SELECT 1 FROM essay_answers WHERE essay_question_id = ? LIMIT 1", (qid,)).fetchone():
        return False
    conn.execute("DELETE FROM essay_questions WHERE id = ? AND posting_id = ?", (qid, pid))
    conn.commit()
    return True


def replace_body(conn: sqlite3.Connection, pid: int, text: str, ocr_used: bool) -> bool:
    """공고 본문을 새로 읽은 글로 바꾼다. 바뀌었으면 True(요건 카드는 부르는 쪽이 다시 만든다)."""
    p = conn.execute("SELECT body_hash FROM postings WHERE id = ?", (pid,)).fetchone()
    h = body_hash(text)
    conn.execute("UPDATE postings SET fetched_at = ? WHERE id = ?", (_now(), pid))
    changed = h != p["body_hash"]
    if changed:
        conn.execute("UPDATE postings SET body_text = ?, body_hash = ?, changed_at = ?, ocr_used = ? WHERE id = ?",
                     (text, h, _now(), int(ocr_used), pid))
    conn.commit()
    return changed


def refresh(conn: sqlite3.Connection, pid: int, ocr=None, transport=None, provider=None) -> str:
    """주소로 넣은 공고를 다시 읽는다. 본문이 바뀌었으면 표시하고 요건 카드를 다시 만든다."""
    p = conn.execute("SELECT * FROM postings WHERE id = ?", (pid,)).fetchone()
    if p is None:
        raise KeyError(pid)
    if not p["canonical_url"]:
        made = make_card(conn, pid, provider)
        return "요건 카드를 만들었어요." if made else (p["card_error"] or "요건 카드를 만들지 못했어요.")
    f = fetch(p["canonical_url"], ocr=ocr, transport=transport)
    changed = replace_body(conn, pid, f.text, f.ocr_used)
    made = make_card(conn, pid, provider)
    if changed:
        return "공고 내용이 바뀌어서 요건 카드를 다시 만들었어요." if made else "공고 내용이 바뀌었어요. 요건 카드는 AI 연결 뒤 다시 만들 수 있어요."
    return "공고 내용은 그대로예요." if made else (conn.execute(
        "SELECT card_error FROM postings WHERE id = ?", (pid,)).fetchone()[0] or "요건 카드를 만들지 못했어요.")


def set_status(conn: sqlite3.Connection, pid: int, status: str) -> None:
    if status not in STATUS_LABEL:
        raise ValueError(status)
    conn.execute("UPDATE postings SET status = ? WHERE id = ?", (status, pid))
    conn.commit()


def remove(conn: sqlite3.Connection, pid: int) -> None:
    """동생이 넣은 공고만 목록에서 지운다(원본 자료 파일과는 상관없다).
    문항·답·검토·양식은 따라 지워진다. 검토 기록(review_events)·AI 호출 기록(llm_calls)은 검토를 붙잡고 있어서 먼저 떼고,
    이 공고 자소서의 빈 자리 질문도 함께 지운다(답은 이미 경험 카드에 들어가 있다)."""
    qs = "SELECT id FROM essay_questions WHERE posting_id = ?"
    rv = f"SELECT r.id FROM reviews r JOIN essay_answers a ON a.id = r.essay_answer_id WHERE a.essay_question_id IN ({qs})"
    gaps = [r[0] for r in conn.execute(f"SELECT id FROM essay_gaps WHERE essay_question_id IN ({qs})", (pid,))]
    conn.execute(f"DELETE FROM review_events WHERE review_id IN ({rv})", (pid,))
    conn.execute(f"UPDATE llm_calls SET review_id = NULL WHERE review_id IN ({rv})", (pid,))
    conn.execute("DELETE FROM postings WHERE id = ?", (pid,))
    if gaps:
        marks = ",".join("?" * len(gaps))
        conn.execute(f"UPDATE review_issues SET question_id = NULL WHERE question_id IN "
                     f"(SELECT id FROM questions WHERE origin = 'essay' AND origin_id IN ({marks}))", gaps)
        conn.execute(f"DELETE FROM questions WHERE origin = 'essay' AND origin_id IN ({marks})", gaps)
    conn.commit()


# 화면용 -------------------------------------------------------------------

def d_day(deadline: str | None, today: date | None = None) -> tuple[int | None, str]:
    if not deadline:
        return None, "마감 미정"
    today = today or date.today()
    try:
        d = date.fromisoformat(deadline[:10])
    except ValueError:
        return None, "마감 미정"
    n = (d - today).days
    if n < 0:
        return n, "마감"
    return n, "D-Day" if n == 0 else f"D-{n}"


def _exp_links(conn, card: dict) -> int:
    words = {w.lower() for w in card.get("keywords", []) + ([card["job_family"]] if card.get("job_family") else []) if w}
    if not words:
        return 0
    n = 0
    for r in conn.execute("SELECT title, tags_json, card_text FROM experiences"):
        hay = " ".join([r["title"] or "", r["card_text"] or "", " ".join(json.loads(r["tags_json"] or "[]"))]).lower()
        if any(w in hay for w in words):
            n += 1
    return n


def _row(conn, r, today=None) -> dict:
    p = dict(r)
    p["dday_n"], p["dday"] = d_day(p["deadline_at"], today)
    p["status_label"] = STATUS_LABEL.get(p["status"], p["status"])
    p["submit_label"] = SUBMIT_LABEL.get(p["submit_method"] or "", "")
    p["card"] = card_mod.load(conn, p["id"]) or None
    p["roles"] = [r["name"] for r in (p["card"] or {}).get("roles") or []]
    p["exp_links"] = _exp_links(conn, p["card"]) if p["card"] else 0
    p["essay_count"] = conn.execute("SELECT COUNT(*) FROM essay_questions WHERE posting_id = ?", (p["id"],)).fetchone()[0]
    return p


def list_view(conn: sqlite3.Connection, today: date | None = None) -> dict:
    rows = [_row(conn, r, today) for r in conn.execute("SELECT * FROM postings")]
    open_rows = [p for p in rows if p["dday_n"] is None or p["dday_n"] >= 0]
    closed = [p for p in rows if p["dday_n"] is not None and p["dday_n"] < 0]
    open_rows.sort(key=lambda p: (p["dday_n"] is None, p["dday_n"] if p["dday_n"] is not None else 0, -p["id"]))
    closed.sort(key=lambda p: p["dday_n"], reverse=True)
    return {
        "postings": open_rows + closed,
        "new": sum(p["status"] == "new" for p in rows),
        "urgent": sum(p["dday_n"] is not None and 0 <= p["dday_n"] <= 7 for p in rows),
        "writing": sum(p["status"] in ("writing", "reviewing") for p in rows),
        "submitted": sum(p["status"] in ("submitted", "result") for p in rows),
        "statuses": list(STATUS_LABEL.items()),
    }


def detail(conn: sqlite3.Connection, pid: int, today: date | None = None) -> dict | None:
    r = conn.execute("SELECT * FROM postings WHERE id = ?", (pid,)).fetchone()
    if r is None:
        return None
    p = _row(conn, r, today)
    from app.services.postings.essays import progress
    p["essays"] = [dict(q) for q in conn.execute(
        "SELECT * FROM essay_questions WHERE posting_id = ? ORDER BY no, id", (pid,))]
    for q in p["essays"]:
        q["progress"] = progress(conn, q["id"], q["char_limit"])
    p["sources"] = [dict(s) for s in conn.execute("SELECT * FROM posting_sources WHERE posting_id = ?", (pid,))]
    p["statuses"] = list(STATUS_LABEL.items())
    from app.db.settings import get_setting
    from app.services.postings.rules import GLOBAL_KEY, _lines
    p["essay_rules"] = r["essay_rules"]
    from app.services.forms.store import forms_for
    p["forms"] = forms_for(conn, pid)
    p["global_rules"] = _lines(get_setting(conn, GLOBAL_KEY, "") or "")
    return p
