"""F-01 폴더 자동 감시.

- 앱을 켜면 한 번 훑어서 꺼져 있던 동안 바뀐 파일을 따라잡는다.
- 켜져 있는 동안 몇 초마다 폴더의 파일 목록(크기·수정 시각)을 비교한다.
  워드·한글은 저장할 때 임시 파일을 만들었다 지우므로, 변화가 멈추고 `quiet` 초가 지난 뒤에 읽는다.
- 읽기(텍스트 옮기기·가리기·기본 정보)는 AI 없이 바로 한다.
- 경험 장부(AI) 반영은 변화가 `ledger_quiet` 초(기본 90초) 잠잠해지면 모아서 한 번에 한다.
  파일 여러 개를 연달아 넣어도 AI 를 한 번만 부른다. 설정 「ledger.auto」가 꺼져 있으면 버튼을 누를 때만.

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
from app.services.ingest.pipeline import PROGRESS, has_changes, read_folder
from app.services.ingest.scan import IGNORED_PREFIXES
from app.services.ledger.update import pending_paragraphs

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
                 on_change: Callable[[], None] | None = None, ledger_quiet: float = 90.0, ledger_provider=None):
        self.db_path = db_path
        self.interval = interval
        self.quiet = quiet
        self.on_change = on_change
        self.status = "off"          # off · watching · reading · error
        self.version = 0             # 읽어서 뭔가 바뀔 때마다 1씩 오른다 (화면 새로고침 신호)
        self.last_checked: str | None = None
        self.last_error: str | None = None
        self.ledger_quiet = ledger_quiet
        self.ledger_provider = ledger_provider  # 테스트용. None 이면 설정대로 고른다
        self.ledger_status = "idle"  # idle · waiting · running
        self.ledger_error: str | None = None
        self.ledger_no_ai = False          # 장부가 멈춘 까닭이 AI 연결 없음인지
        self.ledger_last: str | None = None
        self._ledger_due: float | None = None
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

    def request_ledger(self, delay: float = 0.0) -> None:
        """경험 장부 갱신 예약. 버튼은 바로(0초), 자동은 잠잠해진 뒤."""
        self._ledger_due = time.monotonic() + delay
        self.ledger_status = "waiting"
        self._wake.set()

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def state(self) -> dict:
        error, no_ai = self.ledger_error, self.ledger_no_ai
        if error and self._ledger_rerun_since():   # 버튼으로 다시 시작했으면 예전에 멈춘 까닭은 지난 일
            error, no_ai = None, False
        return {"status": self.status, "version": self.version,
                "last_checked": self.last_checked, "error": self.last_error,
                "ledger": self.ledger_status, "ledger_error": error,
                "ledger_no_ai": no_ai, "ledger_last": self.ledger_last,
                "progress": dict(PROGRESS) if self.status == "reading" else None}

    def _ledger_rerun_since(self) -> bool:
        """감시가 장부 정리를 끝낸 뒤 「장부 새로 정리」 버튼 같은 다른 곳에서 정리를 다시 시작했는지."""
        from app.services.ledger.update import PROGRESS as LEDGER
        if not self.ledger_last:
            return False
        try:
            ended = datetime.fromisoformat(self.ledger_last).timestamp()
        except ValueError:
            return False
        return LEDGER.get("started", 0) > ended

    # 안쪽 ---------------------------------------------------------------
    def _run(self) -> None:
        conn = connect(self.db_path)
        try:
            folder: str | None = None
            self._first_pass = True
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
                        changed = self._read(conn, Path(folder))
                        due, last = None, snapshot(Path(folder))
                        if (changed or self._first_pass) and get_setting(conn, "ledger.auto", True) \
                                and pending_paragraphs(conn):
                            self.request_ledger(self.ledger_quiet)
                        self._first_pass = False
                    if due is None and self._ledger_due is not None and time.monotonic() >= self._ledger_due:
                        self._ledger(conn)
                    elif self.status != "error":
                        self.status = "watching"
                    self.last_checked = datetime.now().isoformat(timespec="seconds")
                else:
                    self.status = "off"
                self._wake.wait(self.interval)
                self._wake.clear()
        finally:
            conn.close()

    def _read(self, conn, root: Path) -> bool:
        from app.services.ingest import tidy
        with tidy.LOCK:   # 폴더 정리하기가 옮기는 동안엔 끝날 때까지 기다렸다 읽는다
            return self._read_now(conn, root)

    def _read_now(self, conn, root: Path) -> bool:
        self.status = "reading"
        try:
            summary = read_folder(conn, root)
        except Exception as e:  # 감시는 멈추지 않는다. 다음 변화 때 다시 읽는다.
            log.exception("폴더 읽기 실패")
            self.status, self.last_error = "error", str(e)
            return False
        self.last_error = None
        self.status = "watching"
        if has_changes(summary):
            self.mark_changed()
            if self.on_change:
                self.on_change()
            return True
        return False

    def _after_ledger(self, conn) -> None:
        """장부가 바뀌면 답할 질문(빈 칸·이미 아는 어학 성적)을 맞춘다. AI 호출 없음. 실패해도 장부는 그대로."""
        try:
            from app.services.questions.experience import sync
            sync(conn)
        except Exception:
            log.exception("질문 맞추기 실패")

    def _ledger(self, conn) -> None:
        """「장부 새로 정리」와 같은 일(`resume.run`). 새 방식으로 처음부터 다시 읽어야 하면 AI 를 많이 불러서
        저절로 하지 않고 버튼을 기다린다."""
        from app.services.profile import resume
        self._ledger_due = None
        if resume.needs_rebuild(conn):
            self.ledger_status = "idle"
            return
        self.ledger_status = "running"
        try:
            s, _ = resume.run(conn, self.ledger_provider)
        except Exception as e:  # 장부 실패도 감시를 멈추지 않는다
            log.exception("장부 정리 실패")
            self.ledger_error = str(e)
            self.ledger_no_ai = False
        else:
            self.ledger_error = s.error
            self.ledger_no_ai = bool(s.error and getattr(s, "no_ai", False))
            if not s.error:
                self._after_ledger(conn)
            if s.classified or s.new_experiences or s.conflicts:
                self.mark_changed()
        self.ledger_last = datetime.now().isoformat(timespec="seconds")
        self.ledger_status = "idle"
