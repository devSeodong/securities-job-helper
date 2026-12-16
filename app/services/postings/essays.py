"""F-10 자소서 작성: 문항별 답을 버전으로 쌓고, 경험 카드를 연결한다. AI 호출 없음."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime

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
        d["restored_from"] = (d["notes"] or {}).get("restored_from")
        d["kind"] = (("AI 글자 수 맞춤" if (d["notes"] or {}).get("fit") else "AI 초안") if d["source"] == "ai"
                     else f"{d['restored_from']}번째를 불러와 고침" if d["restored_from"] and d["notes"].get("edited")
                     else f"{d['restored_from']}번째를 다시 불러옴" if d["restored_from"] else "")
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


def version_of(conn: sqlite3.Connection, pid: int, qid: int, version: int) -> dict:
    """「다시 불러오기」: 옛 버전 글을 답 칸에 넣기만 한다(저장은 동생이 「저장」을 눌러야, 새 버전이 마구 쌓이지 않게)."""
    _question(conn, pid, qid)
    r = conn.execute("SELECT version, text, experience_ids_json FROM essay_answers WHERE essay_question_id = ? AND version = ?",
                     (qid, version)).fetchone()
    if r is None:
        raise KeyError(version)
    return {"version": r["version"], "text": r["text"], "experience_ids": json.loads(r["experience_ids_json"] or "[]")}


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
        "SELECT id, title, card_text, tags_json, star FROM experiences WHERE status != 'removed' ORDER BY id")]
    pl = conn.execute("SELECT experience_ids_json, reason, exp_reasons_json FROM essay_plans WHERE essay_question_id = ?",
                      (qid,)).fetchone()
    plan = {"experience_ids": json.loads(pl[0]), "reason": pl[1], "why": json.loads(pl[2] or "{}")} if pl else None
    sug = set(plan["experience_ids"]) if plan else {s["id"] for s in suggest(conn, q["text"], keywords)}
    from app.services.postings.draft import taken
    tk = taken(conn, pid, qid)          # 다른 문항에 쓴 경험: 체크를 풀고 「N번에 씀」, 초안도 빼고 쓴다
    for e in exps:
        e["tags"] = json.loads(e.pop("tags_json") or "[]")
        e["used_in"] = tk.get(e["id"])
        e["linked"] = e["id"] in linked and not e["used_in"]
        e["suggested"] = e["id"] in sug and not e["used_in"]
        e["why"] = (plan or {}).get("why", {}).get(str(e["id"]), "") if not e["used_in"] else ""
    # 보이는 순서만: 체크 → 추천 → ⭐ → 나머지. ⭐ 는 추천(suggest)·AI 나누기·초안엔 섞지 않는다
    exps.sort(key=lambda e: (bool(e["used_in"]), not e["linked"], not e["suggested"], not e["star"], e["id"]))
    others = [dict(r) for r in conn.execute(
        "SELECT id, no, text, char_limit FROM essay_questions WHERE posting_id = ? ORDER BY no, id", (pid,))]
    for o in others:                     # 문항마다 얼마나 됐나(지금 문항도 같이 보여 몇 개 중 몇 개 끝났는지)
        o["progress"] = progress(conn, o["id"], o["char_limit"])
    gaps = [dict(r) for r in conn.execute(
        """SELECT g.*, qq.id AS question_id, qq.status AS q_status, e.title AS exp_title FROM essay_gaps g
           LEFT JOIN questions qq ON qq.origin = 'essay' AND qq.origin_id = g.id
           LEFT JOIN experiences e ON e.id = g.experience_id WHERE g.essay_question_id = ? ORDER BY g.id""", (qid,))]
    from app.services.postings.draft import gap_status, gaps_split
    gaps, gaps_done = gaps_split(conn, qid, gaps, current["version"] if current else 0)
    from app.services.company import swot
    sw = swot.find(conn, p["company"]) if p["company"] else None
    swot_view = {"company": p["company"] or "", "sid": sw["id"] if sw else None, "has": bool(sw and sw.get("md")),
                 "on": swot.wanted(q), "auto": q.get("use_swot") is None}
    from app.services.company import report as report_mod
    rd = report_mod.dashboard(sw) if sw and (sw.get("report_md") or sw.get("report_sources_json")) else None
    report_view = {"company": p["company"] or "", "sid": sw["id"] if sw else None, "has": bool(rd), "on": report_mod.wanted(q),
                   "auto": q.get("use_report") is None, "d": rd}
    from app.services.postings.draft import open_feedback
    from app.services import storyref
    return {"posting": dict(p), "q": q, "keywords": keywords, "swot": swot_view, "report": report_view,
            "stories": storyref.view(conn, p["company"], q), "feedback": open_feedback(conn, qid), "current": current, "versions": vs, "last_draft": last_draft, "plan": plan,
            "focus": json.loads(q.get("focus_json") or "null"),
            "gaps": gaps, "gaps_done": gaps_done, "gap_status": gap_status(conn, qid),
            "experiences": exps, "counts": counts(current["text"] if current else ""), "others": others,
            "rules": (rl := rules.get_rules(conn, pid)),
            "violations": rules.violations(rl, current["text"]) if current else []}


def progress(conn: sqlite3.Connection, qid: int, limit: int | None) -> dict:
    """문항 하나가 얼마나 됐나(AI 없음): 글자 수·단계·마무리. 공고 화면·편집기 다른 문항·지원 현황이 같이 쓴다."""
    r = conn.execute("SELECT version, char_count FROM essay_answers WHERE essay_question_id = ? ORDER BY version DESC LIMIT 1",
                     (qid,)).fetchone()
    q = conn.execute("SELECT done_at, done_version FROM essay_questions WHERE id = ?", (qid,)).fetchone()
    done = bool(q and q["done_at"])
    if not r:
        return {"state": "empty", "label": "아직 안 씀", "stage": "쓰기 전", "done": done, "edited": False, "chars": 0, "limit": limit}
    n = r["char_count"]
    modes = {m for (m,) in conn.execute("""SELECT DISTINCT r.mode FROM reviews r JOIN essay_answers a ON a.id = r.essay_answer_id
                                           WHERE a.essay_question_id = ? AND r.status = 'done'""", (qid,))}
    stage = "심사 받음" if "panel15" in modes else "검토 받음" if "quick" in modes else "쓰는 중"
    out = {"version": r["version"], "chars": n, "limit": limit, "stage": stage, "done": done,
           "edited": done and (q["done_version"] or 0) < r["version"]}     # 마무리한 뒤에 고쳐 저장함
    if limit and n > limit:
        return {**out, "state": "over", "label": f"{n:,}자 · {n - limit:,}자 넘음"}
    return {**out, "state": "draft", "label": f"{n:,}자" + (f" / {limit:,}자" if limit else "") + f" · {r['version']}번째 버전"}


def set_done(conn: sqlite3.Connection, pid: int, qid: int, on: bool) -> None:
    """「이 문항 마무리했어요」 체크·풀기. 체크할 때의 최신 버전을 남긴다."""
    _question(conn, pid, qid)
    v = conn.execute("SELECT MAX(version) FROM essay_answers WHERE essay_question_id = ?", (qid,)).fetchone()[0]
    conn.execute("UPDATE essay_questions SET done_at = ?, done_version = ? WHERE id = ?",
                 (datetime.now().isoformat(timespec="seconds") if on else None, v if on else None, qid))
    conn.commit()


def done_count(conn: sqlite3.Connection, pid: int) -> tuple[int, int]:
    """공고의 문항 중 마무리한 수와 전체 수."""
    r = conn.execute("SELECT COUNT(done_at), COUNT(*) FROM essay_questions WHERE posting_id = ?", (pid,)).fetchone()
    return r[0], r[1]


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


STEPS = ("쓰기", "빠른 검토", "모의 심사", "마무리")


def flow(v: dict, limit: int | None = None) -> dict:
    """자소서 화면 맨 위 단계 막대와 「지금 할 일」 하나. AI 호출 없음.

    쓰기 → 빠른 검토 → 모의 심사 → 마무리. 막대는 어디까지 왔는지를, 할 일은 지금 먼저 할 것 하나를 보여 준다
    (답할 질문이 남았거나 글자 수가 넘으면 그게 먼저). 검토는 한 번 받으면 다음 단계로 넘어가고,
    AI 초안을 다시 쓰면(새 초안이 검토한 버전보다 뒤) 그 검토는 다시 받을 차례가 된다."""
    cur, rv, pv = v.get("current"), v.get("review"), v.get("panel")
    gs = v.get("gap_status") or {}
    redraft = (v.get("last_draft") or {}).get("version") or 0
    pid, qid = v["posting"]["id"], v["q"]["id"]
    base, jk = f"/postings/{pid}/essays/{qid}", f"{pid}:{qid}"
    over = (v["counts"]["with_spaces"] - limit) if (cur and limit) else 0
    panel_ok = bool(pv and pv.get("status") == "done" and pv["version"] >= redraft)
    quick_ok = bool(rv and rv["version"] >= redraft) or panel_ok
    running = bool(pv and pv.get("status") in ("running", "queued", "paused"))

    # 어디까지 왔나
    if not cur:
        step = 0
    elif not quick_ok:
        step = 1
    elif not panel_ok or pv.get("left"):
        step = 2
    else:
        step = 3

    done = bool(v["q"].get("done_at"))
    if done and cur:
        step = len(STEPS)                # 「마무리했어요」를 체크하면 막대가 끝까지

    # 지금 먼저 할 것 하나: (말, 버튼, 주소, 방식, 일 key)
    if done and cur:
        act = ("이 문항은 마무리했어요. 다른 문항과 함께 한 번에 훑어보세요.", "전체 미리보기", f"/postings/{pid}/preview", "link", "")
    elif not cur:
        act = ("경험을 체크하고 AI 초안을 받거나, 직접 써서 저장해 보세요.", "AI 초안 쓰기", f"{base}/draft", "submit", f"draft:{jk}")
    elif gs.get("open"):
        act = (f"답이 필요한 질문이 {gs['open']}개 있어요. 아는 만큼 답하면 글에 채울 수 있어요.",
               f"질문 {gs['open']}개 답하기", "#gaps", "link", "")
    elif gs.get("answered_since") and cur.get("source") == "ai":
        act = ("질문 답이 모두 모였어요. 다시 쓰면 그 답으로 빈 자리를 채워요.", "AI 초안 다시 쓰기", f"{base}/draft", "submit", f"draft:{jk}")
    elif over > 0:
        act = (f"글자 수가 {over:,}자 넘었어요. 사실은 그대로 두고 줄여요.", "글자 수 맞추기", f"{base}/fit", "submit", f"fit:{jk}")
    elif step == 1:
        act = ("AI 한 명이 점수와 고칠 문장, 면접 꼬리 질문을 줘요.", "빠른 검토 받기", f"{base}/review", "submit", f"review:{jk}")
    elif running:
        act = ("심사위원들이 토론하고 있어요.", "진행 보기", f"/reviews/{pv['id']}/live", "link", "")
    elif pv and pv.get("status") == "failed":
        act = ("지난 심사가 멈췄어요. 받은 답은 그대로 쓰고 이어서 해요.", "이어서 심사", f"{base}/panel", "submit", "")
    elif not panel_ok:
        act = ("AI 심사위원들이 읽고 서로 반박해서 고칠 곳만 남겨요.", "모의 심사 받기", f"{base}/panel", "submit", "")
    elif pv.get("left"):
        act = (f"모의 심사에서 {pv['left']}곳이 남았어요. 고친 문장을 넣거나 넘기면 돼요.",
               f"남은 곳 {pv['left']}곳 고치기", f"/reviews/{pv['id']}", "link", "")
    else:
        act = ("이 문항은 다 정리했어요. 다른 문항과 함께 한 번에 훑어보세요.", "전체 미리보기", f"/postings/{pid}/preview", "link", "")
    say, label, action, how, job = act
    return {"step": step, "steps": [{"name": n, "state": "done" if i < step else "now" if i == step else "todo"}
                                    for i, n in enumerate(STEPS)],
            "say": say, "label": label, "action": action, "how": how, "job": job,
            # 탭은 마지막으로 받은 검토 쪽(둘 다 reviews 표라 id 로 앞뒤를 안다)
            "tab": "panel" if pv and (not rv or pv["id"] > rv["id"]) else "quick"}

def with_asks(conn: sqlite3.Connection, issues: list[dict]) -> list[dict]:
    """검토 지적에 딸린 질문(빈 자리)의 글·상태를 붙인다. 화면을 떠나지 않고 그 자리에서 답하게."""
    for i in issues:
        q = conn.execute("SELECT text, status, answer FROM questions WHERE id = ?", (i["question_id"],)).fetchone() \
            if i.get("question_id") else None
        i["ask"] = dict(q) if q else None
    return issues
