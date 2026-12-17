"""장부 저장·정리·지원서 조회가 공유하는 이력 식별 기준."""
import re

from app.services.profile.resume_catalog import SECTIONS, norm


def aliases(name: str) -> set[str]:
    """이름의 다른 이름들: 전체, 괄호 밖, 괄호 안(「SQL개발자 (SQLD)」 → sql개발자sqld · sql개발자 · sqld). 띄어쓰기·대소문자 무시."""
    n = (name or "").lower()
    out = {re.sub(r"[^0-9a-z가-힣]", "", n), re.sub(r"[^0-9a-z가-힣]", "", re.sub(r"\([^)]*\)", "", n))}
    out |= {re.sub(r"[^0-9a-z가-힣]", "", m) for m in re.findall(r"\(([^)]*)\)", n)}
    return {a for a in out if len(a) >= 3}


def name_key(section: str, data: dict) -> str:
    """후보 검색용 값. 이 값만으로 병합하지 않는다: 학교명·회사명·자격증명처럼 「…명」 칸이 있으면 그것, 없으면 첫 값."""
    named = next((data.get(c) for c in SECTIONS[section].cols if c.endswith("명") and data.get(c)), "")
    first = named or next((data.get(c) for c in SECTIONS[section].cols if data.get(c)), "")
    return section + ":" + norm(str(first))


def nameless(section: str, data: dict) -> bool:
    """이름 칸(학교명·회사명·자격증명 …)이 있는 묶음인데 이름이 비었다.
    이런 줄은 혼자서는 어느 이력인지 알 수 없는 조각이다(「계열: 예체능계열」만 있는 대학교 줄)."""
    named = [c for c in SECTIONS[section].cols if c.endswith("명")]
    return bool(named) and not any(str(data.get(c) or "").strip() for c in named)


def _name_aliases(section: str, row: dict) -> set[str]:
    return aliases(next((row[c] for c in SECTIONS[section].cols if c.endswith("명") and row.get(c)), ""))


_REPEATABLE = {"경력사항", "프로젝트·수행과제", "사회경험·교내외 활동", "교육이수·훈련"}
_QUALIFIERS = {"부서", "직무", "점수", "등급", "전공", "수여기관", "발급기관"}


def _anchor(column: str) -> bool:
    return column.endswith(("일", "일자", "기간", "번호"))


_DATE = re.compile(r"(\d{4})(?:\s*[.년/-]\s*(\d{1,2})(?:\s*[.월/-]\s*(\d{1,2}))?)?")
_FIRST, _LAST = (0, 0, 0), (9999, 99, 99)


def _span(match: re.Match) -> tuple[tuple, tuple]:
    """날짜 하나가 가리키는 때의 처음과 끝. 「2024-11」은 11월 한 달 전체, 「2024」는 그해 전체다."""
    year, month, day = (int(g) if g else None for g in match.groups())
    if month is not None and not 1 <= month <= 12:
        month = day = None
    if day is not None and not 1 <= day <= 31:
        day = None
    lo = (year, month or 1, day or 1)
    hi = (year, month or 12, day or 31)
    return lo, hi


def time_span(text: str | None) -> tuple[tuple, tuple] | None:
    """날짜·기간 글이 가리키는 때(처음, 끝). 날짜가 없으면 None(모름).
    「2022-09 ~ 약 6개월」처럼 한쪽에 날짜가 없으면 그쪽 끝은 열어 둔다."""
    text = text or ""
    dates = list(_DATE.finditer(text))
    if not dates:
        return None
    if len(dates) >= 2:
        return _span(dates[0])[0], _span(dates[-1])[1]
    lo, hi = _span(dates[0])
    if "~" in text:
        before = text.index("~") < dates[0].start()
        return (_FIRST, hi) if before else (lo, _LAST)
    return lo, hi


def same_time(a: str | None, b: str | None) -> bool:
    """두 날짜·기간이 같은 때일 수 있는가. 적힌 자세함이 달라도(2024-11 · 2024-11-30) 겹치면 같은 때이고,
    모르는 쪽이 있으면 부딪치지 않는다. 1월 11일과 11월 1일처럼 겹치지 않을 때만 다른 때다."""
    x, y = time_span(a), time_span(b)
    return x is None or y is None or (x[0] <= y[1] and y[0] <= x[1])


def _date_column(column: str) -> bool:
    return column.endswith(("일", "일자", "기간"))


def _same_value(column: str, a: str, b: str) -> bool:
    if _date_column(column) and time_span(a) and time_span(b):
        return same_time(a, b)
    # 구분자만 지운다. 8.0과 80은 다르다.
    return "".join(a.casefold().split()) == "".join(b.casefold().split())


def compatible(section: str, a: dict, b: dict) -> bool:
    """서로 다른 시점이나 식별 정보가 있는 두 기록은 연결하지 않는다."""
    if a.get("_exp") and b.get("_exp") and a["_exp"] != b["_exp"]:
        return False
    for col in SECTIONS[section].cols:
        if not a.get(col) or not b.get(col):
            continue
        if _anchor(col) or col in _QUALIFIERS:
            if not _same_value(col, str(a[col]), str(b[col])):
                return False
    return True


def same_row(section: str, a: dict, b: dict) -> bool:
    if not compatible(section, a, b):
        return False
    catalog = SECTIONS[section]
    left, right = name_key(section, a), name_key(section, b)
    if left.endswith(":") or right.endswith(":"):
        return False
    if left != right:
        if "자격증" not in catalog.group:
            return False
        if not _name_aliases(section, a) & _name_aliases(section, b):
            return False
    # 반복 가능한 이력은 이름만 같아서는 부족하다.
    if catalog.group in _REPEATABLE or "시험명" in catalog.cols:
        return any(a.get(c) and b.get(c) for c in catalog.cols if _anchor(c))
    return True


def same_projection(section: str, a: dict, b: dict) -> bool:
    """지원서에서만 같은 카드의 다른 분류에 있는 부가 정보를 함께 보여 준다."""
    if same_row(section, a, b):
        return True
    linked = a.get("_exp") and a["_exp"] == b.get("_exp")
    projected = a.get("_from") or b.get("_from")
    return bool(linked and projected and compatible(section, a, b))
