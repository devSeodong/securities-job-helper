"""자료 읽기 흐름: 폴더 스캔 → 추출 → 정리 → 가리기 → chunks 저장.

AI 를 부르지 않는 단계만 여기서 한다. 기본 정보 추출·경험 카드는 다음 단계.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.db.settings import get_setting, set_setting
from app.services.ingest import ocr as ocr_mod
from app.services.ingest.extract import ExtractError, NeedsOcr, NoText, extract
from app.services.ingest.scan import ScanResult, scan_folder
from app.services.profile import store as profile_store
from app.services.profile.extract import extract_fields
from app.services.refine.clean import blocks_to_paras, estimate_tokens
from app.services.refine.mask import mask_text


@dataclass
class ReadSummary:
    scan: ScanResult
    read: int = 0
    ocr_check: int = 0
    errors: int = 0


def read_file(conn: sqlite3.Connection, file_id: int) -> str:
    row = conn.execute("SELECT path, kind FROM source_files WHERE id = ?", (file_id,)).fetchone()
    profile_store.delete_for_file(conn, file_id)
    # 동생이 직접 빼거나 다시 넣은 문단은 다시 읽어도 그대로 둔다 (문단 내용 해시로 기억)
    user_choice = {
        r["text_hash"]: ("user" if r["excluded"] == "user" else None)
        for r in conn.execute(
            "SELECT text_hash, excluded FROM chunks WHERE file_id = ? AND (excluded = 'user' OR user_included = 1)",
            (file_id,),
        )
    }
    conn.execute("DELETE FROM chunks WHERE file_id = ?", (file_id,))
    engine, reason = ocr_mod.get_engine()
    set_setting(conn, "ocr.unavailable", reason)
    try:
        blocks = extract(Path(row["path"]), row["kind"], ocr=ocr_mod.CachedOcr(engine, conn) if engine else None)
    except NeedsOcr:
        status = "ocr_check"
    except NoText:
        # 읽기는 끝났지만 글자가 없음. 상태는 read, 방식 ocr_empty 로 「메모해 주세요」를 띄운다.
        status = "read"
        conn.execute("UPDATE source_files SET extract_method = 'ocr_empty', raw_chars = 0, sent_chars = 0 WHERE id = ?", (file_id,))
    except ExtractError:
        status = "error"
    else:
        send_raw = conn.execute("SELECT send_raw FROM source_files WHERE id = ?", (file_id,)).fetchone()[0]
        paras = blocks_to_paras(blocks, from_pdf=row["kind"] == "pdf")
        # 텍스트 사본: 스크립트가 옮긴 원문 전체. 내 PC 에만 남고 AI 로 나가지 않는다.
        raw_text = "\n\n".join(p.text for p in paras)
        conn.execute(
            "INSERT INTO source_texts(file_id, text) VALUES (?, ?) "
            "ON CONFLICT(file_id) DO UPDATE SET text = excluded.text, created_at = datetime('now')",
            (file_id, raw_text),
        )
        # 가리기 전에 원문에서 기본 정보를 뽑는다. 원래 값은 profile_fields 에만 남는다.
        fields = extract_fields([(p.idx, p.text) for p in paras])
        names = sorted(
            set(profile_store.known_names(conn)) | {f.value for f in fields if f.key in profile_store.NAME_KEYS},
            key=len, reverse=True,
        )
        chunk_ids: dict[int, int] = {}
        for p in paras:
            text, masked = mask_text(p.text, names)
            excluded = None if send_raw else p.excluded
            user_included = 0
            if p.text_hash in user_choice:
                excluded = user_choice[p.text_hash]
                user_included = int(excluded is None)
            cur = conn.execute(
                "INSERT INTO chunks(file_id, page, para_idx, text_clean, tokens, is_table, masked, excluded,"
                " user_included, text_hash, ocr, ocr_low_conf) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (file_id, p.page, p.idx, text, estimate_tokens(text), int(p.is_table), int(masked), excluded,
                 user_included, p.text_hash, int(p.ocr), int(p.low_conf)),
            )
            chunk_ids[p.idx] = cur.lastrowid
        profile_store.save_fields(conn, fields, chunk_ids)
        used_ocr, used_text = any(b.ocr for b in blocks), any(not b.ocr and b.text.strip() for b in blocks)
        method = "text+ocr" if used_ocr and used_text else ("ocr" if used_ocr else "text")
        conn.execute(
            "UPDATE source_files SET raw_chars = ?, extract_method = ? WHERE id = ?",
            (sum(len(p.text) for p in paras), method, file_id),
        )
        update_sent_chars(conn, file_id)
        status = "ocr_check" if any(b.needs_ocr for b in blocks) else "read"
    conn.execute(
        "UPDATE source_files SET status = ?, read_at = ? WHERE id = ?",
        (status, datetime.now().isoformat(timespec="seconds"), file_id),
    )
    conn.commit()
    return status


# 폴더 읽기는 한 번에 하나만. 화면의 「다시 읽기」와 폴더 감시가 겹치지 않게 한다.
FOLDER_LOCK = threading.RLock()


PROGRESS = {"done": 0, "total": 0, "name": "", "started": 0.0}   # 화면의 「읽는 중 3/40」


def read_folder(conn: sqlite3.Connection, root: Path) -> ReadSummary:
    with FOLDER_LOCK:
        return _read_folder(conn, root)


def _read_folder(conn: sqlite3.Connection, root: Path) -> ReadSummary:
    summary = ReadSummary(scan=scan_folder(conn, root))
    pending = [r[0] for r in conn.execute(
        "SELECT id FROM source_files WHERE status = 'new' AND dup_of_id IS NULL ORDER BY id"
    )]
    import time
    PROGRESS.update(done=0, total=len(pending), name="", started=time.time())
    for file_id in pending:
        row = conn.execute("SELECT path FROM source_files WHERE id = ?", (file_id,)).fetchone()
        PROGRESS["name"] = Path(row[0]).name if row else ""
        status = read_file(conn, file_id)
        PROGRESS["done"] += 1
        if status == "read":
            summary.read += 1
        elif status == "ocr_check":
            summary.ocr_check += 1
        else:
            summary.errors += 1
    exclude_ocr_copies(conn)
    profile_store.refresh_statuses(conn)
    profile_store.mask_names_everywhere(conn, profile_store.known_names(conn))
    set_setting(conn, "materials.unsupported", summary.scan.unsupported)
    set_setting(conn, "materials.last_scan", {
        "at": datetime.now().isoformat(timespec="seconds"),
        "added": len(summary.scan.added), "changed": len(summary.scan.changed),
        "removed": summary.scan.removed, "read": summary.read,
    })
    return summary


COPY_MIN = 0.5   # 글자 인식 문단의 두 글자 조각 중 이만큼이 다른 파일 한 곳에 있으면 같은 내용으로 본다


def _bigrams(text: str) -> set[str]:
    t = re.sub(r"[^0-9A-Za-z가-힣]", "", text).lower()
    return {t[i:i + 2] for i in range(len(t) - 1)}


def exclude_ocr_copies(conn: sqlite3.Connection) -> int:
    """「경력기술서 미리보기.png」처럼 글자로 읽은 다른 파일을 찍은 사진은, 글자 인식이 깨져 있어 경험 정리를 흐린다.
    사진에서 읽은 글이 다른 파일(글자로 읽은 것) 하나와 거의 같으면 그 문단들은 보내지 않는다(excluded='copy').
    동생이 「보내기」를 누른 문단은 그대로 둔다. 원문 사본은 지우지 않는다."""
    texts = {r[0]: (r[1], r[2]) for r in conn.execute(
        "SELECT t.file_id, t.text, f.extract_method FROM source_texts t JOIN source_files f ON f.id = t.file_id "
        "WHERE f.dup_of_id IS NULL")}
    plain = {fid: _bigrams(t) for fid, (t, m) in texts.items() if m == "text"}
    n = 0
    for fid, (text, method) in texts.items():
        if method not in ("ocr", "text+ocr"):
            continue
        grams = _bigrams(text)
        if len(grams) < 30:
            continue
        best = max((len(grams & g) / len(grams) for o, g in plain.items() if o != fid), default=0.0)
        if best >= COPY_MIN:
            n += conn.execute("UPDATE chunks SET excluded = 'copy' WHERE file_id = ? AND ocr = 1 "
                              "AND excluded IS NULL AND user_included = 0", (fid,)).rowcount
            update_sent_chars(conn, fid)
    conn.commit()
    return n


def has_changes(summary: ReadSummary) -> bool:
    s = summary.scan
    return bool(s.added or s.changed or s.removed)


def update_sent_chars(conn: sqlite3.Connection, file_id: int) -> None:
    conn.execute(
        "UPDATE source_files SET sent_chars = (SELECT COALESCE(SUM(LENGTH(text_clean)), 0) FROM chunks "
        "WHERE file_id = ? AND excluded IS NULL) WHERE id = ?",
        (file_id, file_id),
    )


def set_chunk_excluded(conn: sqlite3.Connection, chunk_id: int, exclude: bool) -> int:
    """동생이 문단을 직접 빼거나 다시 넣는다. 파일 id 를 돌려준다."""
    row = conn.execute("SELECT file_id FROM chunks WHERE id = ?", (chunk_id,)).fetchone()
    if row is None:
        raise KeyError(chunk_id)
    if exclude:
        conn.execute("UPDATE chunks SET excluded = 'user', user_included = 0 WHERE id = ?", (chunk_id,))
    else:
        conn.execute("UPDATE chunks SET excluded = NULL, user_included = 1 WHERE id = ?", (chunk_id,))
    update_sent_chars(conn, row[0])
    conn.commit()
    return row[0]


def set_send_raw(conn: sqlite3.Connection, file_id: int, on: bool) -> None:
    """파일 전체를 정제 없이 보내는 스위치. 켜면 모든 문단을 보낸다(동생이 직접 뺀 문단 제외)."""
    conn.execute("UPDATE source_files SET send_raw = ? WHERE id = ?", (int(on), file_id))
    if on:
        conn.execute("UPDATE chunks SET excluded = NULL WHERE file_id = ? AND excluded != 'user'", (file_id,))
    else:
        conn.execute("UPDATE source_files SET status = 'new' WHERE id = ?", (file_id,))
    conn.commit()
    if not on:
        read_file(conn, file_id)
    update_sent_chars(conn, file_id)
    conn.commit()


def set_file_skip(conn: sqlite3.Connection, file_id: int, skip: bool) -> int:
    """파일을 통째로 빼거나 다시 넣는다. 원본 파일은 그대로 두고, 빼면 AI 에 안 보내고
    이 파일에서만 나온 경험 카드는 숨긴다. 숨긴 경험 수를 돌려준다."""
    from app.services.ledger.update import refresh_status
    before = conn.execute("SELECT COUNT(*) FROM experiences WHERE status = 'removed'").fetchone()[0]
    conn.execute("UPDATE source_files SET skip = ? WHERE id = ?", (int(skip), file_id))
    conn.commit()
    refresh_status(conn)
    after = conn.execute("SELECT COUNT(*) FROM experiences WHERE status = 'removed'").fetchone()[0]
    return abs(after - before)


def file_detail(conn: sqlite3.Connection, file_id: int) -> dict | None:
    f = conn.execute("SELECT * FROM source_files WHERE id = ?", (file_id,)).fetchone()
    if f is None:
        return None
    text = conn.execute("SELECT text FROM source_texts WHERE file_id = ?", (file_id,)).fetchone()
    chunks = [dict(r) for r in conn.execute(
        "SELECT c.id, c.page, c.para_idx, c.text_clean, c.excluded, c.masked, c.tokens, c.ocr, c.ocr_low_conf,"
        " v.verdict, v.reason, v.experience_id, e.title AS experience_title"
        " FROM chunks c LEFT JOIN para_verdicts v ON v.text_hash = c.text_hash"
        " LEFT JOIN experiences e ON e.id = v.experience_id"
        " WHERE c.file_id = ? ORDER BY c.para_idx",
        (file_id,),
    )]
    sent = [c for c in chunks if c["excluded"] is None]
    return {
        "file": dict(f) | {"name": Path(f["path"]).name},
        "text_copy": text[0] if text else "",
        "chunks": chunks,
        "sent_count": len(sent),
        "excluded_count": len(chunks) - len(sent),
        "kept_ratio": round(100 * f["sent_chars"] / f["raw_chars"]) if f["raw_chars"] else 0,
        "warnings": exclusion_warnings(chunks),
        "low_conf": sum(c["ocr_low_conf"] for c in chunks),
        "ocr_reason": get_setting(conn, "ocr.unavailable"),
    }


# 뺀 문단인데 경험일 수 있는 신호: 1인칭, 과거형 서술, 숫자+단위
EXPERIENCE_HINT_RE = re.compile(r"저는|제가|저의|했습니다|하였습니다|\d+\s*(?:명|개|건|%|회|시간|원|배)")


def exclusion_warnings(chunks: list[dict]) -> list[dict]:
    """안내문·반복으로 표시한 문단 중 경험일 수 있는데 AI 가 아직 판정하지 않은 것. 동생이 직접 뺀 문단은 경고하지 않는다."""
    return [c for c in chunks if c["excluded"] in ("boilerplate", "duplicate") and EXPERIENCE_HINT_RE.search(c["text_clean"])
            and c.get("verdict") in (None, "unclassified")]


def materials_overview(conn: sqlite3.Connection) -> dict:
    files = [dict(r) for r in conn.execute(
        """SELECT f.id, f.path, f.kind, f.status, f.dup_of_id, f.skip,
                  f.raw_chars, f.sent_chars,
                  COUNT(c.id) AS chunk_count,
                  COALESCE(SUM(CASE WHEN c.excluded IS NULL THEN c.tokens END), 0) AS tokens,
                  COALESCE(SUM(c.tokens), 0) AS all_tokens,
                  COALESCE(SUM(c.excluded IS NOT NULL), 0) AS excluded_count,
                  COALESCE(SUM(c.masked), 0) AS masked,
                  COALESCE(SUM(CASE WHEN c.excluded IS NULL THEN c.ocr_low_conf END), 0) AS low_conf,
                  f.extract_method
           FROM source_files f LEFT JOIN chunks c ON c.file_id = f.id
           GROUP BY f.id ORDER BY f.skip, f.path"""
    )]
    for f in files:
        f["name"] = Path(f["path"]).name
    return {
        "files": files,
        "total": len(files),
        "read": sum(f["status"] == "read" and f["dup_of_id"] is None for f in files),
        "skipped": sum(f["skip"] for f in files),
        "duplicates": sum(f["dup_of_id"] is not None for f in files),
        "ocr_check": sum(f["status"] == "ocr_check" for f in files),
        "no_text": sum(f["extract_method"] == "ocr_empty" for f in files),
        "ocr_read": sum(f["extract_method"] in ("ocr", "text+ocr") and f["status"] == "read" for f in files),
        "ocr_reason": get_setting(conn, "ocr.unavailable"),
        "errors": sum(f["status"] == "error" for f in files),
        "tokens": sum(f["tokens"] for f in files),
        "all_tokens": sum(f["all_tokens"] for f in files),
        "paras": sum(f["chunk_count"] for f in files),
        "boilerplate": conn.execute("SELECT COUNT(*) FROM chunks WHERE excluded = 'boilerplate'").fetchone()[0],
        "repeated": conn.execute("SELECT COUNT(*) FROM chunks WHERE excluded = 'duplicate'").fetchone()[0],
        "last_scan": get_setting(conn, "materials.last_scan"),
        "masked": sum(f["masked"] for f in files),
        "excluded": sum(f["excluded_count"] for f in files),
        "unsupported": get_setting(conn, "materials.unsupported", []),
    }


def warning_files(conn: sqlite3.Connection) -> list[dict]:
    """안내문·반복으로 표시한 문단 중 경험일 수 있는데 AI 가 아직 안 본 것이 있는 파일.
    이런 문단도 경험 장부가 「(안내문으로 분류됨)」을 붙여 AI 에 보내므로, 판정이 난 문단은 다시 묻지 않는다."""
    out: dict[int, dict] = {}
    for r in conn.execute(
        "SELECT c.file_id, c.text_clean, f.path FROM chunks c JOIN source_files f ON f.id = c.file_id "
        "LEFT JOIN para_verdicts v ON v.text_hash = c.text_hash "
        "WHERE c.excluded IN ('boilerplate', 'duplicate') AND f.dup_of_id IS NULL AND f.skip = 0 "
        "AND (v.text_hash IS NULL OR v.verdict = 'unclassified')"
    ):
        if EXPERIENCE_HINT_RE.search(r["text_clean"]):
            item = out.setdefault(r["file_id"], {"id": r["file_id"], "name": Path(r["path"]).name, "count": 0})
            item["count"] += 1
    return list(out.values())
