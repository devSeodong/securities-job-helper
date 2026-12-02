"""회사 분석 「최근 30일 소식」. AI(웹 검색을 켠 공급자) 1번으로 최근 30일 기사·커뮤니티 반응을 찾아
한두 문장 말풍선으로 받는다. SWOT 글과 따로 두고, 다시 찾으면 덮는다. 보내는 건 회사·공고 직무 이름뿐."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, datetime, timedelta

from app.services.company import swot
from app.services.llm import client

VERSION = "recent-2"
DAYS = 30
KINDS = ("기사", "커뮤니티", "공시", "리포트", "회사")
TONES = ("좋음", "보통", "나쁨")

PROMPT = """취업 준비생이 「{company}」에 지원하려고 해요. 최근 {days}일({since} ~ {today}) 동안 이 회사에 대해 나온 이야기를 웹에서 직접 찾아 읽어 주세요.
지원하는 공고·직무: {roles}

찾을 곳
- 기사: 국내 경제지·통신사 기사(실적, 사업, 인사, 사고·제재, 채용)
- 커뮤니티: 블라인드·잡플래닛·네이버 카페(독금사 등 취업 카페)·종목 토론방·X·유튜브 같은 곳에서 사람들이 이 회사를 어떻게 말하는지
- 공시·리포트: DART 공시, 증권사·신용평가 리포트 요약

지킬 것
- {since} 이전 글은 빼요. 날짜를 모르면 빼요.
- 실제로 연 글만, 그 글의 주소를 url 에 적어요. 지어내지 마요.
- say 는 그 글이 말하는 것을 해요체 한두 문장(80자 안)으로. 커뮤니티 글은 「…라는 반응이 많아요」처럼 분위기로.
- 개인 이름·닉네임은 적지 마요.
- 지원자에게 쓸모 있는 것(사업 변화, 회사 분위기, 채용·조직 이야기)을 먼저, 많아야 12개.
- kind 는 {kinds} 중 하나, tone 은 회사 입장에서 {tones} 중 하나.

JSON 하나로만 답해 주세요:
{{"summary": "최근 한 달 분위기 한 줄(50자 안)",
  "words": ["키워드", "3~5개"],
  "items": [{{"kind": "기사", "source": "매체·사이트 이름", "date": "YYYY-MM-DD", "say": "", "tone": "보통", "url": "https://..."}}]}}
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def clean(data: dict, today: date | None = None) -> dict:
    """AI 답 → 화면용. 30일(조금 넉넉히 35일) 넘은 글·주소 없는 글은 버리고 최근 것부터."""
    today = today or date.today()
    oldest = today - timedelta(days=DAYS + 5)
    items = []
    for x in (data or {}).get("items") or []:
        if not isinstance(x, dict):
            continue
        url = str(x.get("url") or "").strip()
        say = str(x.get("say") or "").strip()
        m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", str(x.get("date") or ""))
        if not say or not re.match(r"^https?://\S+$", url) or not m:
            continue
        try:
            d = date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            continue
        if d < oldest or d > today + timedelta(days=1):
            continue
        kind = str(x.get("kind") or "").strip()
        tone = str(x.get("tone") or "").strip()
        items.append({"kind": kind if kind in KINDS else "기사", "source": str(x.get("source") or "").strip()[:30],
                      "date": d.isoformat(), "say": say[:160], "tone": tone if tone in TONES else "보통", "url": url})
    items.sort(key=lambda x: x["date"], reverse=True)
    words = [str(w).strip()[:15] for w in (data or {}).get("words") or [] if str(w).strip()][:5]
    return {"summary": str((data or {}).get("summary") or "").strip()[:80], "words": words, "items": items[:12]}


def find(conn: sqlite3.Connection, sid: int, provider=None) -> str:
    cur = swot.get(conn, sid)
    company = cur["company"]
    today = date.today()
    prompt = PROMPT.format(company=company, roles=swot._roles(conn, company), days=DAYS, today=today.isoformat(),
                           since=(today - timedelta(days=DAYS)).isoformat(), kinds="·".join(KINDS), tones="·".join(TONES))
    provider = provider or client.web_provider(conn)
    data = clean(client.complete_json(conn, provider, "swot", VERSION, prompt), today)
    conn.execute("UPDATE company_swot SET recent_json = ?, recent_at = ? WHERE id = ?",
                 (json.dumps(data, ensure_ascii=False), _now(), sid))
    conn.commit()
    if not data["items"]:
        return f"최근 {DAYS}일 동안 {company} 이야기를 찾지 못했어요."
    return f"{company}의 최근 {DAYS}일 소식 {len(data['items'])}개를 찾았어요."


def view(sw: dict) -> dict | None:
    if not sw.get("recent_json"):
        return None
    d = json.loads(sw["recent_json"])
    d["at"] = sw.get("recent_at")
    return d
