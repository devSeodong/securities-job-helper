"""F-04 기본 정보 규칙 추출.

AI 없이 정규식으로 지원서·이력서 문단에서 기본 정보를 뽑는다.
가리기 전 원문 문단을 받는다. 원래 값은 profile_fields 에만 저장되고 AI 로는 나가지 않는다.

한 사람에게 하나뿐인 값(SINGLE_KEYS)은 파일끼리 다르면 충돌로 표시한다.
자격증·어학은 여러 개라 목록(MULTI_KEYS)으로 모은다.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from app.services.refine.mask import ADDRESS_RE, EMAIL_RE, MOBILE_RE

SINGLE_KEYS = (
    "name", "name_hanja", "name_en", "birth", "phone", "email", "address",
    "high_school", "hs_admission", "hs_graduation", "school", "major", "admission", "graduation", "grad_status", "gpa",
    "military", "hobby", "specialty",
)
MULTI_KEYS = ("cert", "lang")

LABELS = {
    "name": "이름", "name_hanja": "한자 이름", "name_en": "영문 이름", "birth": "생년월일", "phone": "휴대폰", "email": "이메일",
    "address": "주소", "high_school": "고등학교", "hs_admission": "고등학교 입학", "hs_graduation": "고등학교 졸업",
    "school": "대학교", "major": "전공",
    "admission": "입학", "graduation": "졸업", "grad_status": "졸업 구분", "gpa": "학점",
    "military": "병역", "hobby": "취미", "specialty": "특기", "cert": "자격증", "lang": "어학",
}


@dataclass(frozen=True)
class Field:
    key: str
    value: str  # 목록형·구조형 값은 JSON 문자열
    para_idx: int


VERSION = "profile-v6"   # 규칙을 바꾸면 올린다. 앱이 켜질 때 이미 읽은 파일의 기본 정보를 다시 뽑는다

# 표 칸 이름이 값과 띄어쓰기 없이 붙어 나오는 경우(PDF 표)를 떼어 낸다
LABEL_WORDS = ("학교명", "학교소재지", "소재지", "학교", "전공", "부전공", "복수전공", "주전공", "학점", "평점", "평균",
               "학력사항", "학력", "졸업예정", "졸업", "입학", "편입", "재학기간", "재학", "기간", "구분", "기타", "최종",
               "출신", "년월", "여부", "학사", "석사", "박사", "학위", "본교", "분교", "주간", "야간", "대학", "계열",
               "실습", "정도", "이수", "명")
REGIONS = ("서울특별시", "서울시", "서울", "부산광역시", "부산", "대구광역시", "대구", "인천광역시", "인천", "광주광역시", "광주",
           "대전광역시", "대전", "울산광역시", "울산", "세종특별자치시", "세종", "경기도", "경기", "강원도", "강원",
           "충청북도", "충북", "충청남도", "충남", "전라북도", "전북", "전라남도", "전남", "경상북도", "경북",
           "경상남도", "경남", "제주특별자치도", "제주")
_PREFIX_RE = re.compile("^(?:" + "|".join(sorted(map(re.escape, LABEL_WORDS + REGIONS), key=len, reverse=True)) + ")")


# 「졸업대학교」「개월대학교」처럼 표 글자가 학교 이름 자리에 끼는 경우
NOT_NAME = frozenset(LABEL_WORDS) | {"개월", "학년", "년도", "과정", "소속", "지역"}
# 「성명」 바로 뒤에 다른 칸 이름이 붙어 나오는 경우
NAME_STOP = ("생년", "한글", "영문", "한자", "주소", "성별", "연락", "이메", "휴대", "전화", "사진", "나이", "국적")


def _strip_labels(name: str, tail: str) -> str | None:
    """「학교명학교소재지성신여자대학교」 → 「성신여자대학교」. 남은 이름이 너무 짧거나 길면 None."""
    while True:
        m = _PREFIX_RE.match(name)
        if not m or len(name) - m.end() < len(tail) + 2:
            break
        name = name[m.end():]
    core = name[: len(name) - len(tail)]
    return name if 2 <= len(core) <= 10 and core not in NOT_NAME else None


def _sp(word: str) -> str:
    """'성명' → '성\\s*명' (지원서 표에서 글자 사이를 띄워 쓰는 경우)."""
    return r"\s*".join(map(re.escape, word))


def _ym(y: str, m: str) -> str:
    return f"{int(y):04d}-{int(m):02d}"


def _ymd(s: str) -> str:
    y, m, d = re.split(r"\s*[.\-/년월일]\s*", s.strip().rstrip("일"))[:3]
    return f"{int(y):04d}-{int(m):02d}-{int(d):02d}"


NAME_RE = re.compile(r"(?<![가-힣])" + _sp("성명") + r"\s*[:：]?\s*(?:\[한글\]\s*)?([가-힣]{2,4})(?![가-힣])")
NAME_HANJA_RE = re.compile(r"\[한자\]\s*([\u4e00-\u9fff]{2,4})")
NAME_EN_RE = re.compile(r"\[영문\]\s*([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){1,2})")
BIRTH_RE = re.compile(_sp("생년월일") + r"\s*[:：]?\s*(\d{4}\s*[년./-]\s*\d{1,2}\s*[월./-]\s*\d{1,2})")

HIGH_RE = re.compile(r"([가-힣]{2,}고등학교)")
UNIV_RE = re.compile(r"([가-힣]{2,}대학교)")
MAJOR_RE = re.compile(r"([가-힣]{2,}(?:학과|학부))(?![가-힣])")
UNIV_DATES_RE = re.compile(
    r"대학교?\s+(\d{4})\s*년\s*(\d{1,2})\s*월\s+(\d{4})\s*년\s*(\d{1,2})\s*월\s*(\((?:졸업예정|졸업|수료|재학|휴학)\))?"
)
# 학교 이름 앞뒤의 「2016.03 ~ 2019.02」「2016년 3월 - 2019년 2월」「2018년 03월 입학2022년 02월 졸업」 같은 기간
RANGE_RE = re.compile(
    r"(\d{4})\s*[.\-/년]\s*(\d{1,2})\s*월?(?:\s*[.\-/]\s*\d{1,2}\s*일?)?\s*\.?\s*(?:~|∼|–|-|부터|입학|편입)\s*"
    r"(\d{4})\s*[.\-/년]\s*(\d{1,2})\s*월?(?:\s*[.\-/]\s*\d{1,2}\s*일?)?"
)


# 학력을 말하는 문단에만 있는 낱말. 「2019.05 ~ 2020.04 ○○대학교 공연학회 학회장」처럼 학교에서 한 활동의 기간은
# 학교 다닌 기간이 아니다
STUDY_RE = re.compile(r"입학|졸업|재학|휴학|편입|수료|학력|학위|학사|석사|박사|전공|학과|학부|계열|학점|평점")


def _range_near(text: str, start: int, end: int) -> tuple[str, str] | None:
    """학교 이름 가까이(앞 40자·뒤 80자)에 있는 기간. 다른 학교 이름을 넘어가지 않고, 학력 문단에서만."""
    if not STUDY_RE.search(text):
        return None
    after = text[end:end + 80]
    cut = re.search(r"[가-힣]{2,}(?:고등학교|대학교|중학교)", after)
    after = after[:cut.start()] if cut else after
    before = text[max(0, start - 40):start]
    cut = list(re.finditer(r"(?:고등학교|대학교|중학교)", before))
    before = before[cut[-1].end():] if cut else before
    for part in (after, before):
        if (m := RANGE_RE.search(part)) and 1 <= int(m.group(2)) <= 12 and 1 <= int(m.group(4)) <= 12:
            return _ym(m.group(1), m.group(2)), _ym(m.group(3), m.group(4))
    return None


GPA_RE = re.compile(r"(?<![\d.])([0-4]\.\d{1,2})\s*/\s*(4\.5|4\.3|4\.0)(?![\d])")

CERT_HEADER_RE = re.compile(r"자격사항|자격증명|발급기관|취득일|취득번호")
CERT_RE = re.compile(
    r"(?P<name>[가-힣A-Za-z][가-힣A-Za-z0-9() ]*?)\s+"
    r"(?P<issuer>[가-힣]+(?:연수원|법인|세무사회|진흥원|협회|공단|위원회|거래소|연합회|은행|회))\s+"
    r"(?P<date>\d{4}\s*[.\-/]\s*\d{1,2}\s*[.\-/]\s*\d{1,2}|합격\s*발표\s*대기|취득\s*예정)"
    r"(?:\s+(?P<no>\d[\d-]*))?"
)

LANG_RE = re.compile(
    r"(?P<test>TOEIC\s*Speaking|TOEIC|TOEFL|TEPS|G-TELP\s*Level\s*\d|OPIc|FLEX|HSK\s*\d급|JLPT\s*N\d|토익스피킹|토익)\s*"
    r"(?P<score>\d{2,3}\s*점?|AL|IH|IM\d?|IL|NH|NM|Level\s*\d|\d급)"
    r"(?:\s+(?P<date>\d{4}\s*[.\-/]\s*\d{1,2}\s*[.\-/]\s*\d{1,2}))?"
)

MIL_RE = re.compile(r"(육군|해군|공군|해병대|의무경찰|사회복무요원)\s+([가-힣]{1,4})(?:\s+([가-힣]{1,6}))?")
MIL_DATES_RE = re.compile(
    r"입대.*?(\d{4})\s*년\s*(\d{1,2})\s*월\s+(\d{4})\s*년\s*(\d{1,2})\s*월\s*(만기|의가사|의병|소집해제)?"
)
HOBBY_RE = re.compile(r"취\s*미\s*[:：]?\s+(.+?)\s+특\s*기\s*[:：]?\s+(.+)$")


def extract_fields(paras: list[tuple[int, str]]) -> list[Field]:
    out: list[Field] = []

    def add(key: str, value, idx: int):
        if value in (None, "", {}):
            return
        v = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
        f = Field(key, v.strip(), idx)
        if f not in out and not (key in SINGLE_KEYS and any(o.key == key for o in out)):
            out.append(f)

    for idx, text in paras:
        if (m := NAME_RE.search(text)) and not m.group(1).startswith(NAME_STOP):
            add("name", m.group(1), idx)
        if m := NAME_HANJA_RE.search(text):
            add("name_hanja", m.group(1), idx)
        if m := NAME_EN_RE.search(text):
            add("name_en", m.group(1), idx)
        if m := BIRTH_RE.search(text):
            add("birth", _ymd(m.group(1)), idx)
        if m := MOBILE_RE.search(text):
            add("phone", re.sub(r"\D", "", m.group(0)), idx)
        no_phone = re.sub(r"(?i)e-?mail\s*[:：]?", " ", MOBILE_RE.sub(" ", text))
        if m := EMAIL_RE.search(no_phone):
            add("email", re.sub(r"(?i)(?:https?|www)$", "", m.group(0)), idx)
        if m := ADDRESS_RE.search(text):
            add("address", m.group(0), idx)

        for m in HIGH_RE.finditer(text):
            if v := _strip_labels(m.group(1), "고등학교"):
                add("high_school", v, idx)
                if r := _range_near(text, m.start(), m.end()):
                    add("hs_admission", r[0], idx)
                    add("hs_graduation", r[1], idx)
                break
        for m in UNIV_RE.finditer(text):
            if v := _strip_labels(m.group(1), "대학교"):
                add("school", v, idx)
                for mm in MAJOR_RE.finditer(text, m.end()):
                    tail = "학과" if mm.group(1).endswith("학과") else "학부"
                    if mv := _strip_labels(mm.group(1), tail):
                        add("major", mv, idx)
                        break
                break
        if m := UNIV_DATES_RE.search(text):
            add("admission", _ym(m.group(1), m.group(2)), idx)
            add("graduation", _ym(m.group(3), m.group(4)), idx)
            if m.group(5):
                add("grad_status", m.group(5).strip("()"), idx)
        else:
            for m in UNIV_RE.finditer(text):
                if r := _range_near(text, m.start(), m.end()):
                    add("admission", r[0], idx)
                    add("graduation", r[1], idx)
                    break
        if (m := GPA_RE.search(text)) and float(m.group(1)) < float(m.group(2)):   # 「4.5/4.5」는 만점 칸
            add("gpa", f"{m.group(1)}/{m.group(2)}", idx)

        if "자격" in text or "발급기관" in text:
            body = CERT_HEADER_RE.sub(" ", text)
            for m in CERT_RE.finditer(body):
                date = m.group("date")
                add("cert", {
                    "name": m.group("name").strip(),
                    "issuer": m.group("issuer"),
                    "date": _ymd(date) if date[0].isdigit() else re.sub(r"\s+", " ", date),
                    "no": m.group("no") or "",
                }, idx)

        for m in LANG_RE.finditer(text):
            add("lang", {
                "test": re.sub(r"\s+", " ", m.group("test")),
                "score": re.sub(r"\s+", "", m.group("score")),
                "date": _ymd(m.group("date")) if m.group("date") else "",
            }, idx)

        if "병역" in text or "입대" in text:
            mil: dict = {}
            if m := MIL_RE.search(text):
                mil.update(branch=m.group(1), rank=m.group(2), specialty=m.group(3) or "")
            if m := MIL_DATES_RE.search(text):
                mil.update(start=_ym(m.group(1), m.group(2)), end=_ym(m.group(3), m.group(4)))
                if m.group(5):
                    mil["discharge"] = m.group(5)
            add("military", mil, idx)

        if m := HOBBY_RE.search(text):
            add("hobby", m.group(1), idx)
            add("specialty", m.group(2), idx)

    return out


def display_value(key: str, value: str) -> str:
    """화면에 보여줄 한 줄."""
    if key == "cert":
        d = json.loads(value)
        return " · ".join(x for x in (d["name"], d["issuer"], d["date"]) if x)
    if key == "lang":
        d = json.loads(value)
        return " · ".join(x for x in (d["test"], d["score"], d["date"]) if x)
    if key == "military":
        d = json.loads(value)
        parts = [d.get("branch", ""), d.get("rank", ""), d.get("specialty", "")]
        if d.get("start"):
            parts.append(f"{d['start']} ~ {d.get('end', '')}")
        if d.get("discharge"):
            parts.append(d["discharge"])
        return " ".join(p for p in parts if p)
    if key == "phone" and len(value) == 11:
        return f"{value[:3]}-{value[3:7]}-{value[7:]}"
    return value
