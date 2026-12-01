"""F-19 AI 사용량 아끼기(T-08).

구독 계정으로 쓰니 호출마다 돈이 나가진 않지만, 구독에도 사용 한도가 있다.
그래서 원 대신 「이번 달 AI 호출 수」로 한도를 둔다. 캐시로 다시 쓴 답은 세지 않는다(llm_calls 에 안 남음).

설정 키
- budget.monthly_calls   한 달 한도(번). 0 이면 한도 없음
- budget.quick_only_80   한도 80% 넘으면 모의 심사는 막고 빠른 검토만
- budget.max_tokens      한 번에 보내는 양(토큰). 넘으면 원문 대신 경험 카드만 잘라 보낸다
- budget.preview         모의 심사 전에 보낼 내용·호출 수를 먼저 보여 준다
- llm.reuse              같은 내용이면 지난 AI 답을 다시 쓴다
"""

from __future__ import annotations

import sqlite3
from datetime import date

from app.db.settings import get_setting
from app.services.llm.providers import LLMError

DEFAULTS = {"budget.monthly_calls": 300, "budget.quick_only_80": True, "budget.max_tokens": 4000,
            "budget.preview": True, "llm.reuse": True, "llm.light": True}
PURPOSE_LABEL = {"review_panel": "모의 심사", "review_quick": "빠른 검토", "essay_draft": "초안", "essay_plan": "경험 나누기",
                 "ledger": "경험 장부", "posting": "요건 카드", "form_map": "양식 칸", "job_gaps": "직무별 빈 곳",
                 "exp_category": "경험 분류", "exp_digest": "한눈에 요약", "review_panel_fix": "심사 고친 문장",
                 "essay_fit": "글자 수 맞추기", "ledger_story": "경험 정리", "ledger_audit": "장부 점검",
                 "ledger_recheck": "장부 다시 보기", "ledger_describe": "설명 칸 채우기", "web_choose": "보기 고르기",
                 "web_issuer": "발급기관", "resume_custom": "새 이력서 칸", "forms": "양식 칸"}
TOKEN_CHOICES = (2000, 3000, 4000, 6000, 8000)
CHARS_PER_TOKEN = 1.5      # 한국어 대략


def setting(conn: sqlite3.Connection, key: str):
    v = get_setting(conn, key)
    return DEFAULTS[key] if v is None else v


def month(conn: sqlite3.Connection, today: date | None = None) -> dict:
    today = today or date.today()
    start = today.replace(day=1).isoformat()
    r = conn.execute("SELECT COUNT(*), COALESCE(SUM(input_tokens), 0), COALESCE(SUM(output_tokens), 0) "
                     "FROM llm_calls WHERE created_at >= ?", (start,)).fetchone()
    by = {PURPOSE_LABEL.get(x[0], x[0]): x[1] for x in conn.execute(
        "SELECT purpose, COUNT(*) FROM llm_calls WHERE created_at >= ? GROUP BY purpose ORDER BY 2 DESC", (start,))}
    limit = int(setting(conn, "budget.monthly_calls") or 0)
    calls = r[0]
    ratio = calls / limit if limit else 0.0
    return {"calls": calls, "input_tokens": r[1], "output_tokens": r[2], "limit": limit, "by_purpose": by,
            "ratio": ratio, "percent": min(100, round(ratio * 100)), "over80": bool(limit) and ratio >= 0.8,
            "over": bool(limit) and calls >= limit}


def nav_text(conn: sqlite3.Connection) -> str:
    m = month(conn)
    return f"이번 달 AI {m['calls']:,}번" + (f" / {m['limit']:,}번" if m["limit"] else "")


def max_prompt_chars(conn: sqlite3.Connection) -> int:
    return int(int(setting(conn, "budget.max_tokens")) * CHARS_PER_TOKEN)


def reuse(conn: sqlite3.Connection) -> bool:
    return bool(setting(conn, "llm.reuse"))


def check(conn: sqlite3.Connection, need: int = 1, panel: bool = False) -> None:
    """한도를 넘길 것 같으면 LLMError. 모의 심사는 80% 규칙도 본다."""
    m = month(conn)
    if not m["limit"]:
        return
    if panel and setting(conn, "budget.quick_only_80") and m["over80"]:
        raise LLMError(f"이번 달 AI를 한도의 {m['percent']}% 썼어요. 모의 심사는 쉬고 빠른 검토만 할게요. 설정에서 바꿀 수 있어요.")
    if m["calls"] + need > m["limit"]:
        raise LLMError(f"이번 달 AI 한도({m['limit']:,}번) 안에서 {need}번을 더 쓸 수 없어요. 설정에서 한도를 올리거나 다음 달에 해 주세요.")
