"""값의 출처는 줄의 출처와 다르다. 실제 개인정보 없이 저장 경계를 검증한다."""
import json

from app.services.ingest.pipeline import read_folder
from app.services.ledger import items
from app.services.ledger.update import _apply, LedgerSummary, pending_paragraphs, make_blocks
from app.services.profile import resume


def internship(db, tmp_path):
    folder = tmp_path / "가상자료"
    folder.mkdir()
    (folder / "수료증.txt").write_text("가상증권 인턴 수료. 시작일 2025-01.", encoding="utf-8")
    (folder / "자소서.txt").write_text("가상증권에서 시장 자료 조사를 맡았어요.", encoding="utf-8")
    read_folder(db, folder)
    blocks = make_blocks(pending_paragraphs(db))
    for n, block in enumerate(blocks, 1):
        block["b"] = f"b{n}"
    refs = {b["file"]: b["b"] for b in blocks}
    data = {"row_new": [{"ref": "N1", "section": "인턴경력", "fields": {
        "회사명": "가상증권", "시작일": "2025-01", "담당업무": "시장 자료 조사"},
        "evidence": {"회사명": [{"b": refs["수료증.txt"], "quote": "가상증권"}],
                     "담당업무": [{"b": refs["자소서.txt"], "quote": "시장 자료 조사"}]}}],
        "blocks": [{"b": b["b"], "rows": ["N1"]} for b in blocks]}
    _apply(db, blocks, data, [], [], "fake", LedgerSummary())
    return db.execute("SELECT id FROM resume_items WHERE section='인턴경력'").fetchone()[0], blocks, data


def test_each_value_has_its_own_source(db, tmp_path):
    from app.services.ledger import evidence
    mid, _, _ = internship(db, tmp_path)
    row = resume.items(db)["인턴경력"][0]
    resume.save_item(db, mid, "인턴경력", row | {"성과": "조사 시간 20% 단축"})
    fields = evidence.view(db, "item", mid)
    company = fields["회사명"]["evidence"]
    work = fields["담당업무"]["evidence"]
    assert {x["file"] for e in company for x in e["locations"]} == {"수료증.txt"}
    assert {x["file"] for e in work for x in e["locations"]} == {"자소서.txt"}
    assert fields["시작일"]["status"] == "unverified"
    assert fields["성과"]["status"] == "confirmed"
    assert fields["성과"]["evidence"][0]["source"] == "manual"
    assert fields["회사명"]["status"] == "located"  # 줄 저장만으로 다른 칸을 확인 처리하지 않는다


def test_repeat_conflict_and_correction_keep_history(db, tmp_path):
    from app.services.ledger import evidence
    mid, blocks, data = internship(db, tmp_path)
    before = db.execute("SELECT COUNT(*) FROM value_evidence").fetchone()[0]
    _apply(db, blocks, data, [], [], "fake", LedgerSummary())
    assert db.execute("SELECT COUNT(*) FROM value_evidence").fetchone()[0] == before
    row = resume.items(db)["인턴경력"][0]
    resume.save_item(db, mid, "인턴경력", row | {"담당업무": "공시 자료 조사"})
    field = evidence.view(db, "item", mid)["담당업무"]
    assert field["status"] == "confirmed" and len(field["history"]) == 1
    items.reset(db)
    assert evidence.view(db, "item", mid)["담당업무"] == field


def test_invalid_quote_never_becomes_a_source(db, tmp_path):
    from app.services.ledger import evidence
    mid, blocks, _ = internship(db, tmp_path)
    evidence.capture(db, "item", mid, {"부서": "기획"},
                     {"부서": [{"b": blocks[0]["b"], "quote": "없는 문장"}]}, blocks)
    assert not db.execute("SELECT 1 FROM value_evidence WHERE field='부서'").fetchone()


def test_period_conflict_keeps_sources_on_new_row(db, tmp_path):
    from app.services.ledger import evidence
    mid, blocks, _ = internship(db, tmp_path)
    _apply(db, blocks, {"row_updates": [{"to": f"R{mid}",
        "fields": {"회사명": "가상증권", "시작일": "2026-01", "담당업무": "시장 자료 조사"},
        "evidence": {"담당업무": [{"b": next(b["b"] for b in blocks if b["file"] == "자소서.txt"),
                                "quote": "시장 자료 조사"}]}}]}, [], [{"id": mid}], "fake", LedgerSummary())
    other = db.execute("SELECT id FROM resume_items WHERE id != ?", (mid,)).fetchone()[0]
    assert evidence.view(db, "item", other)["담당업무"]["status"] == "located"
    assert evidence.view(db, "item", mid)["시작일"]["value"] == "2025-01"


def test_upgrade_does_not_invent_field_sources(tmp_path):
    from app.db import connect, list_migrations, migrate
    from app.services.ledger import evidence
    conn = connect(tmp_path / "old.db")
    for number, path in list_migrations():
        if number > 37:
            break
        conn.executescript(path.read_text(encoding="utf-8"))
    conn.execute("PRAGMA user_version=37")
    mid = conn.execute("INSERT INTO resume_items(section,data_json) VALUES ('인턴경력', ?)",
                       (json.dumps({"회사명": "가상증권"}),)).lastrowid
    items.link(conn, mid, "legacy-paragraph")
    conn.commit()
    migrate(conn)
    migrate(conn)
    assert evidence.view(conn, "item", mid)["회사명"]["status"] == "unverified"
    assert conn.execute("SELECT COUNT(*) FROM item_sources").fetchone()[0] == 1
    conn.close()


def test_reset_preserves_ai_evidence_and_hidden_rows(db, tmp_path):
    from app.services.ledger import evidence
    mid, _, _ = internship(db, tmp_path)
    before = evidence.view(db, "item", mid)
    items.reset(db)
    assert evidence.view(db, "item", mid) == before
    resume.delete_item(db, mid)
    items.reset(db)
    assert db.execute("SELECT source FROM resume_items WHERE id=?", (mid,)).fetchone()[0] == "hidden"
    assert evidence.view(db, "item", mid) == before


def test_dedupe_transfers_evidence_before_deleting(db, tmp_path):
    from app.services.ledger import evidence
    mid, blocks, _ = internship(db, tmp_path)
    copy = db.execute("INSERT INTO resume_items(section,data_json) SELECT section,data_json FROM resume_items WHERE id=?",
                      (mid,)).lastrowid
    evidence.capture(db, "item", copy, {"회사명": "가상증권"},
                     {"회사명": [{"b": next(b["b"] for b in blocks if b["file"] == "자소서.txt"), "quote": "가상증권"}]}, blocks)
    assert items.dedupe(db) == 1
    assert len(evidence.view(db, "item", mid)["회사명"]["evidence"]) == 2
    assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_manual_merge_keeps_conflicting_values_as_history(db):
    from app.services.ledger import evidence
    a = resume.save_item(db, None, "인턴경력", {"회사명": "가상증권", "부서": "조사"})
    b = resume.save_item(db, None, "인턴경력", {"회사명": "가상증권", "부서": "기획"})
    assert resume.merge_items(db, a, [b]) == 1
    fields = evidence.view(db, "item", a)
    # 합친 문구 전체를 사람이 직접 쓴 사실로 승격하지 않는다. 각 조각의 근거만 「일부」로 보인다.
    assert fields["부서"]["value"] == "조사 / 기획"
    assert fields["부서"]["status"] == "partial"
    assert {e["value"] for e in fields["부서"]["evidence"]} == {"조사", "기획"}
    assert evidence.view(db, "item", b)["부서"]["status"] == "confirmed"


def test_question_answer_tracks_only_answered_value(db):
    from app.services.ledger import evidence
    from app.services.questions.experience import answer
    eid = db.execute("INSERT INTO experiences(title) VALUES ('가상증권 인턴')").lastrowid
    qid = db.execute("INSERT INTO questions(origin,origin_id,text,field,missing) VALUES ('experience',?,'성과는요?','result','성과')",
                     (eid,)).lastrowid
    answer(db, qid, "조사 시간을 20% 줄였어요")
    fields = evidence.view(db, "experience", eid)
    assert fields["title"]["status"] == "unverified"
    assert fields["result"]["status"] == "confirmed"
    assert fields["result"]["evidence"][0]["source_ref"] == str(qid)


def test_evidence_page_escapes_values_and_handles_missing(client):
    db = client.app.state.db
    mid = resume.save_item(db, None, "인턴경력", {"회사명": "<script>alert(1)</script>"})
    response = client.get(f"/ledger/evidence/item/{mid}")
    assert response.status_code == 200 and "값마다 연결된 근거" in response.text
    assert "<script>alert(1)</script>" not in response.text
    assert "직접 확인" in response.text
    assert client.get("/ledger/evidence/item/999999").status_code == 404
    assert client.get("/ledger/evidence/invalid/1").status_code == 404


def test_answer_appended_to_filled_story_field_is_partial(db):
    """이미 적힌 칸에 답을 덧붙이면 그 답 조각만 근거가 있다. 예전 글까지 확인한 것으로 보지 않는다."""
    from app.services.ledger import evidence
    from app.services.questions.experience import answer
    eid = db.execute("INSERT INTO experiences(title, result) VALUES ('가상증권 인턴', '보고서 작성')").lastrowid
    qid = db.execute("INSERT INTO questions(origin,origin_id,text,field,missing) VALUES ('experience',?,'성과는요?','result','성과')",
                     (eid,)).lastrowid
    answer(db, qid, "조사 시간을 20% 줄였어요")
    cell = evidence.view(db, "experience", eid)["result"]
    assert cell["value"].endswith("조사 시간을 20% 줄였어요")
    assert cell["status"] == "partial"
    assert [e["source"] for e in cell["evidence"]] == ["answer"] and not cell["history"]


def test_document_evidence_without_paragraph_is_not_counted(db, tmp_path):
    """자료 문단이 사라지면(파일 삭제·다시 읽기) 그 근거로 「원문 위치 연결」이라 하지 않는다."""
    from app.services.ledger import evidence
    mid, _, _ = internship(db, tmp_path)
    db.execute("DELETE FROM chunks")
    cell = evidence.view(db, "item", mid)["회사명"]
    assert cell["status"] == "unverified" and len(cell["evidence"]) == 1
