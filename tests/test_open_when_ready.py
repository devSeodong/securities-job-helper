import httpx

from app import main


def test_opens_only_after_health_answers(monkeypatch):
    calls = {"n": 0}

    def fake_get(url, timeout):
        calls["n"] += 1
        if calls["n"] < 3:
            raise httpx.ConnectError("refused")
        return httpx.Response(200)

    monkeypatch.setattr(main.httpx, "get", fake_get)
    monkeypatch.setattr("time.sleep", lambda s: None)
    opened = []
    assert main.open_when_ready("http://127.0.0.1:1", opener=opened.append)
    assert opened == ["http://127.0.0.1:1"] and calls["n"] == 3
