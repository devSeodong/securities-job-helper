"""파일 통째로 빼기. 가짜 자료만 쓴다."""

from app.services.ingest.pipeline import read_folder
from app.services.ledger import update as ledger_update
from app.services.ledger.update import ledger_view, pending_paragraphs, update_ledger
from tests.fake_llm import FakeLLM


def _setup(db, tmp_path):
    folder = tmp_path / "취업"
    folder.mkdir()
    (folder / "메모1.txt").write_text(
        "투자동아리에서 2차전지 기업분석을 맡았어요.\n\n카페 아르바이트에서 발주표를 엑셀로 바꿨어요.", encoding="utf-8")
    read_folder(db, folder)
    return db.execute("SELECT id FROM source_files").fetchone()[0]


def test_skip_file_hides_its_experiences_and_comes_back(db, tmp_path):
    from app.services.ingest.pipeline import set_file_skip
    fid = _setup(db, tmp_path)
    assert update_ledger(db, FakeLLM()).error is None
    assert len(ledger_view(db)["experiences"]) == 2
    assert set_file_skip(db, fid, True) == 2
    assert ledger_view(db)["experiences"] == [] and pending_paragraphs(db) == []
    assert set_file_skip(db, fid, False) == 2
    assert len(ledger_view(db)["experiences"]) == 2


def test_skipped_file_is_not_sent(db, tmp_path):
    from app.services.ingest.pipeline import set_file_skip
    fid = _setup(db, tmp_path)
    set_file_skip(db, fid, True)
    llm = FakeLLM()
    update_ledger(db, llm)
    assert llm.prompts == []


def test_skip_button_and_labels(client, tmp_path, monkeypatch):
    db = client.app.state.db
    folder = tmp_path / "f"
    folder.mkdir()
    (folder / "메모1.txt").write_text("투자동아리에서 2차전지 기업분석을 맡았어요.", encoding="utf-8")
    client.post("/materials/folder", data={"folder": str(folder)})
    fid = db.execute("SELECT id FROM source_files").fetchone()[0]
    r = client.get(f"/materials/files/{fid}")
    assert "이 파일 통째로 빼기" in r.text and "AI도 경험 아님" not in r.text
    r = client.post(f"/materials/files/{fid}/skip", data={"on": 1}, follow_redirects=True)
    assert "이 파일은 뺐어요" in r.text and "다시 넣기" in r.text
    assert "뺀 파일이에요" in client.get("/materials").text
    r = client.post(f"/materials/files/{fid}/skip", data={"on": 0}, follow_redirects=True)
    assert "다시 넣었어요" in r.text


def test_skipped_file_leaves_check_list(client, tmp_path):
    """뺀 파일은 「확인이 필요해요」(글자 인식·글자 없는 사진 등)에 다시 띄우지 않는다."""
    db = client.app.state.db
    folder = tmp_path / "f"
    folder.mkdir()
    (folder / "스캔안내.txt").write_text("투자동아리에서 2차전지 기업분석을 맡았어요.", encoding="utf-8")
    client.post("/materials/folder", data={"folder": str(folder)})
    fid = db.execute("SELECT id FROM source_files").fetchone()[0]
    db.execute("UPDATE source_files SET status = 'ocr_check' WHERE id = ?", (fid,))
    db.commit()
    assert "글자 인식이 필요해요" in client.get("/materials").text
    client.post(f"/materials/files/{fid}/skip", data={"on": 1})
    page = client.get("/materials").text
    check = page.split('id="check"')[1].split("확인된 정보")[0]
    assert "글자 인식이 필요해요" not in check and "스캔안내.txt" not in check
