"""F-10 글자 수 맞추기: 글자 수 제한을 넘은 답을 AI 로 줄여 새 버전으로 저장한다(덜 줄면 한 번 더, 많아야 2번).

답 전체를 다시 쓰게 하면 긴 글을 통째로 받아야 해서 1분 넘게 걸린다. 문장마다 번호를 붙여 줄일 문장만 받는다.

사실·숫자·소제목·문단은 그대로 두고 줄이기만 한다. 동생 규칙(rules.writer_block)을 지킨다.
같은 글·같은 제한이면 llm_cache 로 다시 부르지 않는다. 프롬프트를 바꾸면 VERSION 을 올린다.
"""

from __future__ import annotations

import json
import re
import sqlite3

from app.services.llm.client import LLMError, complete_json, pick_provider
from app.services.postings import essays, rules

VERSION = "essay-fit-v2"   # v2: 답 전체를 다시 쓰지 않고 줄일 문장만 받는다(출력이 짧아 빠름)
ROUNDS = 2                 # 한 번에 덜 줄었으면 한 번 더

_SENT = re.compile(r"(?<=[.!?。])\s+")


def split(text: str) -> list[list[str]]:
    """줄마다 문장 목록. 줄바꿈(문단·소제목)은 그대로 두고 문장만 번호를 붙여 고친다."""
    return [[x for x in _SENT.split(line) if x] if line.strip() else [] for line in text.replace("\r\n", "\n").split("\n")]


def join(lines: list[list[str]]) -> str:
    return "\n".join(" ".join(x for x in sents if x) for sents in lines).strip()


def numbered(lines: list[list[str]]) -> tuple[str, dict[int, tuple[int, int]]]:
    where, out, n = {}, [], 0
    for li, sents in enumerate(lines):
        row = []
        for si, x in enumerate(sents):
            n += 1
            where[n] = (li, si)
            row.append(f"[{n}] {x}")
        out.append(" ".join(row))
    return "\n".join(out), where


def prompt(text: str, limit: int, question: str, rule_lines: list[str]) -> str:
    target = int(limit * 0.97)
    body, _ = numbered(split(text))
    return "\n".join([
        "너는 자기소개서를 글자 수에 맞게 줄이는 편집자야.",
        f"아래 답은 공백 포함 {len(text)}자인데 제한이 {limit}자야. {target}~{limit}자가 되게 {len(text) - target}자 넘게 줄여.",
        "답 전체를 다시 쓰지 말고, 줄이거나 뺄 문장만 번호로 알려 줘. 나머지 문장은 그대로 남는다.",
        "- 새 사실·숫자·표현을 더하지 않는다. 겹치는 말, 꾸밈말, 덜 중요한 설명이 든 문장부터 줄이거나 뺀다.",
        "- 숫자·성과·고유명사는 되도록 남긴다. 소제목 줄은 고치지 않는다.",
        "- 「［빈 자리 N］」은 그대로 둔다. 마크다운 기호(**, -, #)는 쓰지 않는다.",
        *rules.writer_block(rule_lines),
        "", f"문항: {question}", "", "답(문장마다 [번호]):", body, "",
        'JSON 하나만 답해: {"edits": [{"no": 3, "to": "줄인 문장(통째로 빼려면 \"\")"}]}',
    ])


def apply(text: str, edits) -> str:
    lines = split(text)
    _, where = numbered(lines)
    for e in edits if isinstance(edits, list) else []:
        if not isinstance(e, dict):
            continue
        try:
            li, si = where[int(e.get("no"))]
        except (KeyError, TypeError, ValueError):
            continue
        lines[li][si] = essays.plain(str(e.get("to") or "")).strip()
    return join(lines)


def fit(conn: sqlite3.Connection, pid: int, qid: int, provider=None) -> dict:
    q = conn.execute("SELECT * FROM essay_questions WHERE id = ? AND posting_id = ?", (qid, pid)).fetchone()
    cur = conn.execute("SELECT * FROM essay_answers WHERE essay_question_id = ? ORDER BY version DESC LIMIT 1", (qid,)).fetchone()
    if q is None or cur is None:
        raise KeyError(qid)
    limit = q["char_limit"]
    if not limit or len(cur["text"]) <= limit:
        return {"new": False, "before": len(cur["text"]), "after": len(cur["text"]), "limit": limit}
    provider = provider or pick_provider(conn, "essay")
    text = cur["text"]
    for _ in range(ROUNDS):
        data = complete_json(conn, provider, "essay_fit", VERSION, prompt(text, limit, q["text"], rules.get_rules(conn, pid)))
        text = apply(text, (data or {}).get("edits") if isinstance(data, dict) else None)
        if len(text) <= limit:
            break
    if not text or len(text) >= len(cur["text"]):
        raise LLMError("AI가 글을 줄이지 못했어요. 잠시 뒤 다시 시도해 주세요.")
    ver, new = essays.save(conn, pid, qid, text, json.loads(cur["experience_ids_json"] or "[]"), source="ai",
                           notes={"fit": {"from": len(cur["text"]), "limit": limit}})
    return {"new": new, "version": ver, "before": len(cur["text"]), "after": len(text), "limit": limit}
