"""동생이 적는 자소서 규칙(예: 「가운뎃점(·) 쓰지 않기」, 「~습니다체로 쓰기」).

앱이 규칙을 박아 두지 않는다. 동생이 설정(모든 자소서)과 공고 화면(이 공고만)에 한 줄에 하나씩 적는다.
- AI 초안·고친 문장: 규칙을 지켜서 쓰라고 프롬프트에 넣는다.
- 빠른 검토·모의 심사: 규칙을 어긴 곳도 지적하라고 넣는다.
- 편집기: 규칙에 괄호·따옴표로 적힌 기호가 글에 있으면 몇 군데인지 알려 준다(고치지는 않는다).
- 지원서·양식 채우기: 이력서 값(자소서 문항 빼고)에서 쓰지 말라는 기호를 빼고 넣는다(`scrub`).
"""

from __future__ import annotations

import re
import sqlite3

from app.db.settings import get_setting

GLOBAL_KEY = "essay.rules"
_BAN_WORDS = re.compile(r"(쓰지\s*않|쓰지\s*말|빼|금지|없이|말\s*것|안\s*쓰)")
# 기호를 이름으로만 적은 규칙(「가운뎃점 쓰지 않기」)도 알아본다
_NAMED = ((re.compile(r"가운[뎃데]\s*점|중간\s*점|중점"), "·"),)
# 같은 기호로 보는 모양들(가운뎃점: · ・ ‧ ∙ ･)
_SAME = {"·": "·・‧∙･"}
_QUOTED = re.compile(r"[\(（「『\"'“‘]([^\)）」』\"'”’]{1,4})[\)）」』\"'”’]")


def _lines(text: str | None) -> list[str]:
    """한 줄에 하나. 한 줄에 「가운뎃점 쓰지 않기 / 소제목 쓰기」처럼 앞뒤 띄운 / 로 이어 적어도 나눈다."""
    out = []
    for ln in (text or "").splitlines():
        for part in re.split(r"\s+/\s+", ln):
            part = part.strip(" -•\t")
            if part and part not in out:
                out.append(part)
    return out


def get_rules(conn: sqlite3.Connection, pid: int | None) -> list[str]:
    out = _lines(get_setting(conn, GLOBAL_KEY, "") or "")
    if pid:
        row = conn.execute("SELECT essay_rules FROM postings WHERE id = ?", (pid,)).fetchone()
        for r in _lines(row[0] if row else ""):
            if r not in out:
                out.append(r)
    return out


def writer_block(rules: list[str]) -> list[str]:
    """초안·고친 문장을 쓰는 프롬프트에 붙인다. 규칙이 없으면 프롬프트가 그대로라 캐시도 그대로 맞는다."""
    if not rules:
        return []
    return ["", "지원자가 정한 자소서 규칙(꼭 지킨다):", *[f"- {r}" for r in rules]]


def reviewer_block(rules: list[str]) -> list[str]:
    if not rules:
        return []
    return ["", "지원자가 정한 자소서 규칙(어긴 곳이 있으면 지적한다. 고친 문장도 이 규칙을 지킨다):", *[f"- {r}" for r in rules]]


def banned_marks(rules: list[str]) -> list[tuple[str, str]]:
    """「가운뎃점(·) 쓰지 않기」 → [(규칙, "·")]. 괄호·따옴표 안의 짧은 기호만 본다."""
    out = []
    for r in rules:
        if not _BAN_WORDS.search(r):
            continue
        for m in _QUOTED.finditer(r):
            tok = m.group(1).strip()
            if tok and not re.fullmatch(r"[가-힣a-zA-Z0-9 ]+", tok):   # 낱말이 아니라 기호일 때만
                out.append((r, tok))
        for rx, tok in _NAMED:
            if rx.search(r) and (r, tok) not in out:
                out.append((r, tok))
    return out


def scrub(text: str, marks: list[str]) -> str:
    """지원서·양식에 넣을 이력서 값에서 쓰지 말라는 기호를 뺀다. 가운뎃점은 나열이라 쉼표로(「Python·SQL」 → 「Python, SQL」)."""
    if not text or not marks:
        return text
    for tok in dict.fromkeys(marks):
        if tok in _SAME:
            text = re.sub(r"\s*[" + re.escape(_SAME[tok]) + r"]\s*", ", ", text)
            text = re.sub(r"(,\s*){2,}", ", ", text).strip(" ,")
        else:
            text = re.sub(r"[ \t]{2,}", " ", text.replace(tok, " ")).strip()
    return text


def marks_of(conn: sqlite3.Connection, pid: int | None) -> list[str]:
    """설정(모든 자소서)과 이 공고 규칙에서 쓰지 말라는 기호들."""
    return [tok for _, tok in banned_marks(get_rules(conn, pid))]


def violations(rules: list[str], text: str) -> list[dict]:
    out = []
    for rule, tok in banned_marks(rules):
        n = text.count(tok)
        if n:
            out.append({"rule": rule, "mark": tok, "count": n})
    return out
