import re

import pytest

from app.services.ingest.inbox import InboxError, save_image, save_memo, unique_path

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 32


def test_memo_is_written_as_md(tmp_path):
    p = save_memo(tmp_path, "동아리 회계", "회비 장부 세 개를 하나로 합쳤다.")
    assert p.parent.name == "메모" and p.suffix == ".md" and "동아리 회계" in p.name
    text = p.read_text(encoding="utf-8-sig")
    assert "회비 장부 세 개를 하나로 합쳤다." in text


def test_memo_never_overwrites(tmp_path):
    a = save_memo(tmp_path, "같은 제목", "첫 번째")
    b = save_memo(tmp_path, "같은 제목", "두 번째")
    assert a != b and "(2)" in b.name
    assert "첫 번째" in a.read_text(encoding="utf-8-sig")


def test_memo_title_from_body_and_unsafe_chars(tmp_path):
    p = save_memo(tmp_path, "", "첫 줄이 제목\n둘째 줄")
    assert "첫 줄이 제목" in p.name
    p = save_memo(tmp_path, '../위험:*?"<>|', "내용")
    assert p.parent == tmp_path / "메모"
    assert not any(c in p.name for c in '/\\:*?"<>|')


def test_memo_heading_is_title(tmp_path):
    p = save_memo(tmp_path, "", "# 교내 해커톤\n\n## 한 일\n- 화면을 맡았다")
    assert "교내 해커톤" in p.name
    text = p.read_text(encoding="utf-8-sig")
    assert text.count("# 교내 해커톤") == 1 and "## 한 일" in text


def test_empty_memo_rejected(tmp_path):
    with pytest.raises(InboxError):
        save_memo(tmp_path, "제목", "   ")


def test_image_saved(tmp_path):
    p = save_image(tmp_path, "자격증.png", PNG)
    assert p.parent.name == "사진" and p.read_bytes() == PNG
    p2 = save_image(tmp_path, "image.png", PNG)  # 붙여넣기 이름
    assert "붙여넣기" in p2.name
    assert save_image(tmp_path, "사진.jpeg", JPG).suffix == ".jpg"


@pytest.mark.parametrize("name, data", [("a.exe", PNG), ("a.png", b"MZ" + b"\x00" * 30), ("a.png", b"")])
def test_bad_images_rejected(tmp_path, name, data):
    with pytest.raises(InboxError):
        save_image(tmp_path, name, data)


def test_unique_path(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    (tmp_path / "a (2).txt").write_text("x")
    assert unique_path(tmp_path, "a.txt").name == "a (3).txt"


# 화면 흐름 ----------------------------------------------------------------

def _connect(client, tmp_path):
    folder = tmp_path / "취업"
    folder.mkdir()
    client.post("/materials/folder", data={"folder": str(folder)})
    return folder


def test_memo_flow_reads_immediately(client, tmp_path):
    folder = _connect(client, tmp_path)
    r = client.post("/materials/memo", data={"title": "편의점 알바", "body": "재고 관리 표를 만들어 폐기율을 10% 줄였어요."})
    assert r.status_code == 200 and "메모를 폴더에 저장하고 읽었어요" in r.text
    assert len(list((folder / "메모").glob("*.md"))) == 1
    db = client.app.state.db
    assert "폐기율을 10% 줄였어요" in " ".join(x[0] for x in db.execute("SELECT text_clean FROM chunks"))


def test_photo_flow(client, tmp_path):
    folder = _connect(client, tmp_path)
    r = client.post("/materials/photos", files=[("files", ("cert.png", PNG, "image/png"))])
    assert "사진 1장을" in r.text
    assert len(list((folder / "사진").glob("*.png"))) == 1
    st = client.app.state.db.execute("SELECT status FROM source_files WHERE kind='image'").fetchone()[0]
    assert st == "ocr_check"


def test_memo_without_folder(client):
    r = client.post("/materials/memo", data={"title": "t", "body": "b"})
    assert "먼저 취업 폴더를 골라 주세요" in r.text


def test_memo_drops_unfilled_frame_lines(tmp_path):
    p = save_memo(tmp_path, "해커톤", "## 해커톤\n- 기간: 2024-05\n- 소속(회사·학교·기관): ［모름］\n- 내 역할: \n### 한 일\n- 화면\n- ")
    text = p.read_text(encoding="utf-8-sig")
    assert "기간: 2024-05" in text and "- 화면" in text
    assert "모름" not in text and "내 역할" not in text


# 메모 첨부 ----------------------------------------------------------------

from app.services.ingest import inbox  # noqa: E402


def _staged(tmp_path, files):
    st = tmp_path / "staging"
    token, errors = inbox.stage(st, None, files)
    assert not errors
    return inbox.staged(st, token)


def test_memo_with_attachments_is_one_bundle(tmp_path):
    files = _staged(tmp_path, [("수료증.pdf", b"%PDF-1.4 x"), ("image.png", PNG)])
    p = save_memo(tmp_path / "취업", "교내 해커톤", "화면을 맡았다", files)
    adir = p.parent / (p.stem + "_첨부")
    assert sorted(x.suffix for x in adir.iterdir()) == [".pdf", ".png"]
    text = p.read_text(encoding="utf-8-sig")
    assert "## 첨부" in text and f"(<{adir.name}/수료증.pdf>)" in text
    assert inbox.attached_to(adir / "수료증.pdf") == p.name   # 장부가 그 메모의 첨부로 읽는다
    assert inbox.attached_to(p) is None
    assert not files[0].exists()                              # 맡긴 파일은 옮겨졌다


def test_attachments_only_or_title_only(tmp_path):
    d = save_memo(tmp_path / "취업", "", "", _staged(tmp_path, [("성적표.pdf", b"%PDF-1.7")]))
    assert d.is_dir() and d.name == "첨부" and len(list(d.iterdir())) == 1
    p = save_memo(tmp_path / "취업", "토익 성적", "", _staged(tmp_path, [("toeic.png", PNG)]))
    assert p.suffix == ".md" and p.read_text(encoding="utf-8-sig").startswith("# 토익 성적")
    with pytest.raises(InboxError):
        save_memo(tmp_path / "취업", "제목만", "", [])


@pytest.mark.parametrize("name,data", [("가짜.pdf", b"MZ..."), ("run.exe", b"MZ"), ("글.txt", b"\x00\x01bin"), ("빈.pdf", b"")])
def test_attachment_checks(tmp_path, name, data):
    _token, errors = inbox.stage(tmp_path / "s", None, [(name, data)])
    assert errors


def test_memo_attachment_flow_and_ledger_label(client, tmp_path):
    from app.services.ledger.update import _pending
    folder = _connect(client, tmp_path)
    r = client.post("/materials/memo", data={"title": "편의점 알바", "body": "재고 표를 만들었어요."},
                    files=[("files", ("근무확인.txt", "근무 기간 2023-01 ~ 2023-06".encode(), "text/plain"))])
    assert "첨부 1개를 같이 묶었어요" in r.text
    db = client.app.state.db
    labels = {p["file"] for p in _pending(db, "rows")}
    assert any("편의점 알바.md 의 첨부 근무확인.txt" in x for x in labels), labels


def test_attachments_only_flow(client, tmp_path):
    folder = _connect(client, tmp_path)
    r = client.post("/materials/memo", data={"title": "", "body": ""}, files=[("files", ("cert.png", PNG, "image/png"))])
    assert "첨부 1개를 폴더의 첨부/" in r.text
    assert len(list((folder / "첨부").iterdir())) == 1


def test_bad_attachment_keeps_memo_and_good_files(client, tmp_path):
    folder = _connect(client, tmp_path)
    r = client.post("/materials/memo", data={"title": "", "body": "적은 글"},
                    files=[("files", ("ok.png", PNG, "image/png")), ("files", ("x.exe", b"MZ", "application/octet-stream"))])
    assert "이 형식은 넣을 수 없어요" in r.text and "적은 글" in r.text and "ok.png" in r.text
    assert not (folder / "메모").exists()
    token = re.search(r'name="att" value="([0-9a-f]{32})"', r.text).group(1)
    r = client.post("/materials/memo", data={"title": "", "body": "적은 글", "att": token, "drop": "ok.png"})   # 뺀 첨부는 안 들어간다
    assert "메모를 폴더에 저장하고 읽었어요" in r.text and not list((folder / "메모").glob("*_첨부"))
