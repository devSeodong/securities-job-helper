"""자료 읽기 흐름: 폴더 스캔 → 추출 → 정리 → 가리기 → chunks 저장.

AI 를 부르지 않는 단계만 여기서 한다. 기본 정보 추출·경험 카드는 다음 단계.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.services.ingest.extract import ExtractError, NeedsOcr, extract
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
    conn.execute("DELETE FROM chunks WHERE file_id = ?", (file_id,))
    try:
        blocks = extract(Path(row["path"]), row["kind"])
    except NeedsOcr:
        status = "ocr_check"
    except ExtractError:
        status = "error"
    else:
        paras = blocks_to_paras(blocks, from_pdf=row["kind"] == "pdf")
        # 가리기 전에 원문에서 기본 정보를 뽑는다. 원래 값은 profile_fields 에만 남는다.
        fields = extract_fields([(p.idx, p.text) for p in paras])
        names = sorted(
            set(profile_store.known_names(conn)) | {f.value for f in fields if f.key in profile_store.NAME_KEYS},
            key=len, reverse=True,
        )
        chunk_ids: dict[int, int] = {}
        for p in paras:
            text, masked = mask_text(p.text, names)
            cur = conn.execute(
                "INSERT INTO chunks(file_id, page, para_idx, text_clean, tokens, is_table, masked) VALUES (?,?,?,?,?,?,?)",
                (file_id, p.page, p.idx, text, estimate_tokens(text), int(p.is_table), int(masked)),
            )
            chunk_ids[p.idx] = cur.lastrowid
        profile_store.save_fields(conn, fields, chunk_ids)
        status = "read"
    conn.execute(
        "UPDATE source_files SET status = ?, read_at = ? WHERE id = ?",
        (status, datetime.now().isoformat(timespec="seconds"), file_id),
    )
    conn.commit()
    return status


def read_folder(conn: sqlite3.Connection, root: Path) -> ReadSummary:
    summary = ReadSummary(scan=scan_folder(conn, root))
    pending = [r[0] for r in conn.execute(
        "SELECT id FROM source_files WHERE status = 'new' AND dup_of_id IS NULL ORDER BY id"
    )]
    for file_id in pending:
        status = read_file(conn, file_id)
        if status == "read":
            summary.read += 1
        elif status == "ocr_check":
            summary.ocr_check += 1
        else:
            summary.errors += 1
    profile_store.refresh_statuses(conn)
    profile_store.mask_names_everywhere(conn, profile_store.known_names(conn))
    return summary


def materials_overview(conn: sqlite3.Connection) -> dict:
    files = [dict(r) for r in conn.execute(
        """SELECT f.id, f.path, f.kind, f.status, f.dup_of_id,
                  COUNT(c.id) AS chunk_count, COALESCE(SUM(c.tokens), 0) AS tokens,
                  COALESCE(SUM(c.masked), 0) AS masked
           FROM source_files f LEFT JOIN chunks c ON c.file_id = f.id
           GROUP BY f.id ORDER BY f.path"""
    )]
    for f in files:
        f["name"] = Path(f["path"]).name
    return {
        "files": files,
        "total": len(files),
        "read": sum(f["status"] == "read" and f["dup_of_id"] is None for f in files),
        "duplicates": sum(f["dup_of_id"] is not None for f in files),
        "ocr_check": sum(f["status"] == "ocr_check" for f in files),
        "errors": sum(f["status"] == "error" for f in files),
        "tokens": sum(f["tokens"] for f in files),
        "masked": sum(f["masked"] for f in files),
    }
