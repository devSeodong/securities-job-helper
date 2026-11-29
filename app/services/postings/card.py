"""F-09 공고 요건 카드: 공고 본문을 공고당 한 번 AI 로 요약한다. 본문이 같으면 다시 부르지 않는다."""

from __future__ import annotations

import re

VERSION = "posting-v2"   # 프롬프트를 바꾸면 올린다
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
 "roles": [{"name": "모집 부문·직무 이름(공고 표현 그대로)", "employment_type": "", "location": "", "headcount": "",
            "duties": ["이 직무가 하는 일"], "qualifications": ["이 직무만의 자격"], "preferred": ["이 직무만의 우대"],
            "keywords": ["이 직무가 보는 역량 낱말"]}],
 "summary": "한두 문장 요약"}
자기소개서 문항이 없으면 essay_questions 는 []. 글자 수 제한이 없으면 char_limit 은 null.
한 공고에 모집 부문·직무가 여러 개면 roles 에 하나씩 모두 적어(빠뜨리지 마). 직무가 하나뿐이면 roles 는 [].
duties·qualifications·preferred 는 모든 직무에 공통인 것만 적고, 직무마다 다른 건 roles 안에 적어.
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
        "roles": _roles(data.get("roles")),
        "summary": str(data.get("summary") or "").strip(),
    }


def _roles(v) -> list[dict]:
    out, seen = [], set()
    for r in v if isinstance(v, list) else []:
        if not isinstance(r, dict):
            continue
        name = str(r.get("name") or "").strip()[:60]
        if not name or name in seen:
            continue
        seen.add(name)
        out.append({"name": name, "employment_type": str(r.get("employment_type") or "").strip(),
                    "location": str(r.get("location") or "").strip(), "headcount": str(r.get("headcount") or "").strip(),
                    "duties": _list(r.get("duties")), "qualifications": _list(r.get("qualifications")),
                    "preferred": _list(r.get("preferred")), "keywords": _list(r.get("keywords"))})
    return out if len(out) >= 2 else []


def focus(card: dict, role: str | None) -> dict:
    """동생이 고른 직무에 맞춘 카드: 공통 요건 + 그 직무 요건. 직무를 안 골랐거나 하나뿐이면 그대로."""
    if not card or not role:
        return card
    r = next((x for x in card.get("roles") or [] if x["name"] == role), None)
    if r is None:
        return card
    out = dict(card)
    for k in ("duties", "qualifications", "preferred", "keywords"):
        out[k] = list(dict.fromkeys(r.get(k, []) + card.get(k, [])))
    out["job_family"] = r["name"]
    out["employment_type"] = r.get("employment_type") or card.get("employment_type", "")
    out["role"] = r["name"]
    return out


def load(conn, pid: int) -> dict:
    """요건 카드(고른 직무에 맞춘 것). 없으면 {}."""
    import json
    c = conn.execute("SELECT r.card_json, p.role FROM requirement_cards r JOIN postings p ON p.id = r.posting_id "
                     "WHERE r.posting_id = ?", (pid,)).fetchone()
    return focus(json.loads(c[0]), c[1]) if c else {}
