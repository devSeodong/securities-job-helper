"""F-09 공고 요건 카드: 공고 본문을 공고당 한 번 AI 로 요약한다. 본문이 같으면 다시 부르지 않는다."""

from __future__ import annotations

import re

VERSION = "posting-v1"   # 프롬프트를 바꾸면 올린다
MAX_BODY_CHARS = 12_000  # 공고 본문은 이 길이까지만 보낸다

INSTRUCTIONS = """너는 증권사 채용 공고를 읽고 「요건 카드」로 정리하는 담당이야. 지원자는 이 카드로 지원서를 준비해.
공고에 없는 내용은 지어내지 말고 빈 값("" 또는 [] 또는 null)으로 둬. 글은 공고 표현을 살려 짧게 써.

JSON 하나만 답해. 형식:
{"company": "회사 이름", "title": "공고 제목", "job_family": "직무(예: IB, 리서치, WM, S&T, 리스크, IT)",
 "employment_type": "신입·경력·인턴·채용연계형 인턴 등",
 "deadline": "YYYY-MM-DD 또는 YYYY-MM-DD HH:MM, 없으면 null",
 "submit_method": "web | hwp | hwpx | docx | email | null (지원서 제출 방식)",
 "duties": ["하는 일"], "qualifications": ["지원 자격"], "preferred": ["우대 사항"],
 "process": ["전형 절차 순서대로"], "documents": ["제출 서류"],
 "essay_questions": [{"no": 1, "text": "자기소개서 문항 전문", "char_limit": 1000}],
 "keywords": ["이 공고가 중요하게 보는 역량 낱말 3~8개"],
 "summary": "한두 문장 요약"}
자기소개서 문항이 없으면 essay_questions 는 []. 글자 수 제한이 없으면 char_limit 은 null.
"""


def build_prompt(body: str) -> str:
    body = body.strip()
    if len(body) > MAX_BODY_CHARS:
        body = body[:MAX_BODY_CHARS] + "\n(이하 생략)"
    return f"{INSTRUCTIONS}\n공고 본문:\n<<<\n{body}\n>>>"


SUBMIT = {"web", "hwp", "hwpx", "docx", "email"}
_DATE = re.compile(r"(\d{4})[-./](\d{1,2})[-./](\d{1,2})(?:\D+(\d{1,2}):(\d{2}))?")


def norm_deadline(v) -> str | None:
    m = _DATE.search(str(v or ""))
    if not m:
        return None
    y, mo, d, hh, mm = m.groups()
    out = f"{int(y):04d}-{int(mo):02d}-{int(d):02d}"
    return out + (f" {int(hh):02d}:{mm}" if hh else "")


def _list(v) -> list[str]:
    return [str(x).strip() for x in v if str(x).strip()] if isinstance(v, list) else []


def clean_card(data: dict) -> dict:
    if not isinstance(data, dict):
        data = {}
    qs = []
    for i, q in enumerate(data.get("essay_questions") or [], 1):
        if isinstance(q, dict) and str(q.get("text") or "").strip():
            lim = q.get("char_limit")
            try:
                lim = int(lim) if lim not in (None, "") else None
            except (TypeError, ValueError):
                lim = None
            try:
                no = int(q.get("no") or i)
            except (TypeError, ValueError):
                no = i
            qs.append({"no": no, "text": str(q["text"]).strip(), "char_limit": lim})
    sm = str(data.get("submit_method") or "").strip().lower()
    return {
        "company": str(data.get("company") or "").strip(),
        "title": str(data.get("title") or "").strip(),
        "job_family": str(data.get("job_family") or "").strip(),
        "employment_type": str(data.get("employment_type") or "").strip(),
        "deadline": norm_deadline(data.get("deadline")),
        "submit_method": sm if sm in SUBMIT else None,
        "duties": _list(data.get("duties")),
        "qualifications": _list(data.get("qualifications")),
        "preferred": _list(data.get("preferred")),
        "process": _list(data.get("process")),
        "documents": _list(data.get("documents")),
        "essay_questions": qs,
        "keywords": _list(data.get("keywords")),
        "summary": str(data.get("summary") or "").strip(),
    }
