"""이력서 항목: 표준표(`resume_catalog`, 대분류 19개 + 추가 경험)를 기준으로 내 정보를 칸에 담는다.

- 있는 내용만 채우고 없는 칸은 비워 둔다. 지어내지 않는다.
- 기본 정보에서 바로 아는 칸(이름·학교·자격증·병역 …)은 앱이 옮긴다(source='auto', AI 없음).
- 경험 카드(가린 글)는 AI 가 대분류로 먼저 가르고(1번), 대분류마다 묶음·칸으로 나눠 담는다(대분류당 1번).
- 어느 묶음에도 안 들어간 경험 카드는 앱이 「추가 경험」으로 옮긴다. 그래서 장부에서 빠지는 경험이 없다.
- 동생이 고친 줄은 source='user', 지운 줄은 'hidden' 으로 남고 다시 정리해도 덮지 않는다.
- 직접 적는 대분류(우대사항·희망 조건·추천인·증빙서류)는 AI 에 보내지도, AI 가 채우지도 않는다.
지원서 채우기(`apply.web`)·양식 채우기는 `key_for` 로 칸을 「r.묶음.번호.칸」에 맞추고 `value` 로 꺼낸다.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3

from app.db.settings import get_setting, set_setting
from app.services.llm.client import LLMError, complete_json, pick_provider
from app.services.profile.resume_catalog import (END_COLS, GROUPS, SECTIONS, START_COLS, ai_groups, col_for, norm,
                                                 sections_of)

VERSION = "resume-v3"   # 프롬프트를 바꾸면 올린다
MAX_CARDS = 80
EXTRA = "추가 경험"


def cols(section: str) -> list[str]:
    return SECTIONS[section].cols


# ---------------------------------------------------------------- 저장·읽기

def items(conn: sqlite3.Connection) -> dict[str, list[dict]]:
    """묶음 → 줄 목록(각 줄: 칸 값 + _id·_source·_exp). 숨긴 줄도 담는다(_source='hidden')."""
    out: dict[str, list[dict]] = {s: [] for s in SECTIONS}
    for r in conn.execute("SELECT id, section, data_json, source, exp_id FROM resume_items ORDER BY section, pos, id"):
        if r["section"] not in out:
            continue
        d = {c: "" for c in cols(r["section"])} | json.loads(r["data_json"] or "{}")
        out[r["section"]].append(d | {"_id": r["id"], "_source": r["source"], "_exp": r["exp_id"]})
    for sec, rows in out.items():   # 원문에서 AI 가 찾은 줄(_exp 없음)은 같은 줄(학교명·자격명이 같은 것)의 빈 칸만 채운다
        base = {_key(sec, x): x for x in rows if x["_source"] in ("auto", "user")}
        keep = []
        for x in rows:
            twin = base.get(_key(sec, x)) if x["_source"] == "ai" else None
            if twin is None:
                keep.append(x)
                continue
            for c in cols(sec):
                if not twin.get(c) and x.get(c):
                    twin[c] = x[c]
        out[sec] = keep
    return out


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
    "hobby": "취미.1.취미명", "specialty": "특기.1.특기명"}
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


def learn(conn: sqlite3.Connection, key: str | None, value: str) -> bool:
    """지원서 화면에서 직접 적은 값을 이력서 항목 그 칸에 넣는다(source='user'). 바꿨으면 True. commit 은 부르는 쪽."""
    key, value = r_key(key), (value or "").strip()[:500]
    if not key or not value:
        return False
    try:
        sec, n, col = _split_key(key)
    except ValueError:
        return False
    if sec not in SECTIONS or col not in cols(sec):
        return False
    rows = conn.execute("SELECT id, data_json, source, exp_id FROM resume_items WHERE section = ? AND source != 'hidden' "
                        "ORDER BY pos, id", (sec,)).fetchall()
    if n <= len(rows):
        r = rows[n - 1]
        data = {c: "" for c in cols(sec)} | json.loads(r["data_json"] or "{}")
        if data.get(col) == value:
            return False
        data[col] = value
        conn.execute("UPDATE resume_items SET data_json = ?, source = 'user', updated_at = datetime('now') WHERE id = ?",
                     (json.dumps(_clean(sec, data), ensure_ascii=False), r["id"]))
        return True
    pos = conn.execute("SELECT COALESCE(MAX(pos), 0) + 1 FROM resume_items WHERE section = ?", (sec,)).fetchone()[0]
    conn.execute("INSERT INTO resume_items(section, pos, data_json, source) VALUES (?, ?, ?, 'user')",
                 (sec, pos, json.dumps(_clean(sec, {col: value}), ensure_ascii=False)))
    return True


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
    cred = credentials.all_items(conn) or {}
    certs = cred.get("certs") or [json.loads(x) for x in prof.get("cert", [])]
    langs = cred.get("langs") or [json.loads(x) for x in prof.get("lang", [])]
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
        "WHERE status = 'ok' ORDER BY id LIMIT ?", (MAX_CARDS,)).fetchall()


def input_hash(conn: sqlite3.Connection) -> str:
    h = hashlib.sha256(VERSION.encode())
    h.update("\n".join(h_ for h_, _ in _profile_paras(conn)).encode())
    for r in _cards(conn):
        h.update(json.dumps([r[k] for k in r.keys()], ensure_ascii=False).encode())
    return h.hexdigest()


def stale(conn: sqlite3.Connection) -> bool:
    """경험 카드가 있고, 마지막으로 정리한 뒤 바뀌었으면 True."""
    return bool(_cards(conn)) and get_setting(conn, "resume.hash") != input_hash(conn)


def _card_line(r, full: bool) -> str:
    base = f"E{r['id']} [{r['category'] or '분류 전'}] {r['title']} / 기간: {r['period'] or ''} / 역할: {(r['role'] or '')[:100]}"
    if not full:
        return base
    return (base + f" / 상황: {(r['situation'] or '')[:300]} / 한 일: {(r['action'] or '')[:500]}"
            f" / 결과: {(r['result'] or '')[:300]} / 숫자: {(r['metrics'] or '')[:150]}")


ROUTE_PROMPT = """아래 경험 카드마다 이력서의 어느 대분류에 들어갈 내용이 있는지 골라 줘. 한 카드가 여러 대분류에 들어갈 수 있어.
대분류: {groups}
카드:
{cards}
JSON 하나만 답해: {{"E1": ["경력사항", "업무성과·경력기술"], "E2": []}}"""

GROUP_PROMPT = """아래는 지원자의 경험 카드야. 이력서의 「{group}」 대분류 묶음·칸에 나눠 담아 줘.
- 카드에 있는 내용만. 없는 칸은 빈 문자열로 두고 지어내지 마.
- 날짜는 YYYY-MM(일까지 있으면 YYYY-MM-DD).
- 한 카드가 여러 묶음에 들어갈 수 있어. 이 대분류에 안 맞는 카드는 빼.
- 각 줄에 card(카드 번호 숫자)를 적어.
묶음과 칸:
{schema}
카드:
{cards}
JSON 하나만 답해: {{"묶음 이름": [{{"card": 1, "칸 이름": "값"}}]}}"""


# 학력·자격·어학·병역처럼 경험 카드가 아니라 이력서 원문에 있는 칸(계열·소재지·주야 …)은 원문 문단(가린 글)으로 채운다
PROFILE_SECTIONS = ["기본정보", "취미", "특기", "병역사항", "취업자격"] + [
    s.key for g in ("학력사항", "자격증·면허·공인시험", "어학·외국어·해외경험") for s in sections_of(g)]
PROFILE_DROP = re.compile(r"사진|주민|휴대|전화|이메일|주소|연락")   # 가린 글이라도 이 칸은 묻지 않는다
PROFILE_HINT = re.compile(
    r"고등학교|고교|대학교|대학원|학과|전공|계열|학점|평점|졸업|입학|편입|복수|부전공|주간|야간|본교|분교|캠퍼스|검정고시|장학|"
    r"병역|군필|전역|병장|육군|해군|공군|면제|자격|면허|기사|기능사|어학|외국어|TOEIC|토익|OPIc|오픽|TOEFL|TEPS|JLPT|HSK|"
    r"유학|연수|교환학생|워킹홀리데이|영문|한자|생년|국적|취미|특기", re.I)
PROFILE_CHARS = 12000   # 한 번에 보내는 글자(넘으면 나눠 보낸다)

PROFILE_PROMPT = """아래는 취업 준비생 자료 중 경험 장부가 「경험이 아님」으로 판정한 문단이야(개인 연락처는 가려 있어).
이 가운데 인적사항·학력·병역·자격·어학처럼 이력서 칸에 들어갈 본인 정보를 묶음·칸에 담아 줘.
- 자료에 있는 내용만. 없는 칸은 빈 문자열로 두고 지어내지 마. 계열(인문·자연·상경 …)·소재지·주야구분처럼 적혀 있으면 꼭 옮겨.
- 날짜는 YYYY-MM(일까지 있으면 YYYY-MM-DD).
- 같은 학교·자격이 여러 번 나오면 한 줄로 합쳐. 학교명·자격명은 자료에 쓰인 그대로.
- 회사·공고 안내 글, 표 머리글, 지원 동의 안내는 빼.
- used 에는 이력서 칸에 옮긴 내용이 있는 문단 번호를 모두 적어.
묶음과 칸:
{schema}
문단:
{paras}
JSON 하나만 답해: {{"rows": {{"묶음 이름": [{{"칸 이름": "값"}}]}}, "used": ["p1"]}}"""


def _profile_paras(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """(문단 해시, 가린 글). 경험 장부가 「경험 아님」으로 판정한 문단 전부. 장부를 아직 안 돌렸으면 낱말로 고른 문단."""
    judged = conn.execute("SELECT 1 FROM para_verdicts LIMIT 1").fetchone()
    q = """SELECT DISTINCT c.text_hash, c.text_clean FROM chunks c JOIN source_files f ON f.id = c.file_id
             {join} WHERE f.dup_of_id IS NULL AND f.skip = 0 AND (c.excluded IS NULL OR c.excluded NOT IN ('user', 'copy'))
             {cond} ORDER BY f.path, c.para_idx"""
    if judged:
        rows = conn.execute(q.format(join="JOIN para_verdicts v ON v.text_hash = c.text_hash", cond="AND v.verdict = 'none'"))
    else:
        rows = conn.execute(q.format(join="", cond=""))
    seen, out = set(), []
    for h, t in rows:
        t = (t or "").strip()
        if not t or h in seen or (not judged and not PROFILE_HINT.search(t)):
            continue
        seen.add(h)
        out.append((h, t[:800]))
    return out


def _profile_schema() -> str:
    return "\n".join(f"- {k}: {'·'.join(c for c in cols(k) if not PROFILE_DROP.search(c))}" for k in PROFILE_SECTIONS)


def _profile_rows(conn: sqlite3.Connection, provider) -> dict[str, list[dict]]:
    """경험이 아닌 문단 → 인적사항·학력·병역·자격·어학 줄. PROFILE_CHARS 씩 나눠 보낸다. 옮긴 문단은 resume.profile_used."""
    paras = _profile_paras(conn)
    batches, cur, size = [], [], 0
    for h, t in paras:
        if cur and size + len(t) > PROFILE_CHARS:
            batches.append(cur)
            cur, size = [], 0
        cur.append((h, t))
        size += len(t)
    if cur:
        batches.append(cur)
    out: dict[str, list[dict]] = {}
    used: set[str] = set()
    for batch in batches:
        data = complete_json(conn, provider, "resume_profile", VERSION, PROFILE_PROMPT.format(
            schema=_profile_schema(), paras="\n".join(f"[p{i}] {t}" for i, (_, t) in enumerate(batch, 1))))
        if not isinstance(data, dict):
            continue
        rows = data.get("rows") if isinstance(data.get("rows"), dict) else data
        for p in data.get("used") or []:
            m = re.match(r"p?(\d+)$", str(p).strip())
            if m and 0 < int(m.group(1)) <= len(batch):
                used.add(batch[int(m.group(1)) - 1][0])
        for sec, lst in rows.items():
            if sec not in PROFILE_SECTIONS or not isinstance(lst, list):
                continue
            for it in lst:
                if isinstance(it, dict):
                    row = {c: it.get(c, "") for c in cols(sec) if not PROFILE_DROP.search(c)}
                    if any(str(v).strip() for v in row.values()):
                        out.setdefault(sec, []).append(row)
    set_setting(conn, "resume.profile_used", sorted(used))
    return out


def paragraphs(conn: sqlite3.Connection) -> dict:
    """화면용: 자료의 문단이 어디로 갔는지. 경험 카드 근거 · 이력서 정보 · 그 밖(안내문 등) · 아직 판정 전."""
    c = dict(conn.execute(
        """SELECT COALESCE(v.verdict, 'pending'), COUNT(DISTINCT c.text_hash) FROM chunks c
             JOIN source_files f ON f.id = c.file_id LEFT JOIN para_verdicts v ON v.text_hash = c.text_hash
            WHERE f.dup_of_id IS NULL AND f.skip = 0 AND (c.excluded IS NULL OR c.excluded NOT IN ('user', 'copy'))
            GROUP BY 1""").fetchall())
    used = len(get_setting(conn, "resume.profile_used") or [])
    none = c.get("none", 0)
    return {"total": sum(c.values()), "evidence": c.get("evidence", 0), "profile": min(used, none),
            "other": max(none - used, 0), "pending": c.get("pending", 0) + c.get("unclassified", 0)}


def _card_id(v, ids: set[int]) -> int | None:
    try:
        n = int(re.sub(r"\D", "", str(v or "")) or 0)
    except ValueError:
        return None
    return n if n in ids else None


def build(conn: sqlite3.Connection, provider=None) -> str:
    """경험 카드를 표준표로 나눠 담는다. 같은 카드면 캐시로 AI 를 다시 부르지 않는다."""
    refresh_auto(conn)   # 여기서 commit 한다. AI 를 부르는 몇 분 동안 쓰기 잠금을 쥐지 않게 쓰기는 맨 끝에 한 번에
    rows = _cards(conn)
    if not rows and not _profile_paras(conn):
        return "경험 카드가 아직 없어요. 「내 경험」에서 경험 장부를 먼저 만들어 주세요."
    provider = provider or pick_provider(conn, "resume")
    prof = _profile_rows(conn, provider)
    ids = {r["id"] for r in rows}
    groups = [g for g in ai_groups() if g != EXTRA]
    route = complete_json(conn, provider, "resume_route", VERSION, ROUTE_PROMPT.format(
        groups=", ".join(groups), cards="\n".join(_card_line(r, False) for r in rows))) if rows else {}
    by_group: dict[str, list] = {g: [] for g in groups}
    for k, gs in (route.items() if isinstance(route, dict) else []):
        cid = _card_id(k, ids)
        for g in gs if cid and isinstance(gs, list) else []:
            if g in by_group:
                by_group[g].append(cid)
    placed: set[int] = set()
    n = 0
    results: list[tuple[str, list[dict]]] = []
    for g in groups:
        secs = sections_of(g)
        got: dict[str, list[dict]] = {s.key: [] for s in secs}
        cards = [r for r in rows if r["id"] in by_group[g]]
        if cards:
            schema = "\n".join(f"- {s.key}: {'·'.join(s.cols)}" for s in secs)
            data = complete_json(conn, provider, "resume", VERSION, GROUP_PROMPT.format(
                group=g, schema=schema, cards="\n".join(_card_line(r, True) for r in cards)))
            for sec, lst in (data.items() if isinstance(data, dict) else []):
                if sec not in got or not isinstance(lst, list):
                    continue
                for it in lst:
                    if not isinstance(it, dict):
                        continue
                    exp = _card_id(it.get("card"), ids)
                    row = {c: it.get(c, "") for c in cols(sec)}
                    if any(str(v).strip() for v in row.values()):
                        got[sec].append(row | {"_exp": exp})
                        if exp:
                            placed.add(exp)
        for sec in got:   # 원문에서 찾은 학력·자격·어학 줄도 같은 묶음에(같은 학교·자격이면 화면에서 한 줄로 합친다)
            got[sec] += prof.pop(sec, [])
        results += got.items()
        n += sum(len(lst) for lst in got.values())
    results += prof.items()   # 경험 카드 대분류에 없는 묶음(기본정보·병역사항 …)
    n += sum(len(v) for v in prof.values())
    for sec, lst in results:
        _replace(conn, sec, "ai", lst)
    # 어느 묶음에도 안 들어간 카드는 추가 경험으로(누락 0). 동생이 고친 줄에 이미 있는 카드도 들어간 것으로 본다
    placed |= {r[0] for r in conn.execute("SELECT DISTINCT exp_id FROM resume_items WHERE exp_id IS NOT NULL "
                                          "AND source IN ('user', 'hidden')")}
    extra = [{"경험명": r["title"], "유형": r["category"] or "", "시작일": "", "종료일": "", "기관": "",
              "역할": (r["role"] or "")[:200], "내용": (r["action"] or r["situation"] or "")[:400],
              "성과": (r["result"] or "")[:300], "_exp": r["id"]} for r in rows if r["id"] not in placed]
    for e, r in zip(extra, [r for r in rows if r["id"] not in placed]):
        e["시작일"], e["종료일"] = _split_period(r["period"] or "")
    _replace(conn, EXTRA, "ai", extra)
    set_setting(conn, "resume.hash", input_hash(conn))
    conn.commit()
    msg = f"경험 카드 {len(rows)}개를 이력서 항목 {n}줄로 정리했어요."
    return msg + (f" 어느 묶음에도 안 맞는 {len(extra)}개는 「추가 경험」에 넣었어요." if extra else "")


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


def value(all_items: dict[str, list[dict]], key: str) -> str | None:
    sec, n, col = _split_key(key)
    rows = [x for x in all_items.get(sec, []) if x.get("_source") != "hidden"]
    if n > len(rows):
        return None
    row = rows[n - 1]
    if col == "재직/퇴사" and not row.get(col):
        return "퇴사" if row.get("퇴사일") else None
    return row.get(col) or None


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
_SCHOOL = [(r"graduat\w*(type|status|code)", "졸업구분"), (r"location|region|area", "소재지"),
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
    "공인외국어시험": [(r"(exam|test)(name|code|kind)?$|kind", "시험명"), (r"score|grade|level", "점수"),
                (r"acquir|date", "취득일"), (r"regist|number|no$", "등록번호"), (r"language|lang", "언어")],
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
        text = "major"
    col = next((c for rx, c in NAME_COLS.get(sec, []) if re.search(rx, text)), None)
    return f"r.{sec}.{int(idx or 0) + 1}.{col}" if col else None


def key_by_label(label: str, heading: str, nth: int = 1) -> str | None:
    """제목 + 이름표로. nth: 같은 제목 안에 같은 이름표가 몇 번째로 나왔는지(경력 2 …)."""
    sec = _section_from_heading(heading)
    if not sec:
        return None
    col = col_for(sec, label)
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
    all_items = items(conn)
    out = []
    for g, how in GROUPS:
        secs = []
        for s in sections_of(g):
            rows = [x for x in all_items[s.key] if x["_source"] != "hidden"]
            secs.append({"key": s.key, "cols": s.cols, "rows": [{
                "id": x["_id"], "source": x["_source"],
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
