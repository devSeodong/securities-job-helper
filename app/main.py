"""앱 시작점.

실행 파일을 열면 127.0.0.1의 빈 포트에 서버를 띄우고 기본 브라우저를 연다.
이미 떠 있는 앱이 있으면 새로 띄우지 않고 그 주소만 브라우저로 연다.
"""

from __future__ import annotations

import socket
import threading
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import Paths, default_data_dir, resource_dir
from app.db import open_db
from app.routes import applications, experiences, forms, materials, pages, postings, questions, reviews, settings
from app.services.ingest.watch import FolderWatcher

HOST = "127.0.0.1"
PORT_FILE = "port.txt"
HEALTH_PATH = "/healthz"
# 노션 버튼 로그인의 리디렉션 주소가 고정이어야 해서 이 포트를 먼저 쓴다. 쓰고 있으면 빈 포트로 띄운다.
PREFERRED_PORT = 47615


def create_app(paths: Paths | None = None, watch: bool = True) -> FastAPI:
    """watch=False 면 폴더 자동 감시를 켜지 않는다(테스트용). 「다시 읽기」는 그대로 동작한다."""
    paths = paths or Paths(default_data_dir())

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.db = open_db(paths)
        from app.services.profile.store import rebuild_if_stale
        try:
            rebuild_if_stale(app.state.db)  # 기본 정보 규칙이 바뀌었으면 이미 읽은 파일에서 다시 뽑기
            from app.services.ledger.update import merge_append_conflicts
            merge_append_conflicts(app.state.db)   # 예전 규칙으로 쌓인 「자료마다 달라요」 정리
        except Exception:                    # 다시 뽑기가 실패해도 앱은 켜져야 한다
            import logging
            logging.getLogger(__name__).exception("기본 정보 다시 뽑기 실패")
        app.state.paths = paths
        app.state.flash = None
        # 켤 때 따라잡기 + 켜진 동안 감시. 별도 DB 연결로 백그라운드에서 읽는다.
        app.state.watcher = FolderWatcher(paths.db_path)
        if watch:
            app.state.watcher.start()
        try:
            yield
        finally:
            app.state.watcher.stop()
            app.state.db.close()

    app = FastAPI(title="증권사 취업 도우미", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.mount("/static", StaticFiles(directory=resource_dir() / "static"), name="static")
    app.include_router(materials.router)
    app.include_router(experiences.router)
    app.include_router(settings.router)
    app.include_router(questions.router)
    app.include_router(postings.router)
    app.include_router(reviews.router)
    app.include_router(forms.router)
    app.include_router(applications.router)
    app.include_router(pages.router)

    @app.get(HEALTH_PATH)
    def healthz() -> dict:
        return {"app": "securities-job-helper", "ok": True}

    return app


def find_free_port(preferred: int | None = PREFERRED_PORT) -> int:
    if preferred:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((HOST, preferred))
                return preferred
            except OSError:
                pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


def running_instance_url(data_dir: Path) -> str | None:
    """port.txt에 적힌 포트에서 우리 앱이 응답하면 그 주소를 돌려준다."""
    port_file = data_dir / PORT_FILE
    if not port_file.exists():
        return None
    try:
        port = int(port_file.read_text().strip())
        url = f"http://{HOST}:{port}"
        r = httpx.get(url + HEALTH_PATH, timeout=1.0)
        if r.status_code == 200 and r.json().get("app") == "securities-job-helper":
            return url
    except (ValueError, httpx.HTTPError):
        return None
    return None


def open_when_ready(url: str, timeout: float = 60.0, opener=webbrowser.open) -> bool:
    """서버가 실제로 대답할 때 브라우저를 연다.
    pull 한 직후 첫 실행은 파이썬 파일을 새로 컴파일하느라 느려서, 1초 뒤에 열면 빈 화면(연결 거부)이 떴다."""
    import time
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if httpx.get(url + HEALTH_PATH, timeout=1.0).status_code == 200:
                opener(url)
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    opener(url)   # 그래도 안 뜨면 열기라도 해서 새로 고침할 수 있게
    return False


def run() -> None:
    import uvicorn

    paths = Paths(default_data_dir()).ensure()
    existing = running_instance_url(paths.data_dir)
    if existing:
        webbrowser.open(existing)
        return

    port = find_free_port()
    (paths.data_dir / PORT_FILE).write_text(str(port))
    url = f"http://{HOST}:{port}"
    threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
    # 브라우저가 실시간 화면(SSE) 연결을 붙잡고 있어도 Ctrl+C 뒤 3초 안에 꺼지게 한다
    uvicorn.run(create_app(paths), host=HOST, port=port, log_level="warning", timeout_graceful_shutdown=3)


if __name__ == "__main__":
    run()
