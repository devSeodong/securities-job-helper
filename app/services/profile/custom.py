"""지원서에서 처음 본 칸을 이력서 항목(중심 장부)의 칸으로 더한다(F-16).

동생이 지원서에 직접 적은 칸이 표준표 어디에도 안 맞으면(`/ext/typed` → `place`):
- 이름표·묶음 제목만 AI 1번에 보내(값은 안 보냄) 표준표에 같은 뜻 칸이 있으면 그 칸으로(이름표를 그 칸의 다른 이름으로 기억),
  없으면 가장 가까운 묶음에 새 칸을 만든다. 지원서마다 묻는 것이 아닌 칸(동의·서약·이 공고만의 질문)은 안 만든다.
- AI 가 없으면 묶음 제목이 표준표 묶음과 맞을 때만 그 묶음에 이름표 그대로 새 칸을 만든다.
더한 칸은 설정에 남기고 앱을 켤 때마다 표준표(`resume_catalog.SECTIONS`)에 붙인다(`apply`).
"""
from __future__ import annotations

import re
import sqlite3

from app.db.settings import get_setting, set_setting
from app.services.profile import resume_catalog as cat

COLS = "resume.custom_cols"     # {묶음: [새 칸, …]}
ALIASES = "resume.custom_alias"  # {묶음: {norm(이름표): 칸}}
VERSION = "2"

PROMPT = """너는 이력서 항목 표준표를 관리한다. 지원서에서 표준표에 안 맞는 칸 하나를 만났다.
이 칸을 표준표 어디에 둘지 정해라. 값은 모른다. 이름표와 그 칸이 있던 지원서 묶음 제목만 안다.

[지원서 칸]
묶음 제목: {heading}
이름표: {label}

[표준표] (# 대분류 | 방식, 그 아래 「묶음: 칸·칸·…」)
{catalog}

[지원서에서 이미 더한 칸] (표준표 칸과 똑같이 본다. 같은 뜻이면 새로 만들지 말고 이 칸을 col 로 적는다)
{custom}

규칙
- 이 사람에 관한 사실(이력·자격·조건·인적 사항)이 아니면 skip: 동의·서약·확인, 이 회사·이 공고만 묻는 것(지원 경로, 추천 사원, 지원 동기 같은 글).
- 표준표의 어느 묶음에 같은 뜻 칸이 이미 있으면(말만 다름: 「최종학력 졸업일」 ↔ 대학교.졸업일) 그 묶음과 칸 이름을 그대로 적는다.
- 같은 뜻 칸이 없으면 가장 가까운 묶음과 새 칸 이름(짧은 명사, 10자 안)을 적는다. 비슷하지만 뜻이 다른 칸과 합치지 않는다.
- 묶음 이름·칸 이름은 표준표에 적힌 그대로 쓴다(새 칸 이름만 새로 짓는다).

JSON 하나만 답한다:
{{"skip": false, "section": "묶음 이름", "col": "같은 뜻 칸 이름 또는 빈 글", "new": "새 칸 이름 또는 빈 글"}}"""


def apply(conn: sqlite3.Connection) -> None:
    """표준표를 처음 모양으로 되돌린 뒤 설정에 남긴 새 칸·다른 이름을 붙인다."""
    for k, base in cat.BASE_COLS.items():
        cat.SECTIONS[k].cols = list(base)
    for sec, cols in (get_setting(conn, COLS) or {}).items():
        if sec in cat.SECTIONS:
            cat.SECTIONS[sec].cols += [c for c in cols if c not in cat.SECTIONS[sec].cols]
    cat.ALIAS.clear()
    for sec, m in (get_setting(conn, ALIASES) or {}).items():
        if sec in cat.SECTIONS and isinstance(m, dict):
            cat.ALIAS[sec] = dict(m)


def added(conn: sqlite3.Connection) -> dict[str, list[str]]:
    return get_setting(conn, COLS) or {}


def _clean(name: str) -> str:
    name = re.sub(r"[\*★※:：]|\(필수\)|\(선택\)", "", name or "").strip()
    return re.sub(r"\s+", " ", name)[:20]


def _add_col(conn: sqlite3.Connection, sec: str, col: str) -> str:
    have = cat.col_for(sec, col)
    if have and cat.norm(have) == cat.norm(col):
        return have
    m = added(conn)
    m.setdefault(sec, [])
    if col not in m[sec]:
        m[sec].append(col)
    set_setting(conn, COLS, m)
    apply(conn)
    return col


def _alias(conn: sqlite3.Connection, sec: str, label: str, col: str) -> None:
    m = get_setting(conn, ALIASES) or {}
    m.setdefault(sec, {})[cat.norm(label)] = col
    set_setting(conn, ALIASES, m)
    apply(conn)


def place(conn: sqlite3.Connection, label: str, heading: str, provider=None) -> tuple[str, str] | None:
    """표준표에 안 맞는 지원서 칸 → (묶음, 칸). 같은 뜻 칸이면 그 칸, 아니면 새 칸을 만든다. 둘 데가 없으면 None."""
    from app.services.llm.client import LLMError, complete_json, pick_provider
    from app.services.profile.resume import _section_from_heading
    label = _clean(label)
    if len(cat.norm(label)) < 2 or len(label) > 20:
        return None
    guess = _section_from_heading(heading)
    if guess and (c := cat.col_for(guess, label)):
        return guess, c
    try:
        data = complete_json(conn, provider or pick_provider(conn, "forms"), "resume_custom", VERSION,
                             PROMPT.format(heading=heading or "(없음)", label=label, catalog=cat.CATALOG_TEXT.strip(),
                                           custom="\n".join(f"{k}: {'·'.join(v)}" for k, v in added(conn).items()) or "(없음)"))
    except LLMError:
        data = None
    if isinstance(data, dict):
        if data.get("skip"):
            return None
        sec = str(data.get("section") or "").strip()
        if sec in cat.SECTIONS:
            col = str(data.get("col") or "").strip()
            if col in cat.SECTIONS[sec].cols:
                _alias(conn, sec, label, col)
                return sec, col
            new = _clean(str(data.get("new") or "")) or label
            return sec, _add_col(conn, sec, new)
    if guess:   # AI 가 없거나 답이 이상하면 제목이 맞는 묶음에만 이름표 그대로
        return guess, _add_col(conn, guess, label)
    return None
