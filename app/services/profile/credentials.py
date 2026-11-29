"""자격증·어학을 AI 로 정리한다(내 자료 「확인된 정보」).

규칙(정규식)으로는 표 머리글·다른 칸 글이 이름에 붙어 이상하게 나와서, 자격·어학이 보이는 문단
(가린 글 `chunks.text_clean`)만 모아 AI 1번으로 목록을 만든다. 연락처·주민번호·주소는 이미 가려져 있다.
문단이 바뀌었을 때만 다시 부른다(입력 해시). 동생이 질문에 답한 어학 점수는 따로 남겨 함께 보여 준다.
경험 카드 질문이 이미 아는 자격·어학을 묻으면 답을 채워 넣고 묻지 않는다.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3

from app.db.settings import get_setting, set_setting
from app.services.llm.client import complete_json, pick_provider

VERSION = "credentials-v1"
MAX_CHARS = 12000
HINT_RE = re.compile(
    r"자격|면허|어학|기사|기능사|SQLD|SQLP|ADsP|ADP|OPIc|TOEIC|토익|TOEFL|TEPS|G-TELP|JLPT|HSK|한국사|컴퓨터활용|"
    r"투자자산운용사|증권투자|펀드투자|파생상품|CFA|FRM|AICPA|KICPA|CPA|재경관리사|회계관리|MOS|정보처리",
    re.I)
TESTS = ["TOEIC Speaking", "토익스피킹", "OPIc", "TOEIC", "토익", "TOEFL", "TEPS", "G-TELP", "JLPT", "HSK", "FLEX"]


def _source(conn: sqlite3.Connection) -> list[str]:
    seen, out, size = set(), [], 0
    for (t,) in conn.execute(
        """SELECT c.text_clean FROM chunks c JOIN source_files f ON f.id = c.file_id
            WHERE f.dup_of_id IS NULL AND f.skip = 0 ORDER BY f.path, c.para_idx"""):
        t = (t or "").strip()
        if not t or t in seen or not HINT_RE.search(t):
            continue
        seen.add(t)
        t = t[:600]
        if size + len(t) > MAX_CHARS:
            break
        out.append(t)
        size += len(t)
    return out


def input_hash(conn) -> str:
    return hashlib.sha256("\n".join(_source(conn)).encode()).hexdigest()[:16]


def build_prompt(paras: list[str]) -> str:
    body = "\n".join(f"- {p}" for p in paras)
    return f"""아래는 취업 준비생 자료에서 자격증·어학이 나오는 문단이야.
본인이 딴 자격증과 어학 성적만 뽑아. 표 머리글(자격명칭·발급기관 같은 말), 회사·학교 이름, 공고 안내 글은 빼.
같은 자격증이 여러 번 나오면 하나로. 어학은 시험·등급(점수)이 다르면 따로, 날짜가 있으면 같이.
자료에 없는 건 쓰지 마. 날짜는 YYYY-MM 또는 YYYY-MM-DD, 모르면 "".
답은 JSON 하나만:
{{"certs": [{{"name": "정보처리기사", "issuer": "한국산업인력공단", "date": "2024-09"}}],
  "langs": [{{"test": "OPIc", "score": "IH", "date": ""}}]}}

문단
{body}"""


def _clean(data) -> dict:
    out = {"certs": [], "langs": []}
    if not isinstance(data, dict):
        return out
    for c in data.get("certs") or []:
        if isinstance(c, dict) and str(c.get("name") or "").strip():
            item = {k: str(c.get(k) or "").strip()[:40] for k in ("name", "issuer", "date")}
            if item["name"] not in {x["name"] for x in out["certs"]}:
                out["certs"].append(item)
    for c in data.get("langs") or []:
        if isinstance(c, dict) and str(c.get("test") or "").strip() and str(c.get("score") or "").strip():
            item = {k: str(c.get(k) or "").strip()[:30] for k in ("test", "score", "date")}
            if (item["test"], item["score"]) not in {(x["test"], x["score"]) for x in out["langs"]}:
                out["langs"].append(item)
    return out


def refresh(conn: sqlite3.Connection, provider=None, force: bool = False) -> dict | None:
    """문단이 바뀌었을 때만 AI 1번. 자격·어학이 보이는 문단이 없으면 부르지 않는다."""
    paras = _source(conn)
    h = hashlib.sha256("\n".join(paras).encode()).hexdigest()[:16]
    saved = get_setting(conn, "profile.credentials")
    if saved and saved.get("hash") == h and saved.get("version") == VERSION and not force:
        return saved
    if not paras:
        return None
    provider = provider or pick_provider(conn, "credentials")
    data = _clean(complete_json(conn, provider, "credentials", VERSION, build_prompt(paras)))
    saved = {"hash": h, "version": VERSION, **data}
    set_setting(conn, "profile.credentials", saved)
    _import_answers(conn)
    return saved


def _import_answers(conn) -> None:
    """이 기능 전에 질문으로 답한 어학 점수도 가져온다."""
    for missing, answer in conn.execute(
            "SELECT missing, answer FROM questions WHERE origin = 'experience' AND status = 'answered' AND answer IS NOT NULL"):
        if (test := test_in(missing or "")) and (score := score_from_answer(test, answer)):
            add_user(conn, "lang", {"test": test, "score": score, "date": ""})


def is_stale(conn) -> bool:
    saved = get_setting(conn, "profile.credentials")
    return bool(_source(conn)) and (not saved or saved.get("hash") != input_hash(conn) or saved.get("version") != VERSION)


def add_user(conn, kind: str, item: dict) -> None:
    """동생이 질문에 답한 어학·자격. AI 를 다시 돌려도 남는다."""
    items = get_setting(conn, "profile.credentials_user") or []
    if item not in items:
        items.append(item | {"kind": kind})
        set_setting(conn, "profile.credentials_user", items)


def all_items(conn) -> dict | None:
    """화면용. AI 결과가 없으면 None(규칙으로 뽑은 값을 그대로 보여 준다)."""
    saved = get_setting(conn, "profile.credentials")
    user = get_setting(conn, "profile.credentials_user") or []
    if not saved and not user:
        return None
    certs = list((saved or {}).get("certs", []))
    langs = list((saved or {}).get("langs", []))
    for u in user:
        if u["kind"] == "lang" and (u["test"], u["score"]) not in {(x["test"], x["score"]) for x in langs}:
            langs.append({k: u.get(k, "") for k in ("test", "score", "date")} | {"user": True})
        if u["kind"] == "cert" and u["name"] not in {x["name"] for x in certs}:
            certs.append({k: u.get(k, "") for k in ("name", "issuer", "date")} | {"user": True})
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
