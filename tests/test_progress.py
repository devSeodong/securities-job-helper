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


def test_progress_says_it_is_waiting_for_the_first_answer(client, monkeypatch):
    """숫자는 AI 답이 끝나야 올라가서 0/22 에 오래 머문다. 그동안 기다린 시간을 보여 줘서 멈춘 것처럼 안 보이게."""
    now = time.time()
    monkeypatch.setattr(ledger_update, "PROGRESS", {"running": True, "done": 0, "total": 22, "started": now - 200,
                                                    "call_started": now - 200})
    j = client.get("/progress").json()["jobs"][0]
    assert "AI 답 기다리는 중" in j["detail"] and "3분" in j["detail"]


def test_old_ledger_stop_notice_goes_away_when_a_new_run_starts(client, monkeypatch):
    """감시가 남긴 「멈췄어요」(예: 이번 달 한도)는 버튼으로 다시 시작하면 지난 일이라 안 보인다."""
    w = client.app.state.watcher
    monkeypatch.setattr(ledger_update, "PROGRESS", {"running": False, "done": 0, "total": 0, "started": 0})   # 앞 테스트가 돌린 정리 시각이 남지 않게
    w.ledger_error, w.ledger_no_ai, w.ledger_last = "이번 달 AI 한도를 다 썼어요", False, "2026-12-03T21:33:00"
    assert w.state()["ledger_error"]
    from datetime import datetime
    monkeypatch.setattr(ledger_update, "PROGRESS", {"running": True, "done": 0, "total": 22,
                                                    "started": datetime(2026, 12, 3, 21, 34).timestamp(), "call_started": 0})
    assert w.state()["ledger_error"] is None


def test_busy_ledger_mark_lets_the_page_refresh_when_it_ends(client, monkeypatch):
    """왼쪽 아래 「장부 정리하는 중」은 화면을 그릴 때 한 번 정해져서, 끝나면 app.js 가 /progress 를 보고 새로 고친다."""
    monkeypatch.setattr(ledger_update, "PROGRESS", {"running": True, "done": 0, "total": 3, "started": time.time()})
    html = client.get("/home").text
    assert 'data-while="ledger resume"' in html
    assert {j["kind"] for j in client.get("/progress").json()["jobs"]} == {"ledger"}   # 도는 동안엔 표시와 맞는 일이 있다
    monkeypatch.setattr(ledger_update, "PROGRESS", {"running": False, "done": 3, "total": 3, "started": time.time()})
    assert 'data-while=' not in client.get("/home").text
    assert client.get("/progress").json()["jobs"] == []
    js = open("app/static/app.js", encoding="utf-8").read()
    assert "[data-while]" in js and "location.reload()" in js
