"""F-10 글자 수 맞추기: 글자 수 제한을 넘은 답을 AI 1번으로 줄여 새 버전으로 저장한다.

사실·숫자·소제목·문단은 그대로 두고 줄이기만 한다. 동생 규칙(rules.writer_block)을 지킨다.
같은 글·같은 제한이면 llm_cache 로 다시 부르지 않는다. 프롬프트를 바꾸면 VERSION 을 올린다.
"""

from __future__ import annotations

import json
import sqlite3

from app.services.llm.client import LLMError, complete_json, pick_provider
from app.services.postings import essays, rules

VERSION = "essay-fit-v1"


def prompt(text: str, limit: int, question: str, rule_lines: list[str]) -> str:
    target = int(limit * 0.97)
    return "\n".join([
        "너는 자기소개서를 글자 수에 맞게 줄이는 편집자야.",
        f"아래 답은 공백 포함 {len(text)}자인데 제한이 {limit}자야. {target}~{limit}자(공백·줄바꿈 포함)로 줄여.",
        "- 새 사실·숫자·표현을 더하지 않는다. 겹치는 말, 꾸밈말, 덜 중요한 설명부터 뺀다.",
        "- 숫자·성과·고유명사는 되도록 남긴다. 소제목과 문단 나눔은 그대로 둔다.",
        "- 「［빈 자리 N］」은 그대로 둔다. 마크다운 기호(**, -, #)는 쓰지 않는다.",
        *rules.writer_block(rule_lines),
        "", f"문항: {question}", "", "답:", text, "",
        'JSON 하나만 답해: {"text": "줄인 답 전체(문단은 \\n\\n, 소제목 뒤는 \\n)"}',
    ])


def fit(conn: sqlite3.Connection, pid: int, qid: int, provider=None) -> dict:
    q = conn.execute("SELECT * FROM essay_questions WHERE id = ? AND posting_id = ?", (qid, pid)).fetchone()
    cur = conn.execute("SELECT * FROM essay_answers WHERE essay_question_id = ? ORDER BY version DESC LIMIT 1", (qid,)).fetchone()
    if q is None or cur is None:
        raise KeyError(qid)
    limit = q["char_limit"]
    if not limit or len(cur["text"]) <= limit:
        return {"new": False, "before": len(cur["text"]), "after": len(cur["text"]), "limit": limit}
    provider = provider or pick_provider(conn, "essay")
    data = complete_json(conn, provider, "essay_fit", VERSION,
                         prompt(cur["text"], limit, q["text"], rules.get_rules(conn, pid)))
    lines = [essays.plain(ln) for ln in str((data or {}).get("text") or "").replace("\r\n", "\n").split("\n")] \
        if isinstance(data, dict) else []
    text = "\n".join(lines).strip()
    if not text or len(text) >= len(cur["text"]):
        raise LLMError("AI가 글을 줄이지 못했어요. 잠시 뒤 다시 시도해 주세요.")
    ver, new = essays.save(conn, pid, qid, text, json.loads(cur["experience_ids_json"] or "[]"), source="ai",
                           notes={"fit": {"from": len(cur["text"]), "limit": limit}})
    return {"new": new, "version": ver, "before": len(cur["text"]), "after": len(text), "limit": limit}
