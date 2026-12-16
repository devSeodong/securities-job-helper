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

PLAN_VERSION = "essay-plan-v5"   # v5: 문항마다 꼭 보여 줄 것(focus), v4: 회사 분석이 꼭 필요한 문항(swot), v3: 이미 답에 쓴 경험은 고정, 같은 일을 다룬 카드도 한 문항에만
MAX_CURRENT = 3000   # 지금 글은 이 길이까지만 보낸다
DRAFT_VERSION = "essay-draft-v11"   # v11: 합격 수기 구성(참고만, 베끼지 않음), v10: 기업 분석(R), v9: 체크를 푼 경험은 지금 글에서 뺀다, v8: 지원자 피드백, v7: 지금 글이 있으면 그 글을 바탕으로, v6: 쓸 경험은 모두 글에(빠지면 한 번 더), v5: 회사 분석(SWOT) 몇 줄, v2: 마크다운 금지, v3: 소제목·문단·지원자 규칙 우선, v4: 답 한 줄 먼저·경험 1~2개 깊게·나열 금지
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


def _swot(conn, p, q) -> list[str]:
    """켠 문항이면 회사 분석(SWOT, C)과 기업 분석(R)."""
    from app.services.company import report, swot
    return swot.essay_lines(conn, p["company"], q) + report.essay_lines(conn, p["company"], q)


def _stories(conn, p, q) -> list[str]:
    """켠 문항이면 닮은 합격 수기 문항의 구성·강조점(근거 아님)."""
    from app.services import storyref
    lines = storyref.prompt_lines(conn, p["company"], q)
    return [*lines, ""] if lines else []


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
- 한 경험은 한 문항에만 쓴다. 회사·프로젝트·활동이 같은 카드(예: 같은 회사 재직 카드와 그 회사에서 한 프로젝트 카드)도
  같은 경험으로 보고 한 문항에만 넣는다. 문항마다 서로 다른 면(직무 역량, 협업, 극복, 동기)을 보여 줄 경험을 고른다.
- 「이미 정한 문항」의 경험은 바꾸지 않고, 다른 문항에 다시 쓰지 않는다. 답할 문항만 assign 에 적는다.
- 지원 동기·입사 후 포부처럼 경험이 꼭 필요하지 않은 문항은 이어지는 경험이 있을 때만 고르고, 없으면 [].
- 카드에 없는 내용을 지어내지 않는다.
- 경험마다 이 문항에 고른 까닭을 25자 안의 짧은 말로 적는다(예: "고객 응대 개선을 숫자로 보여 줌"). 문장으로 늘어놓지 않는다.
- 문항마다 회사 분석(사업·전략·최근 소식)을 꼭 참고해야 좋은 답이 되는지 swot 에 true/false 로 적는다
  (지원 동기·입사 후 포부·회사·산업 이해를 묻는 문항은 true, 성격·협업·실패 경험처럼 내 이야기만 묻는 문항은 false).
- focus: 모든 문항(이미 정한 문항도)마다 이 문항에서 꼭 보여 줘야 할 것을 공고 직무에 맞춰 키워드 2~3개(각 10자 안)와
  한 줄(40자 안)로 적는다(예: keys ["고객 관점", "숫자로 성과"], line "고객이 원한 것을 먼저 묻고 바꾼 결과를 숫자로").
JSON 하나만 답해: {"assign": [{"no": 1, "exps": [{"id": "E3", "why": "25자 안 까닭"}], "why": "한 줄 이유", "swot": true}],
 "focus": [{"no": 1, "keys": ["..."], "line": "..."}]}
"""


def _answer_exps(conn, qid: int) -> list[int]:
    r = conn.execute("SELECT experience_ids_json FROM essay_answers WHERE essay_question_id = ? ORDER BY version DESC LIMIT 1",
                     (qid,)).fetchone()
    return [int(x) for x in json.loads(r[0] or "[]")] if r else []


def taken(conn, pid: int, qid: int) -> dict[int, int]:
    """이 문항에서 쓰지 않을 경험 id → 그 경험을 가진 문항 번호. AI 호출 없음.

    앞 번호 문항이 먼저다: 앞 문항의 답·나눈 경험, 뒤 문항의 나눈 경험을 비킨다(뒤 문항의 답은 이 문항에 비킨다)."""
    me = conn.execute("SELECT no FROM essay_questions WHERE id = ? AND posting_id = ?", (qid, pid)).fetchone()
    if me is None:
        return {}
    mine_pl = plan_for(conn, qid)
    mine = set(mine_pl["experience_ids"] if mine_pl else []) | set(_answer_exps(conn, qid))
    out: dict[int, int] = {}
    for o in conn.execute("SELECT id, no FROM essay_questions WHERE posting_id = ? AND id != ? ORDER BY no, id", (pid, qid)):
        pl = plan_for(conn, o["id"])
        ids = list(pl["experience_ids"]) if pl else []
        if (o["no"], o["id"]) < (me["no"], qid):
            ids += _answer_exps(conn, o["id"])
        else:
            ids = [i for i in ids if i not in mine]          # 뒤 문항은 이 문항이 이미 가진 경험을 비킨다
        for i in ids:
            out.setdefault(int(i), o["no"])
    return out


def plan(conn: sqlite3.Connection, pid: int, provider=None) -> dict[int, dict]:
    """문항 id → {experience_ids, reason}. 결과는 essay_plans 에 저장한다.

    답을 쓴 문항은 그 답의 경험으로 고정하고(앞 번호가 먼저, 앞에서 쓴 경험은 뒤에서 빠진다), 나머지 문항만 AI 1번으로
    고른다. AI 답에서도 한 경험은 한 문항에만 남긴다(앞 번호 먼저)."""
    p, card = _posting(conn, pid)
    qs = conn.execute("SELECT * FROM essay_questions WHERE posting_id = ? ORDER BY no, id", (pid,)).fetchall()
    exps = conn.execute("SELECT id, title, card_text FROM experiences WHERE status != 'removed' ORDER BY id").fetchall()
    if not qs:
        return {}
    if not exps:
        raise LLMError("경험 카드가 아직 없어요. 내 자료에서 경험 장부를 먼저 만들어 주세요.")
    valid = {e["id"] for e in exps}
    used: set[int] = set()
    fixed: dict[int, list[int]] = {}
    for q in qs:
        ids = [i for i in _answer_exps(conn, q["id"]) if i in valid and i not in used]
        if ids:
            fixed[q["id"]] = ids
            used |= set(ids)
    todo = [q for q in qs if q["id"] not in fixed]
    data = {}
    if todo:
        title = {e["id"]: e["title"] for e in exps}
        prompt = "\n".join([
            PLAN_INSTRUCTIONS, "공고:", _posting_block(p, card), "", "답할 문항:",
            *[f"{q['no']}. {q['text']}" + (f" ({q['char_limit']}자)" if q["char_limit"] else "") for q in todo],
            "", "이미 정한 문항(바꾸지 않음):",
            *([f"{q['no']}. {q['text']} → " + ", ".join(f"E{i} {title[i]}" for i in fixed[q['id']]) for q in qs if q["id"] in fixed]
              or ["(없음)"]),
            "", "경험 카드:", *[_card_line(e) for e in exps],
        ])
        provider = provider or pick_provider(conn, "essay")
        data = complete_json(conn, provider, "essay_plan", PLAN_VERSION, prompt)
    by_no = {q["no"]: q for q in todo}
    got: dict[int, tuple[list[int], dict, str]] = {}
    for a in (data.get("assign") or []) if isinstance(data, dict) else []:
        try:
            q = by_no.get(int(a.get("no")))
        except (TypeError, ValueError):
            continue
        if q is None or q["id"] in got:
            continue
        ids, whys = [], {}
        for x in a.get("exps") or []:
            ref, w = (x.get("id"), x.get("why")) if isinstance(x, dict) else (x, "")
            m = re.fullmatch(r"E?(\d+)", str(ref or "").strip())
            if m and int(m.group(1)) in valid and int(m.group(1)) not in ids:
                ids.append(int(m.group(1)))
                if str(w or "").strip():
                    whys[str(m.group(1))] = str(w).strip()[:40]
        got[q["id"]] = (ids, whys, str(a.get("why") or "").strip())
        if isinstance(a.get("swot"), bool):      # 회사 분석 참고: 동생이 직접 켜고 끈 문항은 그대로
            conn.execute("UPDATE essay_questions SET use_swot = ? WHERE id = ? AND use_swot IS NULL", (int(a["swot"]), q["id"]))
    by_all = {q["no"]: q for q in qs}
    for f in (data.get("focus") or []) if isinstance(data, dict) else []:     # 문항에서 꼭 보여 줄 것(모든 문항)
        try:
            q = by_all.get(int(f.get("no")))
        except (TypeError, ValueError, AttributeError):
            continue
        keys = [str(k).strip()[:16] for k in (f.get("keys") or []) if str(k).strip()][:3]
        line = str(f.get("line") or "").strip()[:60]
        if q is not None and (keys or line):
            conn.execute("UPDATE essay_questions SET focus_json = ? WHERE id = ?",
                         (json.dumps({"keys": keys, "line": line}, ensure_ascii=False), q["id"]))
    old = {r["essay_question_id"]: json.loads(r["exp_reasons_json"] or "{}")
           for r in conn.execute("SELECT essay_question_id, exp_reasons_json FROM essay_plans")}
    out = {}
    for q in qs:                                  # 앞 번호부터: 한 경험은 한 문항에만
        if q["id"] in fixed:
            ids, whys, why = fixed[q["id"]], {k: v for k, v in old.get(q["id"], {}).items() if int(k) in fixed[q["id"]]}, "이미 쓴 답의 경험"
        elif q["id"] in got:
            ids, whys, why = got[q["id"]]
            ids = [i for i in ids if i not in used]
            used |= set(ids)
            whys = {k: v for k, v in whys.items() if int(k) in ids}
        else:
            continue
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
B. plan: 「쓸 경험」은 지원자가 이 문항에 쓰기로 고른 경험이라 하나도 빠짐없이 글에 들어가야 한다(plan 에도 모두 적는다).
   point 를 가장 잘 증명하는 1~2개를 중심 장면으로 깊게 쓰고, 3개 이상이면 나머지도 point 를 받쳐 주는 문장으로 꼭 한 번은 잇는다.
   「동생 답」이 한 경험에만 몰려 있어도 다른 쓸 경험을 빼지 않는다.
   고른 경험마다 장면 하나를 정한다: 무슨 문제가 있었고, 내가 무엇을 판단했고(왜), 무엇을 했고, 무엇이 바뀌었나.
C. 고르지 않은 사실은 버린다. 카드에 있다고 다 쓰지 않는다. 담당 업무 목록, 기술 이름 나열, 기간·소속·인원 같은
   이력서 정보는 장면을 이해하는 데 필요한 만큼만 한 번 짧게 쓴다(이력서에 이미 있는 정보다).

글 쓰기 규칙
1. 아래 「쓸 경험」「동생 답」「공고」「회사 분석」에 있는 사실만 쓴다. 숫자·성과·역할·기간을 지어내거나 부풀리지 않는다.
2. 문장마다 근거를 src 에 적는다. 경험 카드 칸은 E번호.칸(E3.action, E3.metrics, E3.result 등), 동생 답은 A번호, 공고 내용은 P, 회사 분석은 C, 기업 분석은 R.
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
11. 「지금 글」이 있으면 새로 쓰지 말고 그 글을 바탕으로 고쳐 쓴다. 지금 글의 point·구성·문단·장면·표현은 살리고,
   ［빈 자리 N］는 「동생 답」으로 채우고(모름이면 그 내용 없이 문장을 다듬는다), 근거 없는 꾸밈말·나열만 고친다.
   지금 글에 있는 사실은 지원자가 쓴 것이라 근거로 써도 된다(src 에 "T"). 지금 글에 없는 쓸 경험은 받쳐 주는 문장으로 더한다.
12. 「지원자 피드백」이 있으면 가장 먼저 지킨다. 피드백이 달린 구절은 그 말대로 고치고(빼라면 빼고, 바꾸라면 바꾸고),
   피드백이 없는 문장은 되도록 그대로 둔다. 피드백에 지원자가 적은 사실은 근거로 써도 된다(src 에 F번호).
JSON 하나만 답해:
{"point": "이 문항에 대한 내 답 한 문장", "plan": [{"exp": "E3", "scene": "쓸 장면 한 줄"}],
 "title": "", "sentences": [{"text": "문장", "src": ["E3.action"], "br": false}],
 "gaps": [{"slot": "G1", "exp": "E3 또는 null", "field": "metrics|result|role|action|situation|period|why|evidence|other",
           "ask": "동생에게 물을 질문", "why": "이 답이 왜 필요한지 한 줄"}]}
"""


def _draft_prompt(conn, p, card, q, exp_ids: list[int], notes: list[dict], missed: list[str] | None = None,
                  current: str = "", feedback: list[dict] | None = None, removed: list | None = None) -> str:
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
        DRAFT_INSTRUCTIONS, *rules.writer_block(rules.get_rules(conn, p["id"])), "", "공고 (P):", _posting_block(p, card), *_swot(conn, p, q), "",
        *_stories(conn, p, q),
        f"문항: {q['text']}", f"글자 수: {lim}", "", "쓸 경험:", *(exp_lines or ["(없음)"]), "",
        "동생 답:", *(note_lines or ["(없음)"]),
        *(["", "지금 글 (T, 이 글을 바탕으로 고쳐 써):", current[:MAX_CURRENT]] if current else []),
        *(["", "뺄 경험 (지원자가 체크를 풀었어. 지금 글에 이 경험 이야기가 있으면 그 문장·문단을 모두 빼고, 남은 쓸 경험으로 채워):",
               *[f"- {e['title']}" + (f" / {(e['card_text'] or '')[:120]}" if e["card_text"] else "") for e in removed]]
          if removed and current else []),
        *(["", "지원자 피드백 (꼭 반영):", *[f"F{f['id']} 「{f['quote'][:300]}」 → {f['note'][:300]}" for f in feedback]]
          if feedback else []),
        *(["", f"앞서 쓴 초안에서 쓸 경험 {', '.join(missed)} 이(가) 빠졌어. 이 경험도 장면이나 받쳐 주는 문장으로 꼭 넣어 다시 써."]
          if missed else []),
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
    # 다른 문항에 이미 쓴 경험은 빼고 쓴다(앞 번호 문항이 먼저). 빼고 남은 게 없으면 AI가 나눈 경험으로
    tk = taken(conn, pid, qid)
    dropped = [(i, tk[i]) for i in picked if i in tk]
    picked = [i for i in picked if i not in tk]
    if picked:
        exp_ids = picked
    else:
        pl = plan_for(conn, qid)
        if pl is None or not [i for i in pl["experience_ids"] if i not in tk]:
            plan(conn, pid, provider)
            pl = plan_for(conn, qid) or {"experience_ids": [], "reason": ""}
        tk = taken(conn, pid, qid)
        exp_ids = [i for i in pl["experience_ids"] if i not in tk]
    from app.services import storyref
    if q["use_stories"] != 0 and p["company"]:   # 끄지 않았으면 아직 안 읽은 같은 회사 수기부터 정리(수기마다 AI 1번, 한 번만)
        for sid in storyref.unparsed(conn, p["company"])[:3]:
            try:
                storyref.parse(conn, sid, provider)
            except LLMError:
                break
    notes = _notes(conn, qid)
    vs = essays.versions(conn, qid)
    current = (vs[0]["text"] or "").strip() if vs else ""      # 다시 쓰기는 지금 글을 바탕으로
    last = (vs[0]["notes"] or {}) if vs else {}
    feedback = open_feedback(conn, qid) if current else []
    # 체크를 푼 경험: 지금 글(또는 그 바탕이 된 초안)에 쓰였는데 이번 쓸 경험에 없는 것.
    # 체크를 풀고 「저장」부터 누르면 최신 버전엔 그 경험이 없으니, 앞 버전들에 쓰였고 지금 글에 그 이야기가 남은 것도 본다
    latest = set(vs[0]["experience_ids"] if vs else []) | set(last.get("experience_ids") or [])
    before = set(latest)
    for v in vs[1:]:
        before |= set(v["experience_ids"] or []) | set((v["notes"] or {}).get("experience_ids") or [])
    removed = [dict(r) for r in conn.execute(
        f"SELECT id, title, card_text FROM experiences WHERE id IN ({','.join('?' * len(before))})", tuple(before))
        if r["id"] not in exp_ids] if before and current else []
    removed = [e for e in removed if e["id"] in latest or _lingering(conn, {"sentences": [{"text": current}]}, [e], exp_ids)]
    if vs and vs[0]["source"] == "ai" and not last.get("fit") and not feedback and not removed:
        current = last.get("base", "")      # 방금 AI 가 쓴 글 그대로면 그 초안의 바탕으로(누를 때마다 글이 떠돌지 않게, 같은 입력은 캐시)
    data = complete_json(conn, provider, "essay_draft", DRAFT_VERSION, _draft_prompt(conn, p, card, q, exp_ids, notes, current=current, feedback=feedback, removed=removed))
    if not isinstance(data, dict):
        raise LLMError("AI 답을 읽지 못했어요. 잠시 뒤 다시 시도해 주세요.")
    missed = _missed(data, exp_ids)
    if missed:      # 쓸 경험이 빠진 초안이면 그 경험을 짚어 한 번만 다시
        again = complete_json(conn, provider, "essay_draft", DRAFT_VERSION,
                              _draft_prompt(conn, p, card, q, exp_ids, notes, [f"E{i}" for i in missed], current, feedback, removed))
        if isinstance(again, dict) and again.get("sentences") and len(_missed(again, exp_ids)) < len(missed):
            data = again
        missed = _missed(data, exp_ids)
    if removed and (left := _lingering(conn, data, removed, exp_ids)):   # 뺄 경험 이야기가 남았으면 한 번만 다시
        again = complete_json(conn, provider, "essay_draft", DRAFT_VERSION,
                              _draft_prompt(conn, p, card, q, exp_ids, notes, [f"E{i}" for i in missed], current, feedback, removed)
                              + f"\n\n앞서 쓴 글에 뺄 경험 이야기({', '.join(left)})가 남았어. 그 문장을 빼고 다시 써.")
        if isinstance(again, dict) and again.get("sentences") and len(_lingering(conn, again, removed, exp_ids)) < len(left):
            data = again
            missed = _missed(data, exp_ids)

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
    for n in storyref.copied(conn, [x["text"] for x in sentences]):   # 수기 문장을 옮긴 것은 앱이 짚는다
        sentences[n]["flags"].append("합격 수기와 비슷함")
    body = "\n\n".join(" ".join(pa) for pa in paras if pa).strip()
    title = " ".join(essays.plain(str(data.get("title") or "")).split())
    if body and title:
        body = f"{title}\n{body}"
    if not body:
        raise LLMError("AI가 초안을 쓰지 못했어요. 잠시 뒤 다시 시도해 주세요.")
    notes_json = {"title": title, "point": str(data.get("point") or "").strip()[:200], "sentences": sentences, "gaps": list(gap_ids.values()), "experience_ids": exp_ids,
                  "notes": [n["id"] for n in notes], "base": current,
                  "model": f"{provider.name}:{provider.model}"}
    notes_json["feedback"] = [f["id"] for f in feedback]
    ver, new = essays.save(conn, pid, qid, body, exp_ids, source="ai", notes=notes_json)
    if feedback:      # 반영한 피드백은 접는다(기록은 남김)
        conn.executemany("UPDATE essay_feedback SET status = 'used', used_version = ? WHERE id = ?", [(ver, f["id"]) for f in feedback])
        conn.commit()
    names = {r[0]: r[1] for r in conn.execute("SELECT id, title FROM experiences")}
    return {"version": ver, "new": new, "gaps": len(gap_ids),
            "flagged": sum(1 for s in sentences if s["flags"]),
            "dropped": [{"title": names.get(i, f"경험 {i}"), "no": no} for i, no in dropped],
            "missed": [names.get(i, f"경험 {i}") for i in missed], "feedback": len(feedback)}


def open_feedback(conn, qid: int) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM essay_feedback WHERE essay_question_id = ? AND status = 'open' ORDER BY id", (qid,))]


def add_feedback(conn, qid: int, quote: str, note: str) -> int:
    """답에서 고른 구절과 피드백. 같은 구절에 다시 달면 피드백을 바꾼다."""
    quote, note = " ".join((quote or "").split())[:500], (note or "").strip()[:500]
    if not quote or not note:
        raise ValueError("고칠 구절과 피드백을 적어 주세요.")
    row = conn.execute("SELECT id FROM essay_feedback WHERE essay_question_id = ? AND quote = ? AND status = 'open'",
                       (qid, quote)).fetchone()
    if row:
        conn.execute("UPDATE essay_feedback SET note = ? WHERE id = ?", (note, row[0]))
        fid = row[0]
    else:
        fid = conn.execute("INSERT INTO essay_feedback(essay_question_id, quote, note) VALUES (?, ?, ?)", (qid, quote, note)).lastrowid
    conn.commit()
    return fid


def _lingering(conn, data: dict, removed: list[dict], exp_ids: list[int]) -> list[str]:
    """뺄 경험의 제목 낱말 중 남은 쓸 경험엔 없는 낱말이 글에 남았으면 그 낱말들."""
    text = " ".join(str(x.get("text") or "") for x in data.get("sentences") or [] if isinstance(x, dict))
    kept = " ".join(f"{r[0]} {r[1] or ''}" for r in conn.execute(
        f"SELECT title, card_text FROM experiences WHERE id IN ({','.join('?' * len(exp_ids))})", tuple(exp_ids))) if exp_ids else ""
    out = []
    for e in removed:
        for w in re.findall(r"[A-Za-z]{3,}|[가-힣]{3,}", e["title"] or ""):
            if w not in kept and w in text and w not in out:
                out.append(w)
    return out


def _missed(data: dict, exp_ids: list[int]) -> list[int]:
    """글의 근거(src)에 한 번도 안 나온 쓸 경험."""
    used = set()
    for s in data.get("sentences") or []:
        if isinstance(s, dict):
            for x in s.get("src") or []:
                m = re.match(r"\s*E(\d+)", str(x))
                if m:
                    used.add(int(m.group(1)))
    return [i for i in exp_ids if i not in used]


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


def _used_notes(conn, qid: int) -> set[int]:
    last = conn.execute("SELECT notes_json FROM essay_answers WHERE essay_question_id = ? AND source = 'ai' "
                        "ORDER BY version DESC LIMIT 1", (qid,)).fetchone()
    return set(json.loads(last["notes_json"] or "{}").get("notes", [])) if last else set()


def gaps_split(conn, qid: int, gaps: list[dict], version: int) -> tuple[list[dict], list[dict]]:
    """「초안에 필요한 답」에 보일 것 / 접어 둘 것. 답했거나 「몰라요」 한 질문은 그 답이 들어간 AI 초안이 나왔거나
    그 뒤로 자소서 버전이 바뀌면 접는다(질문이 끝없이 쌓이지 않게). 답은 지워지지 않고 다음 초안에 계속 쓰인다."""
    used = _used_notes(conn, qid)
    show, done = [], []
    for g in gaps:
        old = g["status"] != "open" and (g["id"] in used or (g.get("done_version") or 0) < version)
        (done if old else show).append(g)
    return show, done


def gap_status(conn, qid: int) -> dict:
    """빈 자리 질문 상태. answered_since: 마지막 AI 초안 뒤에 새로 답한 질문 수(다시 쓸 이유)."""
    rows = conn.execute("SELECT id, status FROM essay_gaps WHERE essay_question_id = ?", (qid,)).fetchall()
    used = _used_notes(conn, qid)
    return {"open": sum(r["status"] == "open" for r in rows), "total": len(rows),
            "answered_since": sum(1 for r in rows if r["status"] != "open" and r["id"] not in used)}
