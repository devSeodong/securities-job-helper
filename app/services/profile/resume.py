"""이력서 항목: 지원서·양식에 흔히 나오는 묶음(학력·경력·프로젝트·어학·자격·수상·교육 …)을 정해진 칸으로.

- 기본 정보에서 바로 아는 것(학력·병역)과 자격증·어학 시험은 앱이 그대로 옮긴다(AI 없음, source='auto').
- 경력·프로젝트·외국어 활용·컴퓨터 활용·수상·교육 이수·대외활동·해외 경험은 경험 카드(가린 글)를 AI 1번으로
  나눠 담는다(source='ai'). 경험 카드가 바뀌면 「다시 정리」만 띄우고 저절로 부르지 않는다.
- 동생이 고친 줄은 source='user' 로 남고, 다시 정리해도 덮지 않는다.
지원서 채우기(`apply.web`)와 양식 채우기는 이 표만 보고 「경력 1 회사명」처럼 넣는다.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3

from app.db.settings import get_setting, set_setting
from app.services.llm.client import LLMError, complete_json, pick_provider

VERSION = "resume-v1"   # 프롬프트를 바꾸면 올린다
MAX_CARDS = 60

# 묶음 → (화면 이름, [(칸, 화면 이름)])
SECTIONS: dict[str, tuple[str, list[tuple[str, str]]]] = {
    "education": ("학력", [("level", "구분"), ("school", "학교"), ("campus", "본교/분교"), ("location", "소재지"),
                           ("degree", "학위"), ("entry", "입학 구분"), ("status", "졸업 구분"), ("start", "입학"),
                           ("end", "졸업"), ("major", "전공"), ("major2", "복수·부전공"), ("track", "계열"),
                           ("day_night", "주간/야간"), ("gpa", "평점"), ("gpa_max", "만점")]),
    "career": ("경력", [("kind", "고용형태"), ("company", "회사명"), ("department", "부서"), ("position", "직급"),
                        ("start", "입사"), ("end", "퇴사"), ("working", "재직/퇴사"), ("task", "담당업무"),
                        ("leave_reason", "퇴직 사유")]),
    "project": ("프로젝트", [("name", "프로젝트명"), ("client", "발주처"), ("workplace", "근무처"), ("start", "시작"),
                            ("end", "끝"), ("contribution", "기여도(%)"), ("role", "역할"), ("comment", "내용")]),
    "lang_test": ("공인외국어시험", [("test", "시험"), ("score", "점수·등급"), ("date", "취득일"), ("no", "등록번호")]),
    "lang_skill": ("외국어 활용 능력", [("language", "언어"), ("speaking", "회화"), ("writing", "작문"), ("reading", "독해")]),
    "license": ("자격증", [("name", "자격증명"), ("issuer", "발급기관"), ("no", "등록번호"), ("date", "취득일")]),
    "software": ("컴퓨터 활용", [("category", "구분"), ("name", "프로그램"), ("level", "수준"), ("period", "사용 기간")]),
    "award": ("수상", [("name", "상훈명"), ("org", "수여기관"), ("date", "수상일"), ("comment", "수상 내역")]),
    "course": ("교육 이수", [("name", "과정명"), ("org", "교육기관"), ("start", "시작"), ("end", "끝"),
                            ("hours", "교육 시간"), ("comment", "주요 내용")]),
    "activity": ("대외활동", [("name", "활동명"), ("org", "기관·단체"), ("role", "역할"), ("start", "시작"),
                             ("end", "끝"), ("comment", "내용")]),
    "oversea": ("해외 경험", [("purpose", "목적"), ("country", "국가"), ("start", "출국"), ("end", "입국"),
                             ("comment", "내용")]),
    "military": ("병역", [("status", "병역 구분"), ("branch", "군별"), ("rank", "계급"), ("specialty", "병과"),
                         ("start", "입대"), ("end", "전역"), ("discharge", "전역 사유")]),
}
AI_SECTIONS = ("career", "project", "lang_skill", "software", "award", "course", "activity", "oversea")
DATE_COLS = ("start", "end", "date")

PROMPT = """아래는 지원자의 경험 카드야. 이력서 칸에 넣을 수 있게 묶음별로 나눠 담아 줘.
- 카드에 없는 값은 지어내지 말고 빈 문자열. 날짜는 YYYY-MM(일까지 있으면 YYYY-MM-DD).
- 한 카드가 여러 묶음에 들어갈 수 있어(예: 공모전 수상 → award 와 project). 어디에도 안 맞으면 빼.
- 수준(회화·작문·독해·컴퓨터)은 상·중·하 중 하나, 카드에 근거가 없으면 빈 문자열.
- card 에는 카드 번호(E번호의 숫자)를 적어.
묶음과 칸:
{schema}
카드:
{cards}
JSON 하나만 답해: {{"career": [{{"card": 1, ...}}], "project": [], "lang_skill": [], "software": [], "award": [], "course": [], "activity": [], "oversea": []}}"""


def cols(section: str) -> list[str]:
    return [c for c, _ in SECTIONS[section][1]]


def col_label(section: str, col: str) -> str:
    return dict(SECTIONS[section][1]).get(col, col)


# ---------------------------------------------------------------- 저장·읽기

def items(conn: sqlite3.Connection) -> dict[str, list[dict]]:
    """묶음 → 줄 목록(각 줄: 칸 값 + _id·_source·_exp)."""
    out: dict[str, list[dict]] = {s: [] for s in SECTIONS}
    for r in conn.execute("SELECT id, section, data_json, source, exp_id FROM resume_items ORDER BY section, pos, id"):
        if r["section"] not in out:
            continue
        d = {c: "" for c in cols(r["section"])} | json.loads(r["data_json"] or "{}")
        out[r["section"]].append(d | {"_id": r["id"], "_source": r["source"], "_exp": r["exp_id"]})
    return out


def _clean(section: str, data: dict) -> dict:
    return {c: str(data.get(c) or "").strip()[:200] for c in cols(section)}


def save_item(conn: sqlite3.Connection, item_id: int | None, section: str, data: dict) -> int:
    """동생이 고치거나 더한 줄. source='user' 라 다시 정리해도 남는다."""
    if section not in SECTIONS:
        raise KeyError(section)
    d = json.dumps(_clean(section, data), ensure_ascii=False)
    if item_id:
        conn.execute("UPDATE resume_items SET data_json = ?, source = 'user', updated_at = datetime('now') WHERE id = ?",
                     (d, item_id))
    else:
        pos = conn.execute("SELECT COALESCE(MAX(pos), 0) + 1 FROM resume_items WHERE section = ?", (section,)).fetchone()[0]
        item_id = conn.execute("INSERT INTO resume_items(section, pos, data_json, source) VALUES (?, ?, ?, 'user')",
                               (section, pos, d)).lastrowid
    conn.commit()
    return item_id


def delete_item(conn: sqlite3.Connection, item_id: int) -> None:
    """지운 줄은 다시 정리해도 살아나지 않게 숨김으로 남긴다(source='hidden')."""
    conn.execute("UPDATE resume_items SET source = 'hidden' WHERE id = ?", (item_id,))
    conn.commit()


def _replace(conn: sqlite3.Connection, section: str, source: str, rows: list[dict]) -> None:
    """그 묶음의 source 줄을 새로 바꾼다. 동생이 고친 줄·지운 줄과 같은 경험 카드에서 나온 건 다시 넣지 않는다."""
    kept = conn.execute("SELECT exp_id, data_json FROM resume_items WHERE section = ? AND source IN ('user', 'hidden')",
                        (section,)).fetchall()
    kept_exp = {r["exp_id"] for r in kept if r["exp_id"]}
    kept_keys = {_key(section, json.loads(r["data_json"] or "{}")) for r in kept}
    conn.execute("DELETE FROM resume_items WHERE section = ? AND source = ?", (section, source))
    for pos, row in enumerate(rows, 1):
        exp = row.pop("_exp", None)
        data = _clean(section, row)
        if not any(data.values()) or (exp and exp in kept_exp) or _key(section, data) in kept_keys:
            continue
        conn.execute("INSERT INTO resume_items(section, pos, data_json, source, exp_id) VALUES (?, ?, ?, ?, ?)",
                     (section, pos, json.dumps(data, ensure_ascii=False), source, exp))


def _key(section: str, data: dict) -> str:
    first = next((data.get(c) for c in ("company", "name", "school", "test", "language", "status") if data.get(c)), "")
    return section + ":" + re.sub(r"\s", "", str(first))


# ---------------------------------------------------------------- 앱이 바로 아는 것(AI 없음)

def refresh_auto(conn: sqlite3.Connection) -> None:
    """기본 정보·자격증·어학 시험에서 학력·병역·자격증·공인외국어시험 줄을 만든다. 화면을 열 때마다 싸게 돈다."""
    from app.services.forms.mapping import _profile
    from app.services.profile import credentials
    prof = _profile(conn)
    one = lambda k: (prof.get(k) or [""])[0]   # noqa: E731
    edu = []
    if one("high_school"):
        edu.append({"level": "고등학교", "school": one("high_school"), "start": one("hs_admission"),
                    "end": one("hs_graduation"), "status": "졸업" if one("hs_graduation") else ""})
    if one("school"):
        gpa, gmax = (one("gpa").split("/") + [""])[:2] if one("gpa") else ("", "")
        edu.append({"level": "대학교", "school": one("school"), "degree": "학사", "major": one("major"),
                    "start": one("admission"), "end": one("graduation"), "status": one("grad_status"),
                    "gpa": gpa, "gpa_max": gmax})
    _replace(conn, "education", "auto", edu)
    mil = one("military")
    if mil:
        d = json.loads(mil)
        _replace(conn, "military", "auto", [{"status": "군필" if d.get("end") else "", **d}])
    cred = credentials.all_items(conn) or {}
    certs = cred.get("certs") or [json.loads(x) for x in prof.get("cert", [])]
    langs = cred.get("langs") or [json.loads(x) for x in prof.get("lang", [])]
    _replace(conn, "license", "auto", [{"name": c.get("name"), "issuer": c.get("issuer"), "date": c.get("date"),
                                        "no": c.get("no")} for c in certs])
    _replace(conn, "lang_test", "auto", [{"test": x.get("test"), "score": x.get("score"), "date": x.get("date")}
                                         for x in langs])
    conn.commit()


# ---------------------------------------------------------------- 경험 카드 → AI 1번

def _cards(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT id, title, period, role, situation, action, result, category FROM experiences "
        "WHERE status = 'ok' ORDER BY id LIMIT ?", (MAX_CARDS,)).fetchall()


def input_hash(conn: sqlite3.Connection) -> str:
    h = hashlib.sha256(VERSION.encode())
    for r in _cards(conn):
        h.update(json.dumps([r[k] for k in r.keys()], ensure_ascii=False).encode())
    return h.hexdigest()


def stale(conn: sqlite3.Connection) -> bool:
    """경험 카드가 있고, 마지막으로 정리한 뒤 바뀌었으면 True."""
    return bool(_cards(conn)) and get_setting(conn, "resume.hash") != input_hash(conn)


def build(conn: sqlite3.Connection, provider=None) -> str:
    """경험 카드를 이력서 묶음으로 나눠 담는다. 같은 카드면 캐시로 AI 를 다시 부르지 않는다."""
    refresh_auto(conn)
    rows = _cards(conn)
    if not rows:
        return "경험 카드가 아직 없어요. 「내 경험」에서 경험 장부를 먼저 만들어 주세요."
    cards = "\n".join(
        f"E{r['id']} [{r['category'] or '분류 전'}] {r['title']} / 기간: {r['period'] or ''} / 역할: {(r['role'] or '')[:80]} / "
        f"상황: {(r['situation'] or '')[:160]} / 한 일: {(r['action'] or '')[:220]} / 결과: {(r['result'] or '')[:120]}"
        for r in rows)
    schema = "\n".join(f"- {s} ({SECTIONS[s][0]}): " + ", ".join(f"{c}={label}" for c, label in SECTIONS[s][1])
                       for s in AI_SECTIONS)
    provider = provider or pick_provider(conn, "resume")
    data = complete_json(conn, provider, "resume", VERSION, PROMPT.format(schema=schema, cards=cards))
    ids = {r["id"] for r in rows}
    n = 0
    for s in AI_SECTIONS:
        got = []
        for it in (data.get(s) or []) if isinstance(data, dict) else []:
            if not isinstance(it, dict):
                continue
            try:
                exp = int(re.sub(r"\D", "", str(it.get("card") or ""))) or None
            except ValueError:
                exp = None
            got.append({c: it.get(c, "") for c in cols(s)} | {"_exp": exp if exp in ids else None})
        _replace(conn, s, "ai", got)
        n += len(got)
    set_setting(conn, "resume.hash", input_hash(conn))
    conn.commit()
    return f"경험 카드 {len(rows)}개를 이력서 항목 {n}줄로 정리했어요."


def try_build(conn: sqlite3.Connection, provider=None) -> str:
    try:
        return build(conn, provider)
    except LLMError as e:
        return str(e)


# ---------------------------------------------------------------- 지원서 칸 → 「경력 1 회사명」

def value(all_items: dict[str, list[dict]], key: str) -> str | None:
    """'r.career.1.company' → 값. 숨긴 줄은 건너뛴다."""
    _, section, n, col = key.split(".")
    rows = [x for x in all_items.get(section, []) if x.get("_source") != "hidden"]
    if section == "education":   # 학력은 「고등학교·대학교·대학원」 자리로 고른다
        level = {"1": "고등학교", "2": "대학교", "3": "대학원"}.get(n)
        rows = [x for x in rows if x.get("level") == level]
        n = "1"
    if int(n) > len(rows):
        return None
    row = rows[int(n) - 1]
    if section == "career" and col == "working" and not row.get("working"):
        return "퇴사" if row.get("end") else None
    return row.get(col) or None


def key_label(key: str) -> str:
    _, section, n, col = key.split(".")
    if section == "education":
        return {"1": "고등학교", "2": "대학교", "3": "대학원"}.get(n, "학력") + " " + col_label(section, col)
    return f"{SECTIONS[section][0]} {n} {col_label(section, col)}"


# ---------------------------------------------------------------- 칸 → 「r.묶음.번호.칸」

# 채용 솔루션(recruiter.co.kr 등)의 칸 name: 「career[0].company」「license[1].acquireDate」「highschool.entranceDate」
NAME_RE = re.compile(r"^([A-Za-z]+)(?:\[(\d+)\])?\.([A-Za-z]+)(?:\[\d+\]\.([A-Za-z]+))?$")
NAME_SECTIONS = (
    (re.compile(r"^career|^work(ing)?exp|^employ", re.I), "career"),
    (re.compile(r"^project", re.I), "project"),
    (re.compile(r"^(language|foreign)(skill|ability)", re.I), "lang_skill"),
    (re.compile(r"^(language|foreign|lang)(exam|test|score)", re.I), "lang_test"),
    (re.compile(r"^oversea|^abroad", re.I), "oversea"),
    (re.compile(r"^licen[cs]e|^certif", re.I), "license"),
    (re.compile(r"^(software|computer|oa)", re.I), "software"),
    (re.compile(r"^award|^prize", re.I), "award"),
    (re.compile(r"^(education|training|course)", re.I), "course"),
    (re.compile(r"^(activit|extracurricular|club|volunteer)", re.I), "activity"),
    (re.compile(r"^(military|army)", re.I), "military"),
    (re.compile(r"^high.?school", re.I), "education:1"),
    (re.compile(r"^(college|univ)", re.I), "education:2"),
    (re.compile(r"^grad\w*school|^graduate", re.I), "education:3"),
)
# 묶음별 name 낱말 → 칸(앞에서부터 처음 맞는 것)
NAME_COLS: dict[str, list[tuple[str, str]]] = {
    "career": [(r"reason|retire", "leave_reason"), (r"criteria|employ|type", "kind"), (r"company|corp|organ", "company"),
               (r"dept|department", "department"), (r"position|rank|grade|title", "position"),
               (r"task|duty|job|work(content|detail)", "task"), (r"entrance|start|join|begin|from", "start"),
               (r"leav|end|resign|to$", "end"), (r"working|status|current", "working")],
    "project": [(r"client|order", "client"), (r"(project)?name|title", "name"), (r"workplace|company|place", "workplace"),
                (r"start|begin|entrance|from", "start"), (r"end|finish|leav|to$", "end"),
                (r"contribut|share|percent|rate", "contribution"), (r"role|part", "role"), (r"comment|content|desc|detail", "comment")],
    "lang_skill": [(r"language|lang", "language"), (r"speak|convers", "speaking"), (r"writ|composit", "writing"),
                   (r"read", "reading")],
    "lang_test": [(r"(exam|test)?(name|code|kind)|exam$|test$", "test"), (r"score|grade|level", "score"),
                  (r"date|acquir", "date"), (r"regist|number|no$", "no")],
    "oversea": [(r"purpose|reason", "purpose"), (r"country|nation", "country"), (r"depart|start|from", "start"),
                (r"return|end|to$", "end"), (r"comment|content|desc", "comment")],
    "license": [(r"organ|issu|agency|instit", "issuer"), (r"regist|number|no$", "no"), (r"acquir|date|get", "date"),
                (r"name|title|licen", "name")],
    "software": [(r"category|kind|type", "category"), (r"level|grade|skill$", "level"), (r"period|used|year", "period"),
                 (r"name|program|software", "name")],
    "award": [(r"organ|issu|agency|host", "org"), (r"date", "date"), (r"comment|content|desc|detail", "comment"),
              (r"name|title|award", "name")],
    "course": [(r"organ|agency|instit|host", "org"), (r"start|begin|from", "start"), (r"end|finish|to$", "end"),
               (r"time|hour", "hours"), (r"comment|content|desc|detail", "comment"), (r"name|title|education|course", "name")],
    "activity": [(r"organ|agency|group|host", "org"), (r"role|position", "role"), (r"start|begin|from", "start"),
                 (r"end|finish|to$", "end"), (r"comment|content|desc|detail", "comment"), (r"name|title|activit", "name")],
    "military": [(r"status|type|kind|served", "status"), (r"branch|army|force", "branch"), (r"rank|grade", "rank"),
                 (r"special|mos|part", "specialty"), (r"entrance|start|enlist|join", "start"),
                 (r"discharge\w*(reason|type)|reason", "discharge"), (r"end|discharge|leav", "end")],
    "education": [(r"graduat\w*(type|status|code)", "status"), (r"location|region|area", "location"),
                  (r"category|track|series|affiliation", "track"), (r"day|night", "day_night"),
                  (r"degree", "degree"), (r"branch|campus", "campus"), (r"entrance|admission|enter", "start"),
                  (r"graduat\w*date|end", "end"), (r"perfect|max|total", "gpa_max"), (r"score|gpa|grade", "gpa"),
                  (r"double|minor|sub|second", "major2"), (r"major", "major"), (r"school|name", "school"),
                  (r"entry|transfer", "entry")],
}

# 이름표로만 알 수 있을 때: 묶음 이름(제목) → 묶음, 이름표 → 칸. 학력·자격증·공인 어학 시험은 기존 규칙이 맡는다
LABEL_SECTIONS = (
    (re.compile(r"해외\s*(경험|연수|체류)|어학\s*연수|교환\s*학생"), "oversea"),
    (re.compile(r"외국어\s*(활용|구사|능력)|언어\s*능력"), "lang_skill"),
    (re.compile(r"프로젝트"), "project"),
    (re.compile(r"수상|상훈|포상"), "award"),
    (re.compile(r"경력|직장|근무\s*(경험|이력)|인턴"), "career"),
    (re.compile(r"컴퓨터|OA|소프트웨어|S/?W|IT\s*활용|PC\s*활용", re.I), "software"),
    (re.compile(r"교육\s*(이수|사항|과정)|연수\s*(사항|이력)|훈련"), "course"),
    (re.compile(r"대외\s*활동|사회\s*활동|동아리|봉사|기타\s*활동"), "activity"),
    (re.compile(r"병역|군\s*(복무|경력)"), "military"),
)
LABEL_COLS: dict[str, list[tuple[str, str]]] = {
    "career": [(r"퇴(직|사)\s*사유|이직\s*사유", "leave_reason"), (r"고용\s*형태|근무\s*형태|구분", "kind"),
               (r"회사|직장|기관|근무처|기업", "company"), (r"부서", "department"), (r"직급|직위|직책", "position"),
               (r"담당\s*업무|업무\s*내용|주요\s*업무|직무", "task"), (r"재직\s*(여부|상태)|재직|퇴사\s*여부", "working"),
               (r"입사|시작|근무\s*기간\s*시작", "start"), (r"퇴사|종료|끝", "end")],
    "project": [(r"프로젝트\s*명|과제\s*명|프로젝트$", "name"), (r"발주|고객", "client"), (r"근무처|수행\s*기관", "workplace"),
                (r"기여|참여\s*율|%", "contribution"), (r"역할|담당", "role"), (r"시작", "start"), (r"종료|끝", "end"),
                (r"내용|설명", "comment")],
    "lang_skill": [(r"외국어|언어", "language"), (r"회화|말하기", "speaking"), (r"작문|쓰기", "writing"), (r"독해|읽기", "reading")],
    "oversea": [(r"목적|구분", "purpose"), (r"국가|나라", "country"), (r"출국|시작", "start"), (r"귀국|입국|종료|끝", "end"),
                (r"내용|기관|설명", "comment")],
    "software": [(r"구분|분야|종류", "category"), (r"수준|활용\s*도|능력", "level"), (r"기간", "period"),
                 (r"프로그램|소프트웨어|S/?W|명", "name")],
    "award": [(r"수여|기관|주최", "org"), (r"수상\s*일|일자|날짜", "date"), (r"내용|내역|설명", "comment"),
              (r"상훈|수상\s*명|상\s*명|대회|명", "name")],
    "course": [(r"기관|주관", "org"), (r"시간", "hours"), (r"시작", "start"), (r"종료|끝|수료", "end"),
               (r"내용|설명", "comment"), (r"과정|교육\s*명|명", "name")],
    "activity": [(r"기관|단체|주최", "org"), (r"역할|직책", "role"), (r"시작", "start"), (r"종료|끝", "end"),
                 (r"내용|설명", "comment"), (r"활동\s*명|명|이름", "name")],
    "military": [(r"병역\s*(구분|사항)|구분|필\s*여부", "status"), (r"군별", "branch"), (r"계급", "rank"), (r"병과", "specialty"),
                 (r"전역\s*사유|면제\s*사유|사유", "discharge"), (r"입대", "start"), (r"전역|제대", "end")],
}
_PERIOD_RE = re.compile(r"기간|일자|날짜")


def _pick(rules: list[tuple[str, str]], text: str, flags=re.I) -> str | None:
    for rx, col in rules:
        if re.search(rx, text, flags):
            return col
    return None


def key_for(name: str, label: str, section: str, nth: int = 1) -> str | None:
    """칸 하나 → 「r.career.1.company」. name 이 뜻을 담고 있으면 그걸 먼저, 아니면 제목+이름표로.
    nth: 같은 묶음 안에 같은 이름표가 몇 번째로 나왔는지(경력 2 …)."""
    m = NAME_RE.match(name or "")
    if m:
        prefix, idx, sub, inner = m.groups()
        sec = next((s for rx, s in NAME_SECTIONS if rx.search(prefix)), None)
        if sec:
            if sec.startswith("education:"):
                sec, n = "education", sec.split(":")[1]
                if inner and re.search(r"major", sub, re.I):   # collegeMajor[0].majorName
                    sub = "major" + ("2" if re.search(r"double|minor|sub", inner, re.I) else "")
            else:
                n = str(int(idx or 0) + 1)
            col = _pick(NAME_COLS[sec], (sub + (inner or "")).lower())
            if col:
                return f"r.{sec}.{n}.{col}"
    head = section or ""
    sec = next((s for rx, s in LABEL_SECTIONS if rx.search(head)), None)
    if not sec:
        return None
    lab = label or ""
    col = _pick(LABEL_COLS[sec], lab)
    if not col and _PERIOD_RE.search(lab):
        col = "start" if nth % 2 else "end"   # 「기간」 칸이 두 개면 앞이 시작
        nth = (nth + 1) // 2
    if not col:
        return None
    return f"r.{sec}.{nth}.{col}"
