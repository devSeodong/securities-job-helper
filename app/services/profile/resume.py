"""이력서 항목: 표준표(`resume_catalog`, 대분류 19개 + 추가 경험)를 기준으로 내 정보를 칸에 담는다.

- 있는 내용만 채우고 없는 칸은 비워 둔다. 지어내지 않는다.
- 기본 정보에서 바로 아는 칸(이름·학교·자격증·병역 …)은 앱이 옮긴다(source='auto', AI 없음).
- 이 표가 곧 중심 장부의 줄이다. 장부 AI(ledger.update)가 문단을 읽고 줄을 바로 쓴다. 이력서만의 AI 는 없다.
- 묶음을 못 받은 경험 카드는 앱이 「추가 경험」으로 옮긴다(ledger.items.place_orphans). 그래서 빠지는 경험이 없다.
- 동생이 고친 줄은 source='user', 지운 줄은 'hidden' 으로 남고 다시 정리해도 덮지 않는다.
- 직접 적는 대분류(우대사항·희망 조건·추천인·증빙서류)는 AI 에 보내지도, AI 가 채우지도 않는다.
지원서 채우기(`apply.web`)·양식 채우기는 `key_for` 로 칸을 「r.묶음.번호.칸」에 맞추고 `value` 로 꺼낸다.
"""

from __future__ import annotations

import json
from datetime import date
import re
import logging
import sqlite3

from app.db.settings import get_setting, set_setting
from app.services.llm.client import LLMError
from app.services.profile.resume_catalog import (END_COLS, GROUPS, SECTIONS, START_COLS, col_for, norm,
                                                 sections_of)

log = logging.getLogger(__name__)
MAX_CARDS = 2000
EXTRA = "추가 경험"


def cols(section: str) -> list[str]:
    return SECTIONS[section].cols


# ---------------------------------------------------------------- 저장·읽기

def items(conn: sqlite3.Connection) -> dict[str, list[dict]]:
    """묶음 → 줄 목록(각 줄: 칸 값 + _id·_source·_exp). 숨긴 줄도 담는다(_source='hidden')."""
    out: Items = Items({s: [] for s in SECTIONS})
    stars = star_keys(conn)
    for r in conn.execute("SELECT id, section, data_json, source, exp_id, star FROM resume_items ORDER BY section, pos, id"):
        if r["section"] not in out:
            continue
        d = {c: "" for c in cols(r["section"])} | json.loads(r["data_json"] or "{}")
        out[r["section"]].append(d | {"_id": r["id"], "_source": r["source"], "_exp": r["exp_id"],
                                      "_star": bool(r["star"]) or f"{r['section']}|{_key(r['section'], d)}" in stars})
    for sec, rows in out.items():   # 원문에서 AI 가 찾은 줄(_exp 없음)은 같은 줄(학교명·자격명이 같은 것)의 빈 칸만 채운다
        keep = []
        for x in rows:
            twin = None
            if x["_source"] in ("ai", "auto") and not x["_exp"]:
                # 같은 자격을 다른 이름으로 쓴 줄(「SQLD」·「SQL개발자 (SQLD)」)도 같은 줄로 본다. 앱이 옮긴 줄끼리·AI 줄은 앞 줄에 합친다
                twin = next((k for k in keep if k["_source"] != "hidden" and (x["_source"] == "ai" or k["_source"] in ("auto", "user"))
                             and same_row(sec, k, x)), None)
            if twin is None:
                keep.append(x)
                continue
            for c in cols(sec):
                if not twin.get(c) and x.get(c):
                    twin[c] = x[c]
        out[sec] = keep
    guess = _story_guess(conn, out)
    exp_ids = {x["_exp"] or guess.get(x["_id"]) for rows in out.values() for x in rows} - {None}
    if exp_ids:   # 경험 카드에서 온 줄은 그 카드 이야기도 들고 있다(지원서 「교육내용」「활동내용」 같은 주관식 칸을 채울 때 씀)
        q = ",".join("?" * len(exp_ids))
        story = {r["id"]: {c: (r[c] or "").strip() for c in ("situation", "role", "action", "result", "metrics", "extra")}
                 for r in conn.execute(f"SELECT id, situation, role, action, result, metrics, extra FROM experiences WHERE id IN ({q})",
                                       tuple(exp_ids))}
        for rows in out.values():
            for x in rows:
                if (e := x["_exp"] or guess.get(x["_id"])) in story:
                    x["_story"] = story[e]
    return out


_GENERIC = {"수상", "우수상", "최우수상", "대상", "장려상", "과정", "교육", "이수", "수료", "프로젝트", "및", "개발", "활동", "참여",
            "the", "and", "of", "to", "ai", "x", "기", "반"}


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+|[가-힣]+|\d+", (text or "").lower()) if len(w) >= 2 and w not in _GENERIC}


def _story_guess(conn: sqlite3.Connection, out: dict[str, list[dict]]) -> dict[int, int]:
    """경험 카드와 이어지지 않은 줄(장부 점검이 카드에서 만든 수상·교육 줄 …)이 어느 카드 이야기인지 짐작한다(화면·지원서용, 저장 안 함).
    ① 줄의 근거 문단이 그 카드의 근거 문단과 겹치면 그 카드 ② 아니면 줄의 짧은 값(이름·대회명·기관)과 카드 제목의 낱말이
    둘 이상 겹치고 그런 카드가 하나뿐일 때만."""
    loose = {x["_id"]: x for rows in out.values() for x in rows if not x["_exp"] and x["_source"] != "hidden"}
    if not loose:
        return {}
    got: dict[int, int] = {}
    best: dict[int, tuple[int, int]] = {}
    for r in conn.execute("SELECT s.item_id, es.experience_id, COUNT(*) n FROM item_sources s "
                          "JOIN experience_sources es ON es.text_hash = s.text_hash "
                          "JOIN experiences e ON e.id = es.experience_id AND e.status != 'removed' GROUP BY 1, 2"):
        if r["item_id"] in loose and r["n"] > best.get(r["item_id"], (0, 0))[0]:
            best[r["item_id"]] = (r["n"], r["experience_id"])
    got.update({i: e for i, (_, e) in best.items()})
    titles = [(r["id"], _words(r["title"])) for r in conn.execute("SELECT id, title FROM experiences WHERE status != 'removed'")]
    for i, x in loose.items():
        if i in got:
            continue
        mine = _words(" ".join(str(v) for c, v in x.items() if not c.startswith("_") and isinstance(v, str) and len(v) <= 60))
        hits = sorted(((len(mine & w), e) for e, w in titles), reverse=True)
        if hits and hits[0][0] >= 2 and (len(hits) == 1 or hits[1][0] < hits[0][0]):
            got[i] = hits[0][1]
    return got


def _aliases(name: str) -> set[str]:
    """이름의 다른 이름들: 전체, 괄호 밖, 괄호 안(「SQL개발자 (SQLD)」 → sql개발자sqld · sql개발자 · sqld). 띄어쓰기·대소문자 무시."""
    n = (name or "").lower()
    out = {re.sub(r"[^0-9a-z가-힣]", "", n), re.sub(r"[^0-9a-z가-힣]", "", re.sub(r"\([^)]*\)", "", n))}
    out |= {re.sub(r"[^0-9a-z가-힣]", "", m) for m in re.findall(r"\(([^)]*)\)", n)}
    return {a for a in out if len(a) >= 3}


def same_row(section: str, a: dict, b: dict) -> bool:
    """같은 묶음의 두 줄이 같은 것인가: 「…명」 칸(없으면 첫 값)의 다른 이름이 하나라도 같다."""
    if _key(section, a) == _key(section, b):
        return not _key(section, a).endswith(":")
    name = lambda d: next((str(d.get(c)) for c in cols(section) if c.endswith("명") and d.get(c)), "")
    return bool(_aliases(name(a)) & _aliases(name(b)))


def _clean(section: str, data: dict) -> dict:
    return {c: str(data.get(c) or "").strip()[:500] for c in cols(section)}


def save_item(conn: sqlite3.Connection, item_id: int | None, section: str, data: dict) -> int:
    """동생이 고치거나 더한 줄. source='user' 라 다시 정리해도 남는다."""
    if section not in SECTIONS:
        raise KeyError(section)
    clean = _clean(section, data)
    d = json.dumps(clean, ensure_ascii=False)
    if item_id:
        old = conn.execute("SELECT data_json, exp_id FROM resume_items WHERE id = ?", (item_id,)).fetchone()
        conn.execute("UPDATE resume_items SET data_json = ?, source = 'user', updated_at = datetime('now') WHERE id = ?",
                     (d, item_id))
        if old and old["exp_id"]:
            before = json.loads(old["data_json"] or "{}")
            _to_card(conn, old["exp_id"], section, {c: v for c, v in clean.items() if v and v != before.get(c)})
    else:
        pos = conn.execute("SELECT COALESCE(MAX(pos), 0) + 1 FROM resume_items WHERE section = ?", (section,)).fetchone()[0]
        item_id = conn.execute("INSERT INTO resume_items(section, pos, data_json, source) VALUES (?, ?, ?, 'user')",
                               (section, pos, d)).lastrowid
    conn.commit()
    return item_id


def _to_card(conn: sqlite3.Connection, exp_id: int, section: str, changed: dict) -> None:
    """이력서 항목에서 고친 값을 그 경험 카드의 「보충」에도 넣는다. 경험 장부와 이력서 항목이 따로 놀지 않게."""
    if not changed:
        return
    from app.services.ledger.update import _append, _rebuild_card
    row = conn.execute("SELECT extra FROM experiences WHERE id = ?", (exp_id,)).fetchone()
    if row is None:
        return
    line = f"[이력서 {section}] " + " · ".join(f"{c}: {v}" for c, v in changed.items())
    conn.execute("UPDATE experiences SET extra = ?, updated_at = datetime('now') WHERE id = ?",
                 (_append(row["extra"], line), exp_id))
    _rebuild_card(conn, exp_id)


# 기본 정보 키(양식 채우기·지원서 규칙) → 이력서 항목 칸. 지원서에서 적은 값도 이 표에 들어가게
PROFILE_R = {
    "name": "기본정보.1.한글성명", "name_en": "기본정보.1.영문성명", "name_hanja": "기본정보.1.한자성명",
    "birth": "기본정보.1.생년월일", "phone": "연락처.1.휴대전화", "email": "연락처.1.이메일", "address": "주소.1.기본주소",
    "high_school": "고등학교.1.학교명", "hs_admission": "고등학교.1.입학일", "hs_graduation": "고등학교.1.졸업일",
    "school": "대학교.1.학교명", "major": "대학교.1.전공", "admission": "대학교.1.입학일", "graduation": "대학교.1.졸업일",
    "grad_status": "대학교.1.졸업구분", "gpa.score": "대학교.1.평점", "gpa.max": "대학교.1.만점",
    "hobby": "취미.1.취미명", "specialty": "특기.1.특기명", "military": "병역사항.1.병역구분"}
_CERT_R = {"name": "자격증명", "issuer": "발급기관", "date": "취득일", "no": "등록번호"}
_LANG_R = {"test": "시험명", "score": "점수", "date": "취득일"}


def r_key(key: str | None) -> str | None:
    """「phone」「cert.2.date」 같은 키를 「r.연락처.1.휴대전화」로. 이미 r. 이면 그대로."""
    if not key:
        return None
    if key.startswith("r."):
        return key
    if key in PROFILE_R:
        return "r." + PROFILE_R[key]
    m = re.match(r"^(cert|lang)\.(\d+)\.(\w+)$", key)
    if m:
        sec, table = ("자격증", _CERT_R) if m.group(1) == "cert" else ("공인외국어시험", _LANG_R)
        if m.group(3) in table:
            return f"r.{sec}.{m.group(2)}.{table[m.group(3)]}"
    return None


def asked_of(keys) -> frozenset:
    """지원서가 따로 묻는 묶음들(그 지원서 칸 키에서). 그 묶음 줄은 같은 풀의 다른 칸에 또 넣지 않는다."""
    out = set()
    for k in keys:
        rk = r_key(k) if isinstance(k, str) else None
        if rk:
            try:
                out.add(_split_key(rk.split("~")[0])[0])
            except (ValueError, KeyError):
                pass
    return frozenset(out)


def backfill(conn: sqlite3.Connection, asked: frozenset = frozenset()) -> int:
    """같은 것을 적은 장부 줄들(지원서 칸에서 한 줄로 합쳐 읽은 것)의 빈 칸을 서로의 값으로 채운다.
    지원서를 채울수록 나뉘어 있던 줄들이 모두 풍부해진다. 숨긴 줄·이미 적힌 칸은 건드리지 않는다. 채운 칸 수. commit 은 부르는 쪽."""
    all_items = items(conn)
    all_items.asked = asked
    n = 0
    seen: set[int] = set()
    for sec in SECTIONS:
        if not (sec in FAMILY or pool_of(sec)) or not all_items.get(sec) and not any(all_items.get(o) for o in pool_of(sec)):
            continue
        for row in rows_of(all_items, sec):
            members = row.get("_members") or []
            if len(members) < 2 or row.get("_part"):
                continue
            for mid, src, ren in members:
                if mid in seen or mid is None:
                    continue
                back = {to: c for c, to in ren.items()} if src != sec else {c: c for c in cols(sec)}
                r = conn.execute("SELECT data_json, source FROM resume_items WHERE id = ?", (mid,)).fetchone()
                if not r or r["source"] == "hidden":
                    continue
                data = {c: "" for c in cols(src)} | json.loads(r["data_json"] or "{}")
                got = 0
                for c, v in row.items():
                    if c.startswith("_") or not isinstance(v, str) or not v.strip():
                        continue
                    mc = back.get(c)
                    if mc and mc in cols(src) and not (data.get(mc) or "").strip():
                        data[mc] = v
                        got += 1
                if got:
                    conn.execute("UPDATE resume_items SET data_json = ?, updated_at = datetime('now') WHERE id = ?",
                                 (json.dumps(_clean(src, data), ensure_ascii=False), mid))
                    n += got
                seen.add(mid)
    return n


def learn(conn: sqlite3.Connection, key: str | None, value: str, asked: frozenset = frozenset()) -> bool:
    """지원서 화면에서 직접 적은 값을 이력서 항목 그 칸에 넣는다(source='user'). 바꿨으면 True. commit 은 부르는 쪽."""
    key, value = r_key(key), (value or "").strip()[:500]
    if not key or not value:
        return False
    try:
        sec, n, col = _split_key(key)
    except ValueError:
        return False
    if sec not in SECTIONS or col not in cols(sec) or _piece(value, "", col):
        return False
    # 지원서의 n번째 줄은 지원서가 읽은 줄(rows_of: 가까운 묶음 줄 포함·최근 것부터)과 같은 줄이다.
    # 그 줄이 장부에 있으면 그 줄(가까운 묶음 줄이면 그 묶음의 같은 뜻 칸)을 고친다. 묶음 안 순번으로 고르면 엉뚱한 줄·빈 줄이 생긴다
    all_items = items(conn)
    all_items.asked = asked
    view = rows_of(all_items, sec)
    if n <= len(view):
        return _learn_into(conn, view[n - 1], sec, col, value)
    name = _name_col(sec) if (sec in FAMILY or pool_of(sec)) else None
    # 이름 없이 먼저 적힌 줄(수준만 적고 프로그램명은 아직)은 새 줄을 또 만들지 않고 그 줄을 채운다
    loose = next((x for x in all_items[sec] if name and x["_source"] != "hidden" and not x.get(name) and not x.get(col)), None)
    if loose:
        return _learn_into(conn, loose, sec, col, value)
    pos = conn.execute("SELECT COALESCE(MAX(pos), 0) + 1 FROM resume_items WHERE section = ?", (sec,)).fetchone()[0]
    conn.execute("INSERT INTO resume_items(section, pos, data_json, source) VALUES (?, ?, ?, 'user')",
                 (sec, pos, json.dumps(_clean(sec, {col: value}), ensure_ascii=False)))
    return True


def _learn_into(conn: sqlite3.Connection, row: dict, sec: str, col: str, value: str) -> bool:
    """지원서 n번째 줄에 적은 값을 그 줄을 이룬 장부 줄에 넣는다. 합친 줄이면 그 칸이 있는 줄 모두에(같은 것을 적은 줄이 다 풍부해지게).
    맨 앞 줄은 값을 바꾸고, 나머지 줄은 비어 있을 때만 채운다."""
    members = row.get("_members") or [(row.get("_id"), row.get("_from") or sec, None)]
    done = False
    for i, (mid, src, ren) in enumerate(members):
        done |= _learn_one(conn, {"_id": mid, "_part": row.get("_part") if i == 0 else None}, sec, src, ren, col, value, only_empty=i > 0)
    return done


def _learn_one(conn, row: dict, sec: str, src: str, ren: dict | None, col: str, value: str, only_empty: bool) -> bool:
    if src != sec:
        back = {to: c for c, to in (ren or col_map(src, sec)).items()}
        col = back.get(col, col)
        if col not in cols(src):
            return False   # 그 묶음엔 없는 칸(OA 활용능력의 「구분」): 이름에서 다시 알 수 있어 남기지 않는다
    r = conn.execute("SELECT id, data_json FROM resume_items WHERE id = ?", (row.get("_id"),)).fetchone()
    if not r:
        return False
    data = {c: "" for c in cols(src)} | json.loads(r["data_json"] or "{}")
    if only_empty and (data.get(col) or "").strip():
        return False
    if (part := row.get("_part")) and part in (data.get(col) or ""):
        # 한 줄에 여럿 적은 이름(「MariaDB / MySQL」)을 나눠 넣은 칸: 그 조각만 바꾼다
        value = data[col].replace(part, value, 1)
    if data.get(col) == value or _piece(value, data.get(col) or "", col):
        return False
    data[col] = value
    conn.execute("UPDATE resume_items SET data_json = ?, source = 'user', updated_at = datetime('now') WHERE id = ?",
                 (json.dumps(_clean(src, data), ensure_ascii=False), r["id"]))
    return True


_PHONE_COL = re.compile(r"전화|휴대|연락처|팩스")


def _piece(value: str, old: str, col: str) -> bool:
    """세 칸으로 나뉜 전화번호(010 / 1234 / 5678)·나뉜 이메일(아이디 @ 도메인)·나뉜 날짜(연 / 월)처럼
    지원서가 한 값을 여러 칸으로 받으면 한 칸 값은 조각이다. 조각으로 전체 값을 덮지 않는다."""
    v, o = re.sub(r"[^0-9A-Za-z]", "", value), re.sub(r"[^0-9A-Za-z]", "", old)
    if _PHONE_COL.search(col) and len(re.sub(r"\D", "", value)) < 9:
        return True                       # 전화번호 한 조각(장부가 비어 있어도 조각을 번호로 두지 않는다)
    if col.endswith("일") and re.fullmatch(r"\d{1,2}\s*[월일]?", value.strip()):
        return True                       # 연·월로 나뉜 날짜 목록의 「2월」 한 칸은 날짜가 아니다
    if not v or not o or len(v) >= len(o) or v not in o:
        return False
    return v.isdigit() or "@" in old      # 이름(정보처리기사 필기 → 정보처리기사)을 줄인 건 조각이 아니다


def is_piece(key: str, value: str) -> bool:
    """그 칸에 넣으면 조각으로 보고 안 받을 값인지(전화번호 한 칸 …)."""
    try:
        _sec, _n, col = _split_key(r_key(key) or "")
    except ValueError:
        return False
    return _piece((value or "").strip(), "", col)


def delete_item(conn: sqlite3.Connection, item_id: int) -> None:
    """지운 줄은 다시 정리해도 살아나지 않게 숨김으로 남긴다."""
    conn.execute("UPDATE resume_items SET source = 'hidden' WHERE id = ?", (item_id,))
    conn.commit()


def _key(section: str, data: dict) -> str:
    """같은 줄인지 가르는 값: 학교명·회사명·자격증명처럼 「…명」 칸이 있으면 그것, 없으면 첫 값."""
    named = next((data.get(c) for c in cols(section) if c.endswith("명") and data.get(c)), "")
    first = named or next((data.get(c) for c in cols(section) if data.get(c)), "")
    return section + ":" + norm(str(first))


def _replace(conn: sqlite3.Connection, section: str, source: str, rows: list[dict]) -> None:
    """그 묶음의 source 줄을 새로 바꾼다. 동생이 고친 줄·지운 줄(같은 경험 카드거나 첫 칸이 같은 것)은 다시 넣지 않는다.
    AI 줄은 앱이 옮긴 줄(auto)과 같은 것도 다시 넣지 않는다."""
    guard = ("user", "hidden")
    kept = conn.execute(f"SELECT exp_id, data_json, source FROM resume_items WHERE section = ? AND source IN "
                        f"({','.join('?' * len(guard))})", (section, *guard)).fetchall()
    kept_exp = {r["exp_id"] for r in kept if r["exp_id"]}
    kept_keys = {_key(section, json.loads(r["data_json"] or "{}")) for r in kept}
    conn.execute("DELETE FROM resume_items WHERE section = ? AND source = ?", (section, source))
    for pos, row in enumerate(rows, 1):
        exp = row.pop("_exp", None)
        data = _clean(section, row)
        if not any(data.values()) or (exp and exp in kept_exp) or (source != "ai" and _key(section, data) in kept_keys) \
                or (source == "ai" and exp and _key(section, data) in kept_keys):
            continue
        conn.execute("INSERT INTO resume_items(section, pos, data_json, source, exp_id) VALUES (?, ?, ?, ?, ?)",
                     (section, pos, json.dumps(data, ensure_ascii=False), source, exp))


# ---------------------------------------------------------------- 앱이 바로 아는 것(AI 없음)

def refresh_auto(conn: sqlite3.Connection) -> None:
    """기본 정보·자격·어학·관심 직무에서 바로 아는 칸을 옮긴다. 화면을 열 때마다 싸게 돈다."""
    from app.services.forms.mapping import _profile
    from app.services.profile import credentials
    prof = _profile(conn)
    one = lambda k: (prof.get(k) or [""])[0]   # noqa: E731
    _replace(conn, "기본정보", "auto", [{"한글성명": one("name"), "영문성명": one("name_en"),
                                       "한자성명": one("name_hanja"), "생년월일": one("birth")}])
    _replace(conn, "연락처", "auto", [{"휴대전화": one("phone"), "이메일": one("email")}])
    _replace(conn, "주소", "auto", [{"기본주소": one("address")}])
    _replace(conn, "취미", "auto", [{"취미명": one("hobby")}])
    _replace(conn, "특기", "auto", [{"특기명": one("specialty")}])
    mil = json.loads(one("military")) if one("military") else {}
    _replace(conn, "병역사항", "auto", [{
        "병역구분": "군필" if mil.get("end") else "", "군별": mil.get("branch"), "계급": mil.get("rank"),
        "병과": mil.get("specialty"), "복무 시작일": mil.get("start"), "복무 종료일": mil.get("end"),
        "전역구분": mil.get("discharge")}] if mil else [])
    _replace(conn, "고등학교", "auto", [{"학교명": one("high_school"), "입학일": one("hs_admission"),
                                      "졸업일": one("hs_graduation"), "졸업구분": "졸업" if one("hs_graduation") else ""}]
             if one("high_school") else [])
    gpa, gmax = ((one("gpa").split("/") + [""])[:2]) if one("gpa") else ("", "")
    _replace(conn, "대학교", "auto", [{"학위": "학사", "학교명": one("school"), "전공": one("major"),
                                     "입학일": one("admission"), "졸업일": one("graduation"),
                                     "졸업구분": one("grad_status"), "평점": gpa, "만점": gmax}]
             if one("school") else [])
    # 자격·어학 줄은 장부 AI 가 쓴다. 여기서는 질문 답, 그리고 장부 줄이 아직 없을 때만 규칙으로 뽑은 값
    user = credentials.user_items(conn)
    has = lambda secs: conn.execute(   # noqa: E731
        f"SELECT 1 FROM resume_items WHERE source IN ('ai', 'user') AND section IN ({','.join('?' * len(secs))}) LIMIT 1",
        secs).fetchone()
    certs = ([] if has(credentials.CERT_SECTIONS) else [json.loads(x) for x in prof.get("cert", [])]) + user["certs"]
    langs = ([] if has(("공인외국어시험",)) else [json.loads(x) for x in prof.get("lang", [])]) + user["langs"]
    _replace(conn, "자격증", "auto", [{"자격증명": c.get("name"), "발급기관": c.get("issuer"), "취득일": c.get("date"),
                                    "등록번호": c.get("no"), "등급": c.get("grade")} for c in certs])
    _replace(conn, "공인외국어시험", "auto", [{"시험명": x.get("test"), "점수": x.get("score"), "취득일": x.get("date")}
                                        for x in langs])
    _replace(conn, "희망직무", "auto", [{"직무": j, "우선순위": str(i)}
                                     for i, j in enumerate(get_setting(conn, "collect.jobs") or [], 1)])
    conn.commit()


# ---------------------------------------------------------------- 경험 카드 → AI

def _cards(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT id, title, period, role, situation, action, result, metrics, category FROM experiences "
        "WHERE status != 'removed' ORDER BY id LIMIT ?", (MAX_CARDS,)).fetchall()


def stale(conn: sqlite3.Connection) -> bool:
    """장부를 새 방식으로 다시 읽어야 하거나 아직 안 읽은 문단이 있으면 True.
    점검(빠진 줄·겹친 카드)만 남은 것은 넣지 않는다: 질문에 답해 카드가 조금만 바뀌어도 점검 입력이 바뀌어서
    알림이 늘 떠 있게 된다. 점검은 다음 장부 정리 때 같이 돈다."""
    from app.services.ledger import update as ledger
    return not built(conn) or bool(ledger.pending_paragraphs(conn))


def built(conn: sqlite3.Connection) -> bool:
    from app.services.ledger.prompt import STRUCTURE as LEDGER_VERSION
    return get_setting(conn, "ledger.version") == LEDGER_VERSION


def paragraphs(conn: sqlite3.Connection) -> dict:
    """자료 문단이 장부의 어디로 갔는지: 경험 카드 · 이력서 정보(칸 줄) · 그 밖 · 아직 안 읽음."""
    c = dict(conn.execute(
        """SELECT CASE WHEN v.text_hash IS NULL THEN 'pending'
                       WHEN v.verdict = 'evidence' AND v.experience_id IS NOT NULL THEN 'evidence'
                       WHEN v.verdict = 'evidence' THEN 'profile' ELSE v.verdict END, COUNT(DISTINCT c.text_hash)
             FROM chunks c JOIN source_files f ON f.id = c.file_id
             LEFT JOIN para_verdicts v ON v.text_hash = c.text_hash
            WHERE f.dup_of_id IS NULL AND f.skip = 0 AND (c.excluded IS NULL OR c.excluded NOT IN ('user', 'copy'))
            GROUP BY 1""").fetchall())
    return {"total": sum(c.values()), "evidence": c.get("evidence", 0), "profile": c.get("profile", 0),
            "other": c.get("none", 0), "pending": c.get("pending", 0) + c.get("unclassified", 0)}


def needs_rebuild(conn: sqlite3.Connection) -> bool:
    """예전 구조로 읽은 판정이 남아 있어 새 방식으로 처음부터 다시 읽어야 하면 True.
    이때는 폴더 감시가 저절로 정리하지 않고 「장부 새로 정리」를 기다린다(AI 를 많이 불러서)."""
    from app.services.ledger.prompt import STRUCTURE as LEDGER_VERSION
    if built(conn) or get_setting(conn, "ledger.reset_for") == LEDGER_VERSION:
        return False
    return conn.execute("SELECT 1 FROM para_verdicts LIMIT 1").fetchone() is not None


def calls(conn: sqlite3.Connection) -> int:
    """「장부 새로 정리」가 부를 AI 횟수 어림."""
    from app.services.ledger import audit
    from app.services.ledger import update as ledger
    if not needs_rebuild(conn):
        return (2 * len(ledger.batches(ledger._pending(conn, "rows"))) + len(ledger.batches(ledger._pending(conn, "story")))
                + audit.pending_calls(conn))
    total = conn.execute("SELECT COALESCE(SUM(tokens), 0) FROM (SELECT DISTINCT c.text_hash, c.tokens FROM chunks c "
                         "JOIN source_files f ON f.id = c.file_id WHERE f.dup_of_id IS NULL AND f.skip = 0)").fetchone()[0]
    return 2 * max(1, -(-total // ledger.BATCH_TOKENS)) if total else 0   # 이력서 정리·경험 정리 두 번 읽는다


def rebuild_calls(conn: sqlite3.Connection) -> int:
    """「처음부터 다시 읽기」가 부를 AI 횟수 어림: 모든 문단을 이력서 정리·경험 정리 두 번 읽는다."""
    from app.services.ledger import update as ledger
    total = conn.execute("SELECT COALESCE(SUM(tokens), 0) FROM (SELECT DISTINCT c.text_hash, c.tokens FROM chunks c "
                         "JOIN source_files f ON f.id = c.file_id WHERE f.dup_of_id IS NULL AND f.skip = 0)").fetchone()[0]
    return 2 * max(1, -(-total // ledger.BATCH_TOKENS)) if total else 0


def run(conn: sqlite3.Connection, provider=None):
    """장부 정리 한 번: 새 방식이 처음이면 판정을 지우고 → 안 읽은 문단 → 다 읽었으면 점검 → 묶음 정리.
    「장부 새로 정리」 버튼과 폴더 감시가 같이 쓴다. (update_ledger 요약, 점검 요약)을 돌려준다."""
    from app.services.ledger import items as ledger_items
    from app.services.ledger import update as ledger
    from app.services.ledger.prompt import STRUCTURE as LEDGER_VERSION
    refresh_auto(conn)
    if not built(conn) and get_setting(conn, "ledger.reset_for") != LEDGER_VERSION:   # 새 방식으로 처음 한 번만 지운다
        ledger_items.reset(conn)
        set_setting(conn, "ledger.reset_for", LEDGER_VERSION)
    s = ledger.update_ledger(conn, provider)
    a = {"back": 0, "rows": 0, "merged": 0}
    if s.error:
        return s, a
    if not ledger.pending_paragraphs(conn):   # 문단을 다 읽었을 때만 점검(빠진 줄·겹친 카드·「이력 아님」 다시 보기)
        from app.services.ledger import audit
        try:
            a = audit.finish(conn, provider)
        except Exception:   # 점검이 실패해도 읽은 장부는 그대로 두고 다음 정리 때 다시 한다
            log.exception("장부 점검 실패")
            conn.rollback()
    ledger_items.place_orphans(conn)
    ledger_items.sync_categories(conn)
    if not ledger.pending_paragraphs(conn):
        set_setting(conn, "ledger.version", LEDGER_VERSION)
        from app.services.ledger import audit
        if get_setting(conn, "ledger.audit"):   # 점검이 돈 뒤 묶음 정리로 바뀐 카드 줄 때문에 점검을 또 부르지 않게
            set_setting(conn, "ledger.audit", audit.input_hash(conn))
    conn.commit()
    if not ledger.pending_paragraphs(conn):   # 바뀐 카드만 「한눈에」 요약(가벼운 모델). 따로 누르는 버튼을 두지 않는다
        from app.services.ledger import digest
        try:
            a["digested"] = digest.make(conn, provider=provider)
        except Exception:   # 요약이 안 돼도 장부는 그대로. 상세 화면은 칸을 줄로 나눠 보여 준다
            log.exception("한눈에 요약 실패")
            conn.rollback()
    return s, a


def build(conn: sqlite3.Connection, provider=None) -> str:
    """장부 새로 정리(버튼): 모든 문단을 새로 읽어 표준표 줄·경험 카드를 채운다(경험 카드·내가 고친 줄은 그대로).
    이력서 항목만의 AI 는 없다. 장부가 곧 이력서 항목이다."""
    s, a = run(conn, provider)
    if s.error:
        return s.error
    msg = f"자료 문단 {s.classified:,}개를 장부에 정리했어요. 새 경험 {s.new_experiences}개, 이력서 줄 {s.items}개를 채웠어요."
    if a["rows"] or a["merged"] or a["back"]:
        msg += f" 점검에서 빠진 줄 {a['rows']}개를 더하고, 같은 경험 카드 {a['merged']}쌍을 합치고, 다시 본 문단 {a['back']}개를 넣었어요."
    if a.get("described"):
        msg += f" 수상·교육 같은 줄 {a['described']}개에 원문 설명을 옮겼어요."
    return msg


def rebuild(conn: sqlite3.Connection, provider=None) -> str:
    """처음부터 다시: 판정을 지우고 모든 문단을 다시 읽는다."""
    from app.services.ledger import items as ledger_items
    from app.services.ledger.prompt import STRUCTURE as LEDGER_VERSION
    ledger_items.reset(conn)
    set_setting(conn, "ledger.version", "")
    set_setting(conn, "ledger.reset_for", LEDGER_VERSION)
    return build(conn, provider)


def _split_period(p: str) -> tuple[str, str]:
    ds = re.findall(r"(\d{4})\s*[.\-/년]\s*(\d{1,2})", p)
    fmt = [f"{y}-{int(m):02d}" for y, m in ds]
    return (fmt[0] if fmt else "", fmt[1] if len(fmt) > 1 else "")


def coverage(conn: sqlite3.Connection) -> dict:
    """경험 카드 중 이력서 항목에 들어간 것·안 들어간 것."""
    cards = {r["id"]: r["title"] for r in _cards(conn)}
    inside = {r[0] for r in conn.execute("SELECT DISTINCT exp_id FROM resume_items WHERE exp_id IS NOT NULL")}
    missing = [{"id": i, "title": t} for i, t in cards.items() if i not in inside]
    return {"cards": len(cards), "inside": len(cards) - len(missing), "missing": missing}


def try_build(conn: sqlite3.Connection, provider=None) -> str:
    try:
        return build(conn, provider)
    except LLMError as e:
        return str(e)


# ---------------------------------------------------------------- 칸 → 「r.묶음.번호.칸」 → 값

def _split_key(key: str) -> tuple[str, int, str]:
    _, rest = key.split(".", 1)
    sec, n, col = rest.split(".", 2)
    return sec, int(n), col


# 지원서의 큰 칸 하나(컴퓨터활용·수상)에 장부의 가까운 묶음 줄도 같이 보인다: 장부는 Excel 을 「OA 활용능력」,
# Python 을 「프로그래밍 언어」, 공모전 수상을 「공모전 수상」에 두지만 지원서엔 「컴퓨터활용」「수상경력」 칸 하나뿐이다.
# 묶음 → [(가까운 묶음, {그 묶음 칸: 이 묶음 칸})]. 이름이 같은 칸은 그대로 옮긴다
FAMILY: dict[str, list[tuple[str, dict[str, str]]]] = {
    "컴퓨터활용": [
        ("OA 활용능력", {"숙련도": "수준", "활용업무": "활용내용"}),
        ("프로그래밍 언어", {"언어명": "프로그램명", "숙련도": "수준", "활용프로젝트": "활용내용"}),
        ("데이터베이스", {"DBMS명": "프로그램명", "숙련도": "수준", "구축/운영경험": "활용내용"}),
        ("데이터 분석능력", {"분석도구": "프로그램명", "숙련도": "수준", "활용경험": "활용내용"}),
        ("디자인 도구", {"숙련도": "수준", "제작경험": "활용내용"}),
        ("개발도구", {"도구명": "프로그램명", "숙련도": "수준"}),
        ("기술스택", {"기술명": "프로그램명", "숙련도": "수준", "활용경험": "활용내용"}),
        ("AI 활용능력", {"모델/도구명": "프로그램명", "숙련도": "수준", "활용성과": "활용내용"}),
        ("협업도구", {"숙련도": "수준"}),
    ],
    "교육이수": [
        ("국비교육", {}),
        ("부트캠프", {"운영기관": "교육기관", "커리큘럼": "교육내용"}),
        ("직업교육(NCS)", {"기관명": "교육기관"}),
        ("직업훈련", {"훈련과정명": "과정명", "훈련기관": "교육기관", "시간": "교육시간"}),
        ("직무 전문교육", {"시간": "교육시간"}),
        ("사내교육", {"교육명": "과정명", "회사명": "교육기관"}),
        ("온라인 강의", {"강의명": "과정명", "플랫폼": "교육기관", "시간": "교육시간"}),
        ("수료증", {"발급기관": "교육기관", "수료일": "종료일"}),
    ],
    "수상": [
        ("교내수상", {"학교명": "수여기관", "수상등급": "수상등급"}),
        ("교외수상", {"주최기관": "수여기관"}),
        ("공모전 수상", {"공모전명": "상훈명", "주최기관": "수여기관", "등급": "수상등급", "기여내용": "내용"}),
        ("해커톤 수상", {"대회명": "상훈명", "주최기관": "수여기관", "등급": "수상등급", "기여내용": "내용"}),
    ],
}
_NAME_COL = {"컴퓨터활용": "프로그램명", "수상": "상훈명", "교육이수": "과정명"}

# 같은 종류의 것을 담는 묶음끼리(한 풀): 지원서 「자격증」 칸은 국가기술·국가전문·민간 자격 … 줄을, 「경력」 칸은 인턴·아르바이트 …
# 줄을 모두 모아 읽는다. 장부는 같은 것을 이름이 다른 묶음에 나눠 두기 쉬워서, 묶음 하나만 읽으면 지원서에 빠진다.
# 대분류 → 같은 종류가 아닌 묶음(정보·증빙·성과처럼 따로 묻는 것). 풀 안 묶음은 서로를 읽는다(칸은 같은 뜻 칸으로 옮김)
POOLS: dict[str, tuple[str, ...]] = {
    "자격증·면허·공인시험": ("자격 갱신정보", "기타 공인시험"),
    "수상경력": ("수상 증빙",),
    "교육이수·훈련": ("학교교육(NCS)", "교육성과", "세미나", "워크숍", "컨퍼런스 참가"),
    "경력사항": ("회사정보", "근무정보", "연봉정보", "부서이동", "승진이력", "경력공백", "인사평가"),
    "프로젝트·수행과제": (),
    "사회경험·교내외 활동": ("공모전 참가", "해커톤 참가", "경진대회 참가", "기타 경험"),
}


def pool_of(sec: str) -> list[str]:
    """그 묶음과 같이 읽는 묶음들(자기 자신 빼고). 컴퓨터활용처럼 칸 이름을 정해 둔 묶음(FAMILY)은 그 목록."""
    if sec in FAMILY:
        return [o for o, _ in FAMILY[sec]]
    s = SECTIONS.get(sec)
    if not s or s.group not in POOLS or sec in POOLS[s.group]:
        return []
    return [x.key for x in SECTIONS.values() if x.group == s.group and x.key != sec and x.key not in POOLS[s.group]]


def col_map(src: str, dst: str) -> dict[str, str]:
    """src 묶음 칸 → dst 묶음의 같은 뜻 칸. 정해 둔 이름(FAMILY) → 같은 이름 → 다른 이름(SYNONYMS) 순. 이름 칸끼리는 늘 잇는다."""
    from app.services.profile.resume_catalog import col_for
    fixed = dict(FAMILY.get(dst, [])).get(src, {})
    out: dict[str, str] = {}
    for c in cols(src):
        to = fixed.get(c) or (c if c in cols(dst) else None) or col_for(dst, c)
        if to and to in cols(dst) and to not in out.values():
            out[c] = to
    a, b = _name_col(src), _name_col(dst)
    if a and b and a not in out and b not in out.values():
        out[a] = b
    return out


# 날짜 칸이 있는 반복 묶음은 지원서에 최근 것부터 넣는다(장부에 쌓인 순서는 읽은 자료 순서라 뒤섞여 보인다)
SORT_DATE = {"자격증": "취득일", "공인외국어시험": ("응시일", "취득일"), "수상": "수상일", "교육이수": "종료일",
             "봉사활동": "종료일", "해외경험": "출국일"}


def _when(sec: str, row: dict) -> str:
    cs = SORT_DATE.get(sec)
    for c in (cs,) if isinstance(cs, str) else cs or ():
        if m := re.search(r"(\d{4})\D{0,3}(\d{1,2})?(?:\D{0,3}(\d{1,2}))?", str(row.get(c) or "")):
            return f"{m[1]}{int(m[2] or 0):02d}{int(m[3] or 0):02d}"
    return ""


def _split_names(sec: str, row: dict) -> list[dict]:
    """한 줄에 여러 프로그램을 적은 컴퓨터활용 줄(「MariaDB / MySQL / Oracle」)은 지원서 한 칸에 하나씩 넣게 나눈다."""
    name = _NAME_COL.get(sec)
    if sec != "컴퓨터활용" or not name:
        return [row]
    parts = [p.strip() for p in re.split(r"\s*[/,·]\s*|\s+및\s+", row.get(name) or "") if p.strip()]
    return [row] if len(parts) < 2 else [row | {name: p, "_part": p} for p in parts]


def _name_col(sec: str) -> str | None:
    return _NAME_COL.get(sec) or next((c for c in cols(sec) if c.endswith("명")), None)


class Items(dict):
    """묶음 → 줄 목록. asked: 지금 채우는 지원서가 따로 묻는 묶음들(그 묶음 줄은 다른 칸에 또 넣지 않는다)."""
    asked: frozenset = frozenset()


def rows_of(all_items: dict[str, list[dict]], sec: str) -> list[dict]:
    """지원서 칸이 읽는 그 묶음의 줄(숨긴 줄 빼고). 같은 풀의 묶음(pool_of) 줄도 같은 뜻 칸으로 옮겨 모으고,
    같은 것(다른 이름으로 쓴 것·같은 경험 카드에서 온 것)은 한 줄로 합쳐 빈 칸을 서로 채운다. 하나만 고르지 않는다.
    합친 줄은 _members 에 장부의 원래 줄(id·묶음·칸 이름 짝)을 모두 들고 있다(지원서에 적은 값·합친 값을 다 같이 돌려 넣는 데 씀).
    날짜가 있는 묶음은 최근 것부터."""
    out: list[dict] = []
    def add(row: dict, member: tuple) -> None:
        for r in _split_names(sec, row):
            # 같은 줄(다른 이름으로 쓴 것, 또는 같은 경험 카드에서 온 「공모전 수상」 줄)이면 빈 칸만 채운다
            twin = next((k for k in out if same_row(sec, k, r) or (r.get("_exp") and k.get("_exp") == r.get("_exp")
                                                                    and (r.get("_from") or k.get("_from")))), None)
            if twin is None:
                out.append(dict(r) | {"_members": [member]})
                continue
            for c in cols(sec):
                if not twin.get(c) and r.get(c):
                    twin[c] = r[c]
            twin["_star"] = twin.get("_star") or r.get("_star")
            twin["_story"] = twin.get("_story") or r.get("_story")
            twin["_exp"] = twin.get("_exp") or r.get("_exp")
            if member not in twin["_members"]:
                twin["_members"].append(member)
    pooled = sec in FAMILY or bool(pool_of(sec))
    name = _name_col(sec) if pooled else None
    ident = {c: c for c in cols(sec)}
    for x in all_items.get(sec, []):
        # 이름 칸이 빈 줄(지원서에서 수준·사용기간만 적혀 생긴 줄)은 지원서 칸에 넣지 않는다: 어느 것의 수준인지 모른다
        if x.get("_source") != "hidden" and (not name or x.get(name)):
            add(x, (x.get("_id"), sec, ident))
    asked = getattr(all_items, "asked", frozenset())
    for other in pool_of(sec):
        if other in asked:
            continue   # 이 지원서가 그 묶음을 따로 묻는다(「인턴 경력」 칸이 따로 있음): 거기에만 넣는다
        ren = col_map(other, sec)
        for x in all_items.get(other, []):
            if x.get("_source") == "hidden":
                continue
            row = {c: "" for c in cols(sec)}
            for c, v in x.items():
                to = ren.get(c)
                if to in row and v and not row[to]:
                    row[to] = v
            if name and not row.get(name):
                continue
            if any(row.get(c) for c in cols(sec)):
                add(row | {"_id": x.get("_id"), "_source": x.get("_source"), "_from": other, "_exp": x.get("_exp"),
                           "_story": x.get("_story"), "_star": x.get("_star")}, (x.get("_id"), other, ren))
    if sec in SORT_DATE:
        out.sort(key=lambda r: _when(sec, r) or "0", reverse=True)   # 날짜 없는 줄은 맨 뒤(파이썬 정렬은 안정이라 나머지 순서는 그대로)
    out.sort(key=lambda r: not r.get("_star"))   # ⭐ 줄이 먼저: 지원서 칸이 모자라면 ⭐ 부터 들어간다
    return out


# ---------------------------------------------------------------- 즐겨찾기 ⭐
# 줄 id 의 star 칸 + 「묶음|줄 열쇠」 목록(설정). 앱이 옮긴 줄·AI 줄은 다시 정리할 때 새 줄로 바뀌어서 열쇠로도 기억한다.
STARS = "resume.stars"


def star_keys(conn: sqlite3.Connection) -> set[str]:
    try:
        return set(get_setting(conn, STARS) or [])
    except sqlite3.Error:
        return set()


def toggle_star(conn: sqlite3.Connection, item_id: int) -> bool:
    """줄 하나 ⭐ 켜고 끄기. 켜졌으면 True."""
    r = conn.execute("SELECT section, data_json, star FROM resume_items WHERE id = ?", (item_id,)).fetchone()
    if r is None:
        raise KeyError(item_id)
    k = f"{r['section']}|{_key(r['section'], {c: '' for c in cols(r['section'])} | json.loads(r['data_json'] or '{}'))}" \
        if r["section"] in SECTIONS else ""
    keys = star_keys(conn)
    on = not (r["star"] or k in keys)
    conn.execute("UPDATE resume_items SET star = ? WHERE id = ?", (int(on), item_id))
    if k:
        (keys.add if on else keys.discard)(k)
        set_setting(conn, STARS, sorted(keys))
    conn.commit()
    return on


# ---------------------------------------------------------------- 합치기
# 같은 것을 이름이 다른 줄·다른 묶음에 나눠 적은 것(「SQLD」·「SQL개발자」, 「공모전 수상」·「수상」)을 한 줄로 모은다.
# 하나를 고르지 않는다: 빈 칸은 채우고, 설명 칸은 다른 내용을 이어 붙이고, 맞는 칸이 없는 값도 설명 칸에 남긴다.
# 남는 줄은 「고침(user)」, 합쳐진 줄은 숨김이라 다시 정리해도 살아나지 않는다.
NOT_SAME = "resume.not_same"   # 「다른 거예요」 한 짝(줄 열쇠 둘)
_KEEP_ONE = re.compile(r"일$|일자$|기간|연도|년도|번호|점수|등급|학점|구분|여부|^수준$|^숙련도$")


def _note_col(sec: str) -> str | None:
    """맞는 칸이 없는 값을 남길 설명 칸."""
    return next((c for c in cols(sec) if re.search(r"내용$|^설명$|^비고$|^상세|^활동$|^담당업무$", c)), None)


def _row(conn: sqlite3.Connection, item_id: int):
    r = conn.execute("SELECT id, section, data_json, source, exp_id, star FROM resume_items WHERE id = ?", (item_id,)).fetchone()
    if r is None or r["section"] not in SECTIONS:
        raise KeyError(item_id)
    return r, {c: "" for c in cols(r["section"])} | json.loads(r["data_json"] or "{}")


def mergeable(a: str, b: str) -> bool:
    """두 묶음의 줄을 합칠 수 있나: 같은 묶음이거나 같은 풀(pool_of)."""
    return a == b or b in pool_of(a) or a in pool_of(b)


def merge_items(conn: sqlite3.Connection, keep_id: int, other_ids: list[int]) -> int:
    """other 줄들을 keep 줄로 모은다. 합친 줄 수를 돌려준다."""
    keep, data = _row(conn, keep_id)
    sec, exp, star, n = keep["section"], keep["exp_id"], bool(keep["star"]), 0
    note = _note_col(sec)
    name = _name_col(sec)
    for oid in other_ids:
        if oid == keep_id:
            continue
        other, od = _row(conn, oid)
        if not mergeable(sec, other["section"]) or other["source"] == "hidden":
            continue
        ren = {c: c for c in cols(sec)} if other["section"] == sec else col_map(other["section"], sec)
        for c, v in od.items():
            v = str(v or "").strip()
            if not v:
                continue
            to = ren.get(c)
            if to and not data.get(to):
                data[to] = v
            elif to and norm(v) not in norm(data[to]) and to != name and not _KEEP_ONE.search(to):
                data[to] = f"{data[to]} / {v}"[:500]   # 설명 칸: 둘 다 남긴다
            elif not to and note and norm(v) not in norm(data.get(note) or ""):
                data[note] = (f"{data[note]} / " if data.get(note) else "") + f"{c}: {v}"
                data[note] = data[note][:500]
        exp = exp or other["exp_id"]
        star = star or bool(other["star"])
        conn.execute("UPDATE resume_items SET source = 'hidden', updated_at = datetime('now') WHERE id = ?", (oid,))
        n += 1
    if n:
        conn.execute("UPDATE resume_items SET data_json = ?, source = 'user', exp_id = ?, star = ?, updated_at = datetime('now') "
                     "WHERE id = ?", (json.dumps(_clean(sec, data), ensure_ascii=False), exp, int(star), keep_id))
    conn.commit()
    return n


def _pair_key(conn: sqlite3.Connection, a: dict, b: dict) -> str:
    ka, kb = f"{a['_sec']}|{_key(a['_sec'], a)}", f"{b['_sec']}|{_key(b['_sec'], b)}"
    return " ~ ".join(sorted((ka, kb)))


def not_same(conn: sqlite3.Connection, a_id: int, b_id: int) -> None:
    """「다른 거예요」: 이 두 줄은 다시 같은 것일 수 있다고 묻지 않는다(다시 정리해 줄 id 가 바뀌어도 열쇠로 기억)."""
    (ra, da), (rb, db) = _row(conn, a_id), _row(conn, b_id)
    keys = set(get_setting(conn, NOT_SAME) or [])
    keys.add(_pair_key(conn, da | {"_sec": ra["section"]}, db | {"_sec": rb["section"]}))
    set_setting(conn, NOT_SAME, sorted(keys))
    conn.commit()


def _span(sec: str, row: dict) -> tuple[str, str]:
    """줄의 기간(YYYY-MM). 시작·끝 칸, 없으면 「기간」 칸, 그것도 없으면 날짜 칸 하나."""
    s = next((row[c] for c in cols(sec) if c in START_COLS and row.get(c)), "")
    e = next((row[c] for c in cols(sec) if c in END_COLS and row.get(c)), "")
    if not s and (p := next((row[c] for c in cols(sec) if "기간" in c and row.get(c)), "")):
        s, e = _split_period(p)
    if not s:
        s = next((row[c] for c in cols(sec) if re.search(r"일$|일자$", c) and row.get(c)), "")
    s, e = _split_period(s)[0] or s[:7], (_split_period(e)[0] or e[:7]) if e else ""
    return s, e or s


def _overlap(a: tuple[str, str], b: tuple[str, str]) -> bool:
    return bool(a[0] and b[0]) and a[0] <= b[1] and b[0] <= a[1]


_ORG = re.compile(r"기관|회사명|근무처|발주처|주최|주관|학교명|단체명|소속")


def _orgs(sec: str, row: dict) -> set[str]:
    return {norm(row[c]) for c in cols(sec) if _ORG.search(c) and row.get(c) and len(norm(row[c])) >= 2}


def candidates(conn: sqlite3.Connection, limit: int = 30) -> list[dict]:
    """같은 것일 수 있는 두 줄(같은 묶음이나 같은 풀). 근거: 다른 이름이 같음·같은 경험 카드·같은 기관 + 기간 겹침이나
    이름 낱말 겹침·기간 겹침 + 이름 낱말 둘 이상 겹침. 「다른 거예요」 한 짝은 빼고, AI 를 부르지 않는다."""
    all_items = items(conn)
    rows = [x | {"_sec": s} for s, xs in all_items.items() for x in xs if x["_source"] != "hidden"]
    no = set(get_setting(conn, NOT_SAME) or [])
    for x in rows:   # 줄마다 한 번만 센다(짝은 줄 수의 제곱이라)
        sx = x["_sec"]
        x["_nm"] = str(x.get(_name_col(sx) or "") or _key(sx, x).split(":", 1)[1])
        x["_al"], x["_wd"] = _aliases(x["_nm"]) | {norm(x["_nm"])}, _words(x["_nm"])
        x["_sp"], x["_og"] = _span(sx, x), _orgs(sx, x)
    ok = {}
    out = []
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            sa, sb = a["_sec"], b["_sec"]
            if (sa, sb) not in ok:
                ok[sa, sb] = mergeable(sa, sb)
            na, nb = a["_nm"], b["_nm"]
            if not ok[sa, sb] or not (na and nb):
                continue
            wa, wb = a["_wd"], b["_wd"]
            span = _overlap(a["_sp"], b["_sp"])
            org = bool(a["_og"] & b["_og"])
            if a["_al"] & b["_al"] - {""}:
                why = "이름이 같아요"
            elif a["_exp"] and a["_exp"] == b["_exp"] and sa != sb:
                why = "같은 경험에서 왔어요"
            elif org and (span or wa & wb):
                why = "기관이 같고 " + ("기간이 겹쳐요" if span else "이름이 비슷해요")
            elif span and len(wa & wb) >= 2:
                why = "기간이 겹치고 이름이 비슷해요"
            else:
                continue
            if _pair_key(conn, a, b) in no:
                continue
            out.append({"a": {"id": a["_id"], "sec": sa, "name": na}, "b": {"id": b["_id"], "sec": sb, "name": nb}, "why": why})
            if len(out) >= limit:
                return out
    return out


def value(all_items: dict[str, list[dict]], key: str) -> str | None:
    sec, n, col = _split_key(key)
    rows = rows_of(all_items, sec)
    if n > len(rows):
        return None
    row = rows[n - 1]
    if row.get(col):
        return row[col]
    return _derived(sec, col, row)


def row_words(all_items: dict[str, list[dict]], key: str) -> list[str]:
    """그 칸이 든 줄의 다른 짧은 값(언어 「영어」·전공 …). 검색 결과가 여러 개일 때 맞는 걸 가리는 데 쓴다."""
    try:
        sec, n, col = _split_key(key)
    except (ValueError, KeyError):
        return []
    rows = rows_of(all_items, sec)
    if n > len(rows):
        return []
    out = []
    for c, v in rows[n - 1].items():
        v = str(v or "").strip()
        if c.startswith("_") or c == col or not v or len(v) > 12 or not re.search(r"[A-Za-z가-힣]", v):
            continue
        out.append(v)
    return out[:6]


def _derived(sec: str, col: str, row: dict) -> str | None:
    """적힌 칸에서 바로 알 수 있는 구분 칸(지원서는 이걸 먼저 골라야 학교 칸이 켜지는 곳이 많다)."""
    if col == "재직/퇴사":
        return "퇴사" if row.get("퇴사일") else None
    if col == "졸업구분" and (m := re.match(r"(\d{4})\D{0,3}(\d{1,2})", row.get("졸업일") or "")):
        return "졸업" if (int(m[1]), int(m[2])) <= (date.today().year, date.today().month) else "졸업예정"
    if sec == "대학교" and col == "학위" and (name := (row.get("학교명") or "").strip()):
        if re.search(r"대학교(\s|$|\()", name) and not re.search(r"전문|기능|폴리텍", name):
            return "학사"
        if re.search(r"전문대학|폴리텍|기능대학", name):
            return "전문학사"
    if sec == "공인외국어시험" and col in ("응시일", "취득일"):   # 어학 성적은 응시일과 발표(취득)일 중 하나만 적힌 경우가 많다
        return row.get("취득일" if col == "응시일" else "응시일") or None
    if sec == "공인외국어시험" and col == "등급" and not re.fullmatch(r"[\d.,\s점]+", row.get("점수") or "0"):
        return row.get("점수") or None   # OPIc·TOEIC Speaking 은 점수 칸에 등급(IH)을 적어 둔 경우
    if sec == "컴퓨터활용" and col == "구분":
        return _sw_kind(row.get("프로그램명") or "", row.get("_from") or "")
    if (story := row.get("_story")) and (parts := _story_for(col)):
        # 지원서의 주관식 설명 칸(교육내용·활동내용·본인역할 …)이 장부 줄엔 비어 있어도 이어진 경험 카드 이야기로 채운다
        text = "\n".join(story[p] for p in parts if story.get(p))
        if text:
            return text
    if col in ORG_ROLES:   # 주최·주관·수여기관은 같은 곳인 경우가 많고 자료엔 하나만 적혀 있기 쉽다
        return next((row[c] for c in ORG_ROLES[col] if row.get(c)), None)
    return None


# 설명 칸 → 경험 카드의 어느 칸으로 채우는지. 이름·날짜·기관 같은 짧은 칸은 넣지 않는다
_STORY_COLS = (
    (r"^(본인)?역할$|^담당역할$|^기여내용$", ("role",)),
    (r"성과|결과|수상사유", ("result", "metrics")),
    (r"내용$|^담당업무$|^주요업무$|^업무내용$|^커리큘럼$|^활동$|^설명$|^상세", ("situation", "action", "result")),
)


def _story_for(col: str) -> tuple[str, ...] | None:
    return next((parts for rx, parts in _STORY_COLS if re.search(rx, col)), None)


# 기관 칸끼리 서로 대신하는 순서(같은 줄 안에서만). 교육기관·소속기관·수행기관처럼 뜻이 다른 칸은 넣지 않는다
ORG_ROLES = {
    "주최기관": ("주관기관", "수여기관", "운영기관"),
    "주관기관": ("주최기관", "운영기관", "수여기관"),
    "수여기관": ("주최기관", "주관기관", "대회명"),   # 영화제·대회가 주는 상은 그 대회가 주는 곳
    "운영기관": ("주관기관", "주최기관"),
    "발급기관": ("시행기관", "수여기관"),
    "시행기관": ("발급기관",),
}


# 컴퓨터활용 「구분」(OA·언어·그래픽·공학용·기타): 지원서는 이걸 먼저 골라야 프로그램명 칸이 켜지는 곳이 많다
_SW_KINDS = (
    ("OA", r"excel|엑셀|word\b|워드|power\s*point|파워\s*포인트|ppt|한글|hwp|한컴|outlook|access|office|오피스|스프레드\s*시트|spreadsheet|google\s*(docs|sheets)"),
    ("언어", r"python|파이썬|java|자바|sql|c\+\+|c#|\bc\b|\br\b|javascript|typescript|vba|kotlin|swift|go\b|matlab 언어|html|css|php|ruby|scala"),
    ("그래픽", r"photoshop|포토샵|illustrator|일러스트|figma|피그마|premiere|프리미어|after\s*effects|애프터\s*이펙트|indesign|인디자인|sketch|canva|캔바|lightroom|blender"),
    ("공학용", r"cad|캐드|matlab|매트랩|solidworks|catia|ansys|labview|spss|sas\b|stata|minitab|arcgis"),
)


def _sw_kind(name: str, src: str) -> str | None:
    if src in ("프로그래밍 언어", "데이터베이스"):
        return "언어"
    if src == "디자인 도구":
        return "그래픽"
    if src == "OA 활용능력":
        return "OA"
    for kind, rx in _SW_KINDS:
        if re.search(rx, name, re.I):
            return kind
    return None   # 목록에 없는 이름: 지원서 화면에서 보기 목록을 보고 AI 가 고른다(web.choose_options)


def key_label(key: str) -> str:
    sec, n, col = _split_key(key)
    return f"{sec} {n} {col}"


# 채용 솔루션(recruiter.co.kr 등)의 칸 name: 「career[0].company」「license[1].acquireDate」「highschool.entranceDate」
NAME_RE = re.compile(r"^([A-Za-z]+)(?:\[(\d+)\])?\.([A-Za-z]+)(?:\[\d+\]\.([A-Za-z]+))?$")
NAME_SECTIONS = (
    (r"^intern", "인턴경력"),
    (r"^career|^work(ing)?exp|^employ", "직장경력"),
    (r"^project", "프로젝트"),
    (r"^(language|foreign)(skill|ability)", "외국어활용능력"),
    (r"^(language|foreign|lang)(exam|test|score)", "공인외국어시험"),
    (r"^oversea|^abroad", "해외경험"),
    (r"^licen[cs]e|^certif", "자격증"),
    (r"^(software|computer|oa)", "컴퓨터활용"),
    (r"^award|^prize", "수상"),
    (r"^(education|training|course)", "교육이수"),
    (r"^volunteer", "봉사활동"),
    (r"^club", "동아리"),
    (r"^(activit|extracurricular)", "대외활동"),
    (r"^(military|army)", "병역사항"),
    (r"^high.?school", "고등학교"),
    (r"^grad\w*school|^graduate", "대학원"),
    (r"^(college|univ)", "대학교"),
)
_SCHOOL = [(r"graduat\w*(type|status|code)", "졸업구분"), (r"entrance\w*type|entry|transfer", "입학구분"), (r"location|region|area", "소재지"),
           (r"category|track|series|affiliation", "계열"), (r"day|night", "주야구분"), (r"degree", "학위"),
           (r"branch|campus", "본분교"), (r"entrance|admission|enter", "입학일"), (r"graduat\w*date|end", "졸업일"),
           (r"perfect|max|total", "만점"), (r"score|gpa|grade", "평점"), (r"major", "전공"),
           (r"school|name", "학교명"), (r"entry|transfer", "입학구분")]
NAME_COLS: dict[str, list[tuple[str, str]]] = {
    "직장경력": [(r"reason|retire", "퇴직사유"), (r"criteria|employ|type", "고용형태"), (r"company|corp|organ", "회사명"),
             (r"dept|department", "부서"), (r"position|rank|grade|title", "직급"), (r"duty|responsib", "직책"),
             (r"task|job|work(content|detail)", "담당업무"), (r"entrance|start|join|begin|from", "입사일"),
             (r"leav|end|resign|to$", "퇴사일"), (r"working|status|current", "재직/퇴사")],
    "인턴경력": [(r"company|corp|organ", "회사명"), (r"dept|department", "부서"), (r"type|kind", "인턴유형"),
             (r"task|duty|work", "담당업무"), (r"start|entrance|begin|from", "시작일"), (r"end|leav|to$", "종료일"),
             (r"job", "직무"), (r"result|perform|achiev", "성과"), (r"convert|regular", "정규직 전환여부")],
    "프로젝트": [(r"client|order", "발주처"), (r"(project)?name|title", "프로젝트명"), (r"workplace|company|place", "근무처"),
             (r"start|begin|entrance|from", "시작일"), (r"end|finish|leav|to$", "종료일"),
             (r"contribut|share|percent|rate", "기여도"), (r"role|part", "역할"),
             (r"comment|content|desc|detail", "수행내용")],
    "외국어활용능력": [(r"language|lang", "언어"), (r"speak|convers", "회화수준"), (r"writ|composit", "작문수준"),
                (r"read", "독해수준"), (r"listen|hear", "듣기수준")],
    "공인외국어시험": [(r"(exam|test)(name|code|kind)?$|kind", "시험명"), (r"grade|level|class", "등급"), (r"score", "점수"),
                (r"(exam|test|take)\w*date", "응시일"), (r"acquir|date", "취득일"), (r"regist|number|no$", "등록번호"),
                (r"language|lang", "언어")],
    "해외경험": [(r"purpose|reason", "목적"), (r"country|nation", "국가"), (r"city", "도시"),
             (r"depart|start|from", "출국일"), (r"return|end|to$", "입국일"), (r"comment|content|desc", "내용")],
    "자격증": [(r"organ|issu|agency|instit", "발급기관"), (r"regist|number|no$", "등록번호"),
            (r"acquir|date|get", "취득일"), (r"grade|level", "등급"), (r"name|title|licen", "자격증명")],
    "컴퓨터활용": [(r"category|kind|type", "구분"), (r"level|grade|skill$", "수준"), (r"period|used|year", "사용기간"),
              (r"name|program|software", "프로그램명"), (r"comment|content|desc", "활용내용")],
    "수상": [(r"organ|issu|agency|host", "수여기관"), (r"date", "수상일"), (r"grade|level|rank", "수상등급"),
           (r"comment|content|desc|detail", "내용"), (r"name|title|award", "상훈명")],
    "교육이수": [(r"organ|agency|instit|host", "교육기관"), (r"start|begin|from", "시작일"), (r"end|finish|to$", "종료일"),
             (r"time|hour", "교육시간"), (r"comment|content|desc|detail", "교육내용"),
             (r"name|title|education|course", "과정명")],
    "봉사활동": [(r"organ|agency|host", "활동기관"), (r"start|begin|from", "시작일"), (r"end|finish|to$", "종료일"),
             (r"time|hour", "봉사시간"), (r"comment|content|desc", "봉사내용"), (r"name|title", "봉사명")],
    "동아리": [(r"organ|agency|group", "소속기관"), (r"position|role", "직책"), (r"start|begin|from", "시작일"),
            (r"end|finish|to$", "종료일"), (r"comment|content|desc", "활동내용"), (r"name|title|club", "동아리명")],
    "대외활동": [(r"organ|agency|group|host", "주최기관"), (r"role|position", "역할"), (r"start|begin|from", "시작일"),
             (r"end|finish|to$", "종료일"), (r"comment|content|desc|detail", "내용"), (r"name|title|activit", "활동명")],
    "병역사항": [(r"discharge\w*(reason|type)|reason", "전역구분"), (r"status|type|kind|served", "병역구분"),
             (r"branch|army|force", "군별"), (r"rank|grade", "계급"), (r"special|mos|part", "병과"),
             (r"entrance|start|enlist|join", "복무 시작일"), (r"end|discharge|leav", "복무 종료일")],
    "고등학교": _SCHOOL, "대학교": _SCHOOL, "대학원": _SCHOOL,
}

# 화면 제목에 이 말이 있으면 그 묶음(묶음 이름이 그대로 안 나오는 흔한 제목)
HEADINGS = (
    (r"추가\s*경험|기타\s*경험", "추가 경험"),
    (r"해외\s*연수|어학\s*연수", "어학연수"),
    (r"교환\s*학생", "교환학생"),
    (r"해외\s*(경험|체류)", "해외경험"),
    (r"외국어\s*(활용|구사|능력)|언어\s*능력", "외국어활용능력"),
    (r"공인\s*외국어|어학\s*(시험|성적|사항)|외국어\s*시험|어학", "공인외국어시험"),
    (r"인턴", "인턴경력"),
    (r"아르바이트|알바", "아르바이트"),
    (r"프로젝트|수행\s*과제", "프로젝트"),
    (r"수상|상훈|포상", "수상"),
    (r"경력|직장|근무\s*(경험|이력)", "직장경력"),
    (r"컴퓨터|OA|소프트웨어|S/?W|IT\s*활용|PC\s*활용", "컴퓨터활용"),
    (r"자격|면허", "자격증"),
    (r"봉사", "봉사활동"),
    (r"동아리", "동아리"),
    (r"교육\s*(이수|사항|과정)|연수\s*(사항|이력)|훈련", "교육이수"),
    (r"대외\s*활동|사회\s*활동|기타\s*활동|활동\s*사항", "대외활동"),
    (r"병역|군\s*(복무|경력)", "병역사항"),
    (r"대학원", "대학원"),
    (r"고등\s*학교|고교", "고등학교"),
    (r"대학교|대학\b|학부", "대학교"),
    (r"취미", "취미"), (r"특기", "특기"), (r"존경", "존경하는 인물"),
    (r"보훈", "보훈사항"), (r"장애", "장애사항"), (r"희망\s*(연봉|급여)", "희망연봉"),
    (r"희망\s*근무\s*지", "희망근무지역"), (r"추천인", "추천인"), (r"논문", "학술논문"), (r"특허", "특허"),
)
_PERIOD_RE = re.compile(r"기간|일자|날짜|년월")
_HALF_RE = re.compile(r"\s*(시작|종료)$")
_UNIT_RE = re.compile(r"\s*(연도|년도|연월|년월|일자|날짜)$")


def _section_from_heading(head: str) -> str | None:
    """제목 「경력사항 > 직장경력」 → 묶음. 묶음 이름이 그대로 있으면 가장 긴 것, 없으면 흔한 제목 표."""
    parts = [p for p in re.split(r"\s*>\s*", head or "") if p]
    for part in reversed(parts):   # 가까운 제목부터
        n = norm(part)
        hit = max((s for s in SECTIONS if len(norm(s)) >= 2 and norm(s) in n), key=lambda s: len(norm(s)), default=None)
        if hit:
            return hit
        for rx, sec in HEADINGS:
            if re.search(rx, part, re.I):
                return sec
    return None


def key_by_name(name: str) -> str | None:
    """칸 name 이 뜻을 담고 있을 때만(career[0].company …)."""
    m = NAME_RE.match(name or "")
    if not m:
        return None
    prefix, idx, sub, inner = m.groups()
    sec = next((s for rx, s in NAME_SECTIONS if re.search(rx, prefix, re.I)), None)
    if not sec:
        return None
    text = (sub + (inner or "")).lower()
    if inner and re.search(r"major", sub, re.I) and sec in ("대학교", "대학원"):   # collegeMajor[0].majorName
        if re.search(r"double|minor|sub|second", inner, re.I):
            return None   # 복수·부전공은 「추가전공」 묶음이라 학교 줄과 번호가 다르다
        text = "category" if re.search(r"category|series|affiliation", inner, re.I) else "major"   # 전공 계열 고르기
    col = next((c for rx, c in NAME_COLS.get(sec, []) if re.search(rx, text)), None)
    return f"r.{sec}.{int(idx or 0) + 1}.{col}" if col else None


def key_by_label(label: str, heading: str, nth: int = 1) -> str | None:
    """제목 + 이름표로. nth: 같은 제목 안에 같은 이름표가 몇 번째로 나왔는지(경력 2 …)."""
    sec = _section_from_heading(heading)
    if not sec:
        return None
    col = col_for(sec, label)
    if not col and (bare := re.sub(r"\s*(검색|찾기|조회)$", "", label or "").strip()) and bare != label:
        col = col_for(sec, bare)   # 「학교검색」「자격증검색」 칸 = 학교명·자격증명
    label = re.sub(r"[\s*★:]+$", "", label or "")   # 「입학 연도 *」 필수 표시
    if not col and (m := _HALF_RE.search(label or "")):   # 확장이 「~」 앞뒤로 가른 「재학기간 시작·종료」
        pick = [c for c in cols(sec) if c in (START_COLS if m.group(1) == "시작" else END_COLS)]
        col = pick[0] if pick else None
        label = "" if col else label[:m.start()]
    if not col and (bare := _UNIT_RE.sub("", label or "").strip()) and bare != (label or "").strip():
        col = col_for(sec, bare + "일") or col_for(sec, bare)   # 「졸업 연도」「입사 년월」 = 졸업일·입사일
    if not col and _PERIOD_RE.search(label or ""):   # 「기간」 칸이 두 개면 앞이 시작
        starts = [c for c in cols(sec) if c in START_COLS]
        ends = [c for c in cols(sec) if c in END_COLS]
        if starts and ends:
            col = starts[0] if nth % 2 else ends[0]
            nth = (nth + 1) // 2
    return f"r.{sec}.{nth}.{col}" if col else None


def key_for(name: str, label: str, heading: str, nth: int = 1) -> str | None:
    return key_by_name(name) or key_by_label(label, heading, nth)


def view(conn: sqlite3.Connection) -> list[dict]:
    """화면용: 대분류 → 묶음(줄 있는 것 / 빈 것)."""
    from app.services.ledger.items import storyable
    all_items = items(conn)
    titles = {r[0]: r[1] for r in conn.execute("SELECT id, title FROM experiences WHERE status != 'removed'")}
    out = []
    for g, how in GROUPS:
        secs = []
        for s in sections_of(g):
            rows = [x for x in all_items[s.key] if x["_source"] != "hidden"]
            secs.append({"key": s.key, "cols": s.cols, "rows": [{
                "id": x["_id"], "source": x["_source"], "star": x.get("_star"),
                "exp": x["_exp"] if x["_exp"] in titles else None, "exp_title": titles.get(x["_exp"]),
                # 이야기가 될 줄인데 경험이 없음(한쪽에만 있음). 앱이 옮긴 줄은 장부 줄과 합쳐 보이므로 뺀다
                "lonely": storyable(s.key) and x["_exp"] not in titles and x["_source"] != "auto",
                "main": [x[c] for c in s.cols if x.get(c)][:3],
                "empty": [c for c in s.cols if not x.get(c)],
                "cells": [{"col": c, "value": x.get(c, "")} for c in s.cols]} for x in rows]})
        for sec in secs:   # 표 머리글: 어느 줄에든 값이 있는 칸만(앞에서 5개)
            used = [c for c in sec["cols"] if any(x["cells"][i]["value"] for x in sec["rows"] for i in [sec["cols"].index(c)])]
            sec["shown"] = used[:5]
            for x in sec["rows"]:
                x["shown"] = [next(c["value"] for c in x["cells"] if c["col"] == k) for k in sec["shown"]]
        out.append({"title": g, "how": how, "filled": [s for s in secs if s["rows"]],
                    "empty": [s for s in secs if not s["rows"]],
                    "lines": sum(len(s["rows"]) for s in secs)})
    by_sec = {s["key"]: s for g in out for s in g["filled"]}
    for key, s in by_sec.items():   # 「다른 줄과 합치기」에서 고를 수 있는 줄: 같은 묶음·같은 풀
        s["peers"] = [{"id": x["id"], "label": f"{o} · " + (" / ".join(x["main"]) or "빈 줄")}
                      for o, t in by_sec.items() if mergeable(key, o) for x in t["rows"]][:200]
    return out


def adopt_answers(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """예전에 지원서에서 이름표로만 기억해 둔 값을 이력서 항목 빈 칸으로 옮긴다. 맞는 칸이 없는 것만 돌려준다(화면에 보여 줌)."""
    from app.services.apply.web import ANSWERS
    from app.services.forms.mapping import RULES, _lookup
    answers = get_setting(conn, ANSWERS) or {}
    if not answers:
        return []
    items_now, left, moved = items(conn), [], False
    for label, val in answers.items():
        key = r_key(_lookup(RULES, label))
        if not key:
            sec = next((s for s in ("기본정보", "연락처", "주소", "병역사항", "고등학교", "대학교") if col_for(s, label)), None)
            key = f"r.{sec}.1.{col_for(sec, label)}" if sec else None
        if key and not value(items_now, key):
            moved |= learn(conn, key, val)
        elif not key:
            left.append((label, val))
    if moved:
        conn.commit()
    return left
