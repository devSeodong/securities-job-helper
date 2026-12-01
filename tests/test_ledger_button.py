"""장부 새로 정리 버튼 하나: 왼쪽 메뉴 아래 + 내 경험·이력서 항목 위 알림, 폴더 감시도 같은 일을 한다."""

from app.db.settings import get_setting, set_setting
from app.services.ledger import update as ledger_update
from app.services.ledger.prompt import STRUCTURE
from app.services.profile import resume
from tests.fake_llm import FakeLLM
from tests.test_ledger import setup_folder


def test_one_button_in_side_and_notes_on_both_screens(client, tmp_path, monkeypatch):
    client.post("/materials/folder", data={"folder": str(setup_folder(tmp_path))})
    for path in ("/experiences", "/resume", "/materials"):
        html = client.get(path).text
        assert 'class="side__ledbtn"' in html and "장부 새로 정리 · AI" in html   # 모든 화면 왼쪽 아래
        assert "경험 장부 갱신" not in html
    assert "아직 장부에 안 넣은 자료 문단이" in client.get("/experiences").text
    assert "아직 장부에 안 넣은 자료 문단이" in client.get("/resume").text

    monkeypatch.setattr(ledger_update, "pick_provider", lambda conn, purpose: FakeLLM())
    r = client.post("/resume/build", data={"next": "/experiences"}, follow_redirects=False)
    assert r.headers["location"] == "/experiences"                      # 누른 화면으로 돌아온다
    assert client.app.state.db.execute("SELECT COUNT(*) FROM experiences").fetchone()[0] == 2
    assert get_setting(client.app.state.db, "ledger.version") == STRUCTURE
    html = client.get("/experiences").text
    assert "아직 장부에 안 넣은 자료 문단이" not in html
    assert client.post("/resume/build", data={"next": "//evil.example"}, follow_redirects=False).headers["location"] == "/resume"


def test_old_structure_waits_for_the_button(db, tmp_path):
    """예전 구조로 읽은 판정이 있으면 처음부터 다시 읽어야 해서, 감시는 저절로 하지 않고 버튼을 기다린다."""
    from app.services.ingest.pipeline import read_folder
    from app.services.ingest.watch import FolderWatcher
    read_folder(db, setup_folder(tmp_path))
    h = db.execute("SELECT text_hash FROM chunks LIMIT 1").fetchone()[0]
    db.execute("INSERT INTO para_verdicts (text_hash, verdict) VALUES (?, 'none')", (h,))
    set_setting(db, "ledger.version", "old")
    db.commit()
    assert resume.needs_rebuild(db) and resume.calls(db) >= 2
    w = FolderWatcher.__new__(FolderWatcher)
    w.ledger_provider, w._ledger_due, w.ledger_status = FakeLLM(), 0.0, "waiting"
    w._ledger(db)
    assert w.ledger_status == "idle" and db.execute("SELECT COUNT(*) FROM experiences").fetchone()[0] == 0

    resume.build(db, FakeLLM())                                          # 버튼: 지우고 새 방식으로 모두 읽는다
    assert not resume.needs_rebuild(db) and get_setting(db, "ledger.version") == STRUCTURE
    assert db.execute("SELECT COUNT(*) FROM experiences").fetchone()[0] == 2


def test_same_cert_under_two_names_is_listed_once(db):
    import json

    from app.services.profile import credentials
    for sec, name in (("국가기술자격", "정보처리기사"), ("국가공인민간자격", "SQLD"), ("자격증", "SQLD(SQL 개발자)"),
                      ("자격증", "ADsP(데이터분석 준전문가)"), ("국가공인민간자격", "ADsP")):
        if sec not in resume.SECTIONS:
            sec = "자격증"
        col = next(c for c in resume.cols(sec) if c.endswith("명"))
        db.execute("INSERT INTO resume_items (section, data_json, source, exp_id) VALUES (?, ?, 'ai', NULL)",
                   (sec, json.dumps({col: name, "발급기관": "한국데이터산업진흥원"}, ensure_ascii=False)))
    db.commit()
    names = [c["name"] for c in credentials.all_items(db)["certs"]]
    assert sorted(names) == ["ADsP(데이터분석 준전문가)", "SQLD(SQL 개발자)", "정보처리기사"]


def test_one_note_at_a_time_and_audit_alone_is_not_stale(client, tmp_path, monkeypatch):
    """알림은 한 번에 하나(장부 정리 먼저). 점검만 남은 것으로는 알림을 띄우지 않는다."""
    from app.services.ledger import audit
    client.post("/materials/folder", data={"folder": str(setup_folder(tmp_path))})
    monkeypatch.setattr(ledger_update, "pick_provider", lambda conn, purpose: FakeLLM())
    monkeypatch.setattr(audit, "pick_provider", lambda conn, purpose: FakeLLM())
    client.post("/resume/build")
    db = client.app.state.db
    db.execute("UPDATE experiences SET role = role || ' 보충' WHERE id = (SELECT MIN(id) FROM experiences)")   # 질문에 답해 카드가 바뀜
    db.commit()
    assert not resume.stale(db)
    html = client.get("/experiences").text
    assert "장부 점검만" not in html and 'class="side__ledbtn"' not in html

    db.execute("DELETE FROM para_verdicts WHERE text_hash = (SELECT MIN(text_hash) FROM chunks)")   # 새 문단이 생김
    db.commit()
    html = client.get("/experiences").text
    assert "아직 장부에 안 넣은 자료 문단이" in html and "한눈에 요약 만들기" not in html and "장부 묶음대로 나누기" not in html
