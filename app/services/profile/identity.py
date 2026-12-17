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


def _name_aliases(section: str, row: dict) -> set[str]:
    return aliases(next((row[c] for c in SECTIONS[section].cols if c.endswith("명") and row.get(c)), ""))


_REPEATABLE = {"경력사항", "프로젝트·수행과제", "사회경험·교내외 활동", "교육이수·훈련"}
_QUALIFIERS = {"부서", "직무", "점수", "등급", "전공", "수여기관", "발급기관"}


def _anchor(column: str) -> bool:
    return column.endswith(("일", "일자", "기간", "번호"))


def _comparable(column: str, value: str) -> str:
    # 구분자를 지우면 1월 11일과 11월 1일, 8.0과 80이 같아진다.
    if column.endswith(("일", "일자")):
        match = re.fullmatch(r"(\d{4})[.년/ -]+(\d{1,2})(?:[.월/ -]+(\d{1,2}))?[월일.]?", value.strip())
        if match:
            year, month, day = match.groups()
            return year + month.zfill(2) + (day.zfill(2) if day else "")
    return "".join(value.casefold().split())


def compatible(section: str, a: dict, b: dict) -> bool:
    """서로 다른 시점이나 식별 정보가 있는 두 기록은 연결하지 않는다."""
    if a.get("_exp") and b.get("_exp") and a["_exp"] != b["_exp"]:
        return False
    for col in SECTIONS[section].cols:
        if not a.get(col) or not b.get(col):
            continue
        if _anchor(col) or col in _QUALIFIERS:
            if _comparable(col, str(a[col])) != _comparable(col, str(b[col])):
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


def period_key(period: str | None) -> str:
    """날짜 사이의 경계를 보존한다. 1월 11일과 11월 1일은 다르다."""
    return _comparable("일자", period or "")
