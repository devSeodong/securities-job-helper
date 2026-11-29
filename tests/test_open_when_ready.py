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


def test_running_instance_checks_preferred_port_even_without_port_file(monkeypatch, tmp_path):
    seen = []

    def fake_get(url, timeout):
        seen.append((url, timeout))
        return httpx.Response(200, json={"app": "securities-job-helper"})

    monkeypatch.setattr(main.httpx, "get", fake_get)
    assert main.running_instance_url(tmp_path) == f"http://127.0.0.1:{main.PREFERRED_PORT}"
    assert seen[0][1] >= 3   # 바쁜 앱도 알아보게 넉넉히 기다린다


def test_waits_for_preferred_port_then_gives_up(monkeypatch):
    ports = iter([5000, 5000, main.PREFERRED_PORT])
    monkeypatch.setattr(main, "find_free_port", lambda: next(ports))
    monkeypatch.setattr("time.sleep", lambda s: None)
    assert main.wait_for_preferred_port() == main.PREFERRED_PORT
    monkeypatch.setattr(main, "find_free_port", lambda: 5001)
    assert main.wait_for_preferred_port(wait=0) == 5001


def test_kill_running_stops_ai_process():
    import subprocess
    import sys

    from app.services.llm import providers
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    providers.RUNNING.add(proc)
    try:
        assert providers.kill_running() == 1
        assert proc.wait(timeout=5) != 0
    finally:
        providers.RUNNING.discard(proc)
