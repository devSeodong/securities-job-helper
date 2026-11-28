import pytest


def test_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json()["app"] == "securities-job-helper"


@pytest.mark.parametrize("path", ["/", "/materials", "/questions", "/applications", "/settings"])
def test_nav_pages_render(client, path):
    r = client.get(path)
    assert r.status_code == 200
    assert "취업 도우미" in r.text


def test_app_creates_data_dir_and_db(client, paths):
    assert paths.db_path.exists()


def test_preferred_port_used_when_free():
    import socket
    from app.main import HOST, find_free_port
    with socket.socket() as s:
        s.bind((HOST, 0))
        busy = s.getsockname()[1]
        assert find_free_port(busy) != busy  # 쓰고 있으면 다른 빈 포트
    assert find_free_port(None) > 0
