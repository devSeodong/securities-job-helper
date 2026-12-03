"""F-32 폴더 정리하기: 장부 판정으로 갈 곳을 정하고, 옮기고, 빠진 파일 없이 맞추고, 되돌린다(가짜 자료, AI 없음)."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote

import pytest

from app.services.ingest import tidy
from app.services.ingest.pipeline import read_folder


def _write(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _folder(root: Path) -> None:
    _write(root / "잡동사니" / "해커톤.md", "# 해커톤\n\n가짜 해커톤에서 주식 추천 앱을 만들어 3등을 했다.\n\n"
           "발표 자료를 만들고 시연을 맡았다.\n\n인턴 때 배운 대시보드 기술을 이 해커톤에서 썼다.")
    _write(root / "메모" / "2026-01-02_인턴.md", "# 인턴\n\n가짜증권 인턴으로 리서치 자료를 정리했다.\n\n## 첨부\n- [수료.txt](<2026-01-02_인턴_첨부/수료.txt>)")
    _write(root / "메모" / "2026-01-02_인턴_첨부" / "수료.txt", "가짜증권 인턴 수료증. 인턴 기간 동안 리서치 업무를 했다.")
    _write(root / "자소서_가짜증권.txt", "지원 동기: 가짜 해커톤에서 주식 추천 앱을 만들며 증권업에 관심이 생겼다.")
    _write(root / "주요 서류.md", "자격증: 가짜기사 2024-05-01 취득")
    _write(root / "잡담.txt", "오늘 점심은 김치찌개였다.")
    _write(root / "새 파일.txt", "아직 장부가 안 읽은 새 파일이다.")
    _write(root / "노션" / "페이지.md", "노션에서 가져온 해커톤 이야기")
    (root / "압축.zip").write_bytes(b"PK\x03\x04 fake")
    _write(root / "~$임시.docx", "임시")


def _judge(db) -> dict:
    """가짜 장부: 경험 카드 두 개, 자격 줄 하나, 파일 문단마다 판정."""
    e1 = db.execute("INSERT INTO experiences(title, category, status) VALUES ('가짜 해커톤', '공모전·수상', 'ok')").lastrowid
    e2 = db.execute("INSERT INTO experiences(title, category, status) VALUES ('가짜증권 인턴', '경력·인턴', 'ok')").lastrowid
    item = db.execute("INSERT INTO resume_items(section, data_json, source) VALUES ('국가기술자격', '{}', 'ai')").lastrowid
    for c in db.execute("SELECT c.text_hash, c.text_clean, f.path FROM chunks c JOIN source_files f ON f.id = c.file_id").fetchall():
        name, text = Path(c["path"]).name, c["text_clean"]
        if name == "새 파일.txt":
            continue
        if "인턴" in text:
            row = ("evidence", e2, None)
        elif "해커톤" in text or "발표" in text:
            row = ("evidence", e1, None)
        elif "자격증" in text:
            row = ("evidence", None, item)
        else:
            row = ("none", None, None)
        db.execute("INSERT OR REPLACE INTO para_verdicts(text_hash, verdict, experience_id, item_id) VALUES (?,?,?,?)",
                   (c["text_hash"], *row))
    db.commit()
    return {"e1": e1, "e2": e2}


@pytest.fixture
def setup(client, tmp_path):
    root = tmp_path / "취준"
    _folder(root)
    client.post("/materials/folder", data={"folder": str(root)})
    db = client.app.state.db
    ids = _judge(db)
    return client, db, root.resolve(), ids


def test_plan_follows_the_ledger(setup):
    client, db, root, _ = setup
    plan = {u.rel: u for u in tidy.plan(db, root)}
    hack = plan["잡동사니/해커톤.md"]
    assert hack.dest == "경험/공모전·수상/가짜 해커톤" and "문단 3개" in hack.why
    assert hack.links == ["경험/경력·인턴/가짜증권 인턴"]          # 인턴 문단도 하나 있어 바로 가기
    memo = plan["메모/2026-01-02_인턴.md"]
    assert memo.dest == "경험/경력·인턴/가짜증권 인턴" and memo.attach == "메모/2026-01-02_인턴_첨부"
    assert memo.files == ["메모/2026-01-02_인턴.md", "메모/2026-01-02_인턴_첨부/수료.txt"]
    assert "메모/2026-01-02_인턴_첨부/수료.txt" not in plan           # 첨부는 메모와 한 묶음
    assert plan["자소서_가짜증권.txt"].dest == "자소서"
    assert plan["주요 서류.md"].dest.startswith("이력과 서류/")
    assert plan["잡담.txt"].dest == "보관함"
    assert not plan["새 파일.txt"].moves and "안 읽은" in plan["새 파일.txt"].why
    assert not plan["노션/페이지.md"].moves
    assert plan["압축.zip"].dest == "미분류"
    assert "~$임시.docx" not in plan
    # 모든 파일이 어느 묶음엔 들어 있다(누락 0)
    assert sorted(f for u in plan.values() for f in u.files) == sorted(tidy.inventory(root))


def test_run_moves_everything_and_keeps_db_paths(setup):
    client, db, root, _ = setup
    before = tidy.inventory(root)
    page = client.get("/materials/tidy")
    assert "옮길 곳을 정했어요" in page.text and "이대로 정리하기" in page.text
    r = client.post("/materials/tidy/run", data={"unit": ["잡담.txt"], "dest": ["보관함/잡담"]})
    assert "빠진 파일이 없어요" in r.text and "바로 가기 1개" in r.text
    after = tidy.inventory(root)
    assert len(after) == len(before) and sum(after.values()) == sum(before.values())
    assert (root / "경험/경력·인턴/가짜증권 인턴/2026-01-02_인턴.md").is_file()
    assert (root / "경험/경력·인턴/가짜증권 인턴/2026-01-02_인턴_첨부/수료.txt").is_file()
    assert (root / "보관함/잡담/잡담.txt").is_file()                 # 동생이 바꾼 갈 곳
    assert (root / "새 파일.txt").is_file() and (root / "노션/페이지.md").is_file()
    assert not (root / "잡동사니").exists() and not (root / "메모").exists()   # 빈 폴더만 지움
    link = root / "경험/경력·인턴/가짜증권 인턴/해커톤 (바로 가기).url"
    assert link.is_file() and "해커톤.md" in unquote(link.read_text(encoding="utf-8"))
    # DB 경로를 같이 고쳐서 다시 읽지 않고, 바로 가기는 자료로 안 친다
    s = read_folder(db, root)
    assert s.read == 0 and not s.scan.added and not s.scan.removed
    assert not any(u.endswith(".url") for u in s.scan.unsupported)
    # 첨부는 옮긴 뒤에도 그 메모의 첨부로 읽힌다
    from app.services.ingest.inbox import attached_to
    assert attached_to(root / "경험/경력·인턴/가짜증권 인턴/2026-01-02_인턴_첨부/수료.txt") == "2026-01-02_인턴.md"
    # 다시 열면 다 제자리
    assert not [u for u in tidy.plan(db, root) if u.moves and u.rel != "보관함/잡담/잡담.txt"]


def test_undo_puts_everything_back(setup):
    client, db, root, _ = setup
    before = tidy.inventory(root)
    client.post("/materials/tidy/run", data={})
    assert tidy.inventory(root) != before
    r = client.post("/materials/tidy/undo")
    assert "원래 자리로 돌려놨어요" in r.text
    assert tidy.inventory(root) == before
    assert not list(root.rglob("*.url")) and not (root / "경험").exists()
    s = read_folder(db, root)
    assert s.read == 0 and not s.scan.added
    assert 'action="/materials/tidy/undo"' not in client.get("/materials/tidy").text


def test_mismatch_rolls_back(setup, monkeypatch):
    client, db, root, _ = setup
    before = tidy.inventory(root)
    monkeypatch.setattr(tidy, "_remap", lambda before, moves: {})    # 옮긴 뒤 목록이 맞지 않는 척
    r = client.post("/materials/tidy/run", data={})
    assert "모두 되돌렸어요" in r.text
    assert tidy.inventory(root) == before


def test_name_clash_keeps_md_and_attachment_together(setup):
    client, db, root, _ = setup
    _write(root / "경험/경력·인턴/가짜증권 인턴/2026-01-02_인턴.md", "이미 있는 같은 이름")
    tidy.run(db, root, client.app.state.paths.data_dir, {})
    d = root / "경험/경력·인턴/가짜증권 인턴"
    assert (d / "2026-01-02_인턴 (2).md").is_file() and (d / "2026-01-02_인턴 (2)_첨부/수료.txt").is_file()
    assert (d / "2026-01-02_인턴.md").read_text(encoding="utf-8") == "이미 있는 같은 이름"


def test_dest_must_stay_inside_folder():
    assert tidy.clean_dest(" 경험\\새 폴더/ ") == "경험/새 폴더"
    assert tidy.clean_dest("") == ""
    for bad in ("../밖", "C:\\Windows", "경험/../../밖"):
        with pytest.raises(tidy.TidyError):
            tidy.clean_dest(bad)
