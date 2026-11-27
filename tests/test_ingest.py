import os

import pytest

from app.services.ingest.extract import NeedsOcr, extract
from app.services.ingest.pipeline import materials_overview, read_folder
from app.services.ingest.scan import scan_folder
from tests.fixtures import (
    ESSAY, FAKE_ADDRESS, FAKE_EMAIL, FAKE_PHONE, FAKE_RRN,
    make_blank_pdf, make_docx, make_hwpx, make_pdf,
)


@pytest.fixture
def folder(tmp_path):
    d = tmp_path / "취업"
    d.mkdir()
    return d


def all_text(db):
    return "\n".join(r[0] for r in db.execute("SELECT text_clean FROM chunks"))


# 스캔 · 변경 감지 ------------------------------------------------------

def test_scan_adds_supported_files_only(db, folder):
    make_docx(folder / "a.docx")
    (folder / "memo.xyz").write_text("모르는 형식", encoding="utf-8")
    (folder / "~$a.docx").write_bytes(b"temp")
    r = scan_folder(db, folder)
    assert len(r.added) == 1
    assert r.unsupported == ["memo.xyz"]  # 조용히 버리지 않고 알린다


def test_unchanged_file_is_not_reread(db, folder):
    make_docx(folder / "a.docx")
    read_folder(db, folder)
    s = read_folder(db, folder)
    assert s.read == 0
    assert len(s.scan.unchanged) == 1


def test_changed_file_is_reread(db, folder):
    p = make_docx(folder / "a.docx")
    read_folder(db, folder)
    import docx
    d = docx.Document(p)
    d.add_paragraph("새로 추가한 문단입니다. 결과를 숫자로 적었습니다.")
    d.save(p)
    os.utime(p, (p.stat().st_atime, p.stat().st_mtime + 10))
    s = read_folder(db, folder)
    assert s.scan.changed and s.read == 1
    assert "새로 추가한 문단" in all_text(db)


def test_duplicate_content_is_skipped(db, folder):
    make_docx(folder / "a.docx")
    (folder / "a_복사본.docx").write_bytes((folder / "a.docx").read_bytes())
    s = read_folder(db, folder)
    assert s.read == 1 and len(s.scan.duplicates) == 1


def test_removed_file_is_forgotten(db, folder):
    p = make_docx(folder / "a.docx")
    read_folder(db, folder)
    p.unlink()
    s = read_folder(db, folder)
    assert s.scan.removed == 1
    assert db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 0


def test_original_removed_requeues_duplicate(db, folder):
    make_docx(folder / "a.docx")
    (folder / "b.docx").write_bytes((folder / "a.docx").read_bytes())
    read_folder(db, folder)
    (folder / "a.docx").unlink()
    s = read_folder(db, folder)
    assert s.read == 1
    assert ESSAY[:10] in all_text(db)


def test_original_file_is_never_modified(db, folder):
    p = make_docx(folder / "a.docx")
    before = p.read_bytes()
    read_folder(db, folder)
    assert p.read_bytes() == before


# 추출 -------------------------------------------------------------------

def test_docx_keeps_table_rows(folder):
    blocks = extract(make_docx(folder / "a.docx"), "docx")
    tables = [b.text for b in blocks if b.is_table]
    assert f"휴대폰 | {FAKE_PHONE}" in tables


def test_hwpx_paragraphs_and_tables(folder):
    blocks = extract(make_hwpx(folder / "a.hwpx"), "hwpx")
    assert blocks[0].text == "자기소개서"
    assert any(b.is_table and FAKE_PHONE in b.text for b in blocks)
    assert any(b.text == ESSAY for b in blocks)


def test_pdf_text_layer(folder):
    blocks = extract(make_pdf(folder / "a.pdf"), "pdf")
    assert "흩어진 장부" in " ".join(b.text for b in blocks)


def test_scanned_pdf_needs_ocr(folder):
    with pytest.raises(NeedsOcr):
        extract(make_blank_pdf(folder / "scan.pdf"), "pdf")


def test_statuses_for_ocr_and_unsupported(db, folder):
    make_blank_pdf(folder / "scan.pdf")
    (folder / "old.hwp").write_bytes(b"\xd0\xcf\x11\xe0 fake hwp")
    s = read_folder(db, folder)
    assert s.ocr_check == 1 and s.errors == 1
    o = materials_overview(db)
    assert o["ocr_check"] == 1 and o["errors"] == 1


# 가리기 · 정리 -----------------------------------------------------------

@pytest.mark.parametrize("maker", [make_docx, make_hwpx, make_pdf])
def test_personal_info_never_reaches_chunks(db, folder, maker):
    maker(folder / f"a.{maker.__name__.split('_')[1]}")
    read_folder(db, folder)
    text = all_text(db)
    for secret in (FAKE_PHONE, FAKE_EMAIL, FAKE_RRN, "세종대로", "1203호", "1999년 01월 01일"):
        assert secret not in text
    assert "흩어진 장부" in text


def test_boilerplate_is_kept_but_not_sent(db, folder):
    make_docx(folder / "a.docx")
    read_folder(db, folder)
    assert "동의함" in all_text(db)  # 누락 0: 지우지 않는다
    row = db.execute("SELECT excluded FROM chunks WHERE text_clean LIKE '%동의함%'").fetchone()
    assert row[0] == "boilerplate"
