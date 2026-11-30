"""F-10 AI 초안: 문항별 경험 나누기(공고당 AI 1번)와 근거 있는 문장만 쓰는 초안(문항당 AI 1번).

- 자료에 없는 숫자·성과·역할은 쓰지 않는다. 문장마다 근거(경험 카드 칸, 동생 답, 공고)를 단다.
- 근거가 없는 자리는 「［빈 자리 N］」으로 두고 질문을 만들어 「답변할 질문」(T-04)으로 보낸다.
  경험과 이어진 질문의 답은 그 경험 카드에 들어가서 다음 공고에서도 쓴다.
- AI 말만 믿지 않고, 근거가 없거나 꾸밈말만 있는 문장은 앱이 따로 표시한다.
- 연락처·주소 같은 개인정보는 경험 카드에 이미 가려져 있다. 기본 정보(프로필)는 보내지 않는다.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime

from app.services.llm.client import LLMError, complete_json, pick_provider
from app.services.postings import essays

PLAN_VERSION = "essay-plan-v2"
DRAFT_VERSION = "essay-draft-v4"   # v2: 마크다운 금지, v3: 소제목·문단·지원자 규칙 우선, v4: 답 한 줄 먼저·경험 1~2개 깊게·나열 금지
CARD_CHARS = 600
CARD_FIELDS = ("period", "situation", "role", "action", "result", "metrics", "extra")
FIELD_LABEL = {"period": "기간", "situation": "상황", "role": "역할", "action": "한 일", "result": "결과",
               "metrics": "숫자", "extra": "보충"}
VAGUE = ("열정", "최선을 다", "누구보다", "남다른", "뛰어난", "소통 능력", "책임감", "성실", "도전 정신", "끈기",
         "많은 것을 배웠", "성장할 수 있었", "큰 도움", "역량을 키", "기여하고 싶", "보탬이 되")
GAP_FIELD = {"metrics": "metrics", "result": "result", "role": "role", "action": "action", "situation": "situation",
             "period": "period", "why": "extra", "evidence": "extra", "other": "extra"}
GAP_STEP = {"metrics": "result", "result": "result", "why": "why", "evidence": "evidence"}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _posting(conn, pid: int):
    p = conn.execute("SELECT * FROM postings WHERE id = ?", (pid,)).fetchone()
    if p is None:
        raise KeyError(pid)
    from app.services.postings import card as card_mod
    return p, card_mod.load(conn, pid)


def _posting_block(p, card: dict) -> str:
    lines = [f"회사: {p['company'] or '미정'} / 공고: {p['title']} / 직무: {p['job_family'] or '미정'}"]
    for key, label in (("duties", "하는 일"), ("qualifications", "자격"), ("preferred", "우대"), ("keywords", "핵심 낱말")):
        if card.get(key):
            lines.append(f"{label}: " + ", ".join(card[key][:8]))
    if card.get("summary"):
        lines.append(f"요약: {card['summary']}")
    return "\n".join(lines)


def _card_line(e) -> str:
    text = (e["card_text"] or e["title"] or "").replace("\n", " / ")
    return f"E{e['id']} | {e['title']} | {text[:CARD_CHARS]}"


# 1) 문항별 경험 나누기 ----------------------------------------------------

PLAN_INSTRUCTIONS = """너는 취업 준비생의 자기소개서 설계를 돕는 담당이야.
공고의 자기소개서 문항마다 어떤 경험 카드를 쓸지 골라 줘.
- 문항이 묻는 것에 가장 잘 맞는 경험을 1~2개 고른다. 공고의 하는 일·자격·핵심 낱말과 이어지는 경험을 먼저.
- 한 경험을 여러 문항에 쓰지 않도록 나눈다. 꼭 겹쳐야 하면 why 에 이유를 적는다.
- 지원 동기·입사 후 포부처럼 경험이 꼭 필요하지 않은 문항은 이어지는 경험이 있을 때만 고르고, 없으면 [].
- 카드에 없는 내용을 지어내지 않는다.
- 경험마다 이 문항에 고른 까닭을 25자 안의 짧은 말로 적는다(예: "고객 응대 개선을 숫자로 보여 줌"). 문장으로 늘어놓지 않는다.
JSON 하나만 답해: {"assign": [{"no": 1, "exps": [{"id": "E3", "why": "25자 안 까닭"}], "why": "한 줄 이유"}]}
"""


def plan(conn: sqlite3.Connection, pid: int, provider=None) -> dict[int, dict]:
    """문항 id → {experience_ids, reason}. 결과는 essay_plans 에 저장한다."""
    p, card = _posting(conn, pid)
    qs = conn.execute("SELECT * FROM essay_questions WHERE posting_id = ? ORDER BY no, id", (pid,)).fetchall()
    exps = conn.execute("SELECT id, title, card_text FROM experiences WHERE status != 'removed' ORDER BY id").fetchall()
    if not qs:
        return {}
    if not exps:
        raise LLMError("경험 카드가 아직 없어요. 내 자료에서 경험 장부를 먼저 만들어 주세요.")
    prompt = "\n".join([
        PLAN_INSTRUCTIONS, "공고:", _posting_block(p, card), "", "문항:",
        *[f"{q['no']}. {q['text']}" + (f" ({q['char_limit']}자)" if q["char_limit"] else "") for q in qs],
        "", "경험 카드:", *[_card_line(e) for e in exps],
    ])
    provider = provider or pick_provider(conn, "essay")
    data = complete_json(conn, provider, "essay_plan", PLAN_VERSION, prompt)
    valid = {e["id"] for e in exps}
    by_no = {q["no"]: q for q in qs}
    out = {}
    for a in (data.get("assign") or []) if isinstance(data, dict) else []:
        try:
            q = by_no.get(int(a.get("no")))
        except (TypeError, ValueError):
            continue
        if q is None:
            continue
        ids, whys = [], {}
        for x in a.get("exps") or []:
            ref, w = (x.get("id"), x.get("why")) if isinstance(x, dict) else (x, "")
            m = re.fullmatch(r"E?(\d+)", str(ref or "").strip())
            if m and int(m.group(1)) in valid and int(m.group(1)) not in ids:
                ids.append(int(m.group(1)))
                if str(w or "").strip():
                    whys[str(m.group(1))] = str(w).strip()[:40]
        why = str(a.get("why") or "").strip()
        conn.execute("""INSERT INTO essay_plans(essay_question_id, experience_ids_json, reason, exp_reasons_json, created_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(essay_question_id) DO UPDATE SET experience_ids_json = excluded.experience_ids_json,
                          reason = excluded.reason, exp_reasons_json = excluded.exp_reasons_json, created_at = excluded.created_at""",
                     (q["id"], json.dumps(ids), why, json.dumps(whys, ensure_ascii=False), _now()))
        out[q["id"]] = {"experience_ids": ids, "reason": why, "why": whys}
    conn.commit()
    return out


def plan_for(conn, qid: int) -> dict | None:
    r = conn.execute("SELECT * FROM essay_plans WHERE essay_question_id = ?", (qid,)).fetchone()
    return {"experience_ids": json.loads(r["experience_ids_json"]), "reason": r["reason"]} if r else None


# 2) 초안 ---------------------------------------------------------------

DRAFT_INSTRUCTIONS = """너는 취업 준비생의 자기소개서 초안을 쓰는 담당이야. 좋은 자소서는 자료를 다 옮긴 글이 아니라,
문항이 묻는 것에 한 가지 답을 하고 그 답을 장면으로 증명하는 글이야. 아래 순서와 규칙을 꼭 지켜.

먼저 설계(point·plan 에 적는다)
A. point: 이 문항에 대한 내 답을 한 문장으로 정한다. 문항이 묻는 것(예: 직무 역량, 협업, 실패 극복, 지원 동기)과
   공고의 하는 일 하나에 바로 이어져야 한다. 글 전체가 이 한 문장을 증명하는 데 쓰인다.
B. plan: point 를 가장 잘 증명하는 경험 1~2개를 중심 장면으로 고른다. 「쓸 경험」이 더 많으면 나머지는 point 를 받쳐 줄 때만
   한 문장으로 잇고, 아니면 쓰지 않는다.
   고른 경험마다 장면 하나를 정한다: 무슨 문제가 있었고, 내가 무엇을 판단했고(왜), 무엇을 했고, 무엇이 바뀌었나.
C. 고르지 않은 사실은 버린다. 카드에 있다고 다 쓰지 않는다. 담당 업무 목록, 기술 이름 나열, 기간·소속·인원 같은
   이력서 정보는 장면을 이해하는 데 필요한 만큼만 한 번 짧게 쓴다(이력서에 이미 있는 정보다).

글 쓰기 규칙
1. 아래 「쓸 경험」「동생 답」「공고」에 있는 사실만 쓴다. 숫자·성과·역할·기간을 지어내거나 부풀리지 않는다.
2. 문장마다 근거를 src 에 적는다. 경험 카드 칸은 E번호.칸(E3.action, E3.metrics, E3.result 등), 동생 답은 A번호, 공고 내용은 P.
3. 장면에 꼭 필요한 사실이 자료에 없으면(예: 성과의 숫자, 그렇게 판단한 이유, 지원 동기의 계기), 문장 안 그 자리에 {{G1}} 처럼
   빈 자리를 두고 gaps 에 동생에게 물을 질문을 적는다. 질문 하나에 하나만, 동생이 바로 답할 수 있게 구체적으로.
   이미 「동생 답」에서 답한 것은 다시 묻지 않는다. 「모름」으로 답한 것은 그 내용 없이 쓴다.
4. 첫 문단 첫 문장에 point 를 쓴다(두괄식). 마지막 문단은 그 경험이 공고의 하는 일 하나에 어떻게 쓰일지 구체적으로 한두 문장.
   「또한」「그리고」로 사실을 이어 붙이는 나열 대신, 장면 안에서 판단의 이유와 결과를 보여 준다.
5. 「열정」「최선을 다해」「소통 능력」「많이 배웠다」처럼 근거 없는 꾸밈말로 문장을 채우지 않는다. 행동과 결과로 보여 준다.
6. 합니다체. 글자 수 제한이 있으면 공백 포함 제한의 80~100% 안에서(소제목도 글자 수에 든다).
   분량은 사실을 더 늘어놓아서가 아니라 고른 장면의 판단·행동·결과를 깊게 써서 채운다. 장면이 짧으면 빈 자리로 묻는다.
   새 문단을 시작하는 문장에 "br": true 를 단다(첫 문장 빼고). 한 문단은 장면 하나 또는 생각 하나.
7. 「동생 답」의 표현과 낱말은 되도록 살린다(동생의 글처럼 들리게).
8. 문장은 지원서에 그대로 붙여 넣는 글이라 마크다운(**, -, # 같은 기호)을 쓰지 않는다.
9. 소제목·제목은 sentences 가 아니라 title 에 한 줄로 적는다. 아래 「지원자가 정한 자소서 규칙」이 소제목을 쓰라고 하면
   반드시 title 을 채우고(모양도 그 규칙대로), 그런 규칙이 없으면 title 은 "".
10. 「지원자가 정한 자소서 규칙」의 문체·모양·문단 규칙은 위 4·6·8·9보다 앞선다. 다만 1(사실만)은 늘 지킨다.
JSON 하나만 답해:
{"point": "이 문항에 대한 내 답 한 문장", "plan": [{"exp": "E3", "scene": "쓸 장면 한 줄"}],
 "title": "", "sentences": [{"text": "문장", "src": ["E3.action"], "br": false}],
 "gaps": [{"slot": "G1", "exp": "E3 또는 null", "field": "metrics|result|role|action|situation|period|why|evidence|other",
           "ask": "동생에게 물을 질문", "why": "이 답이 왜 필요한지 한 줄"}]}
"""


def _draft_prompt(conn, p, card, q, exp_ids: list[int], notes: list[dict]) -> str:
    exps = [conn.execute("SELECT * FROM experiences WHERE id = ?", (i,)).fetchone() for i in exp_ids]
    exp_lines = []
    for e in [e for e in exps if e]:
        exp_lines.append(f"E{e['id']} {e['title']}")
        for f in CARD_FIELDS:
            if f in e.keys() and e[f]:
                exp_lines.append(f"  E{e['id']}.{f} ({FIELD_LABEL[f]}): {str(e[f])[:CARD_CHARS]}")
    note_lines = [f"A{n['id']} 질문: {n['ask']}\n  답: {n['answer'] if n['status'] == 'answered' else '모름'}" for n in notes]
    lim = f"{q['char_limit']}자 이내(공백 포함)" if q["char_limit"] else "제한 없음(700자 안팎)"
    from app.services.postings import rules
    return "\n".join([
        DRAFT_INSTRUCTIONS, *rules.writer_block(rules.get_rules(conn, p["id"])), "", "공고 (P):", _posting_block(p, card), "",
        f"문항: {q['text']}", f"글자 수: {lim}", "", "쓸 경험:", *(exp_lines or ["(없음)"]), "",
        "동생 답:", *(note_lines or ["(없음)"]),
    ])


def _flags(text: str, src: list[str], has_slot: bool) -> list[str]:
    flags = []
    if not src and not has_slot:
        flags.append("근거 없음")
    if any(w in text for w in VAGUE) and not re.search(r"\d", text):
        flags.append("추상적")
    return flags


def _notes(conn, qid: int) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM essay_gaps WHERE essay_question_id = ? AND status IN ('answered', 'unknown') ORDER BY id", (qid,))]


def write_draft(conn: sqlite3.Connection, pid: int, qid: int, provider=None, exp_ids: list[int] | None = None) -> dict:
    """AI 초안을 새 버전(source='ai')으로 저장하고, 빈 자리 질문을 만든다.

    exp_ids: 화면 「쓸 경험」에서 체크한 경험. 있으면 그 경험으로 쓰고, 없을 때만 AI가 나눈 경험(essay_plans)을 쓴다."""
    p, card = _posting(conn, pid)
    q = conn.execute("SELECT * FROM essay_questions WHERE id = ? AND posting_id = ?", (qid, pid)).fetchone()
    if q is None:
        raise KeyError(qid)
    provider = provider or pick_provider(conn, "essay")
    picked = sorted({int(i) for i in exp_ids or []
                     if conn.execute("SELECT 1 FROM experiences WHERE id = ?", (int(i),)).fetchone()})
    if picked:
        exp_ids = picked
    else:
        pl = plan_for(conn, qid)
        if pl is None:
            plan(conn, pid, provider)
            pl = plan_for(conn, qid) or {"experience_ids": [], "reason": ""}
        exp_ids = pl["experience_ids"]
    notes = _notes(conn, qid)
    data = complete_json(conn, provider, "essay_draft", DRAFT_VERSION, _draft_prompt(conn, p, card, q, exp_ids, notes))
    if not isinstance(data, dict):
        raise LLMError("AI 답을 읽지 못했어요. 잠시 뒤 다시 시도해 주세요.")

    valid_exp = set(exp_ids)
    slot_no: dict[str, int] = {}
    gap_ids: dict[str, int] = {}
    for g in data.get("gaps") or []:
        if not isinstance(g, dict) or not str(g.get("ask") or "").strip():
            continue
        slot = str(g.get("slot") or f"G{len(slot_no) + 1}").strip("{} ")
        m = re.fullmatch(r"E?(\d+)", str(g.get("exp") or "").strip())
        exp_id = int(m.group(1)) if m and int(m.group(1)) in valid_exp else None
        kind = str(g.get("field") or "other").strip()
        field = GAP_FIELD.get(kind, "extra") if exp_id else "note"
        gap_ids[slot] = _add_gap(conn, pid, q, exp_id, field, GAP_STEP.get(kind, "did"),
                                 str(g["ask"]).strip(), str(g.get("why") or "").strip())
        slot_no[slot] = len(slot_no) + 1

    sentences, paras = [], [[]]
    for s in data.get("sentences") or []:
        if not isinstance(s, dict) or not str(s.get("text") or "").strip():
            continue
        text = essays.plain(str(s["text"]))
        slots = re.findall(r"\{\{\s*(G\d+)\s*\}\}", text)
        for sl in slots:
            text = re.sub(r"\{\{\s*" + sl + r"\s*\}\}", f"［빈 자리 {slot_no.get(sl, '?')}］", text)
        src = [str(x).strip() for x in (s.get("src") or []) if str(x).strip()]
        sentences.append({"text": text, "src": src, "flags": _flags(text, src, bool(slots)),
                          "gaps": [gap_ids[sl] for sl in slots if sl in gap_ids]})
        if s.get("br") and paras[-1]:
            paras.append([])
        paras[-1].append(text)
    body = "\n\n".join(" ".join(pa) for pa in paras if pa).strip()
    title = " ".join(essays.plain(str(data.get("title") or "")).split())
    if body and title:
        body = f"{title}\n{body}"
    if not body:
        raise LLMError("AI가 초안을 쓰지 못했어요. 잠시 뒤 다시 시도해 주세요.")
    notes_json = {"title": title, "point": str(data.get("point") or "").strip()[:200], "sentences": sentences, "gaps": list(gap_ids.values()), "experience_ids": exp_ids,
                  "notes": [n["id"] for n in notes],
                  "model": f"{provider.name}:{provider.model}"}
    ver, new = essays.save(conn, pid, qid, body, exp_ids, source="ai", notes=notes_json)
    return {"version": ver, "new": new, "gaps": len(gap_ids),
            "flagged": sum(1 for s in sentences if s["flags"])}


def _add_gap(conn, pid, q, exp_id, field, step, ask, why) -> int:
    row = conn.execute("SELECT id FROM essay_gaps WHERE essay_question_id = ? AND ask = ?", (q["id"], ask)).fetchone()
    if row:
        return row["id"]
    gid = conn.execute(
        "INSERT INTO essay_gaps(essay_question_id, experience_id, field, ask, why, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (q["id"], exp_id, field, ask, why, _now())).lastrowid
    p = conn.execute("SELECT company, deadline_at FROM postings WHERE id = ?", (pid,)).fetchone()
    reason = f"{p['company'] or '공고'} {q['no']}번 문항 초안에 필요해요." + (f" {why}" if why else "")
    conn.execute(
        """INSERT OR IGNORE INTO questions(origin, origin_id, text, reason, step, field, missing, priority, status, created_at)
           VALUES ('essay', ?, ?, ?, ?, ?, ?, ?, 'open', ?)""",
        (gid, ask, reason, step, field, ask, _priority(p["deadline_at"]), _now()))
    conn.commit()
    return gid


def _priority(deadline: str | None) -> int:
    """마감이 가까운 공고의 질문을 먼저. 경험 카드 빈 칸 질문(0)보다 늘 앞."""
    from app.services.postings.store import d_day
    n, _ = d_day(deadline)
    if n is None or n < 0:
        return 10
    return 10 + max(0, 30 - n)


def gap_status(conn, qid: int) -> dict:
    """빈 자리 질문 상태. answered_since: 마지막 AI 초안 뒤에 새로 답한 질문 수(다시 쓸 이유)."""
    rows = conn.execute("SELECT id, status FROM essay_gaps WHERE essay_question_id = ?", (qid,)).fetchall()
    last = conn.execute("SELECT notes_json FROM essay_answers WHERE essay_question_id = ? AND source = 'ai' "
                        "ORDER BY version DESC LIMIT 1", (qid,)).fetchone()
    used = set(json.loads(last["notes_json"] or "{}").get("notes", [])) if last else set()
    return {"open": sum(r["status"] == "open" for r in rows), "total": len(rows),
            "answered_since": sum(1 for r in rows if r["status"] != "open" and r["id"] not in used)}
