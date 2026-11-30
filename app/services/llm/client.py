"""AI 호출 한 곳: 캐시 → 호출 → 기록.

- 같은 입력이면 다시 부르지 않는다(llm_cache). 키 = 공급자 + 모델 + 프롬프트 버전 + 프롬프트 전문.
- 호출마다 llm_calls 에 용도·토큰을 남긴다(구독 사용량 화면용).
- 답에서 JSON 을 꺼낸다. 깨진 JSON 이면 한 번 더 부탁한다.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3

from app.db.settings import get_setting
from app.services.llm.providers import PROVIDERS, LLMError, Provider, Reply


def cache_key(provider: Provider, version: str, prompt: str) -> str:
    h = hashlib.sha256()
    for part in (provider.name, provider.model, version, prompt):
        h.update(part.encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


def pick_provider(conn: sqlite3.Connection, purpose: str) -> Provider:
    """설정에서 고른 공급자, 없으면 연결된 것 중 Claude → Gemini → ChatGPT 순서."""
    chosen = get_setting(conn, f"llm.{purpose}") or get_setting(conn, "llm.default")
    order = [chosen] if chosen else ["claude", "gemini", "gpt"]
    reasons = []
    for name in order:
        cls = PROVIDERS.get(name)
        if cls is None:
            continue
        p = cls(get_setting(conn, f"llm.model.{name}", "") or "")
        ok, why = p.available()
        if ok:
            return p
        reasons.append(why)
    raise LLMError(" ".join(r for r in reasons if r) or "연결된 AI가 없어요. 설정에서 Claude·Gemini·ChatGPT 중 하나를 연결해 주세요.")


_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)


def extract_json(text: str):
    """답에서 JSON 을 꺼낸다. 코드 블록 안이든 앞뒤에 말이 붙었든."""
    m = _FENCE_RE.search(text)
    candidates = [m.group(1)] if m else []
    candidates.append(text)
    for c in candidates:
        c = c.strip()
        for opener, closer in (("{", "}"), ("[", "]")):
            i, j = c.find(opener), c.rfind(closer)
            if i != -1 and j > i:
                try:
                    return json.loads(c[i:j + 1])
                except json.JSONDecodeError:
                    continue
    raise ValueError("JSON 없음")


def complete_json(conn: sqlite3.Connection, provider: Provider, purpose: str, version: str, prompt: str):
    """JSON 답을 돌려준다. 캐시에 있으면 AI 를 부르지 않는다."""
    from app.services.llm import usage
    key = cache_key(provider, version, prompt)
    row = conn.execute("SELECT response_json FROM llm_cache WHERE cache_key = ?", (key,)).fetchone() if usage.reuse(conn) else None
    if row:
        return json.loads(row[0])
    usage.check(conn)
    if conn.in_transaction:   # AI 를 기다리는 몇 분 동안 쓰기 잠금을 쥐면 다른 화면이 「database is locked」로 죽는다
        conn.commit()
    reply = provider.run(prompt)
    _record(conn, purpose, provider, reply, key)
    try:
        data = extract_json(reply.text)
    except ValueError:
        reply = provider.run(prompt + "\n\n앞의 답이 JSON 형식이 아니었어요. 설명 없이 JSON 하나만 다시 보내 주세요.")
        _record(conn, purpose, provider, reply, key)
        try:
            data = extract_json(reply.text)
        except ValueError as e:
            raise LLMError("AI 답을 읽지 못했어요. 잠시 뒤 다시 시도해 주세요.") from e
    conn.execute(
        "INSERT OR REPLACE INTO llm_cache(cache_key, response_json) VALUES (?, ?)",
        (key, json.dumps(data, ensure_ascii=False)),
    )
    conn.commit()
    return data


def _record(conn, purpose: str, provider: Provider, reply: Reply, key: str) -> None:
    conn.execute(
        "INSERT INTO llm_calls(purpose, provider, model, input_tokens, output_tokens, cached_tokens, cache_key)"
        " VALUES (?,?,?,?,?,?,?)",
        (purpose, provider.name, provider.model, reply.input_tokens, reply.output_tokens, reply.cached_tokens, key),
    )
    conn.commit()   # 다시 묻는 AI 호출 동안 쓰기 잠금을 쥐고 있지 않게
