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
    jobs.JOBS.clear()
