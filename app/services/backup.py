"""F-21 백업: 데이터 폴더(DB·결과·올린 양식·사진)를 zip 하나로. 취업 폴더(원본)는 건드리지 않는다.

DB 는 쓰는 중에도 깨지지 않게 SQLite backup API 로 떠서 넣는다. 최근 KEEP 개만 남긴다.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

KEEP = 10
FOLDERS = ("outputs", "forms", "profile")


def make(conn: sqlite3.Connection, data_dir: Path, backups_dir: Path) -> Path:
    backups_dir.mkdir(parents=True, exist_ok=True)
    out = backups_dir / f"백업_{datetime.now():%Y%m%d-%H%M%S}.zip"
    with tempfile.TemporaryDirectory() as tmp:
        snap = Path(tmp) / "app.db"
        dst = sqlite3.connect(snap)
        try:
            (conn.conn() if hasattr(conn, "conn") else conn).backup(dst)
        finally:
            dst.close()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(snap, "app.db")
            for name in FOLDERS:
                root = data_dir / name
                if not root.exists():
                    continue
                for f in sorted(root.rglob("*")):
                    if f.is_file():
                        z.write(f, f.relative_to(data_dir).as_posix())
    old = sorted(backups_dir.glob("백업_*.zip"))
    for f in old[:-KEEP]:
        f.unlink(missing_ok=True)
    return out


def last(backups_dir: Path) -> datetime | None:
    files = sorted(backups_dir.glob("백업_*.zip")) if backups_dir.exists() else []
    return datetime.fromtimestamp(files[-1].stat().st_mtime) if files else None


def open_folder(path: Path) -> bool:
    """탐색기로 연다. 못 열면 False(화면에 경로를 보여 준다)."""
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path))      # noqa: S606 - 동생 PC 의 탐색기
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except (OSError, AttributeError):
        return False
