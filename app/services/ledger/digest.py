"""경험 상세 「한눈에」 (T-01 경험 상세).

경험 카드 칸은 자료마다 덧붙여져서 길고 겹친다. 카드 여러 개를 모아 AI 1번으로
상황·역할·한 일·결과를 짧은 항목으로, 숫자는 전후 비교로 뽑는다. 카드 글(가린 글)만 보내고,
카드에 없는 사실은 만들지 않게 한다. 프롬프트를 바꾸면 VERSION 을 올린다.
AI 요약이 없으면 화면은 카드 칸을 줄 단위로 나눠 보여 준다(fallback).
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3

from app.services.clock import local
from app.services.llm.client import complete_json_many, pick_provider

VERSION = "digest-v1"
PER_CALL = 8          # AI 한 번에 보낼 카드 수
MAX_CARD = 3000       # 카드 하나에서 보내는 글자 수
FIELD_KEYS = ["situation", "role", "action", "result", "metrics"]
LABELS = {"situation": "상황", "role": "내 역할", "action": "한 일", "result": "결과"}


def card_text(row) -> str:
    parts = [f"제목: {row['title']}"]
    if row["period"]:
        parts.append(f"기간: {row['period']}")
    for k, name in (("situation", "상황"), ("role", "역할"), ("action", "한 일"), ("result", "결과"),
                    ("metrics", "숫자"), ("extra", "보충")):
        v = row[k] if k in row.keys() else None
        if v:
            parts.append(f"{name}: {v}")
    return "\n".join(parts)[:MAX_CARD]


def card_hash(row) -> str:
    return hashlib.sha256(card_text(row).encode()).hexdigest()[:16]


def build_prompt(cards: list[tuple[int, str]]) -> str:
    body = "\n\n".join(f"[E{i}]\n{t}" for i, t in cards)
    return f"""너는 취업 준비생의 경험 카드를 한눈에 보이게 정리하는 편집자야.
카드마다 같은 내용이 여러 번 다르게 적혀 있을 수 있어. 겹치는 건 하나로 합쳐.
카드에 적힌 사실만 써. 없는 숫자·성과·역할을 만들지 마. 문장 대신 짧은 명사형 구절로.
- one_line: 이 경험을 한 줄로(30자 안)
- situation: 배경·문제 1~3개, role: 내 역할 1~2개, action: 한 일 2~5개, result: 결과 1~3개 (항목마다 35자 안)
- numbers: 숫자로 된 성과만. 전후 비교면 {{"label": "검사 시간", "before": "17초", "after": "7.5초"}},
  하나면 {{"label": "정확도", "value": "99%"}}. 회사·팀 성과를 본인 성과처럼 쓰지 마. 없으면 [].
- skills: 쓴 기술·역량 키워드 최대 6개
모든 E번호를 답해. 답은 JSON 하나만:
{{"E3": {{"one_line": "", "situation": [], "role": [], "action": [], "result": [], "numbers": [], "skills": []}}}}

경험 카드
{body}"""


def _clean_list(v, n: int, size: int = 60) -> list[str]:
    if not isinstance(v, list):
        return []
    out = []
    for x in v:
        if isinstance(x, str) and x.strip() and x.strip() not in out:
            out.append(x.strip()[:size])
    return out[:n]


def _clean(d) -> dict | None:
    if not isinstance(d, dict):
        return None
    nums = []
    for x in d.get("numbers") or []:
        if isinstance(x, dict) and x.get("label") and (x.get("value") or (x.get("before") and x.get("after"))):
            nums.append({k: str(x[k])[:30] for k in ("label", "value", "before", "after") if x.get(k)})
    return {
        "one_line": str(d.get("one_line") or "")[:60],
        "situation": _clean_list(d.get("situation"), 3),
        "role": _clean_list(d.get("role"), 2),
        "action": _clean_list(d.get("action"), 5),
        "result": _clean_list(d.get("result"), 3),
        "numbers": nums[:6],
        "skills": _clean_list(d.get("skills"), 6, 20),
    }


def stale_ids(conn: sqlite3.Connection, ids: list[int] | None = None) -> list[int]:
    saved = dict(conn.execute("SELECT experience_id, card_hash FROM experience_digests").fetchall())
    rows = conn.execute("SELECT * FROM experiences WHERE status != 'removed' ORDER BY id").fetchall()
    return [r["id"] for r in rows if (ids is None or r["id"] in ids) and saved.get(r["id"]) != card_hash(r)]


def make(conn: sqlite3.Connection, ids: list[int] | None = None, provider=None) -> int:
    """요약이 없거나 카드가 바뀐 경험만 PER_CALL 개씩 AI 에 보낸다. 만든 개수를 돌려준다."""
    todo = stale_ids(conn, ids)
    if not todo:
        return 0
    provider = provider or pick_provider(conn, "digest")
    rows = {r["id"]: r for r in conn.execute(
        f"SELECT * FROM experiences WHERE id IN ({','.join('?' * len(todo))})", todo)}
    n = 0
    chunks = [[(eid, card_text(rows[eid])) for eid in todo[i:i + PER_CALL]] for i in range(0, len(todo), PER_CALL)]
    # 묶음끼리는 서로 상관없어서 동시에 부른다(차례로 부르면 경험 40개에 4분)
    answers = complete_json_many(conn, provider, "exp_digest", VERSION, [build_prompt(c) for c in chunks])
    for chunk, data in zip(chunks, answers):
        if isinstance(data, Exception):
            raise data
        for eid, _ in chunk:
            d = _clean(data.get(f"E{eid}") if isinstance(data, dict) else None)
            if not d:
                continue
            conn.execute("INSERT OR REPLACE INTO experience_digests(experience_id, card_hash, result_json) VALUES (?,?,?)",
                         (eid, card_hash(rows[eid]), json.dumps(d, ensure_ascii=False)))
            n += 1
        conn.commit()
    return n


def get(conn: sqlite3.Connection, exp_id: int) -> dict | None:
    """{"data": …, "stale": 카드가 바뀌었는지} 또는 None."""
    r = conn.execute("SELECT card_hash, result_json, created_at FROM experience_digests WHERE experience_id = ?",
                     (exp_id,)).fetchone()
    row = conn.execute("SELECT * FROM experiences WHERE id = ?", (exp_id,)).fetchone()
    if not r or not row:
        return None
    return {"data": json.loads(r[1]), "stale": r[0] != card_hash(row), "at": local(r[2])}


# AI 없이 보여 줄 때 --------------------------------------------------------

def lines(text: str | None, limit: int = 0) -> list[str]:
    """덧붙여진 칸을 줄·문장으로 나누고, 거의 같은 줄은 하나만 남긴다."""
    from app.services.ledger.update import _covered
    out: list[str] = []
    for part in re.split(r"\n+|(?<=[다요음함됨임])\.\s+", text or ""):
        p = part.strip(" .·-•")
        if not p:
            continue
        if any(_covered(o, p) for o in out):
            continue
        out = [o for o in out if not _covered(p, o)] + [p]
    return out[:limit] if limit else out


NUM_RE = re.compile(r"(\d[\d,.]*\s*(?:%|초|분|시간|일|건|명|개|회|배|원|만|억|점|위|등|페이지|쪽|MB|GB|ms)"
                    r"(?:\s*(?:→|->|에서)\s*\d[\d,.]*\s*(?:%|초|분|시간|일|건|명|개|회|배|원|만|억|점|ms))?)")


def number_bits(text: str | None, limit: int = 6) -> list[dict]:
    """숫자+단위가 든 짧은 구절(차트 대신 큰 숫자로). 숫자만 덩그러니 남지 않게 그 숫자가 든 구절을 설명으로 붙인다:
    「검색 응답 17초 → 7.5초로 줄임」 → {"value": "17초 → 7.5초", "label": "검색 응답 … 줄임"}."""
    out: list[dict] = []
    for part in re.split(r"[;\n·•]|,\s|(?<=[다요])\.\s", text or ""):
        clause = re.sub(r"\s*[(（][^)）]*[)）]", "", part).strip(" .,-")
        for m in NUM_RE.finditer(clause):
            v = m.group(1).strip()
            if any(v == o["value"] for o in out):
                continue
            after = re.sub(r"^(으로|로|에서|을|를|이|가|의)\s*", "", clause[m.end():].strip())
            label = (clause[:m.start()].strip() + " … " + after).strip(" …,")
            out.append({"value": v, "label": label[:40] + ("…" if len(label) > 40 else "")})
    return out[:limit]


def compare(before: str, after: str) -> dict | None:
    """「17초 → 7.5초」처럼 단위가 같은 전후 숫자면 막대 길이와 변화율."""
    unit = lambda s: re.sub(r"[\d,.\s]", "", s)  # noqa: E731
    try:
        a = float(re.search(r"[\d,.]+", before).group().replace(",", ""))
        b = float(re.search(r"[\d,.]+", after).group().replace(",", ""))
    except (AttributeError, ValueError):
        return None
    if unit(before) != unit(after) or a <= 0 or b < 0:
        return None
    top = max(a, b)
    return {"a": round(100 * a / top), "b": round(100 * b / top), "change": round(100 * (b - a) / a)}
