from app.services.ledger import items
from app.services.profile import resume


def test_question_alias_finds_supported_experience_without_merging_jobs(db):
    from app.services.ledger.search import search
    for year, work in [("2024-01", "시장 조사"), ("2025-01", "공시 분석")]:
        eid = db.execute("INSERT INTO experiences(title,period) VALUES ('가상증권 인턴',?)", (year,)).lastrowid
        mid = resume.save_item(db, None, "인턴경력", {"회사명": "가상증권", "시작일": year, "담당업무": work})
        items.link_exp(db, mid, eid)
    found = search(db, "주요 수행업무")
    assert len(found) == 2 and len({x["id"] for x in found}) == 2
    assert all(x["status"] == "ready" for x in found)
    assert all("담당업무" in x["matched"] for x in found)


def test_unknown_provenance_is_a_candidate_not_a_supported_answer(db):
    from app.services.ledger.search import search
    db.execute("INSERT INTO experiences(title,action) VALUES ('가상 인턴','공시 분석')")
    result, = search(db, "공시 분석")
    assert result["status"] == "hold" and result["reason"]
    assert not search(db, "없는 경험")
    assert not search(db, "")


def test_search_page_is_read_only_and_explains_hold(client):
    db = client.app.state.db
    db.execute("INSERT INTO experiences(title,action) VALUES ('가상 인턴','공시 분석')")
    db.commit()
    response = client.get("/experiences/search", params={"q": "공시 분석"})
    assert response.status_code == 200
    assert "근거 확인이 필요해요" in response.text
