"""중심 장부의 줄(resume_items). 장부 AI 가 문단을 읽고 이력서 표준표 줄을 바로 쓴다.

- 경험 하나는 이야기(experiences) 하나와 이력서 줄 여러 개를 가진다(v4 「한 경험, 두 얼굴」). 줄의 exp_id 가 그 경험이고,
  main=1 은 경험의 대표 줄(분류·이야기 줄)이다. 해커톤에서 상을 받았으면 「해커톤 참가」(대표)·「수상」·「프로젝트」 줄이 모두 같은 경험.
- 이야기가 될 수 있는 묶음(STORY_GROUPS·STORY_SECTIONS)의 줄인데 경험이 없거나, 경험인데 줄이 없으면 한쪽에만 있는 것(누락)으로 센다.
- 이야기가 없는 줄(학력·자격·어학·병역·인적사항 …)은 칸만.
- 앱이 옮긴 줄(auto)은 화면을 열 때마다 새로 쓰이므로 고치지 않고, 같은 줄로 보이는 AI 줄(같은 「…명」)을 둔다.
  화면(resume.items)이 둘을 한 줄로 합친다.
- 동생이 고친 줄(user)은 빈 칸만 채운다. 지운 줄(hidden)은 건드리지 않는다.
"""

from __future__ import annotations

import json
import sqlite3

from app.services.profile.identity import compatible, name_key, nameless, same_row
from app.services.profile.resume_catalog import SECTIONS
from app.services.ledger import evidence, links

EXTRA = "추가 경험"
# 이야기가 될 수 있는 줄: 이 대분류의 줄과 아래 묶음은 경험(이야기)에 묶여 있어야 한다
STORY_GROUPS = {"경력사항", "프로젝트·수행과제", "사회경험·교내외 활동", "수상경력", "교육이수·훈련", "연구실적·논문·지식재산권",
                "포트폴리오·외부활동 실적", "업무성과·경력기술", "추가 경험"}
STORY_SECTIONS = {"외국어 활용경험", "해외경험", "해외유학", "어학연수", "교환학생", "해외봉사"}
# 경력사항 안이라도 회사 속성만 적는 묶음은 이야기 없이 둔다
NOT_STORY = {"회사정보", "근무정보", "연봉정보"}
SUMMARY_ROWS = 400   # 장부 요약에 넣는 칸 줄 수 상한

# 묶음의 대분류 → 「내 경험」 분류. 분류 AI 를 따로 부르지 않는다.
GROUP_CATEGORY = {
    "경력사항": "경력·인턴", "업무성과·경력기술": "경력·인턴",
    "학력사항": "학교·학회", "연구실적·논문·지식재산권": "학교·학회",
    "사회경험·교내외 활동": "동아리·대외활동", "어학·외국어·해외경험": "동아리·대외활동",
    "수상경력": "공모전·수상",
    "자격증·면허·공인시험": "자격·어학·교육", "교육이수·훈련": "자격·어학·교육",
    "프로젝트·수행과제": "개인 프로젝트", "포트폴리오·외부활동 실적": "개인 프로젝트",
    "컴퓨터활용·직무역량·보유기술": "개인 프로젝트",
}
SECTION_CATEGORY = {
    "아르바이트": "아르바이트", "학회·연구회": "학교·학회", "교내활동": "학교·학회", "학생회": "학교·학회",
    "팀 프로젝트": "학교·학회", "교육 프로젝트": "자격·어학·교육", "캡스톤디자인": "학교·학회", "현장실습": "경력·인턴",
    "공모전 참가": "공모전·수상", "해커톤 참가": "공모전·수상", "경진대회 참가": "공모전·수상",
    "실무 프로젝트": "경력·인턴", "외주 프로젝트": "경력·인턴",
}


def storyable(section: str | None) -> bool:
    """이 묶음의 줄은 경험(이야기)에 묶여 있어야 하는지."""
    if not section or section not in SECTIONS or section in NOT_STORY:
        return False
    return section in STORY_SECTIONS or SECTIONS[section].group in STORY_GROUPS


def category_of(section: str | None) -> str | None:
    if not section or section not in SECTIONS or section == EXTRA:   # 추가 경험은 아직 묶음을 모르는 것
        return None
    return SECTION_CATEGORY.get(section) or GROUP_CATEGORY.get(SECTIONS[section].group) or "기타"


def clean(section: str, data: dict) -> dict:
    return {c: str(data.get(c) or "").strip()[:500] for c in SECTIONS[section].cols}


def summary_rows(conn: sqlite3.Connection, linked: bool = False) -> list[dict]:
    """장부 요약의 R 줄(숨긴 줄 빼고). linked=False 면 경험에 안 묶인 줄만(예전 화면·점검용), True 면 모든 줄과 그 경험."""
    out = []
    where = "source != 'hidden'" + ("" if linked else " AND exp_id IS NULL")
    for r in conn.execute(f"SELECT id, section, data_json, exp_id, main FROM resume_items WHERE {where} "
                          "ORDER BY section, pos, id LIMIT ?", (SUMMARY_ROWS,)):
        if r["section"] in SECTIONS:
            out.append({"id": r["id"], "section": r["section"], "data": json.loads(r["data_json"] or "{}"),
                        "exp": r["exp_id"], "main": bool(r["main"])})
    return out


def section_of(conn: sqlite3.Connection, exp_id: int) -> str | None:
    r = conn.execute("SELECT section FROM resume_items WHERE exp_id = ? AND source != 'hidden' ORDER BY main DESC, id LIMIT 1",
                     (exp_id,)).fetchone()
    return r[0] if r else None


def _insert(conn, section: str, data: dict, exp_id: int | None, main: bool = False) -> int:
    pos = conn.execute("SELECT COALESCE(MAX(pos), 0) + 1 FROM resume_items WHERE section = ?", (section,)).fetchone()[0]
    return conn.execute("INSERT INTO resume_items(section, pos, data_json, source, exp_id, main) VALUES (?, ?, ?, 'ai', ?, ?)",
                        (section, pos, json.dumps(data, ensure_ascii=False), exp_id, int(main))).lastrowid


def fill(conn: sqlite3.Connection, item_id: int, fields: dict) -> int:
    """줄의 빈 칸만 채운다. 앱이 옮긴 줄(auto)이면 같은 줄로 합쳐질 AI 줄에 둔다. 쓴 줄 id 를 돌려준다."""
    r = conn.execute("SELECT id, section, data_json, source, exp_id FROM resume_items WHERE id = ?", (item_id,)).fetchone()
    if r is None or r["source"] == "hidden":
        return item_id
    sec = r["section"]
    data = json.loads(r["data_json"] or "{}")
    incoming = clean(sec, fields)
    if not compatible(sec, data, incoming):
        return add(conn, sec, incoming) or item_id
    if r["source"] == "auto":
        new = {c: v for c, v in incoming.items() if v and not data.get(c)}
        twin = clean(sec, data) | new
        for t in conn.execute("SELECT id, data_json FROM resume_items WHERE section = ? AND source = 'ai' AND exp_id IS NULL",
                              (sec,)):
            if same_row(sec, twin, json.loads(t["data_json"] or "{}")):
                return fill(conn, t["id"], twin)
        return _insert(conn, sec, twin, None)
    return _fill_empty(conn, item_id, sec, data, incoming)


def _fill_empty(conn: sqlite3.Connection, item_id: int, sec: str, data: dict, incoming: dict) -> int:
    """줄의 빈 칸에만 값을 쓴다. 이미 적힌 칸은 그대로(다른 값은 값별 근거에 이력으로 남는다)."""
    new = {c: v for c, v in incoming.items() if v and not data.get(c)}
    if new:
        conn.execute("UPDATE resume_items SET data_json = ?, updated_at = datetime('now') WHERE id = ?",
                     (json.dumps(clean(sec, data | new), ensure_ascii=False), item_id))
    return item_id


def join_fragment(conn: sqlite3.Connection, owner: int, fields: dict, exp_id: int | None) -> int:
    """이름 없는 조각 줄의 값을 그 이력 줄(fragment_owner)에 넣는다. 값이 부딪치지 않으면 보통 채우기와 같고,
    같은 이야기에 묶인 줄이라 이력이 분명한데 적힌 값이 다르면(자료마다 다른 퇴사 달) 빈 칸만 채운다."""
    r = conn.execute("SELECT section, data_json FROM resume_items WHERE id = ?", (owner,)).fetchone()
    data, incoming = json.loads(r["data_json"] or "{}"), clean(r["section"], fields)
    if compatible(r["section"], data, incoming):
        got = fill(conn, owner, incoming)
    else:
        got = _fill_empty(conn, owner, r["section"], data, incoming)
    if exp_id:
        link_exp(conn, got, exp_id)
    return got


def add(conn: sqlite3.Connection, section: str, fields: dict, exp_id: int | None = None, main: bool = False) -> int | None:
    """새 줄. 같은 묶음에 동일 이력이 이미 있으면 그 줄의 빈 칸을 채운다.
    exp_id 를 주면 그 경험의 줄로 묶는다(안 묶인 같은 줄이면 묶고, 다른 경험에 묶인 같은 이름 줄은 다른 줄로 본다)."""
    if section not in SECTIONS:
        return None
    data = clean(section, fields)
    if not any(data.values()):
        if exp_id is None:
            return None
    elif (owner := fragment_owner(conn, section, data | {"_exp": exp_id})) is not None:
        return join_fragment(conn, owner, data, exp_id)
    else:
        for r in conn.execute("SELECT id, data_json, exp_id, source FROM resume_items WHERE section = ? AND source != 'hidden'",
                              (section,)):
            if r["exp_id"] not in (None, exp_id) or not same_row(section, data, json.loads(r["data_json"] or "{}")):
                continue
            got = fill(conn, r["id"], data)
            if exp_id:
                link_exp(conn, got, exp_id, main)
            return got
    if exp_id and not main:   # 경험의 첫 줄이면 대표 줄
        main = not conn.execute("SELECT 1 FROM resume_items WHERE exp_id = ? AND main = 1", (exp_id,)).fetchone()
    return _insert(conn, section, data, exp_id, main)


def link_exp(conn: sqlite3.Connection, item_id: int | None, exp_id: int, main: bool = False) -> bool:
    """줄을 경험에 묶는다. 다른 경험에 묶인 줄·지운 줄은 그대로. 경험에 대표 줄이 없으면 이 줄을 대표로."""
    if not item_id:
        return False
    r = conn.execute("SELECT exp_id, source FROM resume_items WHERE id = ?", (item_id,)).fetchone()
    if r is None or r["source"] == "hidden" or r["exp_id"] not in (None, exp_id) or not links.allowed(conn, item_id, exp_id):
        return False
    has_main = conn.execute("SELECT 1 FROM resume_items WHERE exp_id = ? AND main = 1 AND id != ?", (exp_id, item_id)).fetchone()
    conn.execute("UPDATE resume_items SET exp_id = ?, main = CASE WHEN ? THEN 1 ELSE main END WHERE id = ?",
                 (exp_id, int(main or not has_main), item_id))
    if main and has_main:   # 대표는 하나
        conn.execute("UPDATE resume_items SET main = 0 WHERE exp_id = ? AND id != ?", (exp_id, item_id))
    return True


def for_story(conn: sqlite3.Connection, exp_id: int, section: str | None, fields: dict) -> int | None:
    """경험 카드의 줄. 없으면 만들고(묶음을 모르면 추가 경험), 있으면 빈 칸만 채운다."""
    r = conn.execute("SELECT id, source FROM resume_items WHERE exp_id = ? ORDER BY main DESC, id LIMIT 1", (exp_id,)).fetchone()
    if r is not None:
        return r["id"] if r["source"] == "hidden" else fill(conn, r["id"], fields)
    if not section or section not in SECTIONS:
        section = EXTRA
        fields = story_fields(conn, exp_id) | {k: v for k, v in fields.items() if v}
    return add(conn, section, fields, exp_id, main=True)


def story_fields(conn: sqlite3.Connection, exp_id: int) -> dict:
    """묶음을 모르는 경험 카드 → 추가 경험 칸."""
    from app.services.profile.resume import _split_period
    e = conn.execute("SELECT title, period, role, situation, action, result, category FROM experiences WHERE id = ?",
                     (exp_id,)).fetchone()
    if e is None:
        return {}
    start, end = _split_period(e["period"] or "")
    return {"경험명": e["title"], "유형": e["category"] or "", "시작일": start, "종료일": end, "기관": "",
            "역할": (e["role"] or "")[:200], "내용": (e["action"] or e["situation"] or "")[:400],
            "성과": (e["result"] or "")[:300]}


def place_orphans(conn: sqlite3.Connection) -> int:
    """줄이 없는 경험 카드를 「추가 경험」에 넣는다(누락 0). AI 호출 없음."""
    rows = conn.execute("SELECT id FROM experiences WHERE status != 'removed' AND id NOT IN "
                        "(SELECT exp_id FROM resume_items WHERE exp_id IS NOT NULL)").fetchall()
    for r in rows:
        for_story(conn, r["id"], None, {})
    return len(rows)


def settle_extra(conn: sqlite3.Connection) -> int:
    """「추가 경험」 줄은 묶음을 아직 모르는 경험 카드 자신이다. 그 카드에 다른 묶음 줄이 생기면(합친 카드, 뒤에 묶인 줄)
    AI·앱이 만든 추가 경험 줄은 그 묶음 대표 줄에 흡수한다. 동생이 고친 줄은 그대로. 흡수한 줄 수를 돌려준다."""
    n = 0
    for r in conn.execute("SELECT e.id AS extra, e.exp_id FROM resume_items e WHERE e.section = ? AND e.source = 'ai' "
                          "AND e.exp_id IS NOT NULL", (EXTRA,)).fetchall():
        real = conn.execute("SELECT id FROM resume_items WHERE exp_id = ? AND section != ? AND source != 'hidden' "
                            "ORDER BY main DESC, id LIMIT 1", (r["exp_id"], EXTRA)).fetchone()
        if real is None:
            continue
        conn.execute("UPDATE resume_items SET main = 1 WHERE id = ? AND NOT EXISTS (SELECT 1 FROM resume_items "
                     "WHERE exp_id = ? AND main = 1 AND section != ? AND id != ?)", (real["id"], r["exp_id"], EXTRA, real["id"]))
        absorb(conn, real["id"], r["extra"])
        n += 1
    return n


def link(conn: sqlite3.Connection, item_id: int, text_hash: str) -> None:
    conn.execute("INSERT OR IGNORE INTO item_sources(item_id, text_hash) VALUES (?, ?)", (item_id, text_hash))


def sync_categories(conn: sqlite3.Connection) -> int:
    """분류가 없는 경험 카드에 줄의 묶음으로 분류를 붙인다. 동생이 고른 분류는 그대로."""
    n = 0
    for r in conn.execute("SELECT id FROM experiences WHERE category IS NULL").fetchall():
        if cat := category_of(section_of(conn, r["id"])):
            conn.execute("UPDATE experiences SET category = ? WHERE id = ?", (cat, r["id"]))
            n += 1
    return n


def reset(conn: sqlite3.Connection) -> None:
    """모든 문단을 새로 읽게 판정을 지운다. 경험 카드·동생이 고친 줄은 그대로, AI 가 만든 칸 줄만 다시 만든다."""
    conn.execute("DELETE FROM para_verdicts")
    # 값별 근거가 있는 줄은 ID와 과거 값을 보존한다. 다시 읽기는 빈 칸 보충/충돌 기록으로 진행한다.
    conn.execute("DELETE FROM item_sources WHERE item_id IN (SELECT id FROM resume_items WHERE source = 'ai' AND main = 0 "
                 "AND id NOT IN (SELECT item_id FROM value_evidence WHERE item_id IS NOT NULL) "
                 "AND id NOT IN (SELECT item_id FROM ledger_links))")
    conn.execute("DELETE FROM resume_items WHERE source = 'ai' AND main = 0 "
                 "AND id NOT IN (SELECT item_id FROM value_evidence WHERE item_id IS NOT NULL) "
                 "AND id NOT IN (SELECT item_id FROM ledger_links)")
    conn.commit()


# 경험이 어디 소속·누구 일이었는지(회사·발주처·기관·학교) 고르는 칸 순서. 앞 칸일수록 먼저
ORG_COLS = ("발주처", "발주기관", "고객사", "대상회사", "회사명", "기업명", "소속회사", "파견회사", "회사/브랜드명", "소속기관", "소속",
            "기관명", "기관/단체명", "단체명", "수행기관", "실습기관", "활동기관", "주최기관", "주관기관", "운영기관", "교육기관",
            "훈련기관", "연구기관", "학교명", "소속학교", "파견학교", "학교", "기관")


JOB_COLS = ("직무", "담당직무", "담당업무", "부서", "부서명", "직위", "직급", "직책", "전공", "학과", "학위")


def _org_value(section: str, data: dict) -> str:
    cols = SECTIONS[section].cols
    return next((str(data[c]).strip() for c in ORG_COLS if c in cols and str(data.get(c) or "").strip()), "")[:40]


def org_choices(conn: sqlite3.Connection) -> list[dict]:
    """소속 고르기 목록: 장부의 경력·학교 줄(회사명·학교명이 있는 줄). 직무·전공과 기간을 같이 보여 준다."""
    out = []
    for r in conn.execute("SELECT id, section, data_json FROM resume_items WHERE source != 'hidden' ORDER BY section, pos, id"):
        sec = SECTIONS.get(r["section"])
        if sec is None or not ({"회사명", "기업명", "학교명"} & set(sec.cols)):
            continue
        data = json.loads(r["data_json"] or "{}")
        org = next((str(data.get(c) or "").strip() for c in ("회사명", "기업명", "학교명") if str(data.get(c) or "").strip()), "")
        if not org:
            continue
        job = next((str(data[c]).strip() for c in JOB_COLS if c in sec.cols and str(data.get(c) or "").strip()), "")
        when = " ~ ".join(v for v in (str(data.get(c) or "").strip() for c in sec.cols if "시작" in c or "입사" in c or "입학" in c
                                                                            or "종료" in c or "퇴사" in c or "졸업" in c) if v)[:25]
        if any(o["org"] == org and o["job"] == job for o in out):
            continue
        out.append({"id": r["id"], "org": org[:40], "job": job[:30], "when": when, "section": r["section"]})
    return out


def org_of(conn: sqlite3.Connection) -> dict[int, dict]:
    """경험 → 소속 {"org", "job", "item", "user"}. 동생이 고른 경력·학교 줄이나 직접 적은 값이 먼저이고,
    없으면 묶인 이력서 줄의 회사명·발주처·기관명 칸에서 고른다(AI 없음, 대표 줄 → 동생이 고친 줄 → 나머지)."""
    out: dict[int, dict] = {}
    items = {r["id"]: r for r in conn.execute("SELECT id, section, data_json FROM resume_items WHERE source != 'hidden'")}
    for e in conn.execute("SELECT id, org, org_item_id FROM experiences WHERE org_item_id IS NOT NULL OR COALESCE(org, '') != ''"):
        r = items.get(e["org_item_id"])
        if r is not None and r["section"] in SECTIONS:
            data = json.loads(r["data_json"] or "{}")
            cols = SECTIONS[r["section"]].cols
            org = next((str(data.get(c) or "").strip() for c in ("회사명", "기업명", "학교명") if str(data.get(c) or "").strip()), "") \
                or _org_value(r["section"], data)
            job = next((str(data[c]).strip() for c in JOB_COLS if c in cols and str(data.get(c) or "").strip()), "")
            if org:
                out[e["id"]] = {"org": org[:40], "job": job[:30], "item": r["id"], "user": True}
                continue
        if (e["org"] or "").strip():
            out[e["id"]] = {"org": e["org"].strip()[:40], "job": "", "item": None, "user": True}
    for r in conn.execute("SELECT exp_id, section, data_json FROM resume_items WHERE exp_id IS NOT NULL AND source != 'hidden' "
                          "ORDER BY exp_id, main DESC, source = 'user' DESC, id"):
        if r["exp_id"] in out or r["section"] not in SECTIONS:
            continue
        data = json.loads(r["data_json"] or "{}")
        v = _org_value(r["section"], data)
        if v:
            out[r["exp_id"]] = {"org": v, "job": "", "item": None, "user": False}
    return out


def set_org(conn: sqlite3.Connection, exp_id: int, item_id: int | None, text: str = "") -> None:
    """동생이 고른 소속: 장부의 경력·학교 줄(item_id) 또는 직접 적은 이름. 둘 다 비면 앱이 찾은 값으로 돌아간다."""
    conn.execute("UPDATE experiences SET org_item_id = ?, org = ? WHERE id = ?",
                 (item_id, (text or "").strip()[:60] or None, exp_id))
    conn.commit()


def hide_nameless(conn: sqlite3.Connection) -> int:
    """이름 칸(…명)이 있는 묶음인데 이름이 빈 채 지원서에서 들어온 줄(컴퓨터활용 「수준만」「사용기간만」 …)을 숨긴다.
    어느 프로그램·자격 것인지 알 수 없어 지원서·양식에 쓸 수 없다. 지우지 않고 hidden 으로(이력서 항목에서 안 보임)."""
    n = 0
    for r in conn.execute("SELECT id, section, data_json FROM resume_items WHERE source = 'user' AND exp_id IS NULL").fetchall():
        if r["section"] in SECTIONS and nameless(r["section"], json.loads(r["data_json"] or "{}")):
            conn.execute("UPDATE resume_items SET source = 'hidden' WHERE id = ?", (r["id"],))
            n += 1
    return n


def fragment_owner(conn: sqlite3.Connection, section: str, data: dict, skip: int | None = None) -> int | None:
    """이름 없는 조각 줄이 들어갈 줄. 같은 묶음에서 값이 부딪치지 않는 이력이 딱 하나일 때만 그 줄이다.
    같은 이력을 앱(auto)·AI 가 따로 적은 줄은 한 이력으로 센다. 둘 이상이면 어느 것인지 모르니 그대로 둔다."""
    if not nameless(section, data):
        return None
    if data.get("_exp") and (own := _story_record(conn, section, data["_exp"], skip)) is not None:
        return own
    records: list[list[tuple[int, str, dict]]] = []
    for r in conn.execute("SELECT id, source, data_json, exp_id FROM resume_items WHERE section = ? AND source != 'hidden' "
                          "AND id != ? ORDER BY id", (section, skip or 0)):
        other = json.loads(r["data_json"] or "{}") | {"_exp": r["exp_id"]}
        if nameless(section, other) or not compatible(section, other, data):
            continue
        rec = next((x for x in records if same_row(section, x[0][2], other)), None)
        if rec is None:
            records.append([(r["id"], r["source"], other)])
        else:
            rec.append((r["id"], r["source"], other))
    if len(records) != 1:
        return None
    # 앱이 옮긴 줄(auto)은 화면을 열 때마다 다시 만들어지므로, 장부 줄이 있으면 그쪽에 둔다
    return min(records[0], key=lambda x: (x[1] == "auto", x[0]))[0]


def _story_record(conn: sqlite3.Connection, section: str, exp_id: int, skip: int | None) -> int | None:
    """같은 이야기(경험 카드)에 묶인 이 묶음의 이름 있는 줄이 한 이력뿐이면 그 줄. 이야기가 같으니 그 이력의 조각이다."""
    rows = [(r["id"], json.loads(r["data_json"] or "{}")) for r in conn.execute(
        "SELECT id, data_json FROM resume_items WHERE section = ? AND exp_id = ? AND source != 'hidden' AND id != ? ORDER BY id",
        (section, exp_id, skip or 0))]
    named = [(i, d) for i, d in rows if not nameless(section, d)]
    if named and all(same_row(section, named[0][1], d) for _, d in named[1:]):
        return named[0][0]
    return None


def absorb(conn: sqlite3.Connection, keep: int, drop: int) -> None:
    """drop 줄을 keep 줄에 흡수한 뒤 지운다: 근거 문단·판정·⭐·값별 근거·연결 후보를 옮긴다."""
    conn.execute("INSERT OR IGNORE INTO item_sources(item_id, text_hash) SELECT ?, text_hash FROM item_sources "
                 "WHERE item_id = ?", (keep, drop))
    conn.execute("DELETE FROM item_sources WHERE item_id = ?", (drop,))
    conn.execute("UPDATE para_verdicts SET item_id = ? WHERE item_id = ?", (keep, drop))
    conn.execute("UPDATE resume_items SET star = 1 WHERE id = ? AND (SELECT star FROM resume_items WHERE id = ?) = 1",
                 (keep, drop))   # 합쳐도 ⭐ 는 남는다
    evidence.transfer(conn, "item", keep, drop)
    links.transfer(conn, "item", keep, drop)
    conn.execute("DELETE FROM resume_items WHERE id = ?", (drop,))


def dedupe(conn: sqlite3.Connection) -> int:
    """같은 묶음에 동일 이력인 AI 줄(경험의 대표 줄 빼고)을 하나로 합치고, 이름 없는 조각 줄은 그 이력에 넣는다.
    빈 칸은 서로 채우고, 근거 문단은 남는 줄로 옮긴다. 합친 줄 수를 돌려준다.
    (장부 AI 는 여러 묶음을 동시에 읽어서, 한 묶음이 만든 줄을 다른 묶음은 모른 채 그 줄의 칸 하나만 새 줄로 적기도 한다)"""
    rows = conn.execute("SELECT id, section, data_json, exp_id FROM resume_items WHERE source = 'ai' AND main = 0 "
                        "ORDER BY id").fetchall()
    first: dict[str, list[int]] = {}
    datas: dict[int, dict] = {}
    gone = 0
    for r in rows:
        if r["section"] not in SECTIONS:
            continue
        sec = r["section"]
        data = json.loads(r["data_json"] or "{}") | {"_exp": r["exp_id"]}
        key = name_key(sec, data)
        candidates = first.setdefault(key, [])
        keep = next((mid for mid in candidates if same_row(sec, datas[mid], data)), None)
        if keep is None:
            candidates.append(r["id"])
            datas[r["id"]] = data
            continue
        kd = datas[keep]
        if r["exp_id"] and not kd["_exp"]:
            conn.execute("UPDATE resume_items SET exp_id = ? WHERE id = ?", (r["exp_id"], keep))
            kd["_exp"] = r["exp_id"]
        merged = clean(sec, {c: kd.get(c) or data.get(c) for c in SECTIONS[sec].cols})
        conn.execute("UPDATE resume_items SET data_json = ? WHERE id = ?", (json.dumps(merged, ensure_ascii=False), keep))
        datas[keep] = merged | {"_exp": kd["_exp"]}
        absorb(conn, keep, r["id"])
        gone += 1
    for r in conn.execute("SELECT id, section, data_json, exp_id FROM resume_items WHERE source = 'ai' AND main = 0 "
                          "ORDER BY id").fetchall():
        data = json.loads(r["data_json"] or "{}")
        if r["section"] not in SECTIONS:
            continue
        owner = fragment_owner(conn, r["section"], data | {"_exp": r["exp_id"]}, skip=r["id"])
        if owner is not None:
            absorb(conn, join_fragment(conn, owner, data, r["exp_id"]), r["id"])
            gone += 1
    return gone


def relink(conn: sqlite3.Connection) -> int:
    """경험에 안 묶인, 이야기가 될 수 있는 줄을 근거 문단이 겹치는 경험에 묶는다(AI 없음).
    겹치는 문단이 가장 많은 경험 하나가 분명할 때만. 묶은 줄 수."""
    n = 0
    for r in conn.execute("SELECT id, section FROM resume_items WHERE exp_id IS NULL AND source != 'hidden'").fetchall():
        if not storyable(r["section"]):
            continue
        hits = conn.execute(
            """SELECT es.experience_id AS e, COUNT(*) AS n FROM item_sources s
                 JOIN experience_sources es ON es.text_hash = s.text_hash
                 JOIN experiences x ON x.id = es.experience_id AND x.status != 'removed'
                WHERE s.item_id = ? GROUP BY es.experience_id ORDER BY n DESC""", (r["id"],)).fetchall()
        if len(hits) == 1:
            n += link_exp(conn, r["id"], hits[0]["e"])
        elif hits:
            for hit in hits:
                links.propose(conn, r["id"], hit["e"], "같은 문단에 여러 경험이 있어요")
    return n


def one_sided(conn: sqlite3.Connection) -> dict:
    """한쪽에만 있는 것: 이야기가 될 수 있는데 경험이 없는 줄, 이력서 줄이 대표 줄(추가 경험 포함)뿐인데
    이야기에 상·수료·자격이 나오는 경험. 화면 숫자와 점검이 쓴다(AI 없음)."""
    rows = [dict(r) | {"data": json.loads(r["data_json"] or "{}")} for r in conn.execute(
        "SELECT id, section, data_json FROM resume_items WHERE exp_id IS NULL AND source != 'hidden' ORDER BY section, id")
        if storyable(r["section"])]
    exps = []
    for e in conn.execute("SELECT id, title, result, metrics, action FROM experiences WHERE status != 'removed'").fetchall():
        text = " ".join(str(e[k] or "") for k in ("title", "result", "metrics", "action"))
        secs = {x[0] for x in conn.execute("SELECT section FROM resume_items WHERE exp_id = ? AND source != 'hidden'", (e["id"],))}
        need = [sec for sec, words in FACE_WORDS if any(w in text for w in words) and not secs & FACE_SECTIONS[sec]]
        if need:
            exps.append({"id": e["id"], "title": e["title"], "need": need})
    return {"rows": rows, "exps": exps, "count": len(rows) + len(exps)}


# 이야기에 이 낱말이 나오면 그 묶음(또는 가까운 묶음) 줄도 있어야 한다
FACE_WORDS = [
    ("수상", ("수상", "최우수상", "우수상", "장려상", "입상", "금상", "은상", "동상")),
    ("교육이수", ("수료", "이수")),
]
FACE_SECTIONS = {
    "수상": {s for s, x in SECTIONS.items() if x.group == "수상경력"},
    "교육이수": {s for s, x in SECTIONS.items() if x.group == "교육이수·훈련"} | {"교육 프로젝트"},
}
