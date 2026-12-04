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
from app.services.llm.providers import LLMError, LLMTimeout, Provider
from app.services.ledger import items as ledger_items
from app.services.ledger.prompt import FIELDS, STORY_VERSION, VERSION, build_resume_prompt, build_story_prompt
from app.services.profile import store as profile_store
from app.services.refine.mask import mask_text

# 한 번에 보내는 문단 분량(장부 요약 제외). 자료 120여 개(약 55만 토큰)면 2,500 으로는 200번 넘게 불러야 해서
# 한 달 한도(기본 300번)를 장부 한 번에 다 쓴다. 12,000 이면 50번 안팎.
BATCH_TOKENS = 12000
MAX_TRIES = 2         # 답에서 빠진 문단을 다시 보내는 횟수
# 한 번 부를 때 기다리는 시간. 장부 AI 는 줄·설명 칸·이야기를 원문으로 길게 쓰므로 다른 일(5분)보다 길게 둔다.
# 그래도 답이 안 오면 보내는 양을 반으로 줄여 남은 문단부터 다시 보낸다(MIN_BATCH 까지). 읽은 데까지는 이미 저장돼 있다.
CALL_TIMEOUT = 12 * 60
MIN_BATCH = 1500
CARD_FIELDS = list(FIELDS)
# 화면 위 진행 막대용. 「AI 몇 번째 / 전체」와 시작 시각(남은 시간 어림)
PROGRESS = {"running": False, "done": 0, "total": 0, "started": 0.0, "call_started": 0.0}   # call_started: 지금 AI 답을 기다리기 시작한 때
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
    shrunk: int = 0        # 답이 늦어 줄인 한 번 분량(토큰). 0 이면 안 줄임
    no_ai: bool = False    # 연결된 AI 가 없어서 못 함(설정으로 안내). 아니면 중간에 멈춘 것
    touched: set[int] = field(default_factory=set)
    files: set[str] = field(default_factory=set)
    new_ids: set[int] = field(default_factory=set)


def pending_paragraphs(conn: sqlite3.Connection) -> list[dict]:
    """아직 읽을 문단: 이력서 정리(첫 번째 읽기)가 안 된 문단 + 경험 정리(두 번째 읽기)가 안 된 이력 문단. 같은 내용은 한 번만.
    각 문단의 stage 가 "rows" 면 첫 번째, "story" 면 두 번째 읽기 차례다."""
    return _pending(conn, "rows") + _pending(conn, "story")


def _pending(conn: sqlite3.Connection, stage: str) -> list[dict]:
    names = profile_store.known_names(conn)
    if stage == "rows":
        cond = "(v.text_hash IS NULL OR (v.verdict = 'unclassified' AND v.tries < ?))"
    else:   # 이력서 정리에서 이력으로 본 문단 중 경험 정리를 아직 안 한 것(빠지면 0, -1 … 로 센다)
        cond = "(v.verdict = 'evidence' AND v.story_done <= 0 AND v.story_done > -?)"
    rows = conn.execute(
        f"""SELECT c.text_hash, c.text_clean, c.page, c.excluded, f.path, c.tokens
             FROM chunks c JOIN source_files f ON f.id = c.file_id
             LEFT JOIN para_verdicts v ON v.text_hash = c.text_hash
            WHERE f.dup_of_id IS NULL AND f.skip = 0
              AND (c.excluded IS NULL OR c.excluded NOT IN ('user', 'copy'))  -- copy: 다른 파일을 찍은 사진
              AND {cond}
            ORDER BY f.path, c.para_idx""",
        (MAX_TRIES,),
    ).fetchall()
    seen: set[str] = set()
    out = []
    for r in rows:
        if r["text_hash"] in seen or not r["text_clean"].strip():
            continue
        seen.add(r["text_hash"])
        file_name, _ = mask_text(_file_label(r["path"]), names)  # 파일 이름에 든 이름도 가린다
        out.append({"hash": r["text_hash"], "text": r["text_clean"], "page": r["page"], "stage": stage,
                    "excluded": r["excluded"], "file": file_name, "tokens": r["tokens"]})
    return out


def _file_label(path: str) -> str:
    """문단 옆에 적는 자료 이름. 메모에 단 첨부는 「날짜_제목.md 의 첨부 x.pdf」로 그 메모와 한 묶음임을 알린다."""
    from app.services.ingest.inbox import attached_to
    p = Path(path)
    memo = attached_to(p)
    return f"{memo} 의 첨부 {p.name}" if memo else p.name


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
        "AND i.source != 'hidden' ORDER BY i.main DESC, i.id LIMIT 1) AS section FROM experiences e "
        "WHERE e.status != 'removed' ORDER BY e.id"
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
        summary.no_ai = True
        return summary
    summary.provider = provider.name

    import time
    # 처음 어림: 이력서 정리할 문단은 경험 정리도 한 번 더 읽는다
    PROGRESS.update(running=True, done=0, started=time.time(),
                    total=2 * len(batches(_pending(conn, "rows"))) + len(batches(_pending(conn, "story"))))
    try:
        # 첫 번째 읽기(이력서 정리)를 다 끝낸 뒤 두 번째 읽기(경험 정리). 경험 정리는 이력서 줄 목록을 보고 같은 일인 줄을 묶는다
        _longer_wait(provider)
        limit = BATCH_TOKENS
        for stage, run in (("rows", _run_rows), ("story", _run_stories)):
            rounds = 0
            while rounds <= MAX_TRIES:
                todo = _pending(conn, stage)
                if not todo:
                    break
                todo_batches = batches(todo, limit)
                PROGRESS["total"] = max(PROGRESS["total"], PROGRESS["done"] + len(todo_batches))
                shrunk = False
                for batch in todo_batches:
                    if summary.batches >= max_batches:
                        break
                    summary.batches += 1
                    summary.files.update(p["file"] for p in batch)
                    PROGRESS["call_started"] = time.time()
                    try:
                        run(conn, provider, batch, summary)
                    except LLMTimeout as e:
                        # 답이 너무 길어 시간 안에 못 온 것: 양을 줄여 남은 문단부터 다시(같은 회차로 친다)
                        conn.commit()
                        if limit > MIN_BATCH and len(batch) > 1:
                            limit = max(MIN_BATCH, limit // 2)
                            summary.shrunk = limit
                            shrunk = True
                            break
                        return _stop(conn, summary, e)
                    except LLMError as e:
                        return _stop(conn, summary, e)
                    conn.commit()
                    PROGRESS["done"] += 1
                if not shrunk:
                    rounds += 1
    finally:
        PROGRESS["running"] = False

    summary.unclassified = conn.execute(
        "SELECT COUNT(*) FROM para_verdicts WHERE verdict = 'unclassified' AND tries >= ?", (MAX_TRIES,)
    ).fetchone()[0]
    _refresh_status(conn)
    _record_run(conn, summary)
    conn.commit()
    return summary


def _longer_wait(provider: Provider) -> None:
    for p in (provider, getattr(provider, "heavy", None)):
        if p is not None and hasattr(p, "timeout"):
            p.timeout = max(p.timeout or 0, CALL_TIMEOUT)


def _stop(conn: sqlite3.Connection, summary: LedgerSummary, e: LLMError) -> LedgerSummary:
    summary.error = str(e)
    conn.commit()
    _refresh_status(conn)
    _record_run(conn, summary)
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


def _run_rows(conn: sqlite3.Connection, provider: Provider, batch: list[dict], summary: LedgerSummary) -> None:
    """첫 번째 읽기: 이력서 정리. 문단 → 표준표 줄(설명 칸까지). 경험은 만들지 않는다."""
    paras = [dict(p, p=f"p{i}") for i, p in enumerate(batch, start=1)]
    by_ref = {p["p"]: p for p in paras}
    rows = ledger_items.summary_rows(conn, linked=True)
    known_items = {r["id"] for r in rows}
    data = complete_json(conn, provider, "ledger", VERSION, build_resume_prompt(paras, rows))
    if not isinstance(data, dict):
        data = {}

    new_refs: dict[str, int] = {}   # N1 → 줄 id
    for row in data.get("new") or []:
        if not isinstance(row, dict):
            continue
        ref = str(row.get("ref") or f"N{len(new_refs) + 1}").strip()
        section = _clean(row.get("section"))
        fields = row.get("fields") if isinstance(row.get("fields"), dict) else {}
        if section not in ledger_items.SECTIONS:
            section, fields = ledger_items.EXTRA, fields | {"경험명": next((str(v) for v in fields.values() if v), "")}
        if item_id := ledger_items.add(conn, section, fields):
            new_refs[ref] = item_id
            summary.items += 1

    def resolve(ref) -> int | None:
        """R5 → 5, N1 → 새 줄. 알 수 없는 번호면 -1(다시 보낸다). null 이면 None."""
        if ref is None or str(ref).strip().lower() in ("", "null", "none"):
            return None
        ref = str(ref).strip()
        if ref in new_refs:
            return new_refs[ref]
        if ref[:1].upper() == "R" and ref[1:].isdigit() and int(ref[1:]) in known_items:
            return int(ref[1:])
        return -1

    answered: set[str] = set()
    for item in data.get("paragraphs") or []:
        if not isinstance(item, dict) or item.get("p") not in by_ref or item["p"] in answered:
            continue
        target = resolve(item.get("to"))
        if target == -1:
            continue
        answered.add(item["p"])
        h = by_ref[item["p"]]["hash"]
        if target is None:
            _set_verdict(conn, h, "none", None, _clean(item.get("why")) or "이력 아님", provider.name)
            conn.execute("UPDATE para_verdicts SET story_done = 1 WHERE text_hash = ?", (h,))
        else:
            _set_verdict(conn, h, "evidence", None, None, provider.name, target)
            conn.execute("UPDATE para_verdicts SET story_done = 0 WHERE text_hash = ?", (h,))
            also = item.get("also") if isinstance(item.get("also"), list) else []
            for t in [target] + [resolve(x) for x in also]:
                if t and t != -1:
                    ledger_items.link(conn, t, h)
            summary.evidence += 1
        summary.classified += 1
    _retry_missing(conn, paras, answered, provider.name)

    for up in data.get("updates") or []:
        if not isinstance(up, dict):
            continue
        target = resolve(up.get("to"))
        fields = up.get("fields") if isinstance(up.get("fields"), dict) else {}
        if target and target != -1 and fields:
            ledger_items.fill(conn, target, fields)
            summary.items += 1
    ledger_items.dedupe(conn)          # 같은 칸 줄(자바가 여러 번 …)은 하나로


def _retry_missing(conn, paras: list[dict], answered: set[str], provider: str) -> None:
    """이력서 정리 답에서 빠진 문단 → 다시 보낼 대상."""
    for p in paras:
        if p["p"] not in answered:
            conn.execute(
                "INSERT INTO para_verdicts(text_hash, verdict, tries, provider) VALUES (?, 'unclassified', 1, ?) "
                "ON CONFLICT(text_hash) DO UPDATE SET tries = tries + 1, updated_at = datetime('now')",
                (p["hash"], provider),
            )


def _rows_of_para(conn, h: str) -> list[str]:
    return [f"R{r[0]}" for r in conn.execute(
        "SELECT s.item_id FROM item_sources s JOIN resume_items i ON i.id = s.item_id "
        "WHERE s.text_hash = ? AND i.source != 'hidden' ORDER BY s.item_id", (h,))]


def _run_stories(conn: sqlite3.Connection, provider: Provider, batch: list[dict], summary: LedgerSummary) -> None:
    """두 번째 읽기: 경험 정리. 같은 문단을 다시 읽고 이야기를 쓰며, 같은 일인 이력서 줄을 경험에 묶는다."""
    paras = [dict(p, p=f"p{i}", rows=_rows_of_para(conn, p["hash"])) for i, p in enumerate(batch, start=1)]
    by_ref = {p["p"]: p for p in paras}
    exps = experiences_for_prompt(conn)
    known_ids = {e["id"] for e in exps}
    rows = ledger_items.summary_rows(conn, linked=True)
    known_items = {r["id"] for r in rows}
    data = complete_json(conn, provider, "ledger_story", STORY_VERSION, build_story_prompt(exps, paras, rows))
    if not isinstance(data, dict):
        data = {}
    now = datetime.now().isoformat(timespec="seconds")

    def row_ids(v) -> list[int]:
        out = []
        for x in v if isinstance(v, list) else []:
            x = str(x).strip()
            if x[:1].upper() == "R" and x[1:].isdigit() and int(x[1:]) in known_items:
                out.append(int(x[1:]))
        return out

    new_refs: dict[str, int] = {}   # N1 → 경험 id
    for card in data.get("new") or []:
        if not isinstance(card, dict):
            continue
        story = card.get("story") if isinstance(card.get("story"), dict) else None
        if not story or not _clean(story.get("title")):
            continue
        ref = str(card.get("ref") or f"N{len(new_refs) + 1}").strip()
        linked = row_ids(card.get("rows"))
        main_sec = next((r["section"] for r in rows if linked and r["id"] == linked[0]), None)
        values = {k: _clean(story.get(k)) for k in CARD_FIELDS}
        exp_id = conn.execute(
            f"INSERT INTO experiences({', '.join(CARD_FIELDS)}, tags_json, missing_json, status, category, created_at, updated_at)"
            f" VALUES ({', '.join('?' * len(CARD_FIELDS))}, ?, ?, 'ok', ?, ?, ?)",
            (*values.values(), _json_list(story.get("tags")), _json_list(story.get("missing")),
             ledger_items.category_of(main_sec), now, now),
        ).lastrowid
        for i, rid in enumerate(linked):
            ledger_items.link_exp(conn, rid, exp_id, main=(i == 0))
        new_refs[ref] = exp_id
        summary.new_experiences += 1
        summary.touched.add(exp_id)
        summary.new_ids.add(exp_id)

    def resolve(ref) -> int | None:
        if ref is None or str(ref).strip().lower() in ("", "null", "none"):
            return None
        ref = str(ref).strip()
        if ref in new_refs:
            return new_refs[ref]
        if ref[:1].upper() == "E" and ref[1:].isdigit() and int(ref[1:]) in known_ids:
            return int(ref[1:])
        return -1

    answered: set[str] = set()
    for item in data.get("paragraphs") or []:
        if not isinstance(item, dict) or item.get("p") not in by_ref or item["p"] in answered:
            continue
        exp_id = resolve(item.get("to"))
        if exp_id == -1:
            continue
        answered.add(item["p"])
        h = by_ref[item["p"]]["hash"]
        conn.execute("UPDATE para_verdicts SET story_done = 1, experience_id = ? WHERE text_hash = ?", (exp_id, h))
        if exp_id:
            conn.execute("INSERT OR IGNORE INTO experience_sources(experience_id, text_hash) VALUES (?, ?)", (exp_id, h))
            summary.touched.add(exp_id)
    for p in paras:   # 답에서 빠진 문단은 다시 보낸다(MAX_TRIES 번까지)
        if p["p"] not in answered:
            conn.execute("UPDATE para_verdicts SET story_done = story_done - 1 WHERE text_hash = ?", (p["hash"],))

    for up in data.get("updates") or []:
        if not isinstance(up, dict):
            continue
        exp_id = resolve(up.get("to"))
        if not exp_id or exp_id == -1:
            continue
        for rid in row_ids(up.get("rows")):
            ledger_items.link_exp(conn, rid, exp_id)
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

    ledger_items.relink(conn)          # AI 가 안 묶었어도 근거 문단이 겹치는 경험이 분명하면 묶는다
    for exp_id in summary.touched:
        _rebuild_card(conn, exp_id)
    ledger_items.place_orphans(conn)   # 줄 없는 경험은 추가 경험으로(누락 0)
    ledger_items.sync_categories(conn)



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
