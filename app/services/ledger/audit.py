"""장부 점검: 이미 정리된 장부를 문단부터 다시 읽지 않고, 경험 카드와 줄 목록만 보고 빠진 줄·겹친 카드를 찾는다.

- 빠진 줄: 상을 받은 경험인데 「수상」 줄이 없다, 수료한 교육인데 「교육이수」 줄이 없다 … → 칸 줄을 더한다.
- 겹친 카드: 같은 경험이 카드 두 개로 나뉘었다(파일마다 따로 만들어짐) → 하나로 합친다(근거·칸·질문을 옮김).
카드 글(가린 글)과 줄 이름만 보낸다. 입력이 같으면 다시 부르지 않는다(설정 ledger.audit). 프롬프트를 바꾸면 VERSION 을 올린다.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3

from app.db.settings import get_setting, set_setting
from app.services.ledger import items as ledger_items
from app.services.profile.identity import same_row, same_time
from app.services.llm.client import complete_json, complete_json_many, pick_provider

VERSION = "audit-v2"
# 카드 합치기 규칙(코드)이 바뀌면 올린다. 프롬프트가 같아 AI 답은 캐시에서 다시 쓰고, 합치기만 새 규칙으로 다시 한다
MERGE_RULES = "merge-v2-same-time"
CARDS_PER_CALL = 40
SAME_MIN = 0.3   # 합칠 두 카드 제목의 두 글자 조각 겹침(엉뚱한 카드를 합치지 않게)

PROMPT = """너는 취업 준비생의 「장부」를 점검하는 담당이야. 장부는 이 사람의 이력·경험 전부를 이력서 표준표에 정리한 기록이야.
아래 「경험 카드」(E번호, [대표 묶음])와 「칸 줄」(R번호, 끝의 (E번호)는 그 경험에 묶인 줄)을 보고 두 가지를 찾아.
경험 하나는 이력서 여러 묶음에 줄을 가져야 해(해커톤에서 상 → 해커톤 참가 줄 + 수상 줄). 한쪽에만 있으면 누락이야.

1. 빠진 줄: 경험 카드에 나온 사실인데 이력서 표준표의 다른 묶음에 줄이 없는 것. 「묶음과 칸」의 모든 대분류를 하나씩 대 봐.
   - 상을 받았으면(최우수상·대상·우수상·장려상·입상·선정 …) 「수상」 줄(상훈명·대회명·주최기관·수상일·수상등급).
   - 수료·이수한 교육·부트캠프·국비교육이면 「교육이수」 등 교육 묶음, 딴 자격이면 「자격증」, 어학 성적이면 「공인외국어시험」.
   - 숫자로 된 성과면 「핵심성과」, 인턴·직장 경험의 업무면 「주요업무」, 쓴 언어·도구면 「프로그래밍 언어」·「기술스택」·「OA 활용능력」 등.
   - 결과물(서비스·앱·GitHub·블로그·포트폴리오·논문·특허)이 있으면 그 묶음, 해외에 다녀왔으면 「해외경험」 등, 봉사면 「봉사활동」.
   - 학교·회사·기관 이름이 나오는데 학력·경력 줄이 없으면 그 줄도.
   - 그 경험에 묶인 같은 묶음 줄(같은 E 번호)이 이미 있으면 빼. 카드에 없는 사실은 지어내지 마. 모르는 칸은 비워 둬.
2. 겹친 카드: 같은 경험(같은 대회·같은 회사·같은 프로젝트)이 카드 두 개 이상으로 나뉜 것. 비슷하기만 한 다른 경험은 넣지 마.

묶음과 칸
{catalog}

경험 카드
{cards}

다른 경험 카드(제목만, 겹친 카드를 찾을 때만 써)
{others}

칸 줄
{rows}

답은 JSON 하나만: {{"rows": [{{"from": "E3", "section": "수상", "fields": {{"상훈명": "", "대회명": "", "수상일": "", "수상등급": ""}}}}],
 "same": [["E3", "E9"]]}}"""


def _cards(conn: sqlite3.Connection) -> list[dict]:
    out = []
    for r in conn.execute("SELECT id, title, period, role, result, metrics FROM experiences WHERE status != 'removed' ORDER BY id"):
        bits = [r["title"]] + [str(r[k])[:200].replace("\n", " ") for k in ("period", "role", "result", "metrics") if r[k]]
        out.append({"id": r["id"], "line": f"E{r['id']} [{ledger_items.section_of(conn, r['id']) or '묶음 없음'}] " + " | ".join(bits)})
    return out


def _rows_text(conn) -> str:
    return "\n".join(f"R{r['id']} [{r['section']}] " + " | ".join(f"{k}: {v}" for k, v in r["data"].items() if v)[:160]
                     + (f" (E{r['exp']})" if r.get("exp") else "")
                     for r in ledger_items.summary_rows(conn, linked=True)) or "(없음)"


def _chunks(conn) -> list[list[dict]]:
    cards = _cards(conn)
    return [cards[i:i + CARDS_PER_CALL] for i in range(0, len(cards), CARDS_PER_CALL)]


def input_hash(conn) -> str:
    h = hashlib.sha256((VERSION + MERGE_RULES).encode())
    for c in _cards(conn):
        h.update(c["line"].encode())
    return h.hexdigest()[:16]


def needed(conn) -> bool:
    return bool(_cards(conn)) and get_setting(conn, "ledger.audit") != input_hash(conn)


def calls(conn) -> int:
    return len(_chunks(conn)) if needed(conn) else 0


def run(conn: sqlite3.Connection, provider=None, force: bool = False) -> dict:
    """빠진 줄을 더하고 겹친 카드를 합친다. {"rows": 더한 줄 수, "merged": 합친 카드 수}"""
    out = {"rows": 0, "merged": 0}
    if not force and not needed(conn):
        return out
    from app.services.ledger.prompt import catalog_text
    provider = provider or pick_provider(conn, "ledger")
    pairs: list[tuple[int, int]] = []
    titles = {r["id"]: r["title"] for r in conn.execute("SELECT id, title FROM experiences WHERE status != 'removed'")}
    chunks = _chunks(conn)
    rows_text = _rows_text(conn)
    prompts = [PROMPT.format(catalog=catalog_text(), cards="\n".join(c["line"] for c in chunk), rows=rows_text,
                             others="\n".join(f"E{i} {t}" for i, t in titles.items() if i not in {c["id"] for c in chunk})
                             or "(없음)") for chunk in chunks]
    answers = complete_json_many(conn, provider, "ledger_audit", VERSION, prompts)   # 카드 묶음끼리 동시에
    for chunk, data in zip(chunks, answers):
        if isinstance(data, Exception):
            raise data
        ids = {c["id"] for c in chunk}
        if not isinstance(data, dict):
            continue
        for r in data.get("rows") or []:
            if not isinstance(r, dict) or not isinstance(r.get("fields"), dict):
                continue
            src = _eid(r.get("from"), ids)
            rid = ledger_items.add(conn, str(r.get("section") or "").strip(), r["fields"], src)   # 그 경험의 줄로 묶는다
            if rid:
                out["rows"] += 1
                if src:   # 그 카드의 근거 문단을 이 줄의 근거로도
                    conn.execute("INSERT OR IGNORE INTO item_sources(item_id, text_hash) "
                                 "SELECT ?, text_hash FROM experience_sources WHERE experience_id = ?", (rid, src))
        for grp in data.get("same") or []:
            got = [i for i in (_eid(x, set(titles)) for x in grp) if i] if isinstance(grp, list) else []
            pairs += [(got[0], g) for g in got[1:]]
        conn.commit()
    for keep, drop in pairs:
        if merge(conn, keep, drop):
            out["merged"] += 1
    ledger_items.dedupe(conn)
    ledger_items.place_orphans(conn)
    set_setting(conn, "ledger.audit", input_hash(conn))
    conn.commit()
    return out


# ---------------------------------------------------------------- 「이력 아님」 문단 다시 보기

RECHECK_VERSION = "recheck-v1"
RECHECK_CHARS = 20000   # 한 번에 보내는 글자
HEAD = 180              # 문단마다 앞부분(장부 AI 가 이미 전체를 한 번 읽었다. 두 번째 눈으로 고르기만)
RECHECK = """아래는 취업 준비생 자료 중 장부 정리 담당이 「이 사람의 이력이 아님」으로 둔 문단과 그 이유야(앞부분만).
이 사람 자신의 이력·경험(학력·경력·인턴·아르바이트·활동·동아리·프로젝트·수상·자격·어학·교육·기술·봉사·해외·성과 …)이
조금이라도 담긴 문단 번호만 골라. 회사 소개·공고·안내문·빈 양식·남의 이야기는 고르지 마. 애매하면 골라.
답은 JSON 하나만: {{"back": ["p3", "p17"]}}

{body}"""


def _none_paras(conn) -> list[tuple[str, str, str]]:
    return [(r[0], (r[1] or "").strip(), r[2] or "") for r in conn.execute(
        """SELECT v.text_hash, MIN(c.text_clean), v.reason FROM para_verdicts v
             JOIN chunks c ON c.text_hash = v.text_hash JOIN source_files f ON f.id = c.file_id
            WHERE v.verdict = 'none' AND f.dup_of_id IS NULL AND f.skip = 0
              AND (c.excluded IS NULL OR c.excluded NOT IN ('user', 'copy'))
            GROUP BY v.text_hash ORDER BY MIN(c.id)""")]


def _recheck_todo(conn) -> list[list[tuple[str, str, str]]]:
    done = set(get_setting(conn, "ledger.rechecked") or [])
    todo = [p for p in _none_paras(conn) if p[0] not in done and p[1]]
    out, cur, size = [], [], 0
    for p in todo:
        n = min(len(p[1]), HEAD) + len(p[2]) + 20
        if cur and size + n > RECHECK_CHARS:
            out.append(cur)
            cur, size = [], 0
        cur.append(p)
        size += n
    return out + ([cur] if cur else [])


def recheck_calls(conn) -> int:
    return len(_recheck_todo(conn))


def recheck(conn: sqlite3.Connection, provider=None) -> int:
    """「이력 아님」 문단을 두 번째로 본다. 이력이 담겼다고 고른 문단은 판정을 지워 장부 AI 가 다시 읽게 한다.
    다시 볼 문단 수를 돌려준다. 한 번 본 문단은 다시 묻지 않는다(설정 ledger.rechecked)."""
    batches = _recheck_todo(conn)
    if not batches:
        return 0
    provider = provider or pick_provider(conn, "ledger")
    done = set(get_setting(conn, "ledger.rechecked") or [])
    back = 0
    for batch in batches:
        refs = {f"p{i}": p for i, p in enumerate(batch, 1)}
        body = "\n".join(f"[{k}] ({p[2][:40]}) {p[1][:HEAD]}".replace("\r", " ") for k, p in refs.items())
        data = complete_json(conn, provider, "ledger_recheck", RECHECK_VERSION, RECHECK.format(body=body))
        for k in (data or {}).get("back") or [] if isinstance(data, dict) else []:
            p = refs.get(str(k).strip())
            if p:
                conn.execute("DELETE FROM para_verdicts WHERE text_hash = ?", (p[0],))
                back += 1
        done |= {p[0] for p in batch}
        set_setting(conn, "ledger.rechecked", sorted(done))
        conn.commit()
    return back


# ---------------------------------------------------------------- 설명 칸 채우기

DESCRIBE_VERSION = "describe-v1"
DESCRIBE_CHARS = 16000   # 한 번에 보내는 글자
PARA_CHARS = 1500        # 근거 문단 하나에서 보내는 글자
PARAS_PER_ROW = 3
DESC_RE = re.compile(r"내용$|사유$|^(본인)?역할$|^담당역할$|기여|^담당업무$|^주요업무$|^커리큘럼$|^활동$|^설명$|^상세")
DESCRIBE = """아래는 취업 준비생 장부의 줄(R번호)과 그 줄의 근거가 된 원문 문단이야.
줄마다 「채울 칸」만, 원문이 그 줄에 대해 쓴 설명을 옮겨 채워. 지원서의 같은 칸에 그대로 들어가.
- 원문 문장을 살려 써(군더더기만 덜고 300자 안). 사실·숫자는 바꾸지 마.
- 원문에 그 줄에 대한 내용이 없는 칸은 빼. 지어내지 마. 다른 경험 이야기를 가져오지 마.
- [이름] 같은 가린 표시는 그대로 둬.
답은 JSON 하나만: {{"R12": {{"내용": "", "수상사유": ""}}}}

{body}"""


def _desc_cols(section: str) -> list[str]:
    s = ledger_items.SECTIONS.get(section)
    return [c for c in (s.cols if s else []) if DESC_RE.search(c)]


def _describe_todo(conn) -> list[list[dict]]:
    """설명 칸이 다 빈 AI 줄(경험의 대표 줄은 이야기와 같아서 뺀다) 중 근거 문단이 있는 것. 한 번 물은 줄(같은 근거)은 다시 안 묻는다(설정 ledger.described)."""
    done = set(get_setting(conn, "ledger.described") or [])
    todo = []
    for r in conn.execute("SELECT id, section, data_json, exp_id FROM resume_items WHERE source = 'ai' AND main = 0 ORDER BY id").fetchall():
        cols = _desc_cols(r["section"])
        data = json.loads(r["data_json"] or "{}")
        if not cols or any(data.get(c) for c in cols):
            continue
        paras = [x[0] for x in conn.execute(
            """SELECT MIN(c.text_clean) FROM chunks c WHERE c.text_hash IN (
                   SELECT text_hash FROM item_sources WHERE item_id = ?
                   UNION SELECT text_hash FROM experience_sources WHERE experience_id = ?)
                 GROUP BY c.text_hash ORDER BY MIN(c.id)""", (r["id"], r["exp_id"] or -1)) if (x[0] or "").strip()]
        if not paras:
            continue
        tag = f"{r['id']}:" + hashlib.sha256("\n".join(paras).encode()).hexdigest()[:10]
        if tag in done:
            continue
        head = " | ".join(f"{k}: {v}" for k, v in data.items() if v)[:200]
        text = f"R{r['id']} [{r['section']}] {head}\n채울 칸: {'·'.join(cols)}\n근거:\n" + "\n".join(
            "- " + p.strip()[:PARA_CHARS].replace("\r", " ") for p in paras[:PARAS_PER_ROW])
        todo.append({"id": r["id"], "tag": tag, "cols": cols, "text": text})
    out, cur, size = [], [], 0
    for t in todo:
        if cur and size + len(t["text"]) > DESCRIBE_CHARS:
            out.append(cur)
            cur, size = [], 0
        cur.append(t)
        size += len(t["text"])
    return out + ([cur] if cur else [])


def describe_calls(conn) -> int:
    return len(_describe_todo(conn))


def describe(conn: sqlite3.Connection, provider=None) -> int:
    """수상·교육·활동 줄의 설명 칸(내용·수상사유·본인역할·교육내용 …)이 비었으면 그 줄의 근거 문단을 보내
    원문 설명을 옮긴다. 장부 AI 가 줄을 칸만 만들었거나 점검이 카드 요약으로 만든 줄을 채운다. 채운 줄 수."""
    batches = _describe_todo(conn)
    if not batches:
        return 0
    provider = provider or pick_provider(conn, "ledger")
    done = set(get_setting(conn, "ledger.described") or [])
    filled = 0
    for batch in batches:
        data = complete_json(conn, provider, "ledger_describe", DESCRIBE_VERSION,
                             DESCRIBE.format(body="\n\n".join(t["text"] for t in batch)))
        got = data if isinstance(data, dict) else {}
        for t in batch:
            fields = got.get(f"R{t['id']}")
            if isinstance(fields, dict):
                fields = {c: str(v).strip() for c, v in fields.items() if c in t["cols"] and str(v or "").strip()}
                if fields:
                    ledger_items.fill(conn, t["id"], fields)
                    filled += 1
            done.add(t["tag"])
        set_setting(conn, "ledger.described", sorted(done))
        conn.commit()
    return filled


def finish(conn: sqlite3.Connection, provider=None) -> dict:
    """장부 갱신 뒤 마무리: 「이력 아님」 문단을 두 번째로 보고(되돌린 문단은 장부 AI 가 다시 읽음) → 빠진 줄·겹친 카드 점검.
    입력이 같으면 AI 를 다시 부르지 않는다."""
    from app.services.ledger.update import update_ledger
    out = {"back": recheck(conn, provider), "rows": 0, "merged": 0}
    if out["back"]:
        update_ledger(conn, provider)
    out |= run(conn, provider)
    out["described"] = describe(conn, provider)
    return out


def pending_calls(conn) -> int:
    return recheck_calls(conn) + calls(conn) + describe_calls(conn)


def _eid(v, ids: set[int]) -> int | None:
    s = str(v or "").strip().upper()
    return int(s[1:]) if s[:1] == "E" and s[1:].isdigit() and int(s[1:]) in ids else None


def _same_record(conn: sqlite3.Connection, item_id: int, other) -> bool:
    """두 카드의 대표 줄이 같은 이력인가(같은 묶음이고 값이 같은 이력을 가리킨다)."""
    r = conn.execute("SELECT section, data_json FROM resume_items WHERE id = ?", (item_id,)).fetchone()
    return r["section"] == other["section"] and same_row(r["section"], json.loads(r["data_json"] or "{}"),
                                                         json.loads(other["data_json"] or "{}"))


def _names(conn: sqlite3.Connection, card) -> list[str]:
    """카드를 부르는 이름들: 제목과 묶인 줄의 이름 칸(회사명·과정명 …). 같은 일을 자료마다 다른 제목으로 적어도
    (「센터링크 상담 시스템 개발」 · 「(주)센터링크 Full Stack Developer 재직」) 줄 이름으로 이어진다."""
    out = [card["title"] or ""]
    for r in conn.execute("SELECT section, data_json FROM resume_items WHERE exp_id = ? AND source != 'hidden'", (card["id"],)):
        if r["section"] in ledger_items.SECTIONS:
            data = json.loads(r["data_json"] or "{}")
            out += [str(data[c]) for c in ledger_items.SECTIONS[r["section"]].cols if c.endswith("명") and data.get(c)]
    return out


def _share_name(left: list[str], right: list[str]) -> bool:
    """두 카드의 이름 중 한 쌍이라도 두 글자 조각이 SAME_MIN 넘게 겹친다(엉뚱한 카드를 합치지 않게)."""
    from app.services.ledger.update import _grams
    for x in map(_grams, left):
        for y in map(_grams, right):
            if x and y and len(x & y) / min(len(x), len(y)) >= SAME_MIN:
                return True
    return False


def merge(conn: sqlite3.Connection, keep: int, drop: int) -> bool:
    """같은 경험 카드 둘을 하나로. 칸은 빈 칸을 채우고 보태지는 칸은 덧붙이며, 근거·질문·줄·자소서 연결을 옮긴다.
    기간이 충돌하거나 제목의 공통 근거가 부족하면 별개로 보존한다."""
    from app.services.ledger.update import APPEND_FIELDS, CARD_FIELDS, _append, _rebuild_card
    from app.services.ledger import evidence, links
    if keep == drop:
        return False
    a = conn.execute("SELECT * FROM experiences WHERE id = ?", (keep,)).fetchone()
    b = conn.execute("SELECT * FROM experiences WHERE id = ?", (drop,)).fetchone()
    if a is None or b is None:
        return False
    if not same_time(a["period"], b["period"]) or not _share_name(_names(conn, a), _names(conn, b)):
        return False
    sets = {}
    for k in CARD_FIELDS:
        if b[k] and not a[k]:
            sets[k] = b[k]
        elif b[k] and k in APPEND_FIELDS:
            sets[k] = _append(a[k], b[k])
    if b["extra"]:
        sets["extra"] = _append(a["extra"], b["extra"])
    sets["tags_json"] = json.dumps(list(dict.fromkeys(json.loads(a["tags_json"] or "[]") + json.loads(b["tags_json"] or "[]"))),
                                   ensure_ascii=False)
    sets["missing_json"] = json.dumps(list(dict.fromkeys(json.loads(a["missing_json"] or "[]") + json.loads(b["missing_json"] or "[]"))),
                                      ensure_ascii=False)
    if not a["category"] and b["category"]:
        sets["category"] = b["category"]
    if b["star"] and not a["star"]:      # 합쳐도 ⭐ 는 남는다
        sets["star"] = 1
    conn.execute(f"UPDATE experiences SET {', '.join(f'{k} = ?' for k in sets)}, updated_at = datetime('now') WHERE id = ?",
                 (*sets.values(), keep))
    conn.execute("INSERT OR IGNORE INTO experience_sources(experience_id, text_hash) "
                 "SELECT ?, text_hash FROM experience_sources WHERE experience_id = ?", (keep, drop))
    conn.execute("UPDATE para_verdicts SET experience_id = ? WHERE experience_id = ?", (keep, drop))
    conn.execute("UPDATE experience_conflicts SET experience_id = ? WHERE experience_id = ?", (keep, drop))
    conn.execute("UPDATE OR IGNORE questions SET origin_id = ? WHERE origin = 'experience' AND origin_id = ?", (keep, drop))
    conn.execute("DELETE FROM questions WHERE origin = 'experience' AND origin_id = ?", (drop,))
    conn.execute("UPDATE essay_gaps SET experience_id = ? WHERE experience_id = ?", (keep, drop))
    for table in ("essay_plans", "essay_answers"):
        for r in conn.execute(f"SELECT rowid, experience_ids_json FROM {table} WHERE experience_ids_json LIKE ?", (f"%{drop}%",)).fetchall():
            ids = json.loads(r[1] or "[]")
            if drop in ids:
                new = list(dict.fromkeys(keep if i == drop else i for i in ids))
                conn.execute(f"UPDATE {table} SET experience_ids_json = ? WHERE rowid = ?", (json.dumps(new), r[0]))
    # 줄: 동생이 고친 줄·지운 줄은 남는 카드로 옮기고, AI 줄은 남는 카드 줄의 빈 칸만 채운 뒤 지운다
    keep_row = conn.execute("SELECT id FROM resume_items WHERE exp_id = ? ORDER BY main DESC, id LIMIT 1", (keep,)).fetchone()
    for r in conn.execute("SELECT id, section, source, data_json, main FROM resume_items WHERE exp_id = ?", (drop,)).fetchall():
        if r["source"] in ("user", "hidden") or keep_row is None or not r["main"]:
            # 대표 줄이 아닌 줄(수상·교육 …)과 동생이 고친 줄은 남는 경험으로 옮긴다
            conn.execute("UPDATE resume_items SET exp_id = ?, main = CASE WHEN ? THEN main ELSE 0 END WHERE id = ?",
                         (keep, keep_row is None, r["id"]))
            keep_row = keep_row or r
        elif r["section"] == ledger_items.EXTRA:
            # 묶음을 모르던 카드 자신(추가 경험)은 남는 카드에 흡수된다
            ledger_items.absorb(conn, keep_row["id"], r["id"])
        elif _same_record(conn, keep_row["id"], r):
            ledger_items.absorb(conn, ledger_items.fill(conn, keep_row["id"], json.loads(r["data_json"] or "{}")), r["id"])
        else:
            # 같은 경험의 다른 이력(인턴 + 수상)은 줄과 근거를 그대로 두고 남는 카드에 묶는다
            conn.execute("UPDATE resume_items SET exp_id = ?, main = 0 WHERE id = ?", (keep, r["id"]))
    ledger_items.settle_extra(conn)
    conn.execute("DELETE FROM experience_digests WHERE experience_id = ?", (keep,))   # 요약은 다시 정리
    evidence.transfer(conn, "experience", keep, drop)
    links.transfer(conn, "experience", keep, drop)
    conn.execute("DELETE FROM experiences WHERE id = ?", (drop,))
    _rebuild_card(conn, keep)
    return True
