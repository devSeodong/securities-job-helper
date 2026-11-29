"""동생이 적는 자소서 규칙: 프롬프트에 들어가고, 편집기는 어긴 기호를 알려 준다."""

from app.db.settings import set_setting
from app.services.postings import essays, rules
from app.services.postings.draft import _draft_prompt
from app.services.review import panel, quick
from tests.test_panel_review import _setup


def test_rules_reach_prompts_and_editor(db):
    pid, qid = _setup(db)
    assert rules.get_rules(db, pid) == []
    set_setting(db, rules.GLOBAL_KEY, "가운뎃점(·) 쓰지 않기\n합니다체로 쓰기")
    db.execute("UPDATE postings SET essay_rules = '- 회사 이름은 「가나증권」으로 쓰기\n합니다체로 쓰기' WHERE id = ?", (pid,))
    db.commit()
    got = rules.get_rules(db, pid)
    assert got == ["가운뎃점(·) 쓰지 않기", "합니다체로 쓰기", "회사 이름은 「가나증권」으로 쓰기"]   # 겹친 줄은 한 번

    essays.save(db, pid, qid, "IB·IPO 업무를 배웠습니다. ECM·DCM 도요.", [1])
    v = essays.editor(db, pid, qid)
    assert v["violations"] == [{"rule": "가운뎃점(·) 쓰지 않기", "mark": "·", "count": 2}]   # 고치지는 않는다

    a = db.execute("SELECT * FROM essay_answers WHERE essay_question_id = ? ORDER BY version DESC", (qid,)).fetchone()
    assert "가운뎃점(·) 쓰지 않기" in quick.build_prompt(db, pid, qid, a)
    assert "어긴 곳이 있으면 지적" in panel.shared_prefix(db, a)
    p = db.execute("SELECT * FROM postings WHERE id = ?", (pid,)).fetchone()
    q = db.execute("SELECT * FROM essay_questions WHERE id = ?", (qid,)).fetchone()
    assert "꼭 지킨다" in _draft_prompt(db, p, {}, q, [1], []) and "회사 이름은" in _draft_prompt(db, p, {}, q, [1], [])


def test_rules_pages(client):
    db = client.app.state.db
    pid, qid = _setup(db)
    client.post("/settings/essay-rules", data={"rules": "가운뎃점(·) 쓰지 않기"})
    client.post(f"/postings/{pid}/rules", data={"rules": "회사 이름 정확히"})
    assert rules.get_rules(db, pid) == ["가운뎃점(·) 쓰지 않기", "회사 이름 정확히"]
    page = client.get(f"/postings/{pid}").text
    assert "자소서 규칙" in page and "회사 이름 정확히" in page
    assert "가운뎃점(·) 쓰지 않기" in client.get("/settings").text
    essays.save(db, pid, qid, "A·B", [1])
    assert "군데 있어요" in client.get(f"/postings/{pid}/essays/{qid}").text
