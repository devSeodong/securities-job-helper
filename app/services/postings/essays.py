"""F-10 자소서 작성: 문항별 답을 버전으로 쌓고, 경험 카드를 연결한다. AI 호출 없음."""

from __future__ import annotations

import json
import re
import sqlite3

from app.services.postings import rules

STOP = {"적어", "주세요", "기술", "서술", "경험", "본인", "자신", "무엇", "어떻게", "있다면", "있는지", "그리고", "대해", "통해",
        "이내", "구체적", "구체적으로", "내용", "사례", "하시오", "바랍니다"}


def counts(text: str) -> dict:
    """채용 사이트마다 세는 법이 달라 셋 다 보여 준다. 줄바꿈은 1자로 센다."""
    t = (text or "").replace("\r\n", "\n")
    return {"with_spaces": len(t), "no_spaces": len(re.sub(r"\s", "", t)),
            "bytes": sum(2 if ord(c) > 127 else 1 for c in t)}


def _question(conn, pid: int, qid: int):
    q = conn.execute("SELECT * FROM essay_questions WHERE id = ? AND posting_id = ?", (qid, pid)).fetchone()
    if q is None:
        raise KeyError(qid)
    return q


def versions(conn, qid: int) -> list[dict]:
    out = []
    for r in conn.execute("SELECT * FROM essay_answers WHERE essay_question_id = ? ORDER BY version DESC", (qid,)):
        d = dict(r)
        d["experience_ids"] = json.loads(d["experience_ids_json"] or "[]")
        d["notes"] = json.loads(d["notes_json"]) if d.get("notes_json") else None
        d["kind"] = ("AI 글자 수 맞춤" if (d["notes"] or {}).get("fit") else "AI 초안") if d["source"] == "ai" else ""
        out.append(d)
    return out


def save(conn: sqlite3.Connection, pid: int, qid: int, text: str, experience_ids: list[int],
         source: str = "user", notes: dict | None = None) -> tuple[int, bool]:
    """(버전, 새로 저장했는지). 글과 연결이 그대로면 새 버전을 만들지 않는다."""
    _question(conn, pid, qid)
    text = (text or "").replace("\r\n", "\n").strip()
    ids = sorted({int(i) for i in experience_ids})
    last = conn.execute("SELECT version, text, experience_ids_json FROM essay_answers WHERE essay_question_id = ? "
                        "ORDER BY version DESC LIMIT 1", (qid,)).fetchone()
    if last and last["text"] == text and json.loads(last["experience_ids_json"] or "[]") == ids:
        return last["version"], False
    if not text and not last:
        raise ValueError("답을 조금이라도 적어 주세요.")
    v = (last["version"] if last else 0) + 1
    conn.execute("INSERT INTO essay_answers(essay_question_id, version, text, char_count, experience_ids_json, source, notes_json)"
                 " VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (qid, v, text, counts(text)["with_spaces"], json.dumps(ids), source,
                  json.dumps(notes, ensure_ascii=False) if notes else None))
    conn.execute("UPDATE postings SET status = 'writing' WHERE id = ? AND status IN ('new', 'interest')", (pid,))
    conn.commit()
    return v, True


def keep_typed(conn: sqlite3.Connection, pid: int, qid: int, text: str | None, exp: list[str] | None = None) -> None:
    """답 칸에 적고 저장하지 않은 채 검토·초안·글자 수 맞추기를 누르면, 적은 글을 먼저 새 버전으로 저장한다."""
    if text is None or not text.strip():
        return
    try:
        save(conn, pid, qid, text, [int(x) for x in (exp or []) if str(x).isdigit()])
    except (KeyError, ValueError):
        pass


def restore(conn: sqlite3.Connection, pid: int, qid: int, version: int) -> int:
    """옛 버전을 새 버전으로 다시 쌓는다(기록은 지우지 않는다)."""
    _question(conn, pid, qid)
    r = conn.execute("SELECT text, experience_ids_json FROM essay_answers WHERE essay_question_id = ? AND version = ?",
                     (qid, version)).fetchone()
    if r is None:
        raise KeyError(version)
    v, _ = save(conn, pid, qid, r["text"], json.loads(r["experience_ids_json"] or "[]"))
    return v


def _grams(text: str) -> set[str]:
    words = [w for w in re.findall(r"[가-힣A-Za-z0-9]+", (text or "").lower()) if w not in STOP]
    out = set()
    for w in words:
        if re.fullmatch(r"[a-z0-9]+", w):
            if len(w) >= 2:
                out.add(w)
            continue
        out |= {w[i:i + 2] for i in range(len(w) - 1)} if len(w) > 1 else set()
    return out


def suggest(conn: sqlite3.Connection, question: str, keywords: list[str], limit: int = 3) -> list[dict]:
    """문항 글과 공고 핵심 낱말이 겹치는 경험 카드를 고른다(한글 두 글자 조각 기준)."""
    q = _grams(question) | {g for k in keywords for g in _grams(k)}
    kw = {g for k in keywords for g in _grams(k)}
    scored = []
    for r in conn.execute("SELECT id, title, card_text, tags_json FROM experiences WHERE status != 'removed'"):
        tags = json.loads(r["tags_json"] or "[]")
        hay = _grams(" ".join([r["title"] or "", r["card_text"] or "", " ".join(tags)]))
        s = len(q & hay) + len(kw & hay)
        if s:
            scored.append((s, r["id"], r["title"]))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [{"id": i, "title": t, "score": s} for s, i, t in scored[:limit]]


def editor(conn: sqlite3.Connection, pid: int, qid: int) -> dict:
    q = dict(_question(conn, pid, qid))
    p = conn.execute("SELECT id, company, title, status FROM postings WHERE id = ?", (pid,)).fetchone()
    from app.services.postings import card as card_mod
    keywords = card_mod.load(conn, pid).get("keywords", [])
    vs = versions(conn, qid)
    current = vs[0] if vs else None
    last_draft = next((x for x in vs if x["kind"] == "AI 초안"), None)
    linked = set(current["experience_ids"]) if current else set()
    exps = [dict(r) for r in conn.execute(
        "SELECT id, title, card_text, tags_json FROM experiences WHERE status != 'removed' ORDER BY id")]
    pl = conn.execute("SELECT experience_ids_json, reason, exp_reasons_json FROM essay_plans WHERE essay_question_id = ?",
                      (qid,)).fetchone()
    plan = {"experience_ids": json.loads(pl[0]), "reason": pl[1], "why": json.loads(pl[2] or "{}")} if pl else None
    sug = set(plan["experience_ids"]) if plan else {s["id"] for s in suggest(conn, q["text"], keywords)}
    for e in exps:
        e["tags"] = json.loads(e.pop("tags_json") or "[]")
        e["linked"] = e["id"] in linked
        e["suggested"] = e["id"] in sug
        e["why"] = (plan or {}).get("why", {}).get(str(e["id"]), "")
    exps.sort(key=lambda e: (not e["linked"], not e["suggested"], e["id"]))
    others = [dict(r) for r in conn.execute(
        "SELECT id, no, text FROM essay_questions WHERE posting_id = ? ORDER BY no, id", (pid,))]
    gaps = [dict(r) for r in conn.execute(
        """SELECT g.*, qq.id AS question_id, qq.status AS q_status, e.title AS exp_title FROM essay_gaps g
           LEFT JOIN questions qq ON qq.origin = 'essay' AND qq.origin_id = g.id
           LEFT JOIN experiences e ON e.id = g.experience_id WHERE g.essay_question_id = ? ORDER BY g.id""", (qid,))]
    from app.services.postings.draft import gap_status
    return {"posting": dict(p), "q": q, "keywords": keywords, "current": current, "versions": vs, "last_draft": last_draft, "plan": plan,
            "gaps": gaps, "gap_status": gap_status(conn, qid),
            "experiences": exps, "counts": counts(current["text"] if current else ""), "others": others,
            "rules": (rl := rules.get_rules(conn, pid)),
            "violations": rules.violations(rl, current["text"]) if current else []}


def progress(conn: sqlite3.Connection, qid: int, limit: int | None) -> dict:
    r = conn.execute("SELECT version, char_count FROM essay_answers WHERE essay_question_id = ? ORDER BY version DESC LIMIT 1",
                     (qid,)).fetchone()
    if not r:
        return {"state": "empty", "label": "아직 안 씀"}
    n = r["char_count"]
    if limit and n > limit:
        return {"state": "over", "label": f"{n:,}자 · {n - limit:,}자 넘음", "version": r["version"]}
    return {"state": "draft", "label": f"{n:,}자" + (f" / {limit:,}자" if limit else "") + f" · {r['version']}번째 버전",
            "version": r["version"]}


def preview(conn: sqlite3.Connection, pid: int) -> dict | None:
    """공고의 모든 문항과 최신 답을 한 화면에. 제출 전 점검용."""
    p = conn.execute("SELECT id, company, title, deadline_at, status FROM postings WHERE id = ?", (pid,)).fetchone()
    if p is None:
        return None
    titles = {r["id"]: r["title"] for r in conn.execute("SELECT id, title FROM experiences")}
    items, plain = [], []
    for q in conn.execute("SELECT * FROM essay_questions WHERE posting_id = ? ORDER BY no, id", (pid,)):
        a = conn.execute("SELECT * FROM essay_answers WHERE essay_question_id = ? ORDER BY version DESC LIMIT 1",
                         (q["id"],)).fetchone()
        text = a["text"] if a else ""
        c = counts(text)
        lim = q["char_limit"]
        state = "empty" if not text else "over" if lim and c["with_spaces"] > lim else "ok"
        ids = json.loads(a["experience_ids_json"] or "[]") if a else []
        items.append({"id": q["id"], "no": q["no"], "question": q["text"], "limit": lim, "text": text, "counts": c,
                      "state": state, "version": a["version"] if a else None,
                      "experiences": [titles[i] for i in ids if i in titles]})
        plain.append(f"{q['no']}. {q['text']}" + (f" ({lim:,}자)" if lim else "") + "\n\n" + (text or "(아직 안 씀)"))
    used = [e for it in items for e in it["experiences"]]
    repeated = sorted({e for e in used if used.count(e) > 1})
    return {"posting": dict(p), "questions": items, "plain": "\n\n\n".join(plain),
            "written": sum(it["state"] != "empty" for it in items),
            "over": sum(it["state"] == "over" for it in items),
            "total_chars": sum(it["counts"]["with_spaces"] for it in items), "repeated": repeated}


_TOK = re.compile(r"\s+|[^\s]+")


def diff(conn: sqlite3.Connection, pid: int, qid: int, a: int, b: int) -> dict:
    """두 버전을 낱말 단위로 비교한다. [(종류, 글)] 종류는 same·add·del."""
    _question(conn, pid, qid)
    rows = {r["version"]: r for r in conn.execute(
        "SELECT version, text, char_count, created_at FROM essay_answers WHERE essay_question_id = ? AND version IN (?, ?)",
        (qid, a, b))}
    if a not in rows or b not in rows:
        raise KeyError((a, b))
    import difflib
    ta, tb = _TOK.findall(rows[a]["text"]), _TOK.findall(rows[b]["text"])
    parts: list[tuple[str, str]] = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes():
        if op == "equal":
            parts.append(("same", "".join(ta[i1:i2])))
            continue
        if i2 > i1:
            parts.append(("del", "".join(ta[i1:i2])))
        if j2 > j1:
            parts.append(("add", "".join(tb[j1:j2])))
    added = sum(len(t) for k, t in parts if k == "add")
    removed = sum(len(t) for k, t in parts if k == "del")
    return {"a": dict(rows[a]), "b": dict(rows[b]), "parts": parts, "added": added, "removed": removed,
            "all": [r["version"] for r in conn.execute(
                "SELECT version FROM essay_answers WHERE essay_question_id = ? ORDER BY version DESC", (qid,))]}


_MD_MARKS = re.compile(r"\*\*|__|`|^\s*#{1,6}\s+|^\s*[-*•]\s+", re.M)


def plain(text: str) -> str:
    """지원서에 붙여 넣는 글에서 마크다운 기호를 뺀다(AI 가 지시를 어겨도 기호가 제출되지 않게)."""
    return _MD_MARKS.sub("", text).strip()
