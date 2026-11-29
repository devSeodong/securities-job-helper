"""SQLite 연결과 마이그레이션.

- 파일 하나(app.db), WAL 모드, 외래 키 켬.
- 마이그레이션은 app/db/migrations/NNN_*.sql 을 번호 순서로 적용하고 PRAGMA user_version 에 마지막 번호를 기록한다.
- 적용 전에 기존 DB를 backups/ 에 복사한다(업데이트 실패 시 되돌리기용).
"""

from __future__ import annotations

import re
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from app.config import Paths, resource_dir

MIGRATION_RE = re.compile(r"^(\d{3})_.+\.sql$")


def migrations_dir() -> Path:
    return resource_dir() / "db" / "migrations"


def list_migrations(directory: Path | None = None) -> list[tuple[int, Path]]:
    directory = directory or migrations_dir()
    found = []
    for p in directory.iterdir():
        m = MIGRATION_RE.match(p.name)
        if m:
            found.append((int(m.group(1)), p))
    found.sort()
    return found


def connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def migrate(conn: sqlite3.Connection, paths: Paths | None = None) -> int:
    """대기 중인 마이그레이션을 적용하고 현재 스키마 버전을 돌려준다."""
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    pending = [(n, p) for n, p in list_migrations() if n > current]
    if not pending:
        return current

    if current > 0 and paths is not None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = paths.backups_dir / f"app-v{current}-{stamp}.db"
        conn.execute("PRAGMA wal_checkpoint(FULL)")
        shutil.copy2(paths.db_path, backup)

    for number, path in pending:
        sql = path.read_text(encoding="utf-8")
        conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version={number};\nCOMMIT;")
        current = number
    return current


def open_db(paths: Paths) -> sqlite3.Connection:
    paths.ensure()
    conn = connect(paths.db_path)
    migrate(conn, paths)
    return conn
