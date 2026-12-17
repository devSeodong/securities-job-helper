"""앱 시작점.

실행 파일을 열면 127.0.0.1의 빈 포트에 서버를 띄우고 기본 브라우저를 연다.
이미 떠 있는 앱이 있으면 새로 띄우지 않고 그 주소만 브라우저로 연다.
"""

from __future__ import annotations

import os
import socket
import threading
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import Paths, default_data_dir, resource_dir
from app.db import ThreadDB, open_db
from app.routes import applications, apply, collect, companies, ext, experiences, forms, home, materials, pages, postings, questions, resume, reviews, settings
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
        app.state.db = ThreadDB(paths.db_path, open_db(paths))   # 요청 스레드마다 연결 따로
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
        from app.services.postings.collect import Scheduler
        app.state.collector = Scheduler(paths.db_path)   # 공고 자동 모으기: 하루 1번
        if watch:
            app.state.watcher.start()
            app.state.collector.start()
        try:
            yield
        finally:
            app.state.collector.stop()
            app.state.watcher.stop()
            app.state.db.close()

    app = FastAPI(title="커리어원장", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.mount("/static", StaticFiles(directory=resource_dir() / "static"), name="static")
    app.include_router(materials.router)
    app.include_router(experiences.router)
    app.include_router(resume.router)
    app.include_router(settings.router)
    app.include_router(questions.router)
    app.include_router(collect.router)   # /postings/found 가 /postings/{pid} 보다 먼저
    app.include_router(postings.router)
    app.include_router(reviews.router)
    app.include_router(forms.router)
    app.include_router(applications.router)
    app.include_router(companies.router)
    app.include_router(home.router)
    app.include_router(apply.router)
    app.include_router(ext.router)
    app.middleware("http")(ext.guard)   # 크롬 확장 창구는 우리 확장에서 온 요청만

    @app.middleware("http")
    async def font_cors(request, call_next):
        """크롬 확장 패널도 앱과 같은 글꼴을 쓰게 글꼴 파일만 다른 출처에 열어 준다(글꼴은 CORS 가 없으면 막힌다)."""
        resp = await call_next(request)
        if request.url.path.startswith("/static/fonts/"):
            resp.headers["Access-Control-Allow-Origin"] = "*"
        return resp
    app.include_router(pages.router)

    @app.get(HEALTH_PATH)
    async def healthz() -> dict:   # 스레드풀이 AI 호출로 바빠도 바로 대답하게
        return {"app": "securities-job-helper", "ok": True}

    return app


def find_free_port(preferred: int | None = PREFERRED_PORT) -> int:
    if preferred:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            # 서버(uvicorn)가 켤 때와 같은 조건으로 시험한다. 맥·리눅스는 SO_REUSEADDR 를 켜야
            # 방금 끈 앱이 남긴 TIME_WAIT 연결을 「사용 중」으로 보지 않는다(포트가 자꾸 바뀌던 원인).
            # 윈도우의 SO_REUSEADDR 는 남의 포트를 빼앗는 뜻이라 켜지 않는다.
            if os.name == "posix":
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((HOST, preferred))
                return preferred
            except OSError:
                pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


def _is_ours(url: str, timeout: float = 3.0) -> bool:
    try:
        r = httpx.get(url + HEALTH_PATH, timeout=timeout)
        return r.status_code == 200 and r.json().get("app") == "securities-job-helper"
    except (ValueError, httpx.HTTPError):
        return False


def running_instance_url(data_dir: Path) -> str | None:
    """이미 켜진 우리 앱이 있으면 그 주소. 기본 포트와 port.txt 의 포트를 둘 다 본다.
    AI 를 부르느라 바쁠 수 있어 3초까지 기다린다(1초면 켜진 앱을 못 알아보고 새 포트로 하나 더 띄웠다)."""
    ports = [PREFERRED_PORT]
    try:
        ports.append(int((data_dir / PORT_FILE).read_text().strip()))
    except (OSError, ValueError):
        pass
    for port in dict.fromkeys(ports):
        url = f"http://{HOST}:{port}"
        if _is_ours(url):
            return url
    return None


def wait_for_preferred_port(wait: float = 15.0) -> int:
    """기본 포트가 막혀 있으면(방금 끈 앱이 아직 꺼지는 중) 잠깐 기다린다.
    노션 로그인 주소가 localhost:47615 로 정해져 있어서 포트가 바뀌면 안 된다."""
    import time
    end = time.monotonic() + wait
    told = False
    while True:
        port = find_free_port()
        if port == PREFERRED_PORT or time.monotonic() >= end:
            break
        if not told:
            print(f"이전에 켠 앱이 아직 꺼지는 중이에요. {PREFERRED_PORT} 번 자리가 빌 때까지 잠깐 기다릴게요…", flush=True)
            told = True
        time.sleep(0.5)
    if port != PREFERRED_PORT:
        print(f"{PREFERRED_PORT} 번을 다른 프로그램이 쓰고 있어서 {port} 번으로 켰어요. "
              "크롬 확장과 노션 로그인은 47615 번에서만 돼요. 다른 창에 켜 둔 앱이 있으면 끄고 다시 켜 주세요.", flush=True)
    return port


START_PATH = "/home"   # 앱을 켜면 처음 여는 화면(한눈에)


def open_when_ready(url: str, timeout: float = 60.0, opener=webbrowser.open, start: str = "") -> bool:
    """서버가 실제로 대답할 때 브라우저를 연다.
    pull 한 직후 첫 실행은 파이썬 파일을 새로 컴파일하느라 느려서, 1초 뒤에 열면 빈 화면(연결 거부)이 떴다."""
    import time
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if httpx.get(url + HEALTH_PATH, timeout=1.0).status_code == 200:
                opener(url + start)
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    opener(url + start)   # 그래도 안 뜨면 열기라도 해서 새로 고침할 수 있게
    return False


def run() -> None:
    import uvicorn

    paths = Paths(default_data_dir()).ensure()
    existing = running_instance_url(paths.data_dir)
    if existing:
        if os.environ.get("SJH_NO_BROWSER") != "1":
            webbrowser.open(existing + START_PATH)
        return

    port = wait_for_preferred_port()
    (paths.data_dir / PORT_FILE).write_text(str(port))
    url = f"http://{HOST}:{port}"
    if os.environ.get("SJH_NO_BROWSER") != "1":   # 배포 자동 검증에서만 브라우저 열기를 생략한다
        threading.Thread(target=open_when_ready, args=(url,), kwargs={"start": START_PATH}, daemon=True).start()
    # 브라우저가 실시간 화면(SSE) 연결을 붙잡고 있어도 Ctrl+C 뒤 3초 안에 꺼지게 한다
    print(f"앱을 켰어요: {url}  (끌 때는 이 창에서 Ctrl+C)", flush=True)
    try:
        uvicorn.run(create_app(paths), host=HOST, port=port, log_level="warning", timeout_graceful_shutdown=3)
    finally:
        # AI 를 부르던 중에 끄면 그 작업 스레드가 끝날 때까지(몇 분) 프로세스가 남아 포트를 붙잡았다.
        # 돌던 AI 프로그램을 끄고 바로 나간다. 저장은 단계마다 commit 해 두어서 다음에 켜면 이어서 한다.
        from app.services.llm.providers import kill_running
        kill_running()
        (paths.data_dir / PORT_FILE).unlink(missing_ok=True)
        os._exit(0)


if __name__ == "__main__":
    run()
