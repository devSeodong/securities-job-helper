"""F-01 폴더 자동 감시."""

import time

from app.db.settings import set_setting
from app.services.ingest.watch import FolderWatcher, snapshot
from tests.fixtures import make_docx


def wait_for(cond, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_snapshot_skips_temp_and_hidden(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    (tmp_path / "~$임시.docx").write_text("x")
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "b.txt").write_text("x")
    assert [p.rsplit("/", 1)[-1].rsplit("\\", 1)[-1] for p in snapshot(tmp_path)] == ["a.txt"]


def test_catch_up_then_watch(db, paths, tmp_path):
    folder = tmp_path / "취업"
    folder.mkdir()
    make_docx(folder / "지원서.docx")
    set_setting(db, "materials.folder", str(folder))
    db.commit()

    w = FolderWatcher(paths.db_path, interval=0.05, quiet=0.2)
    w.start()
    try:
        # 켤 때 따라잡기: 기다리지 않고 바로 읽는다
        assert wait_for(lambda: w.version == 1)
        assert db.execute("SELECT status FROM source_files").fetchone()[0] == "read"

        # 켜진 동안: 새 파일이 생기면 잠잠해진 뒤 읽는다
        (folder / "메모.txt").write_text("동아리에서 회계를 맡아 30명 회비를 정리했어요.", encoding="utf-8")
        assert wait_for(lambda: w.version == 2)
        assert db.execute("SELECT COUNT(*) FROM source_files WHERE status='read'").fetchone()[0] == 2

        # 지우면 기록에서도 빠진다
        (folder / "메모.txt").unlink()
        assert wait_for(lambda: w.version == 3)
        assert db.execute("SELECT COUNT(*) FROM source_files").fetchone()[0] == 1
        assert w.state()["status"] == "watching"
    finally:
        w.stop()
    assert w.state()["status"] == "off"


def test_debounce_waits_for_quiet(db, paths, tmp_path):
    folder = tmp_path / "f"
    folder.mkdir()
    set_setting(db, "materials.folder", str(folder))
    db.commit()
    w = FolderWatcher(paths.db_path, interval=0.05, quiet=0.6)
    w.start()
    try:
        assert wait_for(lambda: w.state()["status"] == "watching")
        # 저장 중처럼 계속 바뀌는 동안은 읽지 않는다
        target = folder / "a.txt"
        for i in range(6):
            target.write_text("경험 " * (i + 1), encoding="utf-8")
            time.sleep(0.15)
        assert w.version == 0
        assert wait_for(lambda: w.version == 1)
    finally:
        w.stop()


def test_status_endpoint(client):
    r = client.get("/materials/status")
    assert r.json()["status"] == "off" and r.json()["version"] == 0
