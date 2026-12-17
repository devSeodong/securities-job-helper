import pytest

from app import main


def test_smoke_environment_starts_server_without_opening_browser(paths, monkeypatch):
    import uvicorn
    monkeypatch.setenv("SJH_NO_BROWSER", "1")
    monkeypatch.setattr(main, "default_data_dir", lambda: paths.data_dir)
    monkeypatch.setattr(main, "running_instance_url", lambda _: None)
    monkeypatch.setattr(main, "wait_for_preferred_port", lambda: 47615)
    monkeypatch.setattr(main.webbrowser, "open", lambda *_: pytest.fail("브라우저를 열면 안 돼요"))
    monkeypatch.setattr(main.threading, "Thread", lambda **_: pytest.fail("브라우저 스레드를 시작하면 안 돼요"))
    seen = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: seen.append(kwargs))
    monkeypatch.setattr(main.os, "_exit", lambda code: (_ for _ in ()).throw(SystemExit(code)))
    with pytest.raises(SystemExit) as exit:
        main.run()
    assert exit.value.code == 0
    assert seen[0]["host"] == "127.0.0.1" and seen[0]["port"] == 47615
    assert not (paths.data_dir / "port.txt").exists()


def test_alternate_port_explains_extension_connection(client):
    html = client.get("http://127.0.0.1:50001/home").text
    assert "크롬 확장과 노션 로그인은 연결되지 않아요" in html
    assert "50001번 포트" in html
    assert "크롬 확장과 노션 로그인은 연결되지 않아요" not in client.get("http://127.0.0.1:47615/home").text
