"""요건 카드 직접 고치기: 빠진 전형 절차를 적고, 카드를 다시 만들어도 고친 칸은 그대로."""

import json

from app.services.postings import store
from tests.test_panel_review import CardLLM


def _card(db, pid):
    return json.loads(db.execute("SELECT card_json FROM requirement_cards WHERE posting_id = ?", (pid,)).fetchone()[0])


def test_edit_keeps_after_remake(db):
    pid, _ = store.add_posting(db, text="가나증권 IB 신입 채용 " * 10, provider=CardLLM())
    msg = store.edit_card(db, pid, {"process": "서류전형\n- AI역량검사\n실무진 면접\n임원 면접\n\n채용검진", "deadline": "2026.12.15 18:00"})
    assert "고쳤어요" in msg
    c = _card(db, pid)
    assert c["process"] == ["서류전형", "AI역량검사", "실무진 면접", "임원 면접", "채용검진"]
    assert set(c["_user"]) == {"process", "deadline"}
    assert db.execute("SELECT deadline_at FROM postings WHERE id = ?", (pid,)).fetchone()[0] == "2026-12-15 18:00"
    # 공고를 다시 읽어 카드를 새로 만들어도 고친 칸은 남는다
    db.execute("UPDATE requirement_cards SET body_hash = 'old' WHERE posting_id = ?", (pid,))
    db.commit()
    assert store.make_card(db, pid, CardLLM())
    c = _card(db, pid)
    assert c["process"][1] == "AI역량검사" and c["_user"]["process"]
    assert store.edit_card(db, pid, {"process": "\n".join(c["process"])}) == "바뀐 곳이 없어요."


def test_edit_without_ai_card(client):
    db = client.app.state.db
    pid, _ = store.add_posting(db, text="다라증권 리서치 인턴 모집 공고 본문입니다 " * 5)
    db.execute("DELETE FROM requirement_cards WHERE posting_id = ?", (pid,))   # AI 연결 전
    db.commit()
    assert "직접 적기" in client.get(f"/postings/{pid}").text
    assert "요건 카드 고치기" in client.get(f"/postings/{pid}?edit=card").text
    client.post(f"/postings/{pid}/card", data={"company": "다라증권", "qualifications": "학사 이상", "process": "서류\n면접"})
    page = client.get(f"/postings/{pid}").text
    assert "직접 고침" in page and "학사 이상" in page and "화면 새로 고침" in page
    assert db.execute("SELECT company FROM postings WHERE id = ?", (pid,)).fetchone()[0] == "다라증권"
