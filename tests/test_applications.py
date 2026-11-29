"""F-17 지원 현황(T-07)."""

from datetime import date, timedelta

from app.services import applications as apps
from app.services.postings import store
from tests.test_panel_review import _setup


def test_board_steps_and_schedule(db, paths):
    pid, qid = _setup(db)            # 답을 저장해서 쓰는 중
    today = date(2026, 11, 27)
    db.execute("UPDATE postings SET deadline_at = ? WHERE id = ?", ((today + timedelta(days=2)).isoformat(), pid))
    other, _ = store.add_posting(db, text="다라투자증권 리서치 인턴 모집 " * 10)
    db.execute("UPDATE postings SET status = 'interest', company = '다라투자증권' WHERE id = ?", (other,))
    db.commit()
    b = apps.board(db, today=today)
    cols = {c["key"]: c for c in b["cols"]}
    assert [p["id"] for p in cols["writing"]["cards"]] == [pid] and cols["interest"]["count"] == 1
    card = cols["writing"]["cards"][0]
    assert card["right"] == "D-2" and card["right_tone"] == "red"
    assert "이어 쓰기" in card["next"] or "검토" in card["next"] or "완성" in card["next"]
    assert b["due_week"] == 1 and b["schedule"][0]["soon"] and "마감" in b["schedule"][0]["text"]
    assert apps.board(db, "interest", today=today)["cols"][0]["key"] == "interest"


def test_submit_keeps_copy_and_result(db, paths):
    pid, qid = _setup(db)
    folder = apps.submit(db, paths.outputs_dir, pid, "2026-12-04")
    md = (folder / "자소서.md").read_text(encoding="utf-8")
    assert folder.parent.name == "제출본" and "보고서를 맡았습니다" in md
    p = db.execute("SELECT * FROM postings WHERE id = ?", (pid,)).fetchone()
    assert p["status"] == "submitted" and p["announce_at"] == "2026-12-04" and p["result"] == "wait"
    b = apps.board(db, today=date(2026, 11, 29))
    sub = next(c for c in b["cols"] if c["key"] == "submitted")["cards"][0]
    assert sub["right"] == "12/4 발표" and sub["next"] == "제출본 보관됨"
    assert b["waiting"] == 1 and any("서류 발표" in s["text"] for s in b["schedule"])
    # 제출 뒤 글을 고쳐도 제출본은 그대로
    from app.services.postings import essays
    essays.save(db, pid, qid, "완전히 새 글", [])
    assert "완전히 새 글" not in (folder / "자소서.md").read_text(encoding="utf-8")
    apps.record_result(db, pid, "pass", "면접 12/10")
    p = db.execute("SELECT status, result FROM postings WHERE id = ?", (pid,)).fetchone()
    assert tuple(p) == ("result", "pass")
    assert next(c for c in apps.board(db)["cols"] if c["key"] == "submitted")["cards"][0]["right"] == "서류 합격"


def test_review_moves_to_reviewing(db):
    from tests.test_panel_review import PanelLLM
    from app.services.review import panel
    pid, qid = _setup(db)
    panel.start(db, pid, qid, {"claude": PanelLLM("claude")})
    assert db.execute("SELECT status FROM postings WHERE id = ?", (pid,)).fetchone()[0] == "reviewing"


def test_pages(client):
    db = client.app.state.db
    assert "아직 지원한 곳이 없어요" in client.get("/applications").text
    pid, _ = _setup(db)
    page = client.get("/applications").text
    assert "지원하고 있어요" in page and "쓰는 중" in page and "다가오는 일정" in page
    assert "제출했어요" in client.get(f"/postings/{pid}").text
    client.post(f"/postings/{pid}/submit", data={"announce_at": "2026-12-04"})
    page = client.get("/applications?record=1").text
    assert "제출본" in page and "결과 기록하기" in page and 'name="result"' in page
    client.post(f"/postings/{pid}/result", data={"result": "fail"})
    assert db.execute("SELECT result FROM postings WHERE id = ?", (pid,)).fetchone()[0] == "fail"
    client.post(f"/postings/{pid}/unsubmit")
    assert db.execute("SELECT status FROM postings WHERE id = ?", (pid,)).fetchone()[0] == "reviewing"
