import json

from app.services.ledger import gaps


class FakeGapLLM:
    name = "claude"
    model = "fake"

    def __init__(self):
        self.prompts = []

    def available(self):
        return True, None

    def run(self, prompt):
        from app.services.llm.providers import Reply
        self.prompts.append(prompt)
        ref = prompt.split("\nE", 1)[1].split("\n", 1)[0]
        return Reply(text=json.dumps({
            "summary": "분석 경험은 있는데 재무 숫자 경험이 약해요.",
            "strengths": [{"point": "데이터 처리", "exp": [f"E{ref}"]}],
            "gaps": [{"need": "기업 분석 보고서", "why": "RA 업무", "how": "공모전 참가", "exp": []}],
        }, ensure_ascii=False), input_tokens=10, output_tokens=10)


def _exp(db, title="투자동아리 기업분석", card="역할: 밸류에이션 담당"):
    db.execute("INSERT INTO experiences(title, card_text) VALUES (?, ?)", (title, card))
    db.commit()


def test_analyze_saves_and_marks_stale(db):
    _exp(db)
    llm = FakeGapLLM()
    res = gaps.analyze(db, "리서치", provider=llm)
    assert res["gaps"][0]["need"] == "기업 분석 보고서"
    v = {g["job"]: g for g in gaps.view(db)}
    assert v["리서치"]["result"]["strengths"][0]["exps"][0]["title"] == "투자동아리 기업분석"
    assert not v["리서치"]["stale"] and v["IB"]["result"] is None
    _exp(db, "카페 아르바이트", "역할: 마감")
    assert {g["job"]: g for g in gaps.view(db)}["리서치"]["stale"]


def test_page_and_menu(client):
    r = client.get("/experiences")
    assert r.status_code == 200 and "관심 직무에 더 필요한 경험" in r.text
    assert 'href="/experiences"' in client.get("/settings").text


def test_gaps_button_runs_in_background(client, monkeypatch):
    import threading
    import time

    from app.services import jobs as bg
    monkeypatch.setattr(bg, "SYNC", False)
    db = client.app.state.db
    _exp(db)
    gate = threading.Event()
    llm = FakeGapLLM()
    real_run = llm.run

    def slow_run(prompt):
        gate.wait(5)
        return real_run(prompt)

    llm.run = slow_run
    monkeypatch.setattr(gaps, "pick_provider", lambda conn, purpose: llm)
    r = client.post("/experiences/gaps/리서치", follow_redirects=True)
    assert "다른 화면으로 가도 계속되고" in r.text and "살펴보는 중" in r.text   # 기다리지 않고 바로 돌아온다
    assert any(j["kind"] == "job" for j in client.get("/progress").json()["jobs"])
    r = client.post("/experiences/gaps/리서치", follow_redirects=True)
    assert "이미 하고 있어요" in r.text                                      # 두 번 부르지 않는다
    gate.set()
    end = time.monotonic() + 5
    while bg.running("gaps:리서치") and time.monotonic() < end:
        time.sleep(0.02)
    p = client.get("/progress").json()
    assert p["jobs"] == [] and p["finished"][0]["ok"] and "리서치" in p["finished"][0]["text"]
    assert {g["job"]: g for g in gaps.view(db)}["리서치"]["result"]
    assert len(llm.prompts) == 1
    bg.JOBS.clear()
