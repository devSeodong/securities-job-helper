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


# 칸 이름 짝 맞추기·보기 고르기·요약·공고 요건 뽑기처럼 답이 정해진 쉬운 일은 가벼운 모델로 돌려 구독 한도를 아낀다.
# 장부 정리·자소서 초안·검토·심사처럼 판단이 필요한 일은 기본(큰) 모델 그대로.
LIGHT_PURPOSES = {"forms", "digest", "posting", "memo"}
# CLI 가 받는 모델 별칭. ChatGPT(Codex)는 구독 로그인에서 쓸 수 있는 작은 모델 이름이 자주 바뀌어 기본값을 두지 않는다
# (설정 llm.light.gpt 로 넣을 수 있음). 가벼운 모델이 답하지 못하면 기본 모델로 한 번 더 부른다.
LIGHT_MODELS = {"claude": "haiku", "gemini": "flash"}


def light_on(conn: sqlite3.Connection) -> bool:
    from app.services.llm import usage
    return bool(usage.setting(conn, "llm.light"))


def pick_provider(conn: sqlite3.Connection, purpose: str) -> Provider:
    """설정에서 고른 공급자, 없으면 연결된 것 중 Claude → Gemini → ChatGPT 순서.
    쉬운 일(LIGHT_PURPOSES)은 그 공급자의 가벼운 모델로, 실패하면 기본 모델로 돌아간다(`heavy`)."""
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
            light = get_setting(conn, f"llm.light.{name}", LIGHT_MODELS.get(name, "")) if purpose in LIGHT_PURPOSES and light_on(conn) else ""
            if light and light != getattr(p, "_model_flag", ""):
                lp = cls(light)
                lp.heavy = p
                return lp
            return p
        reasons.append(why)
    raise LLMError(" ".join(r for r in reasons if r) or "연결된 AI가 없어요. 설정에서 Claude·Gemini·ChatGPT 중 하나를 연결해 주세요.")


def web_provider(conn: sqlite3.Connection) -> Provider:
    """심층 웹 서치: 웹을 직접 찾아 읽을 수 있는 공급자. 설정(llm.web)이 없으면 ChatGPT → Gemini → Claude 순서.
    가벼운 모델은 쓰지 않는다(여러 번 찾아 읽고 정리하는 일)."""
    chosen = get_setting(conn, "llm.web")
    reasons = []
    for name in ([chosen] if chosen else ["gpt", "gemini", "claude"]):
        cls = PROVIDERS.get(name)
        if cls is None:
            continue
        p = cls(get_setting(conn, f"llm.model.{name}", "") or "")
        ok, why = p.available()
        if ok:
            p.web = True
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
    provider, reply = _run(provider, prompt)
    _record(conn, purpose, provider, reply, key)
    try:
        data = extract_json(reply.text)
    except ValueError:
        provider, reply = _run(provider, prompt + "\n\n앞의 답이 JSON 형식이 아니었어요. 설명 없이 JSON 하나만 다시 보내 주세요.")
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


def complete_json_many(conn: sqlite3.Connection, provider: Provider, purpose: str, version: str, prompts: list[str],
                       workers: int = 4) -> list:
    """여러 프롬프트를 동시에(많아야 workers 개) 부른다. 답은 프롬프트 순서대로: JSON 이나, 실패한 것은 그 LLMError.
    캐시·기록·JSON 다시 부탁은 complete_json 과 같고, DB 는 이 스레드에서만 만진다(AI 를 기다리는 동안 잠금 없음)."""
    from concurrent.futures import ThreadPoolExecutor
    from app.services.llm import usage
    out: list = [None] * len(prompts)
    keys = [cache_key(provider, version, p) for p in prompts]
    todo = []
    for i, key in enumerate(keys):
        row = conn.execute("SELECT response_json FROM llm_cache WHERE cache_key = ?", (key,)).fetchone() if usage.reuse(conn) else None
        if row:
            out[i] = json.loads(row[0])
        else:
            todo.append(i)
    if not todo:
        return out
    try:
        usage.check(conn, len(todo))
    except LLMError as e:
        for i in todo:
            out[i] = e
        return out
    if conn.in_transaction:
        conn.commit()

    def call(i: int):
        try:
            return _run(provider, prompts[i])
        except LLMError as e:
            return e

    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(todo)))) as pool:
        replies = list(pool.map(call, todo))
    for i, got in zip(todo, replies):
        if isinstance(got, LLMError):
            out[i] = got
            continue
        used, reply = got
        _record(conn, purpose, used, reply, keys[i])
        try:
            data = extract_json(reply.text)
        except ValueError:
            try:   # 깨진 JSON 은 그 하나만 다시 부탁한다
                used, reply = _run(provider, prompts[i] + "\n\n앞의 답이 JSON 형식이 아니었어요. 설명 없이 JSON 하나만 다시 보내 주세요.")
                _record(conn, purpose, used, reply, keys[i])
                data = extract_json(reply.text)
            except (ValueError, LLMError) as e:
                out[i] = e if isinstance(e, LLMError) else LLMError("AI 답을 읽지 못했어요. 잠시 뒤 다시 시도해 주세요.")
                continue
        conn.execute("INSERT OR REPLACE INTO llm_cache(cache_key, response_json) VALUES (?, ?)",
                     (keys[i], json.dumps(data, ensure_ascii=False)))
        conn.commit()
        out[i] = data
    return out


def _run(provider: Provider, prompt: str) -> tuple[Provider, Reply]:
    """가벼운 모델이 답하지 못하면(그 CLI·요금제에 없는 모델 등) 기본 모델로 한 번 더."""
    try:
        return provider, provider.run(prompt)
    except LLMError:
        heavy = getattr(provider, "heavy", None)
        if heavy is None:
            raise
        return heavy, heavy.run(prompt)


def _record(conn, purpose: str, provider: Provider, reply: Reply, key: str) -> None:
    conn.execute(
        "INSERT INTO llm_calls(purpose, provider, model, input_tokens, output_tokens, cached_tokens, cache_key)"
        " VALUES (?,?,?,?,?,?,?)",
        (purpose, provider.name, provider.model, reply.input_tokens, reply.output_tokens, reply.cached_tokens, key),
    )
    conn.commit()   # 다시 묻는 AI 호출 동안 쓰기 잠금을 쥐고 있지 않게
