"""경험 카드 분류: AI 를 따로 부르지 않고 장부 줄의 묶음에서 정한다. 화면은 분류별로 묶고, 동생이 바꿀 수 있다."""

from app.services.ledger import items as ledger_items


def _exp(db, title, section=None):
    eid = db.execute("INSERT INTO experiences(title, status) VALUES (?, 'ok')", (title,)).lastrowid
    if section:
        ledger_items.add(db, section, {}, eid)
    db.commit()
    return eid


def test_category_comes_from_ledger_section(db):
    _exp(db, "투자동아리 기업분석", "동아리")
    _exp(db, "카페 아르바이트", "아르바이트")
    _exp(db, "증권사 인턴", "인턴경력")
    _exp(db, "무언가")
    assert ledger_items.sync_categories(db) == 3
    cats = dict(db.execute("SELECT title, category FROM experiences").fetchall())
    assert cats == {"투자동아리 기업분석": "동아리·대외활동", "카페 아르바이트": "아르바이트", "증권사 인턴": "경력·인턴",
                    "무언가": None}
    ledger_items.place_orphans(db)        # 추가 경험에 들어가도 분류는 비워 둔다(묶음을 아직 모름)
    ledger_items.sync_categories(db)
    assert db.execute("SELECT category FROM experiences WHERE title = '무언가'").fetchone()[0] is None


def test_page_groups_and_change(client):
    db = client.app.state.db
    _exp(db, "투자동아리 기업분석", "동아리")
    _exp(db, "카페 아르바이트", "아르바이트")
    r = client.get("/experiences")
    assert "장부 묶음대로 나누기" in r.text
    r = client.post("/experiences/categorize", follow_redirects=True)
    assert "경험 2개를 장부 묶음대로 나눴어요" in r.text
    assert r.text.index('data-c="아르바이트" data-group') < r.text.index('data-c="동아리·대외활동" data-group')   # 정한 순서대로
    assert "장부 묶음대로 나누기" not in r.text
    eid = db.execute("SELECT id FROM experiences WHERE title = '카페 아르바이트'").fetchone()[0]
    r = client.post(f"/experiences/{eid}/category", data={"category": "경력·인턴"}, follow_redirects=True)
    assert db.execute("SELECT category FROM experiences WHERE id = ?", (eid,)).fetchone()[0] == "경력·인턴"
    ledger_items.sync_categories(db)      # 동생이 고른 분류는 그대로
    assert db.execute("SELECT category FROM experiences WHERE id = ?", (eid,)).fetchone()[0] == "경력·인턴"
