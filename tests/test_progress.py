"""모든 화면 위 진행 막대: /progress 가 지금 도는 일과 몇 번째인지, 남은 시간 어림을 준다."""

import time

from app.services.ingest import pipeline
from app.services.ledger import update as ledger_update
from tests.fake_llm import FakeLLM
from tests.test_ledger import setup_folder


def test_progress_idle_is_empty(client):
    assert client.get("/progress").json() == {"jobs": []}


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
    assert p["running"] is False and p["done"] == p["total"] == 1


def test_every_page_loads_progress_script(client):
    r = client.get("/materials")
    assert 'id="jobbar"' in r.text and "app.js" in r.text
    assert client.get("/static/app.js").status_code == 200
