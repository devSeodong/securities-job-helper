"""설정 「다시 시작하기」: 장부만 비우기·앱 전체 초기화. 둘 다 백업부터, 원본 파일은 그대로(가짜 자료)."""

from __future__ import annotations

import zipfile

from app.db.settings import get_setting, set_setting
from app.services import reset
from app.services.ledger.update import ledger_view, pending_paragraphs, update_ledger
from tests.fake_llm import FakeLLM


def _setup(client, tmp_path):
    folder = tmp_path / "취업"
    folder.mkdir()
    (folder / "메모.txt").write_text("투자동아리에서 2차전지 기업분석을 맡았어요.\n\n카페 아르바이트에서 발주표를 엑셀로 바꿨어요.",
                                     encoding="utf-8")
    client.post("/materials/folder", data={"folder": str(folder)})
    db = client.app.state.db
    update_ledger(db, FakeLLM())
    db.execute("INSERT INTO postings(title, company) VALUES ('가짜 공고', '가짜증권')")
    set_setting(db, "ui.theme", "dark")
    set_setting(db, "ledger.auto", False)
    db.commit()
    assert ledger_view(db)["experiences"]
    return db, folder


def test_ledger_reset_keeps_materials_and_postings(client, tmp_path):
    db, folder = _setup(client, tmp_path)
    cached = db.execute("SELECT COUNT(*) FROM llm_cache").fetchone()[0]
    r = client.post("/settings/reset/ledger")
    assert "장부를 비웠어요" in r.text and "백업_" in r.text
    assert db.execute("SELECT COUNT(*) FROM experiences").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM resume_items").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM para_verdicts").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM llm_cache").fetchone()[0] < cached        # 장부 답 캐시도 지워 정말 새로 읽음
    assert db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] > 0               # 읽어 둔 자료는 그대로
    assert db.execute("SELECT COUNT(*) FROM postings").fetchone()[0] == 1
    assert get_setting(db, "materials.folder") and get_setting(db, "ledger.auto") is False
    assert pending_paragraphs(db)                                                       # 다음 정리 때 처음부터
    assert (folder / "메모.txt").is_file()
    llm = FakeLLM()
    update_ledger(db, llm)
    assert llm.prompts and ledger_view(db)["experiences"]


def test_full_reset_goes_back_to_first_run_with_backup(client, tmp_path):
    db, folder = _setup(client, tmp_path)
    paths = client.app.state.paths
    (paths.data_dir / "forms").mkdir(exist_ok=True)
    (paths.data_dir / "forms" / "양식.docx").write_bytes(b"PK fake")
    calls = db.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0]
    r = client.post("/settings/reset/all")
    assert "처음 상태로 되돌렸어요" in r.text
    for t in ("experiences", "resume_items", "chunks", "source_files", "postings", "llm_cache"):
        assert db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0, t
    assert db.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == calls      # 이번 달 호출 수는 남김
    assert get_setting(db, "materials.folder") is None and get_setting(db, "ui.theme") == "dark"
    assert not (paths.data_dir / "forms").exists()
    assert (folder / "메모.txt").read_text(encoding="utf-8").startswith("투자동아리")   # 원본은 그대로
    zips = sorted(paths.backups_dir.glob("백업_*.zip"))
    assert zips and "forms/양식.docx" in zipfile.ZipFile(zips[-1]).namelist()
    assert "다시 시작하기" in client.get("/settings").text


def test_reset_waits_while_ledger_runs(client, tmp_path):
    from app.services.ledger import update
    db, _ = _setup(client, tmp_path)
    with update.RUN_LOCK:
        r = client.post("/settings/reset/all")
    assert "도는 중이라" in r.text
    assert db.execute("SELECT COUNT(*) FROM experiences").fetchone()[0] > 0
    assert client.post("/settings/reset/what").status_code == 404


def test_settings_shows_backup_folder(client, paths):
    html = client.get("/settings").text
    assert str(paths.backups_dir) in html
    assert 'action="/settings/open/backups"' in html
    # 노션 카드는 노션에 로그인했을 때만 보여서 여기선 안 봄
