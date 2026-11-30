"""관심 직무별 「더 필요한 경험」(내 경험 화면).

설정의 관심 직무(collect.jobs)마다 AI 1번. 경험 카드(가린 글)만 보내고 원문·기본 정보는 보내지 않는다.
경험 카드가 바뀌면(ledger_hash) 화면에 「경험이 바뀌었어요」를 띄우고, 동생이 다시 누를 때만 부른다.
프롬프트를 바꾸면 VERSION 을 올린다.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3

from app.services.clock import local
from app.db.settings import get_setting
from app.services.llm.client import complete_json, pick_provider

VERSION = "gaps-v3"   # v2: 화면 키워드(key)·한 문장 총평, v3: 증권사 고정 빼기
DEFAULT_JOBS = ["리서치", "IB", "리스크"]

JOB_HINT = {
    "리서치": "증권사 리서치센터 애널리스트(RA). 산업·기업 분석, 재무제표·밸류에이션, 보고서 작성, 데이터 처리",
    "IB": "증권사 투자은행(ECM·DCM·M&A·인수금융). 재무 모델링, 딜 실사, 제안서, 대인 커뮤니케이션",
    "리스크": "증권사 리스크관리. 시장·신용·유동성 리스크 측정, VaR, 규제(NCR), 통계·코딩",
    "WM": "자산관리·PB. 고객 상담, 금융상품 이해, 영업, 관련 자격증",
    "S&T": "세일즈앤트레이딩. 시장 이해, 파생상품, 빠른 판단, 숫자 감각",
    "디지털": "디지털·플랫폼 기획. MTS·핀테크 서비스 기획, 데이터 분석, 고객 경험",
    "IT": "증권 IT. 트레이딩·계좌 시스템 개발·운영, 대용량·안정성, 금융 도메인",
    "경영지원": "경영기획·재무·인사 등. 문서 작성, 숫자 관리, 조직 내 조율",
}


def jobs(conn: sqlite3.Connection) -> list[str]:
    return list(get_setting(conn, "collect.jobs") or DEFAULT_JOBS)


def _cards(conn: sqlite3.Connection) -> list[tuple[int, str]]:
    return [(r[0], (r[1] or "").strip()) for r in conn.execute(
        "SELECT id, COALESCE(card_text, title) FROM experiences WHERE status != 'removed' ORDER BY id")]


def ledger_hash(conn: sqlite3.Connection) -> str:
    return hashlib.sha256(json.dumps(_cards(conn), ensure_ascii=False).encode()).hexdigest()[:16]


def build_prompt(job: str, cards: list[tuple[int, str]]) -> str:
    body = "\n\n".join(f"E{i}\n{t}" for i, t in cards)
    return f"""너는 이 직무 채용을 잘 아는 취업 코치야. 아래는 지원자의 경험 장부야.
지원 직무: {job} ({JOB_HINT.get(job, "")})

할 일
1. 이 직무에서 서류·면접 때 강점으로 쓸 수 있는 경험을 골라. 근거 경험 번호(E숫자)를 꼭 붙여.
2. 이 직무에서 보통 기대하지만 장부에 없거나 약한 경험을 골라. 왜 필요한지, 지금부터 할 수 있는 방법(자격증·공모전·스터디·활동 등)을 구체적으로 적어.
   장부에 있는데 표현만 약한 것이면 「이미 있는 경험을 이렇게 다시 정리해 보세요」로 적고 그 경험 번호를 붙여.
3. 장부에 없는 사실을 지어내지 마. 해요체로 짧게 써.
4. 항목마다 화면에 칩으로 보일 key 를 붙여. 명사형 키워드, 띄어쓰기 포함 12자 이내(예: 「밸류에이션 실습」 「CFA 레벨1」).
5. summary 는 한 문장, 60자 이내.

답은 아래 모양의 JSON 하나만 보내. 설명은 쓰지 마.
{{"summary": "한두 문장 총평",
  "strengths": [{{"key": "", "point": "", "exp": ["E3"]}}],
  "gaps": [{{"key": "", "need": "", "why": "", "how": "", "exp": []}}]}}

경험 장부
{body}"""


def analyze(conn: sqlite3.Connection, job: str, provider=None) -> dict:
    cards = _cards(conn)
    if not cards:
        raise ValueError("아직 정리된 경험이 없어요. 「내 자료」에서 경험 장부를 먼저 만들어 주세요.")
    provider = provider or pick_provider(conn, "gaps")
    data = complete_json(conn, provider, "job_gaps", VERSION, build_prompt(job, cards))
    result = {
        "summary": str(data.get("summary") or "").strip(),
        "strengths": [x for x in data.get("strengths") or [] if isinstance(x, dict) and x.get("point")],
        "gaps": [x for x in data.get("gaps") or [] if isinstance(x, dict) and x.get("need")],
    }
    conn.execute(
        "INSERT INTO job_gaps(job, ledger_hash, result_json, provider) VALUES (?,?,?,?) "
        "ON CONFLICT(job) DO UPDATE SET ledger_hash = excluded.ledger_hash, result_json = excluded.result_json, "
        "provider = excluded.provider, created_at = datetime('now')",
        (job, ledger_hash(conn), json.dumps(result, ensure_ascii=False), provider.name),
    )
    conn.commit()
    return result


def short_key(text: str, limit: int = 14, *, given: bool = False) -> str:
    """칩에 들어갈 짧은 이름. AI 가 준 key 는 그대로 쓰고(길면 낱말 단위로 줄임),
    v1 결과처럼 key 가 없으면 문장 앞부분을 쓴다. 「있는」 같은 꾸밈말이 잘리지 않게
    조사는 목적격(을·를)에서만 끊는다."""
    import re
    t = text.strip()
    if not given:
        t = re.split(r"[.,·:(]|(?<=[을를]) ", t, maxsplit=1)[0].strip()
        t = re.sub(r"[을를]$", "", t).strip() or text.strip()
    if len(t) <= limit:
        return t
    words, out = t.split(), ""
    for w in words:
        if len(out) + len(w) + (1 if out else 0) > limit - 1:
            break
        out = f"{out} {w}" if out else w
    return (out or t[:limit - 1]) + "…"


def detail(conn: sqlite3.Connection, job: str) -> dict | None:
    return next((g for g in view(conn) if g["job"] == job), None)


def view(conn: sqlite3.Connection) -> list[dict]:
    now = ledger_hash(conn)
    titles = {f"E{i}": t for i, t in conn.execute("SELECT id, title FROM experiences")}
    saved = {r[0]: r for r in conn.execute("SELECT job, ledger_hash, result_json, created_at FROM job_gaps")}
    out = []
    for job in jobs(conn):
        r = saved.get(job)
        item = {"job": job, "hint": JOB_HINT.get(job, ""), "result": None, "stale": False, "at": None}
        if r:
            res = json.loads(r[2])
            for x in res["strengths"] + res["gaps"]:
                x["exps"] = [{"ref": e, "id": e[1:], "title": titles[e]} for e in x.get("exp") or [] if e in titles]
                x["key"] = (short_key(x["key"], given=True) if x.get("key")
                            else short_key(x.get("point") or x.get("need") or ""))
            item.update(result=res, stale=r[1] != now, at=local(r[3]))
        out.append(item)
    return out
