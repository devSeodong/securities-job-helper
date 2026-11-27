"""F-01 폴더 자동 감시.

- 앱을 켜면 한 번 훑어서 꺼져 있던 동안 바뀐 파일을 따라잡는다.
- 켜져 있는 동안 몇 초마다 폴더의 파일 목록(크기·수정 시각)을 비교한다.
  워드·한글은 저장할 때 임시 파일을 만들었다 지우므로, 변화가 멈추고 `quiet` 초가 지난 뒤에 읽는다.
- 읽기는 AI 를 부르지 않는 단계(텍스트 옮기기·가리기·기본 정보)만 한다.
  경험 장부(AI) 반영은 장부 작업에서 이 감시 결과를 모아서 붙인다.

운영체제 알림(ReadDirectoryChangesW) 대신 목록 비교를 쓴다. 취업 폴더는 파일이 수백 개 수준이라
몇 초마다 훑어도 가볍고, 네트워크 드라이브·클라우드 동기화 폴더에서도 똑같이 동작한다.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from app.db import connect
from app.db.settings import get_setting
from app.services.ingest.pipeline import has_changes, read_folder
from app.services.ingest.scan import IGNORED_PREFIXES

log = logging.getLogger(__name__)
FOLDER_KEY = "materials.folder"


def snapshot(root: Path) -> dict[str, tuple[int, float]]:
    """폴더 안 파일의 (크기, 수정 시각). 숨김·임시 파일은 뺀다."""
    out: dict[str, tuple[int, float]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            if name.startswith(IGNORED_PREFIXES):
                continue
            p = os.path.join(dirpath, name)
            try:
                st = os.stat(p)
            except OSError:  # 그 사이 지워진 파일
                continue
            out[p] = (st.st_size, st.st_mtime)
    return out


class FolderWatcher:
    def __init__(self, db_path: Path, interval: float = 2.0, quiet: float = 3.0,
                 on_change: Callable[[], None] | None = None):
        self.db_path = db_path
        self.interval = interval
        self.quiet = quiet
        self.on_change = on_change
        self.status = "off"          # off · watching · reading · error
        self.version = 0             # 읽어서 뭔가 바뀔 때마다 1씩 오른다 (화면 새로고침 신호)
        self.last_checked: str | None = None
        self.last_error: str | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    # 바깥에서 쓰는 것 ---------------------------------------------------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="folder-watcher", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout)
        self.status = "off"

    def poke(self) -> None:
        """폴더가 바뀌었거나 화면에서 읽은 직후: 기다리지 말고 다시 확인한다."""
        self._wake.set()

    def mark_changed(self) -> None:
        self.version += 1

    def state(self) -> dict:
        return {"status": self.status, "version": self.version,
                "last_checked": self.last_checked, "error": self.last_error}

    # 안쪽 ---------------------------------------------------------------
    def _run(self) -> None:
        conn = connect(self.db_path)
        try:
            folder: str | None = None
            last: dict | None = None
            due: float | None = None  # 이 시각이 지나면 읽는다
            while not self._stop.is_set():
                current = get_setting(conn, FOLDER_KEY)
                if current != folder:  # 처음 켰거나 폴더를 바꿈 → 바로 따라잡기
                    folder, last, due = current, None, time.monotonic()
                if folder and Path(folder).is_dir():
                    snap = snapshot(Path(folder))
                    if last is not None and snap != last:
                        due = time.monotonic() + self.quiet  # 변화가 멈출 때까지 미룬다
                    last = snap
                    if due is not None and time.monotonic() >= due:
                        self._read(conn, Path(folder))
                        due, last = None, snapshot(Path(folder))
                    elif self.status != "error":
                        self.status = "watching"
                    self.last_checked = datetime.now().isoformat(timespec="seconds")
                else:
                    self.status = "off"
                self._wake.wait(self.interval)
                self._wake.clear()
        finally:
            conn.close()

    def _read(self, conn, root: Path) -> None:
        self.status = "reading"
        try:
            summary = read_folder(conn, root)
        except Exception as e:  # 감시는 멈추지 않는다. 다음 변화 때 다시 읽는다.
            log.exception("폴더 읽기 실패")
            self.status, self.last_error = "error", str(e)
            return
        self.last_error = None
        self.status = "watching"
        if has_changes(summary):
            self.mark_changed()
            if self.on_change:
                self.on_change()
