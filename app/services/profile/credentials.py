"""자격증·어학(내 자료 「확인된 정보」, 지원서 자격·어학 칸).

따로 AI 를 부르지 않는다. 중심 장부의 자격증·공인외국어시험 줄(장부 AI 가 문단에서 쓴 줄, 앱이 옮긴 줄,
동생이 고친 줄)을 읽는다. 동생이 질문에 답한 어학 점수는 profile.credentials_user 에 두고 장부 줄로도 옮긴다.
경험 카드 질문이 이미 아는 자격·어학을 물으면 답을 채워 넣고 묻지 않는다.
"""

from __future__ import annotations

import re

from app.db.settings import get_setting, set_setting

TESTS = ["TOEIC Speaking", "토익스피킹", "OPIc", "TOEIC", "토익", "TOEFL", "TEPS", "G-TELP", "JLPT", "HSK", "FLEX"]


def add_user(conn, kind: str, item: dict) -> None:
    """동생이 질문에 답한 어학·자격. AI 를 다시 돌려도 남는다."""
    items = get_setting(conn, "profile.credentials_user") or []
    if item not in items:
        items.append(item | {"kind": kind})
        set_setting(conn, "profile.credentials_user", items)


def user_items(conn) -> dict:
    """동생이 질문에 답한 자격·어학."""
    out = {"certs": [], "langs": []}
    for u in get_setting(conn, "profile.credentials_user") or []:
        if u.get("kind") == "lang":
            out["langs"].append({k: u.get(k, "") for k in ("test", "score", "date")} | {"user": True})
        elif u.get("kind") == "cert":
            out["certs"].append({k: u.get(k, "") for k in ("name", "issuer", "date")} | {"user": True})
    return out


CERT_SECTIONS = ("자격증", "국가기술자격", "국가전문자격", "국가공인민간자격", "민간자격", "국제자격", "전문직 면허", "운전면허")


def all_items(conn) -> dict | None:
    """중심 장부의 자격증·공인외국어시험 줄(앱이 옮긴 줄·장부 AI 줄·동생이 고친 줄을 합친 것). 없으면 None."""
    from app.services.profile import resume
    from app.services.profile.identity import same_row

    def certificate(item):
        return {"자격증명": item["name"], "취득일": item["date"], "발급기관": item["issuer"],
                "등록번호": item["no"], "등급": item["grade"]}

    rows = resume.items(conn)
    certs, langs = [], []
    for sec in CERT_SECTIONS:
        for r in rows.get(sec, []):
            name = r.get("자격증명") or r.get("자격명") or r.get("면허명") or r.get("면허종류") or next(
                (r[c] for c in resume.cols(sec) if c.endswith("명") and r.get(c)), "")
            if r["_source"] == "hidden" or not name:
                continue
            item = {"name": name, "issuer": r.get("발급기관", "") or r.get("시행기관", ""),
                    "date": r.get("취득일", ""), "no": r.get("등록번호", ""), "grade": r.get("등급", "")}
            # 같은 자격을 다른 이름·다른 묶음으로 적은 줄(「SQLD」·「SQLD(SQL 개발자)」)은 하나로: 빈 칸은 채우고 이름은 긴 쪽
            twin = next((c for c in certs if same_row("자격증", certificate(c), certificate(item))), None)
            if twin is not None:
                for k, v in item.items():
                    if v and (not twin.get(k) or (k == "name" and len(v) > len(twin[k]))):
                        twin[k] = v
                if r["_source"] == "user":
                    twin["user"] = True
                continue
            certs.append(item | ({"user": True} if r["_source"] == "user" else {}))
    for r in rows.get("공인외국어시험", []):
        test, score = r.get("시험명", ""), r.get("점수", "") or r.get("등급", "")
        if r["_source"] == "hidden" or not test or not score:
            continue
        langs.append({"test": test, "score": score, "date": r.get("취득일", "")}
                     | ({"user": True} if r["_source"] == "user" else {}))
    if not certs and not langs:
        return None
    return {"certs": certs, "langs": langs}


def _norm(s: str) -> str:
    return re.sub(r"[\s·\-_]", "", s).lower()


def test_in(text: str) -> str | None:
    """「OPIc 등급을 알려 주세요」 → "OPIc"."""
    low = _norm(text)
    return next((t for t in TESTS if _norm(t) in low), None)


def known_answer(conn, missing: str, title: str = "") -> str | None:
    """빈 칸 질문이 이미 아는 어학 성적·자격증 날짜를 물으면 카드에 넣을 한 줄(예: "어학: OPIc IH")."""
    items = all_items(conn)
    if not items:
        return None
    if "자격" in missing and re.search(r"시기|날짜|언제|취득일|연도", missing):
        dated = [c for c in items["certs"] if c.get("date")]
        if dated and len(dated) == len(items["certs"]):
            return "자격증: " + ", ".join(f"{c['name']}({c['date']})" for c in dated)
    test = test_in(missing)
    if not test:
        return None
    hits = [x for x in items["langs"] if _norm(x["test"]) == _norm(test)]
    if not hits:
        return None
    return "어학: " + ", ".join(f"{x['test']} {x['score']}" + (f"({x['date']})" if x.get("date") else "") for x in hits)


def score_from_answer(test: str, answer: str) -> str | None:
    m = re.search(r"\b(AL|IH|IM\s*[1-3]?|IL|NH|NM|NL)\b|(\d{2,3})\s*점?|(Level\s*\d|N\d|\d급)", answer, re.I)
    return re.sub(r"\s+", "", m.group(0)).upper().replace("점", "") if m else None
