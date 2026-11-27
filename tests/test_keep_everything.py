"""누락 0 원칙: 지우지 않기, 텍스트 사본, 형식 추가, 동생의 선택 유지."""

import os
import struct

from app.services.ingest.extract import extract, hwp_para_text, hwp_records
from app.services.ingest.pipeline import (
    file_detail, materials_overview, read_folder, set_chunk_excluded, set_send_raw,
)
from tests.fixtures import ESSAY, FAKE_PHONE, make_docx, make_pdf


def test_text_copy_is_saved_unmasked_but_chunks_are_masked(db, tmp_path):
    make_docx(tmp_path / "a.docx")
    read_folder(db, tmp_path)
    fid = db.execute("SELECT id FROM source_files").fetchone()[0]
    d = file_detail(db, fid)
    assert FAKE_PHONE in d["text_copy"]  # 사본은 원문 그대로 (내 PC 에만)
    assert all(FAKE_PHONE not in c["text_clean"] for c in d["chunks"])
    assert d["file"]["raw_chars"] > d["file"]["sent_chars"] > 0


def test_every_paragraph_is_stored(db, tmp_path):
    make_docx(tmp_path / "a.docx")
    read_folder(db, tmp_path)
    fid = db.execute("SELECT id FROM source_files").fetchone()[0]
    copy_paras = file_detail(db, fid)["text_copy"].split("\n\n")
    assert db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == len(copy_paras)


def test_user_include_survives_reread(db, tmp_path):
    p = make_docx(tmp_path / "a.docx")
    read_folder(db, tmp_path)
    cid = db.execute("SELECT id FROM chunks WHERE excluded = 'boilerplate'").fetchone()[0]
    set_chunk_excluded(db, cid, False)

    import docx
    d = docx.Document(p)
    d.add_paragraph("새 문단")
    d.save(p)
    os.utime(p, (p.stat().st_atime, p.stat().st_mtime + 10))
    read_folder(db, tmp_path)
    assert db.execute("SELECT COUNT(*) FROM chunks WHERE excluded = 'boilerplate'").fetchone()[0] == 0


def test_user_exclude_survives_reread(db, tmp_path):
    make_docx(tmp_path / "a.docx")
    read_folder(db, tmp_path)
    cid = db.execute("SELECT id FROM chunks WHERE text_clean LIKE '%흩어진 장부%'").fetchone()[0]
    set_chunk_excluded(db, cid, True)
    fid = db.execute("SELECT id FROM source_files").fetchone()[0]
    db.execute("UPDATE source_files SET status = 'new' WHERE id = ?", (fid,))
    read_folder(db, tmp_path)
    assert db.execute("SELECT excluded FROM chunks WHERE text_clean LIKE '%흩어진 장부%'").fetchone()[0] == "user"


def test_send_raw_switch(db, tmp_path):
    make_docx(tmp_path / "a.docx")
    read_folder(db, tmp_path)
    fid = db.execute("SELECT id FROM source_files").fetchone()[0]
    before = file_detail(db, fid)["kept_ratio"]
    set_send_raw(db, fid, True)
    assert db.execute("SELECT COUNT(*) FROM chunks WHERE excluded IS NOT NULL").fetchone()[0] == 0
    assert file_detail(db, fid)["kept_ratio"] > before
    set_send_raw(db, fid, False)
    assert db.execute("SELECT COUNT(*) FROM chunks WHERE excluded = 'boilerplate'").fetchone()[0] == 1


def test_warning_when_excluded_paragraph_looks_like_experience(db, tmp_path):
    import docx
    d = docx.Document()
    d.add_paragraph("※ 저는 개인정보 동의서 양식을 30건 정리했습니다.")
    d.add_paragraph("개인정보 수집·이용에 대한 동의 ( V ) 동의함")
    d.save(tmp_path / "a.docx")
    read_folder(db, tmp_path)
    fid = db.execute("SELECT id FROM source_files").fetchone()[0]
    warns = file_detail(db, fid)["warnings"]
    assert len(warns) == 1 and "30건" in warns[0]["text_clean"]


def test_unsupported_files_are_reported(db, tmp_path):
    folder = tmp_path / "f"
    folder.mkdir()
    (folder / "old.doc").write_bytes(b"x")
    make_docx(folder / "a.docx")
    read_folder(db, folder)
    assert materials_overview(db)["unsupported"] == ["old.doc"]


def test_pdf_page_without_text_is_kept_and_flagged(db, tmp_path):
    from pypdf import PdfReader, PdfWriter
    a = make_pdf(tmp_path / "text.pdf")
    w = PdfWriter()
    w.append(PdfReader(str(a)))
    w.add_blank_page(width=595, height=842)
    out = tmp_path / "mixed.pdf"
    with out.open("wb") as f:
        w.write(f)
    a.unlink()
    s = read_folder(db, tmp_path)
    assert s.ocr_check == 1
    assert "흩어진 장부" in " ".join(r[0] for r in db.execute("SELECT text_clean FROM chunks"))


# 형식 ---------------------------------------------------------------------

def test_xlsx(tmp_path):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "활동"
    ws.append(["기간", "활동", "성과"])
    ws.append(["2024.03", "투자 동아리 회장", "회원 40명"])
    wb.save(tmp_path / "a.xlsx")
    texts = [b.text for b in extract(tmp_path / "a.xlsx", "etc")]
    assert "[시트] 활동" in texts
    assert "2024.03 | 투자 동아리 회장 | 회원 40명" in texts


def test_pptx(tmp_path):
    from pptx import Presentation
    from pptx.util import Inches
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "기업 분석 발표"
    tb = slide.shapes.add_textbox(Inches(1), Inches(2), Inches(5), Inches(1))
    tb.text_frame.text = "PSR 비교로 적정가 산정"
    slide.notes_slide.notes_text_frame.text = "팀장으로 발표함"
    prs.save(tmp_path / "a.pptx")
    texts = [b.text for b in extract(tmp_path / "a.pptx", "etc")]
    assert "기업 분석 발표" in texts and "PSR 비교로 적정가 산정" in texts
    assert "[발표자 노트] 팀장으로 발표함" in texts


def test_txt_cp949(tmp_path):
    (tmp_path / "memo.txt").write_bytes("첫 문단\n\n둘째 문단 경험".encode("cp949"))
    assert [b.text for b in extract(tmp_path / "memo.txt", "etc")] == ["첫 문단", "둘째 문단 경험"]


def _record(tag: int, payload: bytes) -> bytes:
    return struct.pack("<I", tag | (len(payload) << 20)) + payload


def test_hwp_record_parsing():
    # 글자, 8글자짜리 인라인 컨트롤(탭 9 제외), 줄바꿈을 섞은 PARA_TEXT
    text = "동아리 회장".encode("utf-16-le")
    ctrl = struct.pack("<H", 11) + b"\x00" * 14  # 확장 컨트롤 = 8 WCHAR
    body = text + ctrl + "으로 40명 운영".encode("utf-16-le") + struct.pack("<H", 13)
    data = _record(66, b"\x00" * 8) + _record(67, body)
    recs = list(hwp_records(data))
    assert [t for t, _ in recs] == [66, 67]
    assert hwp_para_text(recs[1][1]) == "동아리 회장으로 40명 운영"


def test_file_page(client, tmp_path):
    make_docx(tmp_path / "a.docx")
    client.post("/materials/folder", data={"folder": str(tmp_path)})
    fid = client.app.state.db.execute("SELECT id FROM source_files").fetchone()[0]
    r = client.get(f"/materials/files/{fid}")
    assert r.status_code == 200
    assert "AI에 보내요" in r.text and "텍스트 사본 보기" in r.text and "안내문" in r.text
    cid = client.app.state.db.execute("SELECT id FROM chunks WHERE excluded='boilerplate'").fetchone()[0]
    r = client.post(f"/chunks/{cid}/include")
    assert r.status_code == 200
    assert client.app.state.db.execute("SELECT excluded FROM chunks WHERE id=?", (cid,)).fetchone()[0] is None
    r = client.post(f"/materials/files/{fid}/send-raw", data={"on": 1})
    assert "켜짐" in r.text
