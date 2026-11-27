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
    "high_school", "school", "major", "admission", "graduation", "grad_status", "gpa",
    "military", "hobby", "specialty",
)
MULTI_KEYS = ("cert", "lang")

LABELS = {
    "name": "이름", "name_hanja": "한자 이름", "name_en": "영문 이름", "birth": "생년월일", "phone": "휴대폰", "email": "이메일",
    "address": "주소", "high_school": "고등학교", "school": "대학교", "major": "전공",
    "admission": "입학", "graduation": "졸업", "grad_status": "졸업 구분", "gpa": "학점",
    "military": "병역", "hobby": "취미", "specialty": "특기", "cert": "자격증", "lang": "어학",
}


@dataclass(frozen=True)
class Field:
    key: str
    value: str  # 목록형·구조형 값은 JSON 문자열
    para_idx: int


def _sp(word: str) -> str:
    """'성명' → '성\\s*명' (지원서 표에서 글자 사이를 띄워 쓰는 경우)."""
    return r"\s*".join(map(re.escape, word))


def _ym(y: str, m: str) -> str:
    return f"{int(y):04d}-{int(m):02d}"


def _ymd(s: str) -> str:
    y, m, d = re.split(r"\s*[.\-/년월일]\s*", s.strip().rstrip("일"))[:3]
    return f"{int(y):04d}-{int(m):02d}-{int(d):02d}"


NAME_RE = re.compile(_sp("성명") + r"\s*[:：]?\s*(?:\[한글\]\s*)?([가-힣]{2,4})(?![가-힣])")
NAME_HANJA_RE = re.compile(r"\[한자\]\s*([\u4e00-\u9fff]{2,4})")
NAME_EN_RE = re.compile(r"\[영문\]\s*([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){1,2})")
BIRTH_RE = re.compile(_sp("생년월일") + r"\s*[:：]?\s*(\d{4}\s*[년./-]\s*\d{1,2}\s*[월./-]\s*\d{1,2})")

HIGH_RE = re.compile(r"([가-힣]{2,}고등학교)")
UNIV_RE = re.compile(r"([가-힣]{2,}대학교)")
MAJOR_RE = re.compile(r"([가-힣]{2,}(?:학과|학부))(?![가-힣])")
UNIV_DATES_RE = re.compile(
    r"대학교?\s+(\d{4})\s*년\s*(\d{1,2})\s*월\s+(\d{4})\s*년\s*(\d{1,2})\s*월\s*(\((?:졸업예정|졸업|수료|재학|휴학)\))?"
)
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
        if m := NAME_RE.search(text):
            add("name", m.group(1), idx)
        if m := NAME_HANJA_RE.search(text):
            add("name_hanja", m.group(1), idx)
        if m := NAME_EN_RE.search(text):
            add("name_en", m.group(1), idx)
        if m := BIRTH_RE.search(text):
            add("birth", _ymd(m.group(1)), idx)
        if m := MOBILE_RE.search(text):
            add("phone", re.sub(r"\D", "", m.group(0)), idx)
        if m := EMAIL_RE.search(text):
            add("email", m.group(0), idx)
        if m := ADDRESS_RE.search(text):
            add("address", m.group(0), idx)

        if m := HIGH_RE.search(text):
            add("high_school", m.group(1), idx)
        if m := UNIV_RE.search(text):
            add("school", m.group(1), idx)
            if mm := MAJOR_RE.search(text, m.end()):
                add("major", mm.group(1), idx)
        if m := UNIV_DATES_RE.search(text):
            add("admission", _ym(m.group(1), m.group(2)), idx)
            add("graduation", _ym(m.group(3), m.group(4)), idx)
            if m.group(5):
                add("grad_status", m.group(5).strip("()"), idx)
        if m := GPA_RE.search(text):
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
