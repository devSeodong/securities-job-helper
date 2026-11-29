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
