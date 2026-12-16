"""F-11 빠른 검토: AI 하나가 답 한 버전을 본다. 전송량은 4,000토큰 이하로 자른다.

- 문항 적합·구체성·직무 연결·구성·사실(경험 카드와 다른 말) 다섯 가지 점수와 문장 단위 지적.
- 고친 문장은 카드에 있는 사실로만 제안한다. 사실이 더 필요하면 지어내지 않고 동생에게 물을 질문을 낸다
  (AI 초안의 빈 자리 질문과 같은 길로 「답변할 질문」에 들어간다).
- 같은 글·같은 카드면 AI 를 다시 부르지 않고 지난 검토를 보여 준다.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime

from app.services.llm.client import LLMError, complete_json, pick_provider
from app.services.postings import essays

VERSION = "quick-review-v6"   # v6: 합격 수기 구성과 비교, v5: 고친 문장은 원래 구절을 살려 짚은 곳만, v4: 회사 분석(SWOT) 몇 줄, v2: 고친 문장에 마크다운 금지, v3: 증권사 고정 빼고 공고 기준·초점과 나열
MAX_PROMPT_CHARS = 6_000      # 한국어 기준 대략 4,000토큰
KINDS = {"fit": "문항 적합", "specific": "구체성", "job": "직무 연결", "structure": "구성", "fact": "사실 확인",
         "style": "문장"}
SEVERITY = ("high", "mid", "low")

INSTRUCTIONS = """너는 아래 공고 회사의 채용 서류 심사위원이야. 지원자의 자기소개서 답 하나를 빠르게 검토해.
- 점수(1~5): fit(문항이 묻는 것에 답했나), specific(행동·숫자로 구체적인가), job(공고 직무와 이어지나),
  structure(한 가지 메시지로 모였나, 사실을 나열하지 않았나, 흐름), fact(아래 경험 카드와 다른 말·부풀린 말이 없나).
- issues: 고칠 곳을 중요한 순서로 최대 6개. quote 는 답에서 그대로 옮긴 문장이나 구절(바꾸지 말 것).
  이력서처럼 사실을 늘어놓은 문단, 문항·직무와 상관없는 문단처럼 글 전체의 문제가 있으면 그걸 먼저(kind structure).
  이때 quote 는 그 문단 전체, fix 는 메시지를 받치는 사실만 남겨 줄인 문단.
  fix 는 고친 문장 제안. 경험 카드와 답에 있는 사실로만 고친다. 숫자·성과를 지어내지 않는다.
  fix 는 원래 구절을 손보는 것이지 새로 쓰는 게 아니다. 짚은 곳만 바꾸고 상관없는 원래 사실·흐름은 살리며,
  문장 하나를 짚었으면 비슷한 길이(많아야 1.5배)로. 원래 내용을 빼는 건 나열·초점·사실과 다름을 짚었을 때만.
  고치려면 카드에 없는 사실이 필요하면 fix 는 null, need_info 에 지원자에게 물을 질문 하나.
  fix 는 지원서에 그대로 붙여 넣는 문장이라 마크다운 기호(**, -, #)를 쓰지 않는다.
- interview: 이 답을 읽은 면접관이 물을 꼬리 질문 2~3개.
JSON 하나만 답해:
{"summary": "한두 문장 총평", "scores": {"fit": 3, "specific": 2, "job": 3, "structure": 4, "fact": 5},
 "issues": [{"quote": "...", "kind": "fit|specific|job|structure|fact|style", "severity": "high|mid|low",
             "problem": "무엇이 문제인지", "fix": "고친 문장 또는 null", "need_info": "질문 또는 null"}],
 "interview": ["..."]}
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def build_prompt(conn, pid: int, qid: int, answer) -> str:
    p = conn.execute("SELECT * FROM postings WHERE id = ?", (pid,)).fetchone()
    q = conn.execute("SELECT * FROM essay_questions WHERE id = ?", (qid,)).fetchone()
    from app.services.postings import card as card_mod
    card = card_mod.load(conn, pid)
    post = [f"회사: {p['company'] or '미정'} / 직무: {p['job_family'] or '미정'}"]
    for k, label in (("duties", "하는 일"), ("keywords", "핵심 낱말")):
        if card.get(k):
            post.append(f"{label}: " + ", ".join(card[k][:6]))
    from app.services.company import report, swot
    post += swot.essay_lines(conn, p["company"], q, limit=1500)   # 검토는 전송량을 지키려고 짧게
    post += report.essay_lines(conn, p["company"], q, limit=800)
    from app.services import storyref
    post += storyref.prompt_lines(conn, p["company"], q, review=True)
    from app.services.postings import rules
    head = [INSTRUCTIONS, *rules.reviewer_block(rules.get_rules(conn, pid)), "", "공고:", *post, "",
            f"문항: {q['text']}" + (f" ({q['char_limit']}자 이내)" if q["char_limit"] else ""), "",
            "답:", answer["text"], ""]
    ids = json.loads(answer["experience_ids_json"] or "[]")
    from app.services.llm import usage
    limit = usage.max_prompt_chars(conn) if conn is not None else MAX_PROMPT_CHARS
    room = limit - sum(len(x) + 1 for x in head)
    cards = []
    for i in ids[:3]:
        e = conn.execute("SELECT id, title, card_text FROM experiences WHERE id = ?", (i,)).fetchone()
        if e:
            cards.append(f"E{e['id']} {e['title']}: {(e['card_text'] or '').replace(chr(10), ' / ')}")
    if cards:
        per = max(120, room // len(cards) - 10)
        cards = [x[:per] for x in cards]
    return "\n".join(head + ["경험 카드:", *(cards or ["(연결한 경험 없음)"])])[: limit + 2_000]


def _clamp(v) -> int:
    try:
        return min(5, max(1, int(v)))
    except (TypeError, ValueError):
        return 0


def run(conn: sqlite3.Connection, pid: int, qid: int, provider=None) -> dict:
    """최신 버전을 검토한다. (review id, 새로 했는지)."""
    a = conn.execute("""SELECT a.* FROM essay_answers a JOIN essay_questions q ON q.id = a.essay_question_id
                        WHERE a.essay_question_id = ? AND q.posting_id = ? ORDER BY a.version DESC LIMIT 1""",
                     (qid, pid)).fetchone()
    if a is None:
        raise ValueError("검토할 답이 없어요. 먼저 답을 쓰고 저장해 주세요.")
    prompt = build_prompt(conn, pid, qid, a)
    h = hashlib.sha256((VERSION + prompt).encode("utf-8")).hexdigest()
    done = conn.execute("SELECT id FROM reviews WHERE essay_answer_id = ? AND mode = 'quick' AND input_hash = ? "
                        "AND status = 'done' ORDER BY id DESC LIMIT 1", (a["id"], h)).fetchone()
    if done:
        return {"id": done["id"], "new": False}
    provider = provider or pick_provider(conn, "review")
    rid = conn.execute("INSERT INTO reviews(essay_answer_id, mode, input_hash, status, started_at, model) "
                       "VALUES (?, 'quick', ?, 'running', ?, ?)",
                       (a["id"], h, _now(), f"{provider.name}:{provider.model}")).lastrowid
    conn.execute("UPDATE postings SET status = 'reviewing' WHERE id = ? AND status IN ('new', 'interest', 'writing')", (pid,))
    conn.commit()
    try:
        data = complete_json(conn, provider, "review_quick", VERSION, prompt)
        if not isinstance(data, dict):
            raise LLMError("AI 답을 읽지 못했어요. 잠시 뒤 다시 시도해 주세요.")
    except LLMError as e:
        conn.execute("UPDATE reviews SET status = 'failed', error = ?, finished_at = ? WHERE id = ?", (str(e), _now(), rid))
        conn.commit()
        raise
    scores = {k: _clamp((data.get("scores") or {}).get(k)) for k in ("fit", "specific", "job", "structure", "fact")}
    result = {"summary": str(data.get("summary") or "").strip(), "scores": scores,
              "interview": [str(x).strip() for x in (data.get("interview") or []) if str(x).strip()][:3]}
    from app.services.postings.draft import _add_gap
    q = conn.execute("SELECT * FROM essay_questions WHERE id = ?", (qid,)).fetchone()
    for it in (data.get("issues") or [])[:6]:
        if not isinstance(it, dict) or not str(it.get("problem") or "").strip():
            continue
        quote = str(it.get("quote") or "").strip()
        if quote and quote not in a["text"]:
            quote = ""            # 답에 없는 인용은 버린다(AI 가 바꿔 옮긴 경우)
        fix = essays.plain(str(it.get("fix") or "")) or None
        if fix in ("null", "None"):
            fix = None
        need = str(it.get("need_info") or "").strip()
        need = None if need in ("", "null", "None") else need
        qq = None
        if need:
            gid = _add_gap(conn, pid, q, None, "note", "did", need, "검토에서 나온 질문")
            qq = conn.execute("SELECT id FROM questions WHERE origin = 'essay' AND origin_id = ?", (gid,)).fetchone()[0]
        kind = it.get("kind") if it.get("kind") in KINDS else "style"
        sev = it.get("severity") if it.get("severity") in SEVERITY else "mid"
        conn.execute("""INSERT INTO review_issues(review_id, title, severity, kind, detail, suggestion_before, suggestion_after,
                          question_id, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'kept')""",
                     (rid, KINDS[kind], sev, kind, str(it["problem"]).strip(), quote or None,
                      fix if quote else None, qq))
    conn.execute("UPDATE reviews SET status = 'done', result_json = ?, finished_at = ? WHERE id = ?",
                 (json.dumps(result, ensure_ascii=False), _now(), rid))
    conn.commit()
    return {"id": rid, "new": True}


def latest(conn: sqlite3.Connection, qid: int) -> dict | None:
    r = conn.execute("""SELECT r.*, a.version FROM reviews r JOIN essay_answers a ON a.id = r.essay_answer_id
                        WHERE a.essay_question_id = ? AND r.mode = 'quick' AND r.status = 'done'
                        ORDER BY r.id DESC LIMIT 1""", (qid,)).fetchone()
    if r is None:
        return None
    d = dict(r)
    d["result"] = json.loads(d["result_json"] or "{}")
    d["scores"] = [(KINDS[k], v) for k, v in d["result"].get("scores", {}).items() if v]
    order = {"high": 0, "mid": 1, "low": 2}
    d["issues"] = sorted((dict(i) for i in conn.execute("SELECT * FROM review_issues WHERE review_id = ?", (r["id"],))),
                         key=lambda i: (order.get(i["severity"], 1), i["id"]))
    essays.with_asks(conn, d["issues"])
    cur = conn.execute("SELECT MAX(version) FROM essay_answers WHERE essay_question_id = ?", (qid,)).fetchone()[0]
    d["stale"] = cur != r["version"]
    return d


def apply_fix(conn: sqlite3.Connection, pid: int, qid: int, issue_id: int, text: str | None = None) -> int:
    """고친 문장을 지금 글에 넣어 새 버전을 만든다. text: 화면에서 손본 문장(없으면 AI가 고친 문장 그대로)."""
    i = conn.execute("SELECT * FROM review_issues WHERE id = ?", (issue_id,)).fetchone()
    if i is None or not i["suggestion_before"] or not i["suggestion_after"]:
        raise KeyError(issue_id)
    cur = conn.execute("SELECT text, experience_ids_json FROM essay_answers WHERE essay_question_id = ? "
                       "ORDER BY version DESC LIMIT 1", (qid,)).fetchone()
    if cur is None or i["suggestion_before"] not in cur["text"]:
        raise ValueError("고칠 문장이 지금 글에 없어요. 이미 고쳤을 수 있어요.")
    after = essays.plain(" ".join((text or "").split())) or i["suggestion_after"]
    text = cur["text"].replace(i["suggestion_before"], after, 1)
    ver, _ = essays.save(conn, pid, qid, text, json.loads(cur["experience_ids_json"] or "[]"))
    conn.execute("UPDATE review_issues SET status = 'resolved', applied_version = ? WHERE id = ?", (ver, issue_id))
    conn.commit()
    return ver
