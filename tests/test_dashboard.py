"""한눈에(T-00): 장부·공고·질문 숫자와 지금 할 일. AI 호출 없음."""

import json
from datetime import date, timedelta

from app.services import dashboard
from tests.test_panel_review import _setup


def test_empty_page_shows_start_steps(client):
    page = client.get("/home").text
    assert "취업 폴더부터 연결해 볼까요" in page and "처음이면 이렇게 시작해요" in page
    assert 'href="/home"' in page and "한눈에" in page


def test_summary_counts_and_todo(db):
    pid, qid = _setup(db)
    today = date(2026, 12, 2)
    db.execute("UPDATE postings SET deadline_at = ? WHERE id = ?", ((today + timedelta(days=2)).isoformat(), pid))
    db.execute("UPDATE experiences SET category = '동아리·대외활동', missing_json = ? WHERE id = 1",
               (json.dumps(["결과 숫자", "기간"], ensure_ascii=False),))
    db.execute("INSERT INTO experiences(id, title, card_text, category, metrics) VALUES (2, '증권사 인턴', '역할: 리서치', '경력·인턴', '보고서 12건')")
    db.execute("INSERT INTO questions(origin, origin_id, text, status) VALUES ('experience', 2, '기간이 언제였나요?', 'open')")
    db.commit()
    d = dashboard.summary(db, today, ledger={"pending": 30})
    assert d["ex"]["total"] == 2 and d["ex"]["todo_n"] == 1 and d["ex"]["metrics"] == 1
    assert {c["name"] for c in d["ex"]["cats"]} == {"동아리·대외활동", "경력·인턴"}
    assert all(c["pct"] == 100 for c in d["ex"]["cats"])
    assert d["po"]["soon_n"] == 1 and d["po"]["soon"][0]["dday"] == "D-2"
    texts = [t["text"] for t in d["todo"]]
    assert texts[0].startswith("아직 장부에 안 넣은 문단이 30개")   # 새 자료가 가장 먼저
    soon = next(t for t in d["todo"] if t.get("badge") == "D-2")
    assert soon["href"] == f"/postings/{pid}" and soon["tone"] == "warn" and soon["act"]
    assert any("경험 카드 빈 칸 질문 1개" in t for t in texts)
    assert not d["empty"]


def test_page_lists_todo_and_experience_gaps(client):
    db = client.app.state.db
    pid, _ = _setup(db)
    db.execute("UPDATE postings SET deadline_at = ? WHERE id = ?", ((date.today() + timedelta(days=1)).isoformat(), pid))
    db.execute("UPDATE experiences SET missing_json = ? WHERE id = 1", (json.dumps(["결과 숫자"], ensure_ascii=False),))
    db.commit()
    page = client.get("/home").text
    assert "지금 할 일이" in page and "D-1" in page and f"/postings/{pid}" in page
    assert "투자동아리 기업분석" in page and "1칸 채우기" in page
    assert "경험 분류" in page and "2주 안 일정" in page
