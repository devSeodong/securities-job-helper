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
def client(paths):
    with TestClient(create_app(paths, watch=False)) as c:
        yield c
