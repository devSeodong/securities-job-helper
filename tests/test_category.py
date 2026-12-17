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
    assert r.text.index('<td class="lt-cat">아르바이트') < r.text.index('<td class="lt-cat">동아리·대외활동')   # 정한 순서대로
    assert "장부 묶음대로 나누기" not in r.text
    eid = db.execute("SELECT id FROM experiences WHERE title = '카페 아르바이트'").fetchone()[0]
    r = client.post(f"/experiences/{eid}/category", data={"category": "경력·인턴"}, follow_redirects=True)
    assert db.execute("SELECT category FROM experiences WHERE id = ?", (eid,)).fetchone()[0] == "경력·인턴"
    ledger_items.sync_categories(db)      # 동생이 고른 분류는 그대로
    assert db.execute("SELECT category FROM experiences WHERE id = ?", (eid,)).fetchone()[0] == "경력·인턴"


def test_categories_show_records_without_story_and_records_on_other_cards(db, client):
    """학교·자격증처럼 이야기 없는 이력, 다른 분류 카드에 묶인 상도 그 분류 아래 이력 줄로 보인다. 카드 대표 줄·이름 없는 조각은 안 보인다."""
    from app.services.ledger import items
    from app.services.ledger.category import records
    items.add(db, "자격증", {"자격증명": "가나자격 1급", "취득일": "2025-12-12", "발급기관": "가나협회"})
    items.add(db, "대학교", {"학교명": "가상대학교", "입학일": "2018-03"})
    items.add(db, "대학교", {"계열": "예체능계열"})                      # 이름 없는 조각
    exp = db.execute("INSERT INTO experiences(title, status, category) VALUES ('가나 교육과정', 'ok', '자격·어학·교육')").lastrowid
    items.add(db, "교육이수", {"과정명": "가나 교육과정"}, exp, main=True)   # 카드로 이미 보임
    items.add(db, "수상", {"상훈명": "우수상", "대회명": "가나 경진"}, exp)
    db.commit()
    got = records(db, [{"id": exp, "title": "가나 교육과정", "category": "자격·어학·교육"}])
    assert [r["name"] for r in got["자격·어학·교육"]] == ["가나자격 1급"]
    assert [r["name"] for r in got["학교·학회"]] == ["가상대학교"]
    award = got["공모전·수상"][0]
    assert (award["name"], award["exp_id"]) == ("우수상", exp) and "가나 경진" in award["detail"]
    page = client.get("/experiences").text
    assert "가나자격 1급" in page and "이야기 없이 이력만 있어요" in page
