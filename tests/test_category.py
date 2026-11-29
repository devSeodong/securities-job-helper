"""경험 카드 분류: 분류 없는 카드만 AI 1번, 화면은 분류별로 묶고, 동생이 바꿀 수 있다."""

import json

from app.services.ledger import category
from app.services.llm.providers import Reply


class FakeCatLLM:
    name = "claude"
    model = "fake"

    def __init__(self):
        self.prompts = []

    def available(self):
        return True, None

    def run(self, prompt):
        self.prompts.append(prompt)
        ans = {}
        for line in prompt.splitlines():
            if line.startswith("E") and " | " in line:
                ref = line.split(" | ")[0]
                ans[ref] = "아르바이트" if "카페" in line else "동아리·대외활동" if "동아리" in line else "엉뚱한 분류"
        return Reply(text=json.dumps(ans, ensure_ascii=False), input_tokens=5, output_tokens=5)


def _exp(db, title, card=""):
    db.execute("INSERT INTO experiences(title, card_text) VALUES (?, ?)", (title, card))
    db.commit()


def test_classify_only_uncategorized_and_ignores_unknown(db):
    _exp(db, "투자동아리 기업분석")
    _exp(db, "카페 아르바이트")
    _exp(db, "무언가")
    llm = FakeCatLLM()
    assert category.classify(db, llm) == 2
    cats = dict(db.execute("SELECT title, category FROM experiences").fetchall())
    assert cats == {"투자동아리 기업분석": "동아리·대외활동", "카페 아르바이트": "아르바이트", "무언가": None}
    category.classify(db, llm)
    assert "카페" not in llm.prompts[-1]          # 이미 나눈 카드는 다시 안 보낸다


def test_page_groups_and_change(client, monkeypatch):
    db = client.app.state.db
    _exp(db, "투자동아리 기업분석")
    _exp(db, "카페 아르바이트")
    r = client.get("/experiences")
    assert "AI로 분류하기" in r.text
    monkeypatch.setattr(category, "pick_provider", lambda conn, purpose: FakeCatLLM())
    r = client.post("/experiences/categorize", follow_redirects=True)
    assert "경험 2개를 분류했어요" in r.text
    assert r.text.index('data-c="아르바이트" data-group') < r.text.index('data-c="동아리·대외활동" data-group')   # 정한 순서대로
    assert "AI로 분류하기" not in r.text
    eid = db.execute("SELECT id FROM experiences WHERE title = '카페 아르바이트'").fetchone()[0]
    r = client.post(f"/experiences/{eid}/category", data={"category": "경력·인턴"}, follow_redirects=True)
    assert "「경력·인턴」로 옮겼어요" in r.text or "경력·인턴" in r.text
    assert db.execute("SELECT category FROM experiences WHERE id = ?", (eid,)).fetchone()[0] == "경력·인턴"
