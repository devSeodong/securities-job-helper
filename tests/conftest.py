import sys

import pytest
from fastapi.testclient import TestClient

from app.config import Paths
from app.db import open_db
from app.main import create_app


@pytest.fixture
def paths(tmp_path):
    return Paths(tmp_path / "data").ensure()


@pytest.fixture
def db(paths):
    conn = open_db(paths)
    yield conn
    conn.close()


@pytest.fixture
def client(paths, monkeypatch):
    from app.services import jobs
    monkeypatch.setattr(jobs, "SYNC", True)   # 화면 테스트는 AI 작업을 그 자리에서 끝낸다
    with TestClient(create_app(paths, watch=False)) as c:
        yield c
        # 요청 스레드 연결이 commit 안 하고 끝나면 쓰기 잠금을 쥔다(「database is locked」)
        leaks = c.app.state.db.open_transactions()
    jobs.JOBS.clear()
    assert not leaks, f"commit 안 하고 끝난 요청 연결 {leaks}개"


@pytest.fixture(autouse=True)
def _no_render(monkeypatch):
    """공고 읽기의 「화면 없는 크롬으로 그려 보기」는 테스트에서 끈다(필요한 테스트만 켠다)."""
    from app.services.postings import fetch
    monkeypatch.setattr(fetch, "RENDER", None)


@pytest.fixture(autouse=True)
def _fresh_status_caches():
    """설정 화면이 기억해 두는 AI 로그인 상태·노션 페이지 목록이 테스트끼리 섞이지 않게."""
    from app.services.llm import connect
    from app.services.notion import export
    connect.forget()
    export._SHARED.clear()
    yield
    connect.forget()
    export._SHARED.clear()


@pytest.fixture(autouse=True)
def _no_real_ai(monkeypatch):
    """테스트 PC 에 깔린 진짜 CLI(claude 등)를 부르지 않는다. AI 가 필요한 테스트는 가짜 공급자를 직접 넘기거나 모듈의 pick_provider 를 바꾼다."""
    from app.services.llm import client
    from app.services.llm.client import LLMError

    def none(conn, purpose):
        raise LLMError("테스트에선 진짜 AI 를 부르지 않아요")
    real = {"pick_provider": client.pick_provider, "web_provider": client.web_provider}
    fake = {"pick_provider": none, "web_provider": lambda conn: none(conn, "web")}
    monkeypatch.setattr(client, "real_pick_provider", real["pick_provider"], raising=False)   # 고르는 규칙만 시험할 때
    monkeypatch.setattr(client, "real_web_provider", real["web_provider"], raising=False)
    # `from ...client import pick_provider` 로 이름을 가져간 모듈(양식 짝 맞추기·초안 …)은 client 만 바꿔선 막히지 않아서,
    # 진짜 CLI 가 깔린 PC(윈도우 개발 PC)에서 테스트가 진짜 AI 를 불렀다. 진짜 함수를 쥔 앱 모듈을 모두 바꾼다
    for mod in [m for name, m in list(sys.modules.items()) if name == "app" or name.startswith("app.")]:
        for attr, fn in real.items():
            if getattr(mod, attr, None) is fn:
                monkeypatch.setattr(mod, attr, fake[attr])
