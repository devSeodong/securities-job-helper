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
    assert "장부 점검만 남았어요" not in html and 'class="side__ledbtn side__ledbtn--idle"' in html and "새 자료 없음" in html   # 버튼은 늘 있다

    db.execute("DELETE FROM para_verdicts WHERE text_hash = (SELECT MIN(text_hash) FROM chunks)")   # 새 문단이 생김
    db.commit()
    html = client.get("/experiences").text
    assert "아직 장부에 안 넣은 자료 문단이" in html and "한눈에 요약 만들기" not in html and "장부 묶음대로 나누기" not in html


def test_org_is_shown_and_filterable(client, db):
    import json
    from app.services.ledger.items import org_of
    a = db.execute("INSERT INTO experiences (title, role) VALUES ('문서 AI 플랫폼 개발', '백엔드')").lastrowid
    b = db.execute("INSERT INTO experiences (title, role) VALUES ('상담 시스템 구축', '프론트')").lastrowid
    c = db.execute("INSERT INTO experiences (title, role) VALUES ('혼자 만든 앱', '전부')").lastrowid
    sec = next(s for s, x in resume.SECTIONS.items() if "회사명" in x.cols)
    db.execute("INSERT INTO resume_items (section, data_json, source, exp_id, main) VALUES (?, ?, 'ai', ?, 1)",
               (sec, json.dumps({"회사명": "가나테크"}, ensure_ascii=False), a))
    db.execute("INSERT INTO resume_items (section, data_json, source, exp_id, main) VALUES (?, ?, 'ai', ?, 1)",
               (sec, json.dumps({"회사명": "가나테크"}, ensure_ascii=False), b))
    db.commit()
    assert {k: v["org"] for k, v in org_of(db).items()} == {a: "가나테크", b: "가나테크"}
    html = client.get("/experiences").text
    assert '<em class="lt-org">가나테크</em>' in html and f'data-org=""' in html
    assert '<select class="xorg"' not in html                                 # 소속이 하나뿐이면 고르기를 안 띄운다
    db.execute("INSERT INTO resume_items (section, data_json, source, exp_id, main) VALUES (?, ?, 'ai', ?, 1)",
               (sec, json.dumps({"회사명": "다라시스템"}, ensure_ascii=False), c))
    db.commit()
    html = client.get("/experiences").text
    assert '<select class="xorg"' in html and "가나테크 (2)" in html and "다라시스템 (1)" in html


def test_build_also_makes_digests(db, tmp_path):
    from app.services.ingest.pipeline import read_folder
    from app.services.ledger import digest
    read_folder(db, setup_folder(tmp_path))
    llm = FakeLLM()
    resume.build(db, llm)
    assert db.execute("SELECT COUNT(*) FROM experiences").fetchone()[0] == 2
    assert any("한눈에 보이게 정리하는 편집자" in p for p in llm.prompts)       # 장부 정리 끝에 바뀐 카드 요약도


def test_pick_org_from_career_or_type_it(client, db):
    import json
    from app.services.ledger.items import org_choices, org_of
    sec = next(s for s, x in resume.SECTIONS.items() if "회사명" in x.cols and any(c in x.cols for c in ("직무", "담당업무", "부서")))
    job_col = next(c for c in ("직무", "담당업무", "부서") if c in resume.SECTIONS[sec].cols)
    rid = db.execute("INSERT INTO resume_items (section, data_json, source) VALUES (?, ?, 'ai')",
                     (sec, json.dumps({"회사명": "가나테크", job_col: "백엔드 개발"}, ensure_ascii=False))).lastrowid
    eid = db.execute("INSERT INTO experiences (title, role) VALUES ('문서 AI 플랫폼', '백엔드')").lastrowid
    db.commit()
    assert any(o["id"] == rid and o["job"] == "백엔드 개발" for o in org_choices(db))
    html = client.get(f"/experiences/{eid}").text
    assert f'value="item:{rid}"' in html and "직접 입력" in html

    client.post(f"/experiences/{eid}/org", data={"pick": f"item:{rid}"})
    assert org_of(db)[eid] == {"org": "가나테크", "job": "백엔드 개발", "item": rid, "user": True}
    assert "직무 백엔드 개발" in client.get(f"/experiences/{eid}").text
    assert '<em class="lt-org">가나테크</em>' in client.get("/experiences").text

    client.post(f"/experiences/{eid}/org", data={"pick": "text", "text": "다라은행 (발주처)"})
    assert org_of(db)[eid]["org"] == "다라은행 (발주처)" and org_of(db)[eid]["item"] is None
    client.post(f"/experiences/{eid}/org", data={"pick": ""})           # 고르지 않음 → 앱이 찾은 값으로
    assert eid not in org_of(db)


def test_nameless_rows_from_forms_are_hidden(client, db):
    import json
    for d in ({"수준": "초급"}, {"사용기간": "3년"}, {"프로그램명": "Excel", "수준": "중급"}):
        db.execute("INSERT INTO resume_items (section, data_json, source) VALUES ('컴퓨터활용', ?, 'user')",
                   (json.dumps(d, ensure_ascii=False),))
    db.commit()
    client.get("/resume")
    left = [json.loads(r[0]) for r in db.execute("SELECT data_json FROM resume_items WHERE section = '컴퓨터활용' AND source != 'hidden'")]
    assert left == [{"프로그램명": "Excel", "수준": "중급"}]
    assert "처음부터 다시 읽기" not in client.get("/resume").text                     # 설정 안쪽으로
    assert "처음부터 다시 읽기 · AI" in client.get("/settings").text
