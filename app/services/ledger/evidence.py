"""값의 출처 기록과 조회. 호출자는 값 저장과 같은 트랜잭션에서 기록한다.

located는 인용 위치를 확인했다는 뜻이며 사실의 진위나 사람의 승인이 아니다.
줄 전체의 출처·문단 유사도·카드 연결은 이 모듈의 입력으로 사용하지 않는다.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

TARGETS = {"item": ("resume_items", "item_id"), "experience": ("experiences", "experience_id")}
LABELS = {"unverified": "미확인", "partial": "일부만 근거 있음", "located": "원문 위치 연결", "confirmed": "직접 확인"}
RANK = {"unverified": 0, "partial": 1, "located": 2, "confirmed": 3}
# 경험 이야기 칸은 줄을 바꿔 덧붙이고(update._append·질문 답), 줄 합치기는 「 / 」로 잇는다.
# 기록한 값이 지금 값의 한 조각과 같으면 그 조각만 근거가 있는 것이다.
_PIECES = re.compile(r"\n| / ")
SOURCES = {"document": "자료", "manual": "직접 수정", "answer": "질문에 답함", "application": "지원서에서 반영"}


STORY_NAMES = {"title": "경험 이름", "period": "기간", "situation": "상황", "role": "역할", "action": "한 일",
               "result": "결과", "metrics": "숫자", "extra": "보충"}


def field_names(kind: str) -> dict:
    """화면에 보일 칸 이름. 이력서 줄은 칸 이름이 이미 한국어다."""
    return STORY_NAMES if kind == "experience" else {}


def values(conn, kind: str, target: int) -> dict:
    table, _ = TARGETS[kind]
    row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (target,)).fetchone()
    if row is None:
        raise KeyError(target)
    if kind == "item":
        return json.loads(row["data_json"] or "{}")
    from app.services.ledger.prompt import FIELDS
    return {key: row[key] or "" for key in (*FIELDS, "extra")}


def _record(conn, kind, target, field, value, source, source_ref="", text_hash="", start=-1, end=-1):
    _, column = TARGETS[kind]
    conn.execute(
        f"INSERT OR IGNORE INTO value_evidence({column}, field, value, source, source_ref, text_hash, start, end, status, origin) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (target, field, value, source, str(source_ref), text_hash, start, end,
         "located" if source == "document" else "confirmed", f"{kind}:{target}:{field}"))


def capture(conn, kind: str, target: int, fields: dict, citations: dict, blocks: list[dict]) -> None:
    """이번 입력에 속한 문단의 정확한 인용만 받는다. 실패하면 근거 없는 값으로 남는다.

    AI의 칸별 인용은 다른 값과 충돌해 채택되지 않아도 기록한다(조회에서 이력으로 분리).
    같은 인용이 덩어리 안 여러 문단에 있으면 위치가 모호하므로 받지 않는다.
    """
    current = values(conn, kind, target)
    by_b = {b["b"]: b for b in blocks}
    for field, refs in citations.items() if isinstance(citations, dict) else []:
        if field not in current or not (value := str(fields.get(field) or "").strip()) or not isinstance(refs, list):
            continue
        for ref in refs:
            if not isinstance(ref, dict) or not isinstance(ref.get("quote"), str):
                continue
            quote = ref["quote"].strip()
            block = by_b.get(ref.get("b")) if isinstance(ref.get("b"), str) else None
            if not quote or not block:
                continue
            hits = [(p, p["text"].find(quote)) for p in block["paras"] if p["text"].count(quote) == 1]
            if len(hits) != 1 or sum(p["text"].count(quote) for p in block["paras"]) != 1:
                continue
            para, start = hits[0]
            # 해시만 믿고 원문을 저장하지 않는다. 실제 마스킹 문단과 일치해야 한다.
            if not conn.execute("SELECT 1 FROM chunks WHERE text_hash=? AND text_clean=?",
                                (para["hash"], para["text"])).fetchone():
                continue
            _record(conn, kind, target, field, value, "document", text_hash=para["hash"], start=start, end=start + len(quote))


def changed(conn, kind: str, target: int, before: dict, after: dict, source="manual", source_ref="") -> None:
    """실제로 사용자가 바꾼 칸만 확인. 지운 값은 과거 기록으로 남긴다."""
    if source not in {"manual", "answer", "application"}:
        raise ValueError(source)
    for field, value in after.items():
        if value and value != before.get(field):
            _record(conn, kind, target, field, str(value), source, source_ref)


def transfer(conn, kind: str, keep: int, drop: int, columns: dict | None = None) -> None:
    """동일성 검사/사용자 병합 뒤 호출. 원래 값과 출처는 바꾸지 않는다."""
    _, column = TARGETS[kind]
    for row in conn.execute(f"SELECT * FROM value_evidence WHERE {column}=?", (drop,)).fetchall():
        field = columns.get(row["field"]) if columns is not None else row["field"]
        if not field:
            continue  # 대응 없는 칸은 숨긴 원본의 근거에서 확인한다
        conn.execute(
            f"INSERT OR IGNORE INTO value_evidence({column}, field, value, source, source_ref, text_hash, start, end, status, origin, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (keep, field, *(row[k] for k in ("value", "source", "source_ref", "text_hash", "start", "end", "status", "origin", "created_at"))))


def view(conn, kind: str, target: int) -> dict:
    """한 줄·카드의 값마다 근거. 지금 값과 일치하는 근거만 현재 상태로, 다른 값은 이력으로."""
    return view_record(conn, kind, values(conn, kind, target), [target])


def view_record(conn, kind: str, current: dict, targets: list[int]) -> dict:
    """화면의 한 줄이 여러 장부 줄을 품을 때(앱이 옮긴 줄 + AI 줄): 보이는 값(current)과 모든 줄의 근거를 맞춘다."""
    _, column = TARGETS[kind]
    out = {k: {"value": v, "status": "unverified", "evidence": [], "history": []} for k, v in current.items()}
    marks = ",".join("?" * len(targets))
    for row in conn.execute(f"SELECT * FROM value_evidence WHERE {column} IN ({marks}) ORDER BY id", tuple(targets)):
        entry = dict(row)
        entry["locations"] = []
        if row["text_hash"]:
            for loc in conn.execute("SELECT c.text_clean, c.page, c.para_idx, f.path FROM chunks c "
                                    "JOIN source_files f ON f.id=c.file_id WHERE c.text_hash=? ORDER BY f.path,c.para_idx",
                                    (row["text_hash"],)):
                entry["locations"].append({"file": Path(loc["path"]).name, "page": loc["page"],
                                           "paragraph": loc["para_idx"], "quote": loc["text_clean"][row["start"]:row["end"]]})
        cell = out.setdefault(row["field"], {"value": "", "status": "unverified", "evidence": [], "history": []})
        part = _part_of(row["value"], cell["value"])
        cell["evidence" if part else "history"].append(entry)
        # 자료 근거는 지금 그 문단을 찾을 수 있을 때만 센다
        status = row["status"] if row["source"] != "document" or entry["locations"] else "unverified"
        if part == "partial" and status != "unverified":
            status = "partial"
        if part and RANK[status] > RANK[cell["status"]]:
            cell["status"] = status
    return out


def counts(fields: dict) -> dict:
    """값이 있는 칸을 상태별로 센다."""
    out = dict.fromkeys(RANK, 0)
    for cell in fields.values():
        if cell["value"]:
            out[cell["status"]] += 1
    return out


def _part_of(value: str, current: str) -> str:
    """기록한 값이 지금 값 전체(whole)·한 조각(partial)·아님("")."""
    value, current = value.strip(), (current or "").strip()
    if not value or not current:
        return ""
    if value == current:
        return "whole"
    return "partial" if value in {p.strip() for p in _PIECES.split(current)} else ""
