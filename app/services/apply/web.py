"""F-16 웹 지원서 칸 읽기 → 짝 맞추기 → 채우기.

칸을 읽고 넣는 일은 크롬 확장(`app/extension/content.js`)이 동생의 평소 크롬에서 한다. 여기는 짝 맞추기와 값.
1. 확장이 화면의 모든 칸(iframe 포함)을 읽어 보낸다: 이름표·종류·선택지·글자 수. 비밀번호 칸은 자리만, 값은 안 읽는다.
2. 짝 맞추기는 양식 채우기(F-14)와 같은 순서: 규칙 → 자소서 문항 글자 조각 → 남은 칸 이름표만 AI 1번.
   값(이름·연락처 …)은 AI 에 보내지 않고 앱이 로컬에서 넣는다.
3. 모르는 칸은 동생이 화면에서 적는다. 적은 값은 이름표 기준으로 기억해 다음 지원서에서 다시 쓴다.
4. 이미 적힌 칸, 파일 첨부, 체크박스(동의), 보안 문자는 건드리지 않는다. 제출 버튼은 누르지 않는다.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import date, datetime

from app.services.josa import attach
from app.db.settings import get_setting, set_setting
from app.services.forms import mapping
from app.services.forms.doc import FormField, QUESTION_RE

CAPTCHA_RE = re.compile(r"보안\s*문자|자동\s*입력\s*방지|captcha|인증\s*번호", re.I)
ANSWERS = "apply.answers"           # 이름표 → 동생이 적은 값(모든 지원서)
SCANS: dict[int, dict] = {}         # 공고 → 마지막으로 읽은 화면


@dataclass
class WebField:
    sjh: str
    label: str
    type: str
    tag: str = "input"
    name: str = ""
    section: str = ""
    maxlength: int | None = None
    required: bool = False
    value: str = ""
    options: list[str] = field(default_factory=list)
    ph: str = ""              # 칸 안 안내 글
    fmt: str = ""             # 달력 칸 날짜 모양(YM·YMD)
    search: str = ""          # 검색 창으로 고르는 칸이면 그 버튼 글(학교검색 …)
    off: bool = False         # 꺼진 칸(disabled). 앞 구분 칸을 골라야 켜진다
    picker: bool = False      # 누르면 달력이 뜨는 읽기 전용 날짜 칸. 앱이 못 넣어서 값만 알려 준다
    combo: bool = False       # 사이트가 만든 펼침 목록(div 단추 → 보기 목록). tag 는 select 로 온다
    kind: str = "text"        # text | essay | choice | skip
    skip: str = ""            # 건너뛰는 까닭
    row_no: int = 0
    issue: str = ""           # 확장이 관찰한 상태 코드만. 사이트 오류 문구/선택 코드 값은 받지 않는다

    def to_dict(self) -> dict:
        return asdict(self)


def norm_label(s: str) -> str:
    return re.sub(r"[\s\*·:：()\[\]（）_\-]|필수", "", s or "").lower()


def _classify(f: WebField) -> None:
    if f.type == "password":
        f.kind, f.skip, f.value = "skip", "비밀번호는 직접 입력해 주세요. 앱은 읽지도 저장하지도 않아요", ""
    elif f.type == "file":
        f.kind, f.skip = "skip", "파일은 직접 올려 주세요"
    elif f.type == "checkbox":
        f.kind, f.skip = "skip", "체크 칸(동의 등)은 직접 눌러 주세요"
    elif CAPTCHA_RE.search(f.label):
        f.kind, f.skip = "skip", "보안 문자·인증은 직접 입력해 주세요"
    elif f.tag == "select" or f.type == "radio":
        f.kind = "choice"
    elif f.tag == "textarea" and ((f.maxlength or 0) >= 200 or len(f.label) >= 15 or QUESTION_RE.search(f.label)):
        f.kind = "essay"
    if f.kind != "skip" and not f.label:
        f.kind, f.skip = "skip", "이름표가 없는 칸이에요"


def _rows(fields: list[WebField]) -> None:
    """자격증명·취득일처럼 같은 이름표가 여러 번 나오면 몇 번째 줄인지 적는다(자격 1·2 …)."""
    seen: dict[tuple[str, str], int] = {}
    for f in fields:
        if f.kind == "skip":
            continue
        base = norm_label(f.label)
        if mapping._lookup(mapping.CERT_COLS, f.label) or mapping._lookup(mapping.LANG_COLS, f.label):
            k = (f.section, base)
            seen[k] = seen.get(k, 0) + 1
            f.row_no = seen[k]


def fields_from(raw: list[dict]) -> list[WebField]:
    """확장이 읽어 보낸 칸 목록 → WebField. 비밀번호 값은 확장이 안 보내지만 여기서도 한 번 더 비운다."""
    out: list[WebField] = []
    for r in raw or []:
        if not isinstance(r, dict) or not r.get("sjh"):
            continue
        d = {k: r.get(k) for k in WebField.__dataclass_fields__ if k in r and k not in ("kind", "skip", "row_no")}
        d["label"] = str(d.get("label") or "").strip()[:300]
        # 「재학기간 [입학일] ~ [졸업일]」처럼 이름표는 묶음 이름이고 칸 안 안내 글이 진짜 이름인 경우
        ph = d["ph"] = str(r.get("ph") or "").strip()[:60]
        d["fmt"] = str(r.get("fmt") or "")[:4]
        d["search"] = str(r.get("search") or "")[:30]
        d["section"] = str(d.get("section") or "")[:100]
        if ph and mapping._lookup(mapping.RULES, ph) and not mapping._lookup(mapping.RULES, d["label"]):
            d["label"] = ph
        d["type"] = str(d.get("type") or "text").lower()
        d["off"] = bool(d.get("off"))
        d["picker"] = bool(d.get("picker"))
        d["combo"] = bool(d.get("combo"))
        d["issue"] = d.get("issue") if d.get("issue") in ("invalid", "unselected") else ""
        d["value"] = "" if d["type"] == "password" else str(d.get("value") or "")
        d["options"] = [str(o) for o in (d.get("options") or [])][:200]
        mx = d.get("maxlength")
        d["maxlength"] = mx if isinstance(mx, int) and mx > 0 else None
        out.append(WebField(**d))
    from app.services.profile import resume
    for f in out:
        _classify(f)
        # 이력서 묶음 안의 짧은 이름표 긴 글 칸(교육내용·활동내용·본인역할)은 자소서 문항이 아니라 장부 칸이다
        if f.kind == "essay":
            short = len(f.label) < 15 and not QUESTION_RE.search(f.label)
            if resume.question_column(f.label, f.section) or (short and (
                resume.key_by_name(f.name or "") or resume.key_by_label(f.label, f.section)
            )):
                f.kind = "text"
    _rows(out)
    return out


# ---------------------------------------------------------------- 짝 맞추기·값(로컬)

def _form_fields(fields: list[WebField]) -> list[FormField]:
    return [FormField(id=f.sjh, label=f.label[:120], kind="essay" if f.kind == "essay" else "text",
                      required=f.required, limit=f.maxlength, header=f.section, row_no=f.row_no)
            for f in fields if f.kind != "skip"]


def _cred_value(conn, key: str) -> str | None:
    from app.services.profile import credentials
    items = credentials.all_items(conn)
    if not items:
        return None
    kind, n, col = key.split(".")
    rows = items["certs" if kind == "cert" else "langs"]
    if int(n) > len(rows):
        return None
    return rows[int(n) - 1].get(col) or None


def value_of(conn, key: str, prof: dict) -> str | None:
    if key in ("gpa.score", "gpa.max"):   # 학점 「3.95/4.5」를 점수 칸·만점 칸으로 나눈다
        g = mapping.value_for(conn, "gpa", prof) or ""
        parts = g.split("/")
        return (parts[0] if key == "gpa.score" else (parts[1] if len(parts) > 1 else None)) or None
    if key.startswith(("cert.", "lang.")):
        v = _cred_value(conn, key)
        if v is not None:
            return v
    return mapping.value_for(conn, key, prof)


def key_value(conn, key: str | None, res_items: dict, prof: dict) -> str | None:
    """키 하나의 값. 웹 지원서와 문서 양식이 같이 쓴다(값은 늘 이 PC 장부에서)."""
    from app.services.profile import resume
    if not key:
        return None
    if key.startswith("r.") and "~" in key:   # 「기간」 한 칸: 시작일~종료일 두 칸을 이어서
        head, end = key.split("~", 1)
        a = resume.value(res_items, head)
        b = resume.value(res_items, head.rsplit(".", 1)[0] + "." + end)
        return f"{a or ''} ~ {b or ''}".strip(" ~") if (a or b) else None
    rk = resume.r_key(key) if key.startswith(("cert.", "lang.")) else None
    if key.startswith("r."):
        return resume.value(res_items, key)
    if rk and resume.rows_of(res_items, resume._split_key(rk)[0]):
        # 자격·어학 칸은 이름 칸(검색)과 발급기관·등록번호 칸이 같은 줄을 보게 장부 줄 하나(최근 것부터)로 읽는다
        return resume.value(res_items, rk)
    v = value_of(conn, key, prof)
    if not v and (rk := resume.r_key(key)):   # 기본 정보에 없으면 이력서 항목(전에 지원서에 적은 값 포함)에서
        v = resume.value(res_items, rk)
    if not v and key == "gpa":   # 학점 한 칸: 장부 대학교 줄의 평점/만점
        a, b = resume.value(res_items, "r.대학교.1.평점"), resume.value(res_items, "r.대학교.1.만점")
        v = f"{a} / {b}" if a and b else a
    return v


def _clean(f: WebField, value: str, marks: list[str]) -> str:
    """쓰지 말라는 기호를 뺀다. 자소서 문항은 동생이 쓴 글 그대로, 보기에서 고르는 칸은 보기 글 그대로 둔다."""
    from app.services.postings import rules
    if f.kind == "essay" or f.options or not marks:
        return value
    return rules.scrub(value, marks)


DATE_KEYS = ("admission", "graduation", "hs_admission", "hs_graduation", "birth")
YM_RE = re.compile(r"^(\d{4})-(\d{2})(?:-(\d{2}))?$")
PH_DATE_RE = re.compile(r"^(?:yyyy|YYYY)([.\-/]?)(?:mm|MM)(?:\1((?:dd|DD)))?$")


def _fit(f: WebField, value: str, key: str | None = None) -> str:
    """날짜 칸은 YYYY-MM-DD(월 칸은 YYYY-MM)로, 글자 칸의 날짜는 국내 지원서에 흔한 2019.03 모양으로 맞춘다."""
    if f.type in ("date", "month"):
        m = re.search(r"(\d{4})\D{0,3}(\d{1,2})(?:\D{0,3}(\d{1,2}))?", value)
        if m:
            y, mo, d = m.group(1), int(m.group(2)), int(m.group(3) or 1)
            return f"{y}-{mo:02d}" if f.type == "month" else f"{y}-{mo:02d}-{d:02d}"
    # 칸 안내 글이 날짜 모양을 알려 주면(「YYYY.MM」「YYYY-MM-DD」「YYYYMM」) 그 모양 그대로
    if (pm := PH_DATE_RE.match((f.ph or "").strip())) and (m := YM_RE.match(value.strip())):
        y, mo, d = m.groups()
        sep, day = pm[1], bool(pm[2])
        return sep.join([y, mo] + ([d or "01"] if day else []))
    if (key in DATE_KEYS or f.fmt or ((key or "").startswith("r.") and key.endswith((".start", ".end", ".date")))) and (m := YM_RE.match(value.strip())):
        y, mo, d = m.groups()
        if f.fmt == "YM":
            return f"{y}.{mo}"
        if f.fmt == "YMD":
            return f"{y}.{mo}.{d or '01'}"
        return f"{y}.{mo}.{d}" if d else f"{y}.{mo}"
    if f.options and (dp := _date_option(f.options, value)):
        return dp
    if f.maxlength and len(value) > f.maxlength and f.kind != "essay":
        return value[: f.maxlength]
    if f.options and (lv := _level(f.options, value) or _initials(f.options, value) or _years(f.options, value)):
        return lv
    return value


def _picker_day(value: str) -> str:
    """달력 칸에 고를 날짜: 2000-01-15, 일이 없으면 2000-01. 날짜가 아니면 빈 값."""
    m = re.search(r"(\d{4})\D{0,3}(\d{1,2})(?:\D{0,3}(\d{1,2}))?", value or "")
    if not m or not 1 <= int(m.group(2)) <= 12 or (m.group(3) and not 1 <= int(m.group(3)) <= 31):
        return ""
    y, mo = m.group(1), int(m.group(2))
    return f"{y}-{mo:02d}-{int(m.group(3)):02d}" if m.group(3) else f"{y}-{mo:02d}"


def date_part(options: list[str]) -> str | None:
    """「2015년 · 2016년 …」「1월 · 2월 …」처럼 날짜를 나눠 고르는 목록이면 Y·M·D."""
    nums = [int(m[1]) for o in options if (m := re.match(r"^\s*0?(\d{1,4})\s*[년월일]?\s*$", o))]
    if len(nums) < 5 or len(nums) < len([o for o in options if o.strip()]) - 1:
        return None
    if all(1900 <= n <= 2100 for n in nums):
        return "Y"
    if any(re.search(r"\d\s*년", o) for o in options):   # 「1년 · 2년 …」은 사용기간 보기
        return None
    if all(1 <= n <= 12 for n in nums):
        return "M"
    if all(1 <= n <= 31 for n in nums):
        return "D"
    return None


def _date_option(options: list[str], value: str) -> str | None:
    part = date_part(options)
    m = re.search(r"(\d{4})\D{1,3}(\d{1,2})(?:\D{1,3}(\d{1,2}))?", value or "")
    if not part or not m:
        return None
    want = int(m[{"Y": 1, "M": 2, "D": 3}[part]] or 0)
    return next((o for o in options if (x := re.match(r"^\s*0?(\d{1,4})", o)) and int(x[1]) == want), None)


def _years(options: list[str], value: str) -> str | None:
    """사용기간 보기가 「1년·2년 …·10년이상」인데 장부엔 기간(2022-02 ~ 2022-07)·「2년 6개월」로 적혀 있을 때."""
    yrs = {int(m[1]): o for o in options if (m := re.match(r"^\s*(\d+)\s*년\s*$", o))}
    if not yrs or value.strip() in options:
        return None
    if m := re.search(r"(\d{4})\D{1,3}(\d{1,2})\D*?~\s*(?:(\d{4})\D{1,3}(\d{1,2})|(현재|재직|진행))", value):
        today = date.today()
        y2, m2 = (int(m[3]), int(m[4])) if m[3] else (today.year, today.month)
        months = (y2 - int(m[1])) * 12 + m2 - int(m[2]) + 1
    elif m := re.search(r"(\d+)\s*년(?:\s*(\d+)\s*개월)?|(\d+)\s*개월", value):
        months = int(m[1]) * 12 + int(m[2] or 0) if m[1] else int(m[3])
    else:
        return None
    n = max(1, months // 12)
    if n in yrs:
        return yrs[n]
    if n > max(yrs):
        return next((o for o in options if re.search(rf"{max(yrs)}\s*년\s*이상|이상", o)), yrs[max(yrs)])
    return None


def _initials(options: list[str], value: str) -> str | None:
    """줄임말 값(OPIc 「IH」「IM2」·「AL」)을 낱말 첫 글자가 같은 보기(Intermediate High·Intermediate Mid 2·Advanced Low)로."""
    v = re.sub(r"\s", "", value).upper()
    if not re.fullmatch(r"[A-Z]{1,3}\d?", v):
        return None
    hits = [o for o in options if "".join(w[0] for w in re.findall(r"[A-Za-z]+|\d+", o)).upper() == v]
    return hits[0] if len(hits) == 1 else None


# 수준 목록(특급·고급·중급·초급·입문 / 상·중·하)에 장부의 다른 말(상·능숙·보통·기초 …)을 맞춘다
LEVELS = (r"^(상|상급|고급|능숙|우수|매우\s*잘함|advanced|high|fluent)$", r"^(중|중급|보통|중상|중하|intermediate|mid(dle)?)$",
          r"^(하|하급|초급|기초|미흡|beginner|low|basic)$")


def _level(options: list[str], value: str) -> str | None:
    v = re.sub(r"\s", "", value).lower()
    flat = [re.sub(r"\s", "", o).lower() for o in options]
    if not v or any(v == o or (len(o) > 1 and (v in o or o in v)) for o in flat):
        return None   # 그대로 맞는 보기가 있음
    for rx in LEVELS:
        if re.match(rx, v, re.I):
            for o, fo in zip(options, flat):
                if re.match(rx, fo, re.I):
                    return o
    return None


# 채용 솔루션 지원서는 칸 name 이 「highschool.entranceDate」「college[0].score」처럼 뜻을 담고 있다. 이름표보다 확실하다
NAME_HINTS = (
    (re.compile(r"high.?school.*(entrance|admission|enter)(?!\w*(type|code|kind|gubun))", re.I), "hs_admission"),
    (re.compile(r"high.?school.*graduat\w*date", re.I), "hs_graduation"),
    (re.compile(r"^(college|univ\w*)(\[0\])?\.(entrance|admission|enter)(?!\w*(type|code|kind|gubun))\w*", re.I), "admission"),
    (re.compile(r"^(college|univ\w*)(\[0\])?\.graduat\w*date", re.I), "graduation"),
    (re.compile(r"^(college|univ\w*)(\[0\])?\.(score|gpa|grade)$", re.I), "gpa.score"),
    (re.compile(r"^(college|univ\w*)(\[0\])?\.perfect\w*", re.I), "gpa.max"),
)


def _name_hint(f: WebField) -> str | None:
    for rx, key in NAME_HINTS:
        if rx.search(f.name or ""):
            return key
    return None


SHARED: dict[int, frozenset] = {}   # 공고 → 마지막으로 읽은 지원서에서 여러 칸이 같이 받은 이름표(그 이름표로는 기억도, 기억한 값 쓰기도 안 함)


def shared_labels(fields: list) -> frozenset:
    """한 화면에서 칸 하나를 가리키지 못하는 이름표: 종류가 다른 칸 여럿이 같이 받았거나(성명·라디오가 모두 「지원서 작성」),
    묶음 제목과 같은 이름표(이름표를 못 찾아 화면 제목을 받은 칸). 휴대폰 [010]-[1234]-[5678] 처럼 같은 글 칸이 잇단 건 칸 하나로 본다."""
    by: dict[str, set] = {}
    heads = set()
    for f in fields:
        if f.kind == "skip" or not f.label:
            continue
        by.setdefault(norm_label(f.label), set()).add((f.kind, f.type))
        heads |= {norm_label(h) for h in (f.section or "").split(" > ") if h.strip()}
    return frozenset(k for k, kinds in by.items() if len(kinds) > 1 or k in heads)


ASKED: dict[int, frozenset] = {}   # 공고 → 마지막으로 읽은 지원서가 따로 묻는 묶음(지원서에 적은 값을 같은 줄에 넣을 때 씀)


def _have(res_items, secs) -> str:
    """「자격증 6개·수상 3개」: 장부(지원서 칸이 읽는 줄, rows_of)에 있는 줄 수."""
    from app.services.profile import resume
    return "·".join(f"{s} {len(resume.rows_of(res_items, s))}개" for s in secs)


def resolve_keys(conn, pid, fields, provider, use_ai, fmap, entry) -> dict[str, str]:
    """화면 구조와 질문을 장부 키에 연결한다. 지원자 값은 이 단계에서 읽지 않는다."""
    from app.services.profile import resume

    ff = _form_fields(fields)
    # 1) 칸 name 이 뜻을 담고 있으면(highschool.entranceDate …) 그걸로
    known = {f.sjh: k for f in fields if f.kind != "skip" and (k := _name_hint(f))}
    # 2) 이력서 항목 칸 name(career[0].company …)
    known.update({f.sjh: k for f in fields if f.kind != "skip" and f.sjh not in known and (k := resume.key_by_name(f.name))})
    by_name = set(known)
    # 1.5) AI 화면 지도: 칸 → 기본 정보 키, 또는 이력 묶음.칸(몇 번째 줄인지는 화면 순서로 센다. 연·월·일 조각 목록은 한 줄)
    if fmap is not None:
        nth: dict[tuple[str, str], int] = {}
        last = None
        for f in fields:
            v = fmap.fields.get(f.sjh)
            if f.kind == "skip" or f.sjh in by_name or not v:
                continue
            if isinstance(v, tuple):
                if not (v == last and date_part(f.options) in ("M", "D")):
                    nth[v] = nth.get(v, 0) + 1
                last = v
                known[f.sjh] = f"r.{v[0]}.{nth[v]}.{v[1]}"
            else:
                known[f.sjh] = v
        by_name = set(known)
    # 1.6) 줄 적기 덩어리 한 줄: 나온 칸을 그 묶음 n 번째 줄로(규칙 → 못 맞춘 칸만 AI 1번)
    if entry:
        sec, n = str(entry.get("sec") or ""), int(entry.get("n") or 1)
        if sec in resume.SECTIONS:
            todo = []
            for f in fields:
                if f.kind == "skip" or f.sjh == entry.get("gate"):
                    continue
                k = resume.key_by_label(f.label, sec, n) or (resume.key_by_label(f.ph, sec, n) if f.ph else None)
                if k and k.startswith(f"r.{sec}."):
                    known[f.sjh] = k
                else:
                    todo.append(f)
            if todo and use_ai:
                from app.services.apply import formmap
                got = formmap.entry_columns(conn, sec, [x.label or x.ph for x in todo], provider)
                for i, col in got.items():
                    known[todo[i].sjh] = f"r.{sec}.{n}.{col}"
            by_name = set(known)
    # 3) 양식 채우기 규칙(이름·연락처·학교 …) → 자소서 문항
    known.update({k: v for k, v in mapping.rule_map(conn, pid, [x for x in ff if x.id not in known]).items()})
    # 4) 남은 칸은 이력서 표준표의 「묶음 제목 + 이름표」로. 같은 제목에 같은 이름표가 또 나오면 다음 줄
    seen: dict[tuple[str, str], int] = {}
    last = None
    for f in fields:
        if f.kind in ("skip", "essay"):
            continue
        # 같은 뜻의 질문은 표현이 달라도 같은 열의 다음 줄이다.
        hit = resume.question_column(f.label, f.section)
        k = (f.section, hit[1] if hit else norm_label(f.label))
        # 연·월·일로 나뉜 목록(「입학 연도 [2015년][2월]」)은 한 날짜라서 같은 줄로 센다
        if not (k == last and date_part(f.options) in ("M", "D")):
            seen[k] = seen.get(k, 0) + 1
        last = k
        # 양식 규칙이 이력서 칸으로 맞춘 것도 여기서 몇 번째 줄인지 다시 센다
        free = f.sjh not in known or (f.sjh not in by_name and known[f.sjh].startswith("r."))
        if free and (rk := resume.key_by_label(f.label, f.section, seen[k])):
            known[f.sjh] = rk
    if use_ai and fmap is None and not entry:
        known.update(mapping.ai_map(conn, pid, ff, known, provider))   # 지도가 없을 때만: 이미 맞춘 칸은 빼고 보낸다
    # 학점 한 칸 바로 뒤에 만점 칸이 따로 있으면(「[3.95] / [4.5▼]」) 앞 칸엔 점수만
    live = [f for f in fields if f.kind != "skip"]
    for a, b in zip(live, live[1:]):
        if known.get(a.sjh) == "gpa" and a.section == b.section and \
                (known.get(b.sjh) == "gpa.max" or str(known.get(b.sjh) or "").endswith(".만점") or "만점" in b.label):
            known[a.sjh] = "gpa.score"
            if known.get(b.sjh) in (None, "gpa"):
                known[b.sjh] = "gpa.max"
    return known


def plan(conn: sqlite3.Connection, pid: int, fields: list[WebField], provider=None, use_ai: bool = True,
         fmap=None, entry: dict | None = None) -> list[dict]:
    """칸마다 값과 상태. fmap: AI 화면 지도(formmap.FormMap)가 있으면 그게 먼저, 규칙은 지도가 모르는 칸에만.
    entry: 줄 적기 덩어리 한 줄({"sec", "n"}): 구분을 고른 뒤 나온 칸을 장부 그 묶음 n 번째 줄에 맞춘다."""
    from app.services.profile import resume
    from app.services.postings import rules
    marks = rules.marks_of(conn, pid)   # 자소서 규칙의 「가운뎃점(·) 쓰지 않기」 같은 기호는 이력서 값에서도 뺀다
    known = resolve_keys(conn, pid, fields, provider, use_ai, fmap, entry)
    prof = mapping._profile(conn)
    if any(k.startswith("r.") for k in known.values()):
        resume.refresh_auto(conn)
    res_items = resume.items(conn)
    res_items.asked = ASKED[pid] = resume.asked_of(known.values())   # 이 지원서가 따로 묻는 묶음(인턴 칸이 따로면 경력 칸에 인턴을 또 넣지 않음)
    answers = get_setting(conn, ANSWERS) or {}
    shared = SHARED[pid] = shared_labels(fields)
    labels = dict(mapping.catalog(conn, pid)) | {"gpa.score": "학점", "gpa.max": "학점 만점"}
    labels |= {k: resume.key_label(k) for k in known.values() if k.startswith("r.")}
    rows = []
    # 줄 적기 덩어리(entry_save): 구분 칸 하나가 장부 줄 수만큼 「구분 고르기 → 칸 채우기 → 저장 단추」를 맡는다
    gates: dict[str, dict] = {}
    quiet: dict[str, str] = {}
    for g in (fmap.groups if fmap is not None and not entry else []):
        if g.repeat != "entry_save":
            continue
        todo = []
        for sec in g.ledger:
            name = resume._name_col(sec)
            for i, r in enumerate(resume.rows_of(res_items, sec), 1):
                todo.append({"sec": sec, "n": i, "words": g.gate_words.get(sec) or [sec], "name": str(r.get(name) or "") if name else "",
                             **_line_marks(r)})
        # 구분 칸이 없으면(칸이 다 보이고 「채우고 저장」을 되풀이하는 경력사항 꼴) 덩어리 첫 칸이 줄 적기를 맡는다
        live = {x.sjh for x in fields if x.kind != "skip"}
        carrier = g.gate or next((x for x in g.fields if x in live), None)
        if not carrier:
            continue
        gates[carrier] = {"entry": todo[:30], "btn": g.button, "have": _have(res_items, g.ledger), "secs": g.ledger,
                          "gated": bool(g.gate)}
        if todo:
            for s in g.fields:
                if s != carrier:
                    quiet[s] = "구분을 고르면 앱이 한 줄씩 넣어요" if g.gate else "앱이 장부 줄마다 이 칸을 채우고 저장 단추를 눌러요"
    for f in fields:
        row = {"f": f.to_dict(), "key": None, "key_label": "", "value": "", "status": "skip", "why": f.skip}
        if f.sjh in gates:
            gi = gates[f.sjh]
            if gi["entry"]:
                row.update(status="ready", value=gi["entry"][0]["words"][0], entry=gi["entry"], entry_btn=gi["btn"], entry_gated=gi["gated"],
                           why=f"장부에 {gi['have']}가 있어요. " + ("구분을 골라 " if gi["gated"] else "") + "한 줄씩 넣고 저장 단추를 눌러요")
            else:
                row.update(status="none", why=f"내 이력에 {'·'.join(gi['secs'])} 줄이 없어요")
            rows.append(row)
            continue
        if f.sjh in quiet:
            row.update(status="none", why=quiet[f.sjh])
            rows.append(row)
            continue
        if f.kind == "skip":
            rows.append(row)
            continue
        if f.issue:
            row.update(status="ask", why={"invalid": "입력 형식이나 사이트 오류 표시를 확인해 주세요.",
                                          "unselected": "글자는 있지만 검색 결과 선택이 끝나지 않았어요. 직접 골라 주세요."}[f.issue])
            rows.append(row)
            continue
        if f.value.strip():
            row.update(status="filled", why="이미 적혀 있어요")
            rows.append(row)
            continue
        if POST_RE.search(f.search or ""):
            # 우편번호 창(주소 검색)은 사이트마다 다른 바깥 창이라 앱이 고르지 않는다. 본인이 골라 주면 상세 주소는 앱이 넣는다
            row.update(status="ask", why=f"「{f.search}」를 눌러 주소를 골라 주세요")
            rows.append(row)
            continue
        if f.kind != "essay" and PLEDGE_RE.search(f.label or ""):
            # 서약·동의(「…없음을 서약합니다」 예/아니오)는 본인이 읽고 고른다. 전에 고른 값이 있어도 넣지 않는다
            row.update(status="ask", why="내용을 읽고 직접 골라 주세요")
            rows.append(row)
            continue
        key = known.get(f.sjh)
        v = key_value(conn, key, res_items, prof)
        mine = None if norm_label(f.label) in shared else answers.get(norm_label(f.label))
        if key:
            row.update(key=key, key_label=labels.get(key, key), target=resume.edit_target(res_items, key))
        # 이름표로만 기억한 값(「만점기준 4.5」)은 어느 학교 칸인지 모른다: 장부에 그 묶음 줄이 없으면(대학원) 기억도 안 쓴다
        if not v and (gone := _not_in_history(res_items, key)):
            row.update(status="none", why=gone)   # 대학원·경력 3 처럼 장부에 그 줄이 없는 묶음: 채우지도 묻지도 않는다
            rows.append(row)
            continue
        if not v and not mine and f.off and f.kind != "essay":
            # 꺼진 칸(앞 구분 칸을 골라야 켜짐)인데 넣을 값도 없으면 묻지 않는다. 켜지면 화면을 다시 읽어 그때 본다
            row.update(status="none", why="꺼진 칸이에요. 켜지면 다시 볼게요")
            rows.append(row)
            continue
        if f.picker:
            # 달력으로만 고르는 칸: 장부에 날짜가 있으면 「차례대로 하기」가 달력을 열어 연도 → 월 → 일을 누른다(content.js S.calendar).
            # 값은 2000-01-15(일이 없으면 2000-01). 날짜가 아니거나 없으면 직접 고르게 한다(기억한 값은 쓰지 않는다)
            day = _picker_day(v) if v else ""
            if day:
                row.update(value=day, status="ready", why="달력을 열어 골라요", _raw=v)
            else:
                row.update(status="ask", why="달력에서 직접 골라 주세요" + (f" · 내 이력: {_fit(f, v, key)}" if v else ""))
        elif v:
            row.update(value=_clean(f, _fit(f, v, key), marks), status="ready", why="", _raw=v)
        elif mine:
            row.update(value=_clean(f, _fit(f, mine), marks), status="ready", why="전에 적은 값")
        else:
            if f.kind == "essay":
                why = "이 문항 답을 아직 안 썼어요" if key else "맞는 자소서 문항이 없어요"
            elif key and key.startswith("r."):
                why = f"내 이력의 {attach(labels[key], '이')} 비어 있어요. 직접 적은 뒤 장부에 반영할 수 있어요"
            elif key:
                why = f"내 기본 정보의 {attach(labels.get(key, key), '이')} 비어 있어요. 직접 적은 뒤 장부에 반영할 수 있어요"
            else:
                # 칸이 무엇을 묻는지 앱이 못 알아봄(자료가 없다는 뜻이 아님). 지도가 이 칸을 장부 묶음 덩어리 안에 두었으면 그 줄 수도
                g = fmap.group_of(f.sjh) if fmap is not None else None
                do = "골라 주면" if (f.options or f.combo or f.tag == "select" or f.type == "radio") else "적어 주면"
                if g:
                    why = f"앱이 이 칸이 무엇을 묻는지 못 알아봤어요 (장부에 {_have(res_items, g.ledger)}). {do}"
                elif fmap is not None and f.sjh in fmap.fields:
                    # AI 지도가 이 칸을 보고 내 자료(기본 정보·이력 묶음) 어디에도 없다고 했다: 회사만 묻는 질문(사내 교육 수료 여부 …)
                    why = f"이 회사만 묻는 질문이라 내 자료에 없어요. {do}"
                else:
                    why = f"앱이 이 칸이 무엇을 묻는지 못 알아봤어요. {do}"
            row.update(status="ask", why=why)
        if f.search and row["status"] == "ready":
            row["why"] = f"「{f.search}」 창에서 찾아 골라요"
            if v and (rk := key if (key or "").startswith("r.") else resume.r_key(key)):
                row["hint"] = resume.row_words(res_items, rk)   # 결과가 여럿(OPIc(영어)·OPIc(일본어))일 때 가릴 같은 줄 값
        rows.append(row)
    _pieces(rows)
    if use_ai:
        choose_options(conn, rows, res_items, provider)
        public_issuers(conn, rows, res_items, provider)
    return rows


def _split_value(raw: str, n: int, opts: list[list[str]]) -> list[str] | None:
    """한 값을 나뉜 칸 n개에 넣을 조각으로: 전화번호(010 | 1234 | 5678), 이메일(아이디 @ 도메인), 날짜(연 | 월 | 일)."""
    raw = raw.strip()
    if "@" in raw and n == 2:
        return raw.split("@", 1)
    nums = re.findall(r"\d+", raw)
    if len(nums) == 1 and 9 <= len(nums[0]) <= 11 and nums[0].startswith("0"):   # 01012345678
        d = nums[0]
        nums = [d[:3], d[3:-4], d[-4:]] if not d.startswith("02") else [d[:2], d[2:-4], d[-4:]]
    if len(nums) == n:
        return nums
    if n == 2 and len(nums) == 3 and opts[0]:   # 앞자리 목록 + 나머지 한 칸
        return [nums[0], nums[1] + nums[2]]
    return None


def _pieces(rows: list[dict]) -> None:
    """같은 이름표의 칸이 잇달아 여럿이면(휴대폰 [010]-[1234]-[5678], 이메일 [아이디]@[도메인], 생년월일 [연][월][일])
    한 값을 통째로 칸마다 넣지 않고 조각을 나눠 넣는다. 목록 칸은 그 조각과 같은 보기를 고른다."""
    # 이미 적힌 조각 칸(다시 읽었을 때 앞 칸만 채워져 있음)도 자리를 세야 남은 칸에 맞는 조각이 간다
    live = lambda x: x.get("_raw") or (x["status"] == "filled" and x["f"].get("kind") != "skip")
    i = 0
    while i < len(rows):
        r = rows[i]
        j = i + 1
        same = lambda x: (x["f"].get("label") == r["f"].get("label") and x["f"].get("section") == r["f"].get("section")
                          and (x["key"] == r["key"] or not (x.get("_raw") and r.get("_raw"))))
        while live(r) and j < len(rows) and live(rows[j]) and same(rows[j]):
            j += 1
        group = rows[i:j]
        raw = next((g["_raw"] for g in group if g.get("_raw")), None)
        key = next((g["key"] for g in group if g.get("_raw")), None) or ""
        # 몇 번째 줄 칸(r.자격증.2.취득일 · cert.2.date)은 줄마다 다른 값이라 조각이 아니다. 연락처·생일처럼 하나뿐인 값만
        if raw and len(group) > 1 and not re.search(r"\.\d+\.", key) and not any(date_part(g["f"].get("options") or []) for g in group):
            parts = _split_value(raw, len(group), [g["f"].get("options") or [] for g in group])
            if parts:
                for g, v in zip(group, parts):
                    if not g.get("_raw"):
                        continue
                    opts = g["f"].get("options") or []
                    if opts:
                        v = next((o for o in opts if o.strip() == v or (v.isdigit() and o.strip().lstrip("0") == v.lstrip("0") and o.strip().isdigit())), None) \
                            or next((o for o in opts if v.lower() in o.lower()), None)
                    if v:
                        g["value"] = v
                    else:
                        g.update(value="", status="ask", why="보기에서 직접 골라 주세요")
        i = j
    for r in rows:
        r.pop("_raw", None)


ISSUER_VERSION = "1"
ISSUER_PROMPT = """한국 지원서의 자격증·어학시험 칸입니다. 각 시험·자격의 발급(시행)기관 이름을 공식 이름으로 적어 주세요.
확실히 아는 것만 적고, 모르거나 여러 곳이 될 수 있으면 빼세요. 지어내지 마세요.

{items}

JSON 으로만 답하세요: {{"issuer": {{"1": "기관 이름", ...}}}}"""
# 발급기관은 자격 이름만 알면 정해지는 공개 정보다(SQLD → 한국데이터산업진흥원). 등록번호는 본인만 아는 값이라 묻는다
ISSUER_COLS = {"자격증": ("자격증명", "발급기관"), "공인외국어시험": ("시험명", "시행기관")}


def public_issuers(conn: sqlite3.Connection, rows: list[dict], res_items: dict, provider=None) -> None:
    """장부에 발급기관이 비어 있는 자격·어학 줄: 자격 이름만 AI 1번에 보내 공식 기관 이름을 받는다(캐시)."""
    from app.services.llm.client import LLMError, complete_json, pick_provider
    from app.services.profile import resume
    ask: list[tuple[dict, str]] = []
    for row in rows:
        key = row.get("key") or ""
        rk = key if key.startswith("r.") else resume.r_key(key) if key else None
        if row["status"] != "ask" or not rk or row["f"].get("tag") == "select":
            continue
        try:
            sec, n, col = resume._split_key(rk)
        except (ValueError, KeyError):
            continue
        name_col, org_col = ISSUER_COLS.get(sec, (None, None))
        if col != org_col and not (sec == "공인외국어시험" and col == "발급기관"):
            continue
        if name := resume.value(res_items, f"r.{sec}.{n}.{name_col}"):
            ask.append((row, name))
    if not ask:
        return
    prompt = ISSUER_PROMPT.format(items="\n".join(f"{i}: {v}" for i, (_, v) in enumerate(ask, 1)))
    try:
        data = complete_json(conn, provider or pick_provider(conn, "forms"), "web_issuer", ISSUER_VERSION, prompt)
    except LLMError:
        return
    got = (data or {}).get("issuer") if isinstance(data, dict) else None
    for k, v in (got or {}).items() if isinstance(got, dict) else []:
        try:
            row, _ = ask[int(str(k).strip()) - 1]
        except (ValueError, IndexError):
            continue
        if isinstance(v, str) and 2 <= len(v.strip()) <= 40:
            ml = row["f"].get("maxlength") or 0
            row.update(value=v.strip()[: ml] if ml else v.strip(), status="ready", why="자격 이름으로 알려진 발급기관을 넣어요. 맞는지 봐 주세요")


CHOOSE_VERSION = "1"
CHOOSE_PROMPT = """지원서의 목록 칸에서 알맞은 보기를 하나씩 고르세요.
각 줄은 「번호: 값 → 보기들」입니다. 값의 뜻에 가장 맞는 보기 글을 그대로 고르세요. 맞는 게 없으면 고르지 마세요.
예: 「Tableau → OA | 언어 | 그래픽 | 공학용 | 기타」라면 Tableau 는 데이터 시각화 도구라 보기에 따라 「기타」.

{items}

JSON 으로만 답하세요: {{"pick": {{"1": "보기 글", ...}}}}"""


def _norm(s: str) -> str:
    return re.sub(r"[\s\-.()·,/]", "", s or "").lower()


def _option_fits(options: list[str], value: str) -> bool:
    """확장의 목록 넣기(S.fill)가 이 값으로 보기를 찾을 수 있나: 같거나, 한쪽이 다른 쪽을 품음."""
    v = _norm(value)
    return bool(v) and any((o := _norm(x)) and (o == v or (i and (v in o or o in v))) for i, x in enumerate(options))


def choose_options(conn: sqlite3.Connection, rows: list[dict], res_items: dict, provider=None) -> None:
    """목록 칸에 넣을 말이 보기와 안 맞을 때(장부 「능숙함」 ↔ 보기 특급·고급 …), 또는 「구분」 칸을 이름으로 가려야 할 때
    (컴퓨터활용 구분: 목록에 없는 프로그램 Tableau) 값과 보기 글만 AI 1번에 보내 고른다. 개인 정보 칸은 안 보낸다."""
    from app.services.llm.client import LLMError, complete_json, pick_provider
    from app.services.profile import resume
    ask: list[tuple[dict, str, list[str]]] = []
    for row in rows:
        f = row["f"]
        opts = [o for o in (f.get("options") or [])[1:] if o.strip()][:40]   # 첫 보기는 「선택하세요」 같은 안내
        if f.get("tag") != "select" or not opts or SENSITIVE_RE.search(f.get("label") or ""):
            continue
        key = row.get("key") or ""
        if row["status"] == "ready" and not _option_fits(f["options"], row["value"]) and len(row["value"]) <= 40:
            ask.append((row, row["value"], opts))
        elif row["status"] == "ask" and key.startswith("r.") and key.endswith(".구분"):
            sec, n, _ = resume._split_key(key)
            name_col = resume._NAME_COL.get(sec)
            if name_col and (name := resume.value(res_items, f"r.{sec}.{n}.{name_col}")):
                ask.append((row, f"{sec} {name}", opts))
    if not ask:
        return
    prompt = CHOOSE_PROMPT.format(items="\n".join(f"{i}: {v} → {' | '.join(o)}" for i, (_, v, o) in enumerate(ask, 1)))
    try:
        data = complete_json(conn, provider or pick_provider(conn, "forms"), "web_choose", CHOOSE_VERSION, prompt)
    except LLMError:
        return
    picks = (data or {}).get("pick") if isinstance(data, dict) else None
    for k, v in (picks or {}).items() if isinstance(picks, dict) else []:
        try:
            row, _, opts = ask[int(str(k).strip()) - 1]
        except (ValueError, IndexError):
            continue
        if isinstance(v, str) and v.strip() in opts:
            row.update(value=v.strip(), status="ready", why="보기 중에서 AI 가 골랐어요")


ROW_NAME_RE = re.compile(r"^([A-Za-z]\w*)\[(\d+)\]\.")


def more_rows(conn: sqlite3.Connection, rows: list[dict], fmap=None) -> list[dict]:
    """장부 줄이 화면 줄보다 많은 반복 묶음(license[0]… 1줄인데 자격증 3개). 확장이 「+」를 그만큼 눌러 줄을 만든다.
    AI 화면 지도가 「+를 누르고 채우는 덩어리(add_button)」와 그 단추를 짚었으면 그 단추로(btn), 아니면 확장이 단추를 찾는다."""
    from app.services.profile import resume
    res_items = resume.items(conn)
    res_items.asked = resume.asked_of(r.get("key") for r in rows)
    mapped = []
    for g in (fmap.groups if fmap is not None else []):
        if g.repeat != "add_button" or not g.button:
            continue
        inside = set(g.fields)
        have = 0
        for r in rows:
            k = r.get("key") or ""
            rk = k if k.startswith("r.") else resume.r_key(k) if k else None
            if r["f"]["sjh"] in inside and rk:
                try:
                    sec, n, _ = resume._split_key(rk)
                except (ValueError, KeyError):
                    continue
                if sec in g.ledger:
                    have = max(have, n)
        want = min(sum(len(resume.rows_of(res_items, s)) for s in g.ledger), 10)
        if want > have and inside:
            mapped.append({"prefix": "", "sjh": next(iter(inside)), "add": want - have, "section": g.ledger[0],
                           "btn": g.button, "secs": g.ledger})
    groups: dict[str, dict] = {}
    for r in rows:
        f, key = r["f"], r.get("key") or ""
        m = ROW_NAME_RE.match(f.get("name") or "")
        rk = key if key.startswith("r.") else resume.r_key(key) if key else None
        if not rk:
            continue
        try:
            sec, n, _ = resume._split_key(rk)
        except (ValueError, KeyError):
            continue
        # 칸 name 이 없는 화면(React 지원서)은 묶음 제목 + 장부 묶음으로 가르고 몇 번째 줄인지는 앱이 맞춘 번호로 센다
        gk, prefix, idx = (m[1], m[1], int(m[2]) + 1) if m else (f"§{f.get('section')}|{sec}", "", n)
        g = groups.setdefault(gk, {"prefix": prefix, "sec": sec, "have": 0, "sjh": f["sjh"]})
        if idx >= g["have"]:
            g["have"], g["sjh"] = idx, f["sjh"]
    out = []
    for g in groups.values():
        want = min(len(resume.rows_of(res_items, g["sec"])), 10)
        if want > g["have"] and not any(g["sec"] in m["secs"] for m in mapped):
            out.append({"prefix": g["prefix"], "sjh": g["sjh"], "add": want - g["have"], "section": g["sec"]})
    return mapped + out


def _not_in_history(res_items: dict, key: str | None) -> str:
    """장부가 읽는 이력 묶음(학력·경력·자격 …)에 그 번째 줄이 없으면 까닭. 직접 적는 묶음(희망 조건 …)은 묻는다."""
    from app.services.profile import resume
    cred = bool(key and key.startswith(("cert.", "lang.")))
    if cred:
        key = resume.r_key(key)
    if not key or not key.startswith("r."):
        return ""
    try:
        sec, n, _ = resume._split_key(key)
    except (ValueError, KeyError):
        return ""
    meta = resume.SECTIONS.get(sec)
    if not meta or meta.how != "ai":
        return ""
    have = len(resume.rows_of(res_items, sec))
    if n <= have or (cred and not have):   # 자격·어학은 장부 줄이 없으면 기본 정보 목록을 보므로 모른다
        return ""
    return f"내 이력에 {attach(sec, '이')} 없어요" if not have else f"내 이력의 {attach(sec, '은')} {have}개예요"


SENSITIVE_RE = re.compile(r"비밀|password|주민|외국인\s*등록|계좌|카드\s*번호|인증\s*번호|보안\s*문자", re.I)


def remember(conn, label: str, value: str) -> None:
    if not value.strip() or SENSITIVE_RE.search(label or ""):
        return
    answers = get_setting(conn, ANSWERS) or {}
    answers[norm_label(label)] = value.strip()
    set_setting(conn, ANSWERS, answers)


POST_RE = re.compile(r"우편\s*번호|zip|post\s*code", re.I)
PLEDGE_RE = re.compile(r"서약|동의\s*(합니다|하십니까|여부)|사실과\s*(다름|다를)|확인\s*하였|허위", re.I)
CONSENT_RE = re.compile(r"동의|약관|개인\s*정보|수집|이용|제3자|privacy|agree", re.I)
CONTACT_KEYS = ("name", "phone", "email", "birth")


def summary(rows: list[dict]) -> dict:
    c = {"ready": 0, "ask": 0, "skip": 0, "filled": 0, "none": 0}
    for r in rows:
        c[r["status"]] = c.get(r["status"], 0) + 1
    return c


def entry_steps(rows: list[dict]) -> dict | None:
    """지원서 시작 화면(개인정보 동의 + 이름·휴대폰·이메일·비밀번호로 지원서 만들기·로그인)이면 할 일 목록.
    동의·비밀번호·본인 인증은 동생이 직접, 이름·연락처는 앱이 채운다. 해당 없으면 None."""
    pw = [r for r in rows if r["f"]["type"] == "password"]
    consent = [r for r in rows if r["f"]["type"] == "checkbox" and CONSENT_RE.search(r["f"]["label"] or "")]
    if not pw and not consent:
        return None
    if any(r["f"]["kind"] == "essay" for r in rows) or sum(r["status"] in ("ready", "ask") for r in rows) > 6:
        return None   # 자소서·긴 지원서가 같이 있는 화면은 지원서 화면으로 본다
    mine = [r for r in rows if r["status"] in ("ready", "filled", "ask") and r["f"]["type"] not in ("checkbox", "password")]
    return {
        "consent": len(consent), "consent_done": sum(r["f"]["value"] == "체크함" for r in consent),
        "password": len(pw),
        "mine": [r["f"]["label"][:20] for r in mine][:6],
        "mine_ready": sum(r["status"] == "ready" for r in mine),
        "verify": any(CAPTCHA_RE.search(r["f"]["label"] or "") for r in rows),
    }


LIMIT_RE = re.compile(r"\s*[(\[]?\s*(?:최대\s*)?(?:공백\s*포함\s*)?(\d[\d,]*)\s*자\s*(?:이내|이하|내외|까지)?[^)\]]*[)\]]?\s*$")


def _question(label: str) -> tuple[str, int | None]:
    """이름표 → (문항 글, 이름표에 적힌 글자 수). 끝의 필수 표시(*·★)와 「(최대 800자)」는 뗀다."""
    text = re.sub(r"[\s*★]+$", "", label).strip()
    limit = None
    m = LIMIT_RE.search(text)
    if m:
        limit = int(m.group(1).replace(",", ""))
        text = re.sub(r"[\s*★]+$", "", text[: m.start()]).strip()
    return text, limit


def _same_q(a: str) -> str:
    return re.sub(r"[\s*★]+", "", a)


def essays_from(fields: list[WebField]) -> list[dict]:
    """「이 화면의 자소서 문항 가져오기」: 긴 글 칸의 이름표를 문항으로. 글자 수는 칸 maxlength·옆 글자 수 표시 → 이름표 순."""
    out = []
    for f in fields:
        if f.kind == "essay" and len(f.label) >= 5:
            text, limit = _question(f.label)
            out.append({"text": text, "char_limit": f.maxlength or limit})
    return out


def import_essays(conn, pid: int, fields: list[WebField]) -> int:
    """새 문항은 더하고, 이미 있는 문항(필수 표시만 다른 것 포함)은 글자 수가 비어 있으면 채우고 끝의 필수 표시를 뗀다."""
    rows = {_same_q(r[1]): (r[0], r[1], r[2]) for r in conn.execute(
        "SELECT id, text, char_limit FROM essay_questions WHERE posting_id = ?", (pid,))}
    n = conn.execute("SELECT COALESCE(MAX(no), 0) FROM essay_questions WHERE posting_id = ?", (pid,)).fetchone()[0]
    added = 0
    for q in essays_from(fields):
        old = rows.get(_same_q(q["text"]))
        if old:
            qid, text, limit = old
            if (not limit and q["char_limit"]) or text != q["text"]:
                conn.execute("UPDATE essay_questions SET char_limit = COALESCE(char_limit, ?), text = ? WHERE id = ?",
                             (q["char_limit"], q["text"], qid))
            continue
        n += 1
        conn.execute("INSERT INTO essay_questions(posting_id, no, text, char_limit, source) VALUES (?, ?, ?, ?, 'paste')",
                     (pid, n, q["text"], q["char_limit"]))
        rows[_same_q(q["text"])] = (None, q["text"], q["char_limit"])
        added += 1
    conn.commit()
    return added


def store_scan(pid: int, url: str, fields: list[WebField], rows: list[dict]) -> dict:
    SCANS[pid] = {"url": url, "fields": fields, "rows": rows, "at": datetime.now().strftime("%H:%M")}
    return SCANS[pid]



def ai_could_help(rows: list[dict]) -> bool:
    """AI 화면 지도가 더 채울 수 있는 칸이 남았나. 다 적혔거나 남은 게 동의 체크·파일·비밀번호뿐이면 AI 를 기다리게 하지 않는다."""
    for r in rows:
        f = r.get("f") or {}
        if r.get("status") in ("filled", "skip") or f.get("type") in ("checkbox", "file", "password"):
            continue
        if r.get("status") == "ready" and not r.get("entry"):
            continue
        return True
    return False



def _line_marks(row: dict) -> dict:
    """이미 화면에 쌓인 줄인지 알아보는 표시: 기관과 연월. 장부엔 「SQLD」, 화면엔 「SQL 개발자」처럼 이름이 달라도
    기관과 연월이 한 줄에 같이 있으면 같은 줄이다(패널 fill_lines)."""
    org = next((str(v) for c, v in row.items() if not c.startswith("_") and isinstance(v, str) and v.strip()
                and re.search(r"기관|주최|주관|수여|회사명|학교명", c)), "")
    ym = ""
    for c, v in row.items():
        if not c.startswith("_") and isinstance(v, str) and (m := re.search(r"((?:19|20)\d{2})\D{0,3}(\d{1,2})", v)) and re.search(r"일|월|기간|날짜", c):
            ym = m[1] + m[2].zfill(2)
            break
    return {"org": org.strip()[:40], "ym": ym}
