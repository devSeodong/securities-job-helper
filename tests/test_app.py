import pytest


def test_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json()["app"] == "securities-job-helper"


@pytest.mark.parametrize("path", ["/", "/materials", "/questions", "/applications", "/settings"])
def test_nav_pages_render(client, path):
    r = client.get(path)
    assert r.status_code == 200
    assert "커리어원장" in r.text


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


def test_port_with_recently_closed_connections_counts_as_free():
    """앱을 끈 직후 남는 TIME_WAIT 연결은 「사용 중」이 아니다(uvicorn 은 그 상태에서도 켜진다)."""
    import socket
    from app.main import HOST, find_free_port
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((HOST, 0))
    srv.listen()
    port = srv.getsockname()[1]
    cli = socket.create_connection((HOST, port))
    conn, _ = srv.accept()
    conn.close()          # 서버 쪽이 먼저 끊으면 서버 포트에 TIME_WAIT 가 남는다
    cli.close()
    srv.close()
    assert find_free_port(port) == port


def test_fonts_open_to_extension_panel(client):
    r = client.get("/static/fonts/fonts.css")
    assert r.status_code == 200 and r.headers.get("access-control-allow-origin") == "*"
    assert "access-control-allow-origin" not in client.get("/static/app.css").headers
