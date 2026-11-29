"""화면을 떠나도 계속 도는 AI 작업. 버튼을 누르면 바로 돌아가고, 진행 막대(/progress)가 보여 준다.

같은 일(key)이 돌고 있으면 다시 시작하지 않는다(AI 를 두 번 부르지 않게).
스레드는 SQLite 연결을 따로 연다.
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Callable

from app.db import connect

log = logging.getLogger(__name__)

# key → {"label", "hint", "started", "done": bool, "error", "finished", "message"}
JOBS: dict[str, dict] = {}
_lock = threading.Lock()
KEEP_DONE = 60   # 끝난 일은 1분 동안 「끝났어요」로 남긴다


def running(key: str) -> bool:
    j = JOBS.get(key)
    return bool(j and not j["done"])


def start(key: str, label: str, db_path: Path, fn: Callable, hint: str = "") -> bool:
    """fn(conn) 을 뒤에서 돌린다. fn 이 돌려준 글은 끝났을 때 알림으로 쓴다. 이미 돌고 있으면 False."""
    with _lock:
        if running(key):
            return False
        JOBS[key] = {"key": key, "label": label, "hint": hint, "started": time.time(), "done": False,
                     "error": None, "finished": None, "message": None}

    def work() -> None:
        conn = connect(db_path)
        try:
            JOBS[key]["message"] = fn(conn)
        except Exception as e:   # LLMError·ValueError 는 화면에 보여 줄 문장
            log.exception("뒤에서 돌던 작업 실패: %s", key)
            JOBS[key]["error"] = str(e)
        finally:
            conn.close()
            JOBS[key]["done"] = True
            JOBS[key]["finished"] = time.time()

    threading.Thread(target=work, name=f"job-{key}", daemon=True).start()
    return True


def visible() -> list[dict]:
    """진행 막대용: 도는 일과 방금 끝난 일."""
    now = time.time()
    for k, j in list(JOBS.items()):
        if j["done"] and now - j["finished"] > KEEP_DONE:
            JOBS.pop(k, None)
    return [dict(j) for j in JOBS.values()]
