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
