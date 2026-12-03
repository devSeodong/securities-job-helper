"""F-14 양식 칸 → 내 자료 짝 맞추기.

1. 규칙: 칸 이름표를 정리해 흔한 이름(성명·휴대폰·학점·자격증명 …)을 바로 맞춘다. AI 호출 없음.
2. 자소서 칸: 공고의 자소서 문항과 글자 조각 겹침으로 맞춘다. AI 호출 없음.
3. 남은 칸만 AI 1번: 칸 이름표와 고를 수 있는 항목 이름만 보낸다. 값(이름·연락처 …)은 보내지 않는다.
값은 앱이 로컬에서 profile_fields·essay_answers 에서 꺼낸다.
"""

from __future__ import annotations

import json
import re
import sqlite3

from app.services.forms.doc import FormField
from app.services.llm.client import LLMError, complete_json, pick_provider
from app.services.profile.extract import LABELS, SINGLE_KEYS, display_value
from app.services.profile import resume

VERSION = "form-map-v1"
MAX_ROWS = 5   # 자격·어학 반복 줄

# 이름표(공백·기호 뺀 소문자) → 항목
RULES = {
    "name": ("성명", "이름", "한글성명", "성명한글", "한글", "지원자명"),
    "name_hanja": ("한자", "한자성명", "성명한자"),
    "name_en": ("영문", "영문성명", "영문이름", "성명영문"),
    "birth": ("생년월일", "생일"),
    "phone": ("휴대폰", "휴대전화", "핸드폰", "연락처", "전화번호", "휴대폰번호", "mobile"),
    "email": ("이메일", "email", "e-mail", "전자우편", "메일"),
    "address": ("주소", "현주소", "거주지"),
    "high_school": ("고등학교", "고교", "출신고교"),
    "school": ("대학교", "학교명", "출신학교", "대학", "학교"),
    "major": ("전공", "학과", "전공학과"),
    "admission": ("입학", "입학년월", "입학일"),
    "graduation": ("졸업", "졸업년월", "졸업일", "졸업(예정)일"),
    "grad_status": ("졸업구분", "졸업여부", "학적상태"),
    "hs_admission": ("고등학교입학", "고교입학", "고등학교입학일", "고교입학일", "고등학교입학년월"),
    "hs_graduation": ("고등학교졸업", "고교졸업", "고등학교졸업일", "고교졸업일", "고등학교졸업년월"),
    "gpa": ("학점", "평점", "평균학점", "평균평점", "학점평균"),
    "military": ("병역", "병역사항", "군필여부", "병역구분"),
    "hobby": ("취미",),
    "specialty": ("특기",),
}
CERT_COLS = {"name": ("자격증명", "자격명", "자격증", "면허명", "자격종류"), "issuer": ("발급기관", "시행기관", "발행기관", "기관"),
             "date": ("취득일", "취득일자", "취득년월", "발급일"),
             "no": ("취득번호", "자격번호", "자격증번호", "등록번호", "발급번호", "관리번호", "번호")}
LANG_COLS = {"test": ("시험종류", "시험명", "외국어시험", "외국어시험명", "어학시험명", "시험", "어학시험", "외국어"), "score": ("점수", "등급", "점수등급", "성적"),
             "date": ("취득일", "응시일", "취득일자", "취득년월")}
LANG_HINT = ("외국어", "어학", "시험", "점수", "토익", "toeic")


def _norm(s: str) -> str:
    return re.sub(r"[\s\*·:：()\[\]（）_\-]", "", s).lower()


_LEAD = re.compile(r"^(최종|현재|본인|지원자)")   # 「최종학교명」 「현재주소」
_TAIL = re.compile(r"(명|이름)$")                   # 「대학교명」


def _lookup(table: dict, label: str) -> str | None:
    """이름표가 표의 이름과 같으면 그 항목. 없으면 앞의 「최종·현재 …」, 뒤의 「명·이름」을 떼어 한 번 더 본다."""
    n = _norm(label)
    tries = [n]
    for t in (_LEAD.sub("", n), _TAIL.sub("", n), _TAIL.sub("", _LEAD.sub("", n))):
        if len(t) >= 2 and t not in tries:
            tries.append(t)
    for t in tries:
        for key, names in table.items():
            if t in {_norm(x) for x in names}:
                return key
    return None


def _bigrams(s: str) -> set[str]:
    s = re.sub(r"[^가-힣a-zA-Z0-9]", "", s)
    return {s[i:i + 2] for i in range(len(s) - 1)}


def catalog(conn: sqlite3.Connection, pid: int) -> list[tuple[str, str]]:
    """고를 수 있는 항목 (키, 화면 이름). 매핑 화면의 선택지이기도 하다."""
    out = [(k, LABELS[k]) for k in SINGLE_KEYS]
    for n in range(1, MAX_ROWS + 1):
        out += [(f"cert.{n}.name", f"자격증 {n} 이름"), (f"cert.{n}.issuer", f"자격증 {n} 발급기관"), (f"cert.{n}.date", f"자격증 {n} 취득일"),
                (f"cert.{n}.no", f"자격증 {n} 번호"),
                (f"lang.{n}.test", f"어학 {n} 시험"), (f"lang.{n}.score", f"어학 {n} 점수"), (f"lang.{n}.date", f"어학 {n} 취득일")]
    for q in conn.execute("SELECT id, no, text FROM essay_questions WHERE posting_id = ? ORDER BY no", (pid,)):
        out.append((f"essay.{q['id']}", f"자소서 {q['no']}번: {q['text'][:30]}"))
    return out


def rule_map(conn: sqlite3.Connection, pid: int, fields: list[FormField]) -> dict[str, str]:
    m: dict[str, str] = {}
    qs = conn.execute("SELECT id, text FROM essay_questions WHERE posting_id = ?", (pid,)).fetchall()
    for f in fields:
        if f.kind == "essay":
            best, score = None, 0.0
            fb = _bigrams(f.label)
            for q in qs:
                qb = _bigrams(q["text"])
                s = len(fb & qb) / max(1, min(len(fb), len(qb)))
                if s > score:
                    best, score = q["id"], s
            if best and score >= 0.4:
                m[f.id] = f"essay.{best}"
            continue
        base = re.sub(r"\s*\d+$", "", f.label)
        if f.row_no:
            # 제목이 자격·어학 아닌 묶음(대외활동 「기관」·경력 「기간」)이면 이력서 항목 칸이 먼저
            rk = resume.key_by_label(base, f.header, f.row_no)
            if rk and resume._split_key(rk)[0] not in ("자격증", "공인외국어시험"):
                m[f.id] = rk
                continue
            hint = _norm(f.header + " " + base)
            if any(h in hint for h in LANG_HINT) and (col := _lookup(LANG_COLS, base)):
                m[f.id] = f"lang.{f.row_no}.{col}"
            elif col := _lookup(CERT_COLS, base):
                m[f.id] = f"cert.{f.row_no}.{col}"
            elif col := _lookup(LANG_COLS, base):
                m[f.id] = f"lang.{f.row_no}.{col}"
            elif rk := resume.key_by_label(base, f.header, f.row_no):
                m[f.id] = rk
            continue
        if key := _lookup(RULES, base):
            if "대학원" in (f.header or "") and key in SCHOOL_KEYS:
                continue   # 대학원 칸에 대학교 값을 넣지 않는다
            if _is_high_school(f.header) and key in SCHOOL_KEYS and key not in HIGH_SCHOOL_KEYS:
                # 고등학교 줄의 전공·학점 칸에 대학교 값을 넣지 않는다. 장부 고등학교 줄에 같은 칸이 있으면 그것
                if rk := resume.key_by_label(base, f.header, 1):
                    m[f.id] = rk
                continue
            m[f.id] = HIGH_SCHOOL_KEYS.get(key, key) if _is_high_school(f.header) else key
        elif rk := resume.key_by_label(base, f.header, 1):   # 경력·수상·교육 … 은 이력서 항목에서
            m[f.id] = rk
    return m


SCHOOL_KEYS = ("school", "major", "admission", "graduation", "grad_status", "gpa")


# 「고등학교」 칸 묶음 아래의 학교명·입학·졸업은 고등학교 값으로
HIGH_SCHOOL_KEYS = {"school": "high_school", "admission": "hs_admission", "graduation": "hs_graduation"}


def _is_high_school(header: str) -> bool:
    h = _norm(header or "")
    return ("고등학교" in h or "고교" in h) and "대학" not in h


MAP_PROMPT = """지원서 양식의 칸 이름표를, 지원자 자료 항목에 짝지어 줘. 값은 없고 이름표만 있어.
맞는 항목이 없으면 null. 같은 항목을 여러 칸에 써도 돼.
항목:
{catalog}
칸:
{fields}
JSON 하나만 답해: {{"map": {{"칸번호": "항목키 또는 null"}}}}"""


def ai_map(conn: sqlite3.Connection, pid: int, fields: list[FormField], known: dict[str, str], provider=None) -> dict[str, str]:
    """규칙으로 못 맞춘 칸만. 칸 이름표·항목 이름만 보낸다(값은 보내지 않는다)."""
    rest = [f for f in fields if f.id not in known and f.kind not in ("photo", "sign")]   # 사진·서명은 설정 이미지로
    if not rest:
        return {}
    cat = catalog(conn, pid)
    keys = {k for k, _ in cat}
    prompt = MAP_PROMPT.format(catalog="\n".join(f"{k}: {v}" for k, v in cat),
                               fields="\n".join(f"{i}: {f.label}" for i, f in enumerate(rest, 1)))
    try:
        provider = provider or pick_provider(conn, "forms")
        data = complete_json(conn, provider, "form_map", VERSION, prompt)
    except LLMError:
        return {}
    out = {}
    for k, v in ((data or {}).get("map") or {}).items() if isinstance(data, dict) else []:
        try:
            f = rest[int(str(k).strip()) - 1]
        except (ValueError, IndexError):
            continue
        if isinstance(v, str) and v in keys:
            out[f.id] = v
    return out


# ---------------------------------------------------------------- 값 꺼내기(로컬)

def _profile(conn) -> dict[str, list[str]]:
    vals: dict[str, list[str]] = {}
    for r in conn.execute("SELECT key, value, status, confirmed_value FROM profile_fields WHERE status != 'conflict' ORDER BY id"):
        v = r["confirmed_value"] if r["status"] == "confirmed" else r["value"]
        if v and v not in vals.setdefault(r["key"], []):
            vals[r["key"]].append(v)
    return vals


def value_for(conn: sqlite3.Connection, key: str, prof: dict | None = None) -> str | None:
    prof = prof if prof is not None else _profile(conn)
    if key.startswith("essay."):
        row = conn.execute("SELECT text FROM essay_answers WHERE essay_question_id = ? ORDER BY version DESC LIMIT 1",
                           (int(key.split(".")[1]),)).fetchone()
        return row[0] if row and row[0].strip() else None
    if key.startswith("r."):
        resume.refresh_auto(conn)
        return resume.value(resume.items(conn), key)
    if key.startswith(("cert.", "lang.")):
        # 웹 지원서와 같은 줄 순서(장부 줄, 최근 것부터)로 읽는다. 장부 줄이 없을 때만 기본 정보 목록
        rk = resume.r_key(key)
        if rk and resume.rows_of(resume.items(conn), resume._split_key(rk)[0]):
            return resume.value(resume.items(conn), rk)
        kind, n, col = key.split(".")
        items = prof.get(kind, [])
        if int(n) > len(items):
            return None
        return (json.loads(items[int(n) - 1]).get(col) or None)
    vs = prof.get(key)
    if not vs:
        return None
    return display_value(key, vs[0])
