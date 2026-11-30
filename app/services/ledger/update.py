"""F-05 경험 장부 만들기·갱신.

누락 0 을 이렇게 지킨다.
- 동생이 직접 뺀 문단을 빼고, 모든 문단을 AI 에 보낸다(안내문으로 분류된 문단도 표시를 붙여 함께 보낸다).
- 문단마다 「경험 N의 근거」 또는 「경험 아님(이유)」 판정을 받아 para_verdicts 에 남긴다.
- 답에서 빠진 문단은 다시 보낸다. 두 번 보내도 빠지면 「분류 못 함」으로 화면에 띄운다.
- 판정은 문단 내용 해시로 남겨서, 새 파일·바뀐 파일의 새 문단만 다음에 보낸다(증분 갱신).
- 경험 카드는 지우지 않는다. 근거 파일이 모두 사라지면 status='orphan' 으로 표시만 한다.
- 이미 적힌 값은 덮어쓰지 않는다. 다른 값이 나오면 experience_conflicts 로 동생에게 묻는다.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from app.services.llm.client import complete_json, pick_provider
from app.services.llm.providers import LLMError, Provider
from app.services.ledger import items as ledger_items
from app.services.ledger.prompt import FIELDS, VERSION, build_prompt
from app.services.profile import store as profile_store
from app.services.refine.mask import mask_text

# 한 번에 보내는 문단 분량(장부 요약 제외). 자료 120여 개(약 55만 토큰)면 2,500 으로는 200번 넘게 불러야 해서
# 한 달 한도(기본 300번)를 장부 한 번에 다 쓴다. 12,000 이면 50번 안팎.
BATCH_TOKENS = 12000
MAX_TRIES = 2         # 답에서 빠진 문단을 다시 보내는 횟수
CARD_FIELDS = list(FIELDS)
# 화면 위 진행 막대용. 「AI 몇 번째 / 전체」와 시작 시각(남은 시간 어림)
PROGRESS = {"running": False, "done": 0, "total": 0, "started": 0.0}
# 자료가 여러 개면 서로 보태지는 칸. 제목·기간처럼 하나뿐인 칸만 「자료마다 달라요」로 묻는다.
APPEND_FIELDS = ("situation", "role", "action", "result", "metrics")


@dataclass
class LedgerSummary:
    batches: int = 0
    classified: int = 0
    evidence: int = 0
    new_experiences: int = 0
    items: int = 0
    conflicts: int = 0
    unclassified: int = 0
    error: str | None = None
    provider: str | None = None
    touched: set[int] = field(default_factory=set)
    files: set[str] = field(default_factory=set)
    new_ids: set[int] = field(default_factory=set)


def pending_paragraphs(conn: sqlite3.Connection) -> list[dict]:
    """아직 판정이 없거나, 빠져서 다시 보낼 문단. 같은 내용은 한 번만."""
    names = profile_store.known_names(conn)
    rows = conn.execute(
        """SELECT c.text_hash, c.text_clean, c.page, c.excluded, f.path, c.tokens
             FROM chunks c JOIN source_files f ON f.id = c.file_id
             LEFT JOIN para_verdicts v ON v.text_hash = c.text_hash
            WHERE f.dup_of_id IS NULL AND f.skip = 0
              AND (c.excluded IS NULL OR c.excluded NOT IN ('user', 'copy'))  -- copy: 다른 파일을 찍은 사진
              AND (v.text_hash IS NULL OR (v.verdict = 'unclassified' AND v.tries < ?))
            ORDER BY f.path, c.para_idx""",
        (MAX_TRIES,),
    ).fetchall()
    seen: set[str] = set()
    out = []
    for r in rows:
        if r["text_hash"] in seen or not r["text_clean"].strip():
            continue
        seen.add(r["text_hash"])
        file_name, _ = mask_text(Path(r["path"]).name, names)  # 파일 이름에 든 이름도 가린다
        out.append({"hash": r["text_hash"], "text": r["text_clean"], "page": r["page"],
                    "excluded": r["excluded"], "file": file_name, "tokens": r["tokens"]})
    return out


def batches(paras: list[dict], limit: int = BATCH_TOKENS) -> list[list[dict]]:
    out: list[list[dict]] = []
    cur: list[dict] = []
    size = 0
    for p in paras:
        if cur and size + p["tokens"] > limit:
            out.append(cur)
            cur, size = [], 0
        cur.append(p)
        size += p["tokens"]
    if cur:
        out.append(cur)
    return out


def experiences_for_prompt(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT e.id, e.title, e.period, e.role, e.result, (SELECT section FROM resume_items i WHERE i.exp_id = e.id "
        "AND i.source != 'hidden' ORDER BY i.id LIMIT 1) AS section FROM experiences e ORDER BY e.id"
    )]


# 장부 갱신은 한 번에 하나만. 폴더 감시와 「장부 새로 정리」가 겹치면 뒤에 온 쪽은 앞의 것이 끝날 때까지 기다렸다가
# 남은 문단만 읽는다(같은 문단을 두 번 AI 에 보내지 않게).
RUN_LOCK = threading.Lock()


def update_ledger(conn: sqlite3.Connection, provider: Provider | None = None, max_batches: int = 200) -> LedgerSummary:
    with RUN_LOCK:
        return _update_ledger(conn, provider, max_batches)


def _update_ledger(conn: sqlite3.Connection, provider: Provider | None, max_batches: int) -> LedgerSummary:
    summary = LedgerSummary()
    try:
        provider = provider or pick_provider(conn, "ledger")
    except LLMError as e:
        summary.error = str(e)
        return summary
    summary.provider = provider.name

    import time
    PROGRESS.update(running=True, done=0, total=len(batches(pending_paragraphs(conn))), started=time.time())
    try:
        for _round in range(MAX_TRIES + 1):
            todo = pending_paragraphs(conn)
            if not todo:
                break
            todo_batches = batches(todo)
            PROGRESS["total"] = max(PROGRESS["total"], PROGRESS["done"] + len(todo_batches))
            for batch in todo_batches:
                if summary.batches >= max_batches:
                    break
                summary.batches += 1
                summary.files.update(p["file"] for p in batch)
                try:
                    _run_batch(conn, provider, batch, summary)
                except LLMError as e:
                    summary.error = str(e)
                    conn.commit()
                    _refresh_status(conn)
                    _record_run(conn, summary)
                    return summary
                conn.commit()
                PROGRESS["done"] += 1
    finally:
        PROGRESS["running"] = False

    summary.unclassified = conn.execute(
        "SELECT COUNT(*) FROM para_verdicts WHERE verdict = 'unclassified' AND tries >= ?", (MAX_TRIES,)
    ).fetchone()[0]
    _refresh_status(conn)
    _record_run(conn, summary)
    conn.commit()
    return summary


def _record_run(conn: sqlite3.Connection, s: LedgerSummary) -> None:
    """화면의 「마지막 갱신」. 앱을 껐다 켜도 남게 설정에 둔다. AI 를 안 불렀으면 그대로 둔다."""
    if not s.batches:
        return
    from datetime import datetime
    from app.db.settings import set_setting
    set_setting(conn, "ledger.last_run", {
        "at": datetime.now().isoformat(timespec="seconds"),
        "classified": s.classified, "new": len(s.new_ids), "updated": len(s.touched - s.new_ids),
        "conflicts": s.conflicts, "error": s.error,
        "files": sorted(s.files)[:20], "file_count": len(s.files),
        "touched": sorted(s.touched),
    })
    conn.commit()


def when_text(iso: str | None, now=None) -> str:
    """「오늘 오후 7:12」 「어제 오전 9:05」 「11월 28일 오후 3:05」"""
    from datetime import datetime, timedelta
    if not iso:
        return ""
    t = datetime.fromisoformat(iso)
    now = now or datetime.now()
    ampm = "오전" if t.hour < 12 else "오후"
    clock = f"{ampm} {t.hour % 12 or 12}:{t.minute:02d}"
    if t.date() == now.date():
        return f"오늘 {clock}"
    if t.date() == (now - timedelta(days=1)).date():
        return f"어제 {clock}"
    return f"{t.month}월 {t.day}일 {clock}"


def last_run(conn: sqlite3.Connection) -> dict | None:
    from app.db.settings import get_setting
    run = get_setting(conn, "ledger.last_run")
    if not run:
        return None
    parts = [f"새 경험 {run['new']}개" if run["new"] else "", f"보강 {run['updated']}개" if run["updated"] else "",
             f"확인할 값 {run['conflicts']}개" if run["conflicts"] else ""]
    run["when"] = when_text(run["at"])
    run["changes"] = ", ".join(p for p in parts if p) or "바뀐 경험 없음"
    return run


def _run_batch(conn: sqlite3.Connection, provider: Provider, batch: list[dict], summary: LedgerSummary) -> None:
    paras = [dict(p, p=f"p{i}") for i, p in enumerate(batch, start=1)]
    by_ref = {p["p"]: p for p in paras}
    exps = experiences_for_prompt(conn)
    known_ids = {e["id"] for e in exps}
    rows = ledger_items.summary_rows(conn)
    known_items = {r["id"] for r in rows}
    data = complete_json(conn, provider, "ledger", VERSION, build_prompt(exps, paras, rows))
    if not isinstance(data, dict):
        data = {}
    now = datetime.now().isoformat(timespec="seconds")

    # 1) 새 줄: 이야기가 있으면 경험 카드 + 그 줄, 없으면 칸 줄만
    new_refs: dict[str, tuple[int | None, int | None]] = {}   # N1 → (경험 id, 줄 id)
    extra_rows: dict[str, list[int]] = {}                     # N1/E3 → 같은 경험의 다른 묶음 줄(수상·성과 …)
    for card in data.get("new") or []:
        if not isinstance(card, dict):
            continue
        ref = str(card.get("ref") or f"N{len(new_refs) + 1}").strip()
        section = _clean(card.get("section"))
        fields = card.get("fields") if isinstance(card.get("fields"), dict) else {}
        story = card.get("story") if isinstance(card.get("story"), dict) else None
        if story is None and _clean(card.get("title")):   # 예전 모양(카드 칸이 바로 있음)
            story = card
        exp_id = None
        if story and _clean(story.get("title")):
            values = {k: _clean(story.get(k)) for k in CARD_FIELDS}
            exp_id = conn.execute(
                f"INSERT INTO experiences({', '.join(CARD_FIELDS)}, tags_json, missing_json, status, category, created_at, updated_at)"
                f" VALUES ({', '.join('?' * len(CARD_FIELDS))}, ?, ?, 'ok', ?, ?, ?)",
                (*values.values(), _json_list(story.get("tags")), _json_list(story.get("missing")),
                 ledger_items.category_of(section), now, now),
            ).lastrowid
            summary.new_experiences += 1
            summary.touched.add(exp_id)
            summary.new_ids.add(exp_id)
            item_id = ledger_items.for_story(conn, exp_id, section, fields)
        elif section in ledger_items.SECTIONS:
            item_id = ledger_items.add(conn, section, fields)
        else:
            item_id = ledger_items.add(conn, ledger_items.EXTRA, fields | {"경험명": next(
                (str(v) for v in fields.values() if v), "")}) if fields else None
        if exp_id or item_id:
            new_refs[ref] = (exp_id, item_id)
            summary.items += 1
            extra_rows[ref] = _extra_rows(conn, card.get("rows"), summary)

    def resolve(ref) -> tuple[int | None, int | None] | None:
        """E3 → (3, 그 줄), R5 → (None, 5), N1 → 새 줄. 알 수 없는 번호면 -1(다시 보낸다). null 이면 None."""
        if ref is None or str(ref).strip().lower() in ("", "null", "none"):
            return None
        ref = str(ref).strip()
        if ref in new_refs:
            return new_refs[ref]
        head, num = ref[:1].upper(), ref[1:]
        if num.isdigit():
            n = int(num)
            if head == "E" and n in known_ids:
                r = conn.execute("SELECT id FROM resume_items WHERE exp_id = ? ORDER BY id LIMIT 1", (n,)).fetchone()
                return (n, r[0] if r else None)
            if head == "R" and n in known_items:
                return (None, n)
        return (-1, -1)

    # 2) 문단 판정: 어느 줄(경험 카드·칸 줄)의 근거인지
    answered: set[str] = set()
    para_to: dict[str, list[str]] = {}   # E3/N1 → 그 줄의 근거 문단(같은 경험의 다른 묶음 줄에도 근거로 잇는다)
    for item in data.get("paragraphs") or []:
        if not isinstance(item, dict) or item.get("p") not in by_ref or item["p"] in answered:
            continue
        target = resolve(item.get("to", item.get("exp")))
        if target == (-1, -1):
            continue
        answered.add(item["p"])
        h = by_ref[item["p"]]["hash"]
        if target is None:
            _set_verdict(conn, h, "none", None, _clean(item.get("why")) or "이력 아님", provider.name)
        else:
            exp_id, item_id = target
            _set_verdict(conn, h, "evidence", exp_id, None, provider.name, item_id)
            if exp_id:
                conn.execute("INSERT OR IGNORE INTO experience_sources(experience_id, text_hash) VALUES (?, ?)", (exp_id, h))
                summary.touched.add(exp_id)
            for t in [target] + [resolve(x) for x in (item.get("also") or []) if isinstance(item.get("also"), list)]:
                if t and t != (-1, -1) and t[1]:
                    ledger_items.link(conn, t[1], h)
            para_to.setdefault(str(item.get("to", item.get("exp")) or "").strip(), []).append(h)
            summary.evidence += 1
        summary.classified += 1

    for p in paras:  # 답에서 빠진 문단 → 다시 보낼 대상
        if p["p"] not in answered:
            conn.execute(
                "INSERT INTO para_verdicts(text_hash, verdict, tries, provider) VALUES (?, 'unclassified', 1, ?) "
                "ON CONFLICT(text_hash) DO UPDATE SET tries = tries + 1, updated_at = datetime('now')",
                (p["hash"], provider.name),
            )

    # 3) 이미 있는 줄에 새 사실·다른 값
    for up in data.get("updates") or []:
        if not isinstance(up, dict):
            continue
        target = resolve(up.get("to", up.get("exp")))
        if not target or target == (-1, -1):
            continue
        exp_id, item_id = target
        fields = up.get("fields") if isinstance(up.get("fields"), dict) else {}
        if exp_id is None:
            if item_id and fields:
                ledger_items.fill(conn, item_id, fields)
                summary.items += 1
            continue
        section = _clean(up.get("section"))
        if fields or section:
            _story_section(conn, exp_id, section, fields)
        extra_rows.setdefault(str(up.get("to", up.get("exp")) or "").strip(), []).extend(
            _extra_rows(conn, up.get("rows"), summary))
        row = conn.execute("SELECT * FROM experiences WHERE id = ?", (exp_id,)).fetchone()
        for k, v in (up.get("add") or {}).items() if isinstance(up.get("add"), dict) else []:
            v = _clean(v)
            if k not in CARD_FIELDS or not v:
                continue
            if not row[k]:
                conn.execute(f"UPDATE experiences SET {k} = ?, updated_at = ? WHERE id = ?", (v, now, exp_id))
            elif k in APPEND_FIELDS:
                # 다른 자료에서 나온 새 사실은 맞서는 값이 아니라 보탤 내용이다. 덧붙이고 묻지 않는다.
                merged = _append(row[k], v)
                if merged != row[k]:
                    conn.execute(f"UPDATE experiences SET {k} = ?, updated_at = ? WHERE id = ?", (merged, now, exp_id))
            elif row[k] != v:
                summary.conflicts += _add_conflict(conn, exp_id, k, row[k], v, None)
            row = conn.execute("SELECT * FROM experiences WHERE id = ?", (exp_id,)).fetchone()
        for c in up.get("conflicts") or []:
            if isinstance(c, dict) and c.get("field") in CARD_FIELDS and _clean(c.get("new")):
                h = by_ref.get(c.get("p"), {}).get("hash")
                summary.conflicts += _add_conflict(conn, exp_id, c["field"], row[c["field"]] or _clean(c.get("old")),
                                                   _clean(c.get("new")), h)
        summary.touched.add(exp_id)

    for ref, rids in extra_rows.items():
        for rid in rids:
            for h in para_to.get(ref, []):
                ledger_items.link(conn, rid, h)
    for exp_id in summary.touched:
        _rebuild_card(conn, exp_id)
    ledger_items.dedupe(conn)          # 같은 칸 줄(자바가 여러 번 …)은 하나로
    ledger_items.place_orphans(conn)   # 줄 없는 경험 카드는 추가 경험으로(누락 0)
    ledger_items.sync_categories(conn)


def _extra_rows(conn, rows, summary: LedgerSummary) -> list[int]:
    """경험 하나의 다른 묶음 줄(수상·핵심성과·교육이수 …). 이야기 없이 칸만, 같은 줄이 있으면 빈 칸만 채운다."""
    out = []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict) or _clean(r.get("section")) not in ledger_items.SECTIONS:
            continue
        fields = r.get("fields") if isinstance(r.get("fields"), dict) else {}
        if rid := ledger_items.add(conn, _clean(r.get("section")), fields):
            out.append(rid)
            summary.items += 1
    return out


def _story_section(conn, exp_id: int, section: str, fields: dict) -> None:
    """경험 카드의 줄 묶음을 정한다. 추가 경험에 임시로 들어가 있던 줄은 제 묶음으로 옮긴다."""
    r = conn.execute("SELECT id, section, source FROM resume_items WHERE exp_id = ? ORDER BY id LIMIT 1", (exp_id,)).fetchone()
    if r is not None and r["section"] == ledger_items.EXTRA and r["source"] == "ai" \
            and section in ledger_items.SECTIONS and section != ledger_items.EXTRA:
        conn.execute("UPDATE resume_items SET section = ?, data_json = '{}' WHERE id = ?", (section, r["id"]))
    ledger_items.for_story(conn, exp_id, section, fields)
    if cat := ledger_items.category_of(section):
        conn.execute("UPDATE experiences SET category = ? WHERE id = ? AND category IS NULL", (cat, exp_id))


def _set_verdict(conn, h: str, verdict: str, exp_id: int | None, reason: str | None, provider: str,
                 item_id: int | None = None) -> None:
    conn.execute(
        "INSERT INTO para_verdicts(text_hash, verdict, experience_id, reason, provider, tries, item_id) VALUES (?,?,?,?,?,0,?) "
        "ON CONFLICT(text_hash) DO UPDATE SET verdict = excluded.verdict, experience_id = excluded.experience_id, "
        "reason = excluded.reason, provider = excluded.provider, item_id = excluded.item_id, updated_at = datetime('now')",
        (h, verdict, exp_id, reason, provider, item_id),
    )


def _add_conflict(conn, exp_id: int, field_name: str, old, new, h) -> int:
    if not new or old == new or (field_name != "period" and old and _covered(old, new) and _covered(new, old)):
        return 0
    dup = conn.execute(
        "SELECT 1 FROM experience_conflicts WHERE experience_id = ? AND field = ? AND new_value = ?",
        (exp_id, field_name, new),
    ).fetchone()
    if dup:
        return 0
    conn.execute(
        "INSERT INTO experience_conflicts(experience_id, field, old_value, new_value, text_hash) VALUES (?,?,?,?,?)",
        (exp_id, field_name, old, new, h),
    )
    return 1


def _rebuild_card(conn, exp_id: int) -> None:
    row = conn.execute("SELECT * FROM experiences WHERE id = ?", (exp_id,)).fetchone()
    if row is None:
        return
    lines = [f"{FIELDS[k].split(' (')[0]}: {row[k]}" for k in CARD_FIELDS if row[k]]
    if "extra" in row.keys() and row["extra"]:  # T-04 보충 질문 답
        lines.append(f"보충: {row['extra']}")
    card = "\n".join(lines)
    missing = [m for m in json.loads(row["missing_json"] or "[]") if not _filled(row, m)]
    conn.execute(
        "UPDATE experiences SET card_text = ?, card_tokens = ?, missing_json = ? WHERE id = ?",
        (card, len(card) // 2, json.dumps(missing, ensure_ascii=False), exp_id),
    )


# 빈 칸 문장 → 그 칸. 앞에서부터 먼저 맞는 것(질문 화면 T-04 도 같은 표를 쓴다).
MISSING_WORDS: list[tuple[tuple[str, ...], str]] = [
    (("숫자", "수치", "몇 ", "몇명", "몇 명", "퍼센트", "%"), "metrics"),
    (("결과", "성과", "효과", "바뀌"), "result"),
    (("역할", "맡", "담당"), "role"),
    (("기간", "언제", "날짜", "몇 월", "연도"), "period"),
    (("상황", "배경", "계기", "왜 시작"), "situation"),
    (("한 일", "했는지", "어떻게", "행동", "방법", "활동"), "action"),
]


def missing_field(missing: str) -> str | None:
    for words, f in MISSING_WORDS:
        if any(w in missing for w in words):
            return f
    return None


def _filled(row, missing: str) -> bool:
    """「어떤 활동을 했는지」처럼 적힌 빈 칸이 그 사이(다른 자료·답으로) 채워졌는지.
    숫자 칸은 몇 개 있어도 더 보탤 수 있어서(「결과를 숫자로」) 차 있어도 계속 묻는다."""
    f = missing_field(missing)
    return bool(f and f != "metrics" and row[f])


def _refresh_status(conn) -> None:
    """근거 문단이 지금 폴더에 하나도 없으면 orphan, 동생이 뺀 파일에만 있으면 removed(숨김). 지우지는 않는다."""
    conn.execute(
        """UPDATE experiences SET status = CASE
             WHEN EXISTS (SELECT 1 FROM experience_sources s JOIN chunks c ON c.text_hash = s.text_hash
                          JOIN source_files f ON f.id = c.file_id
                          WHERE s.experience_id = experiences.id AND f.skip = 0) THEN 'ok'
             WHEN EXISTS (SELECT 1 FROM experience_sources s JOIN chunks c ON c.text_hash = s.text_hash
                          JOIN source_files f ON f.id = c.file_id
                          WHERE s.experience_id = experiences.id) THEN 'removed'
             ELSE 'orphan' END"""
    )


def refresh_status(conn) -> None:
    _refresh_status(conn)
    conn.commit()


SAME_MIN = 0.75   # 새 글의 두 글자 조각이 이만큼 기존 글에 있으면 같은 내용을 다르게 쓴 것으로 본다


def _grams(t: str) -> set[str]:
    t = "".join(ch for ch in t.lower() if ch.isalnum())
    return {t[i:i + 2] for i in range(len(t) - 1)}


def _covered(old: str, new: str) -> bool:
    """new 의 내용이 old 에 거의 다 들어 있는지(AI 가 같은 사실을 자료마다 조금씩 다르게 쓰는 경우)."""
    g = _grams(new)
    return not g or len(g & _grams(old)) / len(g) >= SAME_MIN


def _append(old: str | None, new: str) -> str:
    """이미 들어 있는 내용이면 그대로, 기존 글을 다 품은 새 글이면 바꾸고, 아니면 줄을 바꿔 덧붙인다."""
    old = old or ""
    if not new or _covered(old, new):
        return old
    if old and _covered(new, old):
        return new
    return f"{old}\n{new}" if old else new


def merge_append_conflicts(conn: sqlite3.Connection) -> int:
    """예전 규칙으로 쌓인 「자료마다 달라요」 중 보태지는 칸(내가 한 일·결과 등)은 덧붙이고 닫는다.
    동생이 이미 고른 것(kept/replaced)은 건드리지 않는다."""
    rows = conn.execute(
        "SELECT id, experience_id, field, new_value FROM experience_conflicts WHERE status = 'open' AND field IN (%s)"
        % ",".join("?" * len(APPEND_FIELDS)), APPEND_FIELDS).fetchall()
    for r in rows:
        cur = conn.execute(f"SELECT {r['field']} FROM experiences WHERE id = ?", (r["experience_id"],)).fetchone()
        if cur is None:
            continue
        conn.execute(f"UPDATE experiences SET {r['field']} = ? WHERE id = ?",
                     (_append(cur[0], r["new_value"] or ""), r["experience_id"]))
        conn.execute("UPDATE experience_conflicts SET status = 'kept' WHERE id = ?", (r["id"],))
    same = [r["id"] for r in conn.execute(
        "SELECT id, old_value, new_value FROM experience_conflicts WHERE status = 'open' AND field != 'period'")
        if r["old_value"] and _covered(r["old_value"], r["new_value"] or "") and _covered(r["new_value"] or "", r["old_value"])]
    conn.executemany("UPDATE experience_conflicts SET status = 'kept' WHERE id = ?", [(i,) for i in same])
    for exp_id in {r["experience_id"] for r in rows}:
        _rebuild_card(conn, exp_id)
    conn.commit()
    return len(rows) + len(same)


def _clean(v) -> str:
    return str(v).strip() if v is not None else ""


def _json_list(v) -> str:
    items = [str(x).strip() for x in v] if isinstance(v, list) else []
    return json.dumps([x for x in items if x], ensure_ascii=False)


# 화면용 -------------------------------------------------------------------

def ledger_view(conn: sqlite3.Connection) -> dict:
    exps = []
    for r in conn.execute(
        """SELECT e.*, (SELECT COUNT(*) FROM experience_sources s WHERE s.experience_id = e.id) AS sources,
                  (SELECT COUNT(*) FROM experience_conflicts c WHERE c.experience_id = e.id AND c.status = 'open')
                    AS open_conflicts
             FROM experiences e WHERE e.status != 'removed' ORDER BY e.id"""
    ):
        e = dict(r)
        e["tags"] = json.loads(e["tags_json"] or "[]")
        e["missing"] = json.loads(e["missing_json"] or "[]")
        e["initial"] = next((ch for ch in e["title"] if ch.isalpha()), "?")
        exps.append(e)
    counts = dict(conn.execute("SELECT verdict, COUNT(*) FROM para_verdicts GROUP BY verdict").fetchall())
    run = last_run(conn)
    recent = set(run["touched"]) if run else set()
    for e in exps:
        e["recent"] = e["id"] in recent
    return {
        "experiences": exps,
        "last_run": run,
        "evidence": counts.get("evidence", 0),
        "none": counts.get("none", 0),
        "unclassified": conn.execute(
            "SELECT COUNT(*) FROM para_verdicts WHERE verdict = 'unclassified' AND tries >= ?", (MAX_TRIES,)
        ).fetchone()[0],
        "pending": len(pending := pending_paragraphs(conn)),
        "pending_calls": len(batches(pending)),
        "conflicts": [dict(r) | {"label": field_label(r["field"])} for r in conn.execute(
            """SELECT c.id, c.field, c.old_value, c.new_value, e.title, e.id AS experience_id
                 FROM experience_conflicts c JOIN experiences e ON e.id = c.experience_id
                WHERE c.status = 'open' ORDER BY c.id"""
        )],
    }


def field_label(key: str) -> str:
    return FIELDS.get(key, key).split(" (")[0]


def resolve_conflict(conn: sqlite3.Connection, conflict_id: int, use_new: bool) -> int:
    row = conn.execute("SELECT * FROM experience_conflicts WHERE id = ?", (conflict_id,)).fetchone()
    if row is None:
        raise KeyError(conflict_id)
    if use_new and row["field"] in CARD_FIELDS:
        conn.execute(f"UPDATE experiences SET {row['field']} = ? WHERE id = ?", (row["new_value"], row["experience_id"]))
        _rebuild_card(conn, row["experience_id"])
    conn.execute("UPDATE experience_conflicts SET status = ? WHERE id = ?",
                 ("replaced" if use_new else "kept", conflict_id))
    conn.commit()
    return row["experience_id"]


def experience_detail(conn: sqlite3.Connection, exp_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM experiences WHERE id = ?", (exp_id,)).fetchone()
    if row is None:
        return None
    e = dict(row)
    e["tags"] = json.loads(e["tags_json"] or "[]")
    e["missing"] = json.loads(e["missing_json"] or "[]")
    e["fields"] = [(field_label(k), e[k]) for k in CARD_FIELDS if k != "title"]
    if e.get("extra"):
        e["fields"].append(("보충", e["extra"]))
    e["sources"] = [dict(r) for r in conn.execute(
        """SELECT DISTINCT c.id, c.text_clean, c.page, f.id AS file_id, f.path
             FROM experience_sources s JOIN chunks c ON c.text_hash = s.text_hash
             JOIN source_files f ON f.id = c.file_id
            WHERE s.experience_id = ? AND f.dup_of_id IS NULL ORDER BY f.path, c.para_idx""",
        (exp_id,),
    )]
    for s in e["sources"]:
        s["file"] = Path(s["path"]).name
    e["conflicts"] = [dict(r) | {"label": field_label(r["field"])} for r in conn.execute(
        "SELECT * FROM experience_conflicts WHERE experience_id = ? AND status = 'open'", (exp_id,)
    )]
    return e
