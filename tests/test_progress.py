"""모든 화면 위 진행 막대: /progress 가 지금 도는 일과 몇 번째인지, 남은 시간 어림을 준다."""

import time

from app.services.ingest import pipeline
from app.services.ledger import update as ledger_update
from tests.fake_llm import FakeLLM
from tests.test_ledger import setup_folder


def test_progress_idle_is_empty(client):
    assert client.get("/progress").json()["jobs"] == []


def test_progress_shows_ledger_count_and_eta(client, monkeypatch):
    monkeypatch.setattr(ledger_update, "PROGRESS", {"running": True, "done": 2, "total": 5, "started": time.time() - 20})
    jobs = client.get("/progress").json()["jobs"]
    assert len(jobs) == 1
    j = jobs[0]
    assert j["kind"] == "ledger" and (j["done"], j["total"]) == (2, 5)
    assert 25 <= j["eta"] <= 35   # 한 번에 10초 → 남은 3번이면 30초쯤


def test_progress_shows_folder_reading(client, monkeypatch):
    w = client.app.state.watcher
    monkeypatch.setattr(w, "state", lambda: {"status": "reading", "ledger": "idle"})
    monkeypatch.setattr(pipeline, "PROGRESS", {"done": 0, "total": 4, "name": "메모.txt", "started": time.time()})
    j = client.get("/progress").json()["jobs"][0]
    assert j["kind"] == "read" and j["detail"] == "메모.txt" and j["eta"] is None


def test_update_ledger_counts_batches(db, tmp_path):
    from app.services.ingest.pipeline import read_folder
    read_folder(db, setup_folder(tmp_path))
    ledger_update.update_ledger(db, FakeLLM())
    p = ledger_update.PROGRESS
    assert p["running"] is False and p["done"] == p["total"] == 2   # 이력서 정리·경험 정리 한 번씩


def test_every_page_loads_progress_script(client):
    r = client.get("/materials")
    assert 'id="jobchip"' in r.text and "app.js" in r.text
    assert client.get("/static/app.js").status_code == 200


def test_last_run_is_kept_and_shown(client, tmp_path, monkeypatch):
    from datetime import datetime

    from app.services.ledger.update import last_run, when_text
    folder = setup_folder(tmp_path)
    client.post("/materials/folder", data={"folder": str(folder)})
    monkeypatch.setattr(ledger_update, "pick_provider", lambda conn, purpose: FakeLLM())
    client.post("/experiences/refresh")
    run = last_run(client.app.state.db)
    assert run["new"] == 2 and run["files"] == ["메모1.txt"] and run["when"].startswith("오늘")
    r = client.get("/experiences")
    assert "마지막 갱신 오늘" in r.text and "새 경험 2개" in r.text and "최근 갱신" in r.text
    assert "갱신" in client.get("/materials").text

    # 바뀐 게 없으면(AI 안 부름) 마지막 기록은 그대로
    client.post("/experiences/refresh")
    assert last_run(client.app.state.db)["at"] == run["at"]

    now = datetime(2026, 11, 29, 19, 30)
    assert when_text("2026-11-29T19:12:00", now) == "오늘 오후 7:12"
    assert when_text("2026-11-28T09:05:00", now) == "어제 오전 9:05"
    assert when_text("2026-11-20T00:05:00", now) == "11월 20일 오전 12:05"


def test_resume_build_job_is_not_shown_twice_with_ledger(client, monkeypatch):
    from app.services import jobs as bg
    monkeypatch.setattr(ledger_update, "PROGRESS", {"running": True, "done": 1, "total": 4, "started": time.time() - 5})
    monkeypatch.setattr(bg, "visible", lambda: [{"key": "resume", "short": "장부 정리", "label": "장부", "hint": "",
                                                 "started": time.time() - 5, "finished": None, "done": False}])
    jobs = client.get("/progress").json()["jobs"]
    assert [j["kind"] for j in jobs] == ["ledger"]


def test_elapsed_reads_as_minutes():
    from app.routes.pages import _took
    assert (_took(42), _took(565), _took(600), _took(3720)) == ("42초", "9분 25초", "10분", "1시간 2분")
