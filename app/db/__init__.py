"""SQLite 연결과 마이그레이션.

- 파일 하나(app.db), WAL 모드, 외래 키 켬.
- 마이그레이션은 app/db/migrations/NNN_*.sql 을 번호 순서로 적용하고 PRAGMA user_version 에 마지막 번호를 기록한다.
- 적용 전에 기존 DB를 backups/ 에 복사한다(업데이트 실패 시 되돌리기용).
"""

from __future__ import annotations

import re
import shutil
import sqlite3
import threading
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


MIGRATION_KEEP = 3


def migrate(conn: sqlite3.Connection, paths: Paths | None = None) -> int:
    """대기 중인 마이그레이션을 적용하고 현재 스키마 버전을 돌려준다."""
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    pending = [(n, p) for n, p in list_migrations() if n > current]
    if not pending:
        return current

    if current > 0 and paths is not None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        auto = paths.backups_dir / "자동"   # 직접 만든 백업(백업_*.zip)과 섞이지 않게
        auto.mkdir(parents=True, exist_ok=True)
        backup = auto / f"app-v{current}-{stamp}.db"
        conn.execute("PRAGMA wal_checkpoint(FULL)")
        shutil.copy2(paths.db_path, backup)
        # 앱을 새 버전으로 켤 때마다 DB 사본이 하나씩 쌓여서(30MB 안팎) 최근 MIGRATION_KEEP 개만 남긴다
        olds = sorted(auto.glob("app-v*.db"), key=lambda f: f.stem.split("-", 2)[-1])   # 이름 끝 날짜·시각 순
        for f in olds[:-MIGRATION_KEEP]:
            f.unlink(missing_ok=True)

    for number, path in pending:
        sql = path.read_text(encoding="utf-8")
        conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version={number};\nCOMMIT;")
        current = number
    return current


class ThreadDB:
    """화면 요청이 같이 쓰는 DB. 스레드마다 연결을 따로 연다.

    연결 하나를 여러 요청 스레드가 동시에 쓰면 「bad parameter or other API misuse」·잠김이 난다.
    WAL 이라 연결이 여러 개여도 읽기·쓰기가 겹칠 수 있다. 쓰는 쪽은 끝나면 commit 해야 한다(안 하면 잠금을 쥔다)."""

    def __init__(self, db_path: Path, first: sqlite3.Connection | None = None):
        self._path = db_path
        self._local = threading.local()
        self._all: list[sqlite3.Connection] = []
        self._lock = threading.Lock()
        if first is not None:
            self._local.conn = first
            self._all.append(first)

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = connect(self._path)
            self._local.conn = c
            with self._lock:
                self._all.append(c)
        return c

    def __getattr__(self, name):
        return getattr(self.conn(), name)

    def __enter__(self):
        return self.conn().__enter__()

    def __exit__(self, *exc):
        return self.conn().__exit__(*exc)

    def open_transactions(self) -> int:
        """처음 연결(켤 때·테스트 코드가 쓰는 것)을 뺀 요청 스레드 연결 중 commit 안 한 것."""
        with self._lock:
            return sum(c.in_transaction for c in self._all[1:])

    def close(self) -> None:
        with self._lock:
            for c in self._all:
                try:
                    c.close()
                except sqlite3.Error:
                    pass
            self._all.clear()


def open_db(paths: Paths) -> sqlite3.Connection:
    paths.ensure()
    conn = connect(paths.db_path)
    migrate(conn, paths)
    from app.services.profile import custom   # 지원서에서 더한 이력서 칸을 표준표에 붙인다
    custom.apply(conn)
    return conn
