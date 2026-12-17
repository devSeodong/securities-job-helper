"""즐겨찾기 ⭐: 이력서 줄·경험 카드. 지원서 칸이 모자라면 ⭐ 줄부터, 자소서 추천·초안엔 안 씀."""

import json

from app.services.profile import resume


def _cert(db, name, date, source="ai"):
    return db.execute("INSERT INTO resume_items(section, data_json, source) VALUES ('자격증', ?, ?)",
                      (json.dumps({"자격증명": name, "취득일": date}, ensure_ascii=False), source)).lastrowid


def test_starred_rows_fill_first_and_survive_rebuild(db):
    a = _cert(db, "컴퓨터활용능력 1급", "2024-01-01")
    _cert(db, "SQLD", "2025-05-01")
    c = _cert(db, "한국사능력검정 1급", "2023-03-01")
    db.commit()
    assert [r["자격증명"] for r in resume.rows_of(resume.items(db), "자격증")][0] == "SQLD"   # 최근 것부터
    assert resume.toggle_star(db, c) is True
    names = [r["자격증명"] for r in resume.rows_of(resume.items(db), "자격증")]
    assert names[0] == "한국사능력검정 1급" and names[1:] == ["SQLD", "컴퓨터활용능력 1급"]
    assert resume.value(resume.items(db), "r.자격증.1.자격증명") == "한국사능력검정 1급"   # 칸이 하나면 ⭐ 줄
    # 다시 정리해 AI 줄이 새로 생겨도(id 가 바뀜) 같은 줄이면 ⭐ 는 남는다
    db.execute("DELETE FROM resume_items WHERE id = ?", (c,))
    _cert(db, "한국사능력검정 1급", "2023-03-01")
    db.commit()
    assert resume.rows_of(resume.items(db), "자격증")[0]["자격증명"] == "한국사능력검정 1급"
    new_id = db.execute("SELECT id FROM resume_items WHERE data_json LIKE '%한국사%'").fetchone()[0]
    assert resume.toggle_star(db, new_id) is False
    assert resume.rows_of(resume.items(db), "자격증")[0]["자격증명"] == "SQLD"
    assert a


def test_star_pages(client):
    db = client.app.state.db
    iid = _cert(db, "SQLD", "2025-05-01", "user")
    db.execute("INSERT INTO experiences(id, title, card_text, category) VALUES (7, '증권사 인턴', '역할: 리서치', '경력·인턴')")
    db.execute("INSERT INTO experiences(id, title, card_text, category) VALUES (8, '카페 아르바이트', '재고', '아르바이트')")
    db.commit()
    client.post(f"/resume/item/{iid}/star")
    page = client.get("/resume").text
    assert "★" in page and "⭐ 즐겨찾기" in page and "data-star" in page
    client.post("/experiences/7/star", data={"next": "/experiences#cards"})
    page = client.get("/experiences").text
    # ⭐ 경험 카드 하나 + 자격·어학·교육 분류에 이력 줄로 보이는 ⭐ SQLD
    assert 'data-filter="star"' in page and "⭐ 즐겨찾기 <b data-star-count>2</b>" in page
    assert db.execute("SELECT star FROM experiences WHERE id = 7").fetchone()[0] == 1
    client.post("/experiences/7/star", data={"next": "/experiences"})
    assert db.execute("SELECT star FROM experiences WHERE id = 7").fetchone()[0] == 0
    # 화면이 그 자리에서 바꿀 때는 다시 읽을 화면 대신 켜졌는지만 돌려준다
    h = {"X-SJH-Fetch": "1"}
    assert client.post("/experiences/7/star", data={"next": "/experiences"}, headers=h).json() == {"star": True}
    assert client.post(f"/resume/item/{iid}/star", headers=h).json() == {"star": False}


def test_star_never_reaches_essay_recommendation():
    """⭐ 는 문항별 추천·AI 나누기·초안 코드에 들어가지 않는다."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "app" / "services" / "postings"
    assert "star" not in (root / "draft.py").read_text(encoding="utf-8")
    src = (root / "essays.py").read_text(encoding="utf-8")
    sug = src[src.index("def suggest"):src.index("\ndef ", src.index("def suggest") + 5)]
    assert "star" not in sug                 # 추천은 ⭐ 를 모른다(목록에서 보이는 순서만 ⭐ 가 앞)
