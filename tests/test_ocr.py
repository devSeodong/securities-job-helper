"""F-02 글자 인식: 사진·스캔 PDF 쪽을 글자로 옮긴다. 엔진은 가짜로 바꿔 끼운다."""

import io
import os
import sys
from pathlib import Path

import pytest

from app.db.settings import set_setting
from app.services.ingest import ocr
from app.services.ingest.ocr import OcrLine, line_uncertain, lines_to_paragraphs
from app.services.ingest.pipeline import file_detail, read_folder
from tests.fixtures import FAKE_PHONE


class FakeOcr:
    name = "fake"

    def __init__(self, lines):
        self.lines = lines
        self.calls = 0

    def recognize(self, data: bytes):
        self.calls += 1
        return list(self.lines)


def png_bytes(color=(255, 255, 255)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (40, 20), color).save(buf, "PNG")
    return buf.getvalue()


LINES = [
    OcrLine("투자자산운용사 합격증", 10, 10, 200, 20),
    OcrLine(f"연락처 {FAKE_PHONE}", 10, 34, 200, 20),          # 바로 다음 줄 → 같은 문단
    OcrLine("동아리에서 30명 회비를 관리했어요", 10, 100, 300, 20),  # 크게 벌어짐 → 새 문단
    OcrLine("ㅎㅏㄱ ㅈㅓㅁ #@$ ^^", 10, 124, 200, 20),            # 깨진 줄
]


@pytest.fixture
def fake_engine(monkeypatch):
    engine = FakeOcr(LINES)
    monkeypatch.setattr(ocr, "get_engine", lambda lang="ko": (engine, None))
    return engine


def test_line_uncertain():
    assert not line_uncertain("2026년 8월 투자자산운용사 취득 (금융투자협회)")
    assert not line_uncertain("TOEIC 905점 · 2024.01.20")
    assert line_uncertain("ㅎㅏㄱㄱㅛ")
    assert line_uncertain("@#$^ ^^ ~`` §¶")


def test_lines_to_paragraphs_groups_by_gap():
    paras = lines_to_paragraphs(list(reversed(LINES)))  # 순서가 섞여 와도 위→아래로
    assert [p[0] for p in paras] == [
        f"투자자산운용사 합격증 연락처 {FAKE_PHONE}",
        "동아리에서 30명 회비를 관리했어요 ㅎㅏㄱ ㅈㅓㅁ #@$ ^^",
    ]
    assert [p[1] for p in paras] == [False, True]


def test_photo_is_read_masked_and_flagged(db, tmp_path, fake_engine):
    folder = tmp_path / "f"
    (folder / "사진").mkdir(parents=True)
    (folder / "사진" / "자격증.png").write_bytes(png_bytes())
    s = read_folder(db, folder)
    assert s.read == 1
    f = db.execute("SELECT id, status, extract_method FROM source_files").fetchone()
    assert (f["status"], f["extract_method"]) == ("read", "ocr")
    rows = db.execute("SELECT text_clean, ocr, ocr_low_conf, masked FROM chunks ORDER BY para_idx").fetchall()
    assert len(rows) == 2 and all(r["ocr"] for r in rows)
    assert FAKE_PHONE not in rows[0]["text_clean"] and rows[0]["masked"]  # 사진 속 연락처도 가린다
    assert [r["ocr_low_conf"] for r in rows] == [0, 1]
    # 텍스트 사본에는 원문 그대로
    assert FAKE_PHONE in db.execute("SELECT text FROM source_texts").fetchone()[0]
    assert file_detail(db, f["id"])["low_conf"] == 1


def test_same_image_is_not_recognized_twice(db, tmp_path, fake_engine):
    folder = tmp_path / "f"
    folder.mkdir()
    (folder / "a.png").write_bytes(png_bytes())
    (folder / "b.png").write_bytes(png_bytes((250, 250, 250)))
    read_folder(db, folder)
    assert fake_engine.calls == 2
    db.execute("UPDATE source_files SET status = 'new'")
    db.commit()
    read_folder(db, folder)  # 다시 읽어도 캐시에서
    assert fake_engine.calls == 2


def test_photo_without_text(db, tmp_path, monkeypatch):
    monkeypatch.setattr(ocr, "get_engine", lambda lang="ko": (FakeOcr([]), None))
    folder = tmp_path / "f"
    folder.mkdir()
    (folder / "수상사진.jpg").write_bytes(png_bytes())
    read_folder(db, folder)
    f = db.execute("SELECT status, extract_method FROM source_files").fetchone()
    assert (f["status"], f["extract_method"]) == ("read", "ocr_empty")


def test_scanned_pdf_page(db, tmp_path, fake_engine):
    from PIL import Image
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    folder = tmp_path / "f"
    folder.mkdir()
    pdf = folder / "스캔_성적표.pdf"
    c = canvas.Canvas(str(pdf))
    c.drawImage(ImageReader(Image.new("RGB", (200, 100), "white")), 50, 600, 200, 100)
    c.save()
    read_folder(db, folder)
    f = db.execute("SELECT status, extract_method FROM source_files").fetchone()
    assert (f["status"], f["extract_method"]) == ("read", "ocr")
    pages = {r[0] for r in db.execute("SELECT page FROM chunks")}
    assert pages == {1}


def test_without_engine_photo_waits(db, tmp_path, monkeypatch):
    monkeypatch.setattr(ocr, "get_engine", lambda lang="ko": (None, "한국어 글자 인식 기능이 없어요."))
    folder = tmp_path / "f"
    folder.mkdir()
    (folder / "a.png").write_bytes(png_bytes())
    read_folder(db, folder)
    assert db.execute("SELECT status FROM source_files").fetchone()[0] == "ocr_check"


def test_page_shows_ocr_checks(client, tmp_path, fake_engine):
    folder = tmp_path / "f"
    folder.mkdir()
    (folder / "자격증.png").write_bytes(png_bytes())
    r = client.post("/materials/folder", data={"folder": str(folder)})
    assert "확실하지 않은 파일이 1개" in r.text
    fid = client.app.state.db.execute("SELECT id FROM source_files").fetchone()[0]
    r = client.get(f"/materials/files/{fid}")
    assert "글자 확인" in r.text and "원본 사진" in r.text
    img = client.get(f"/materials/files/{fid}/original")
    assert img.status_code == 200 and img.content[:4] == b"\x89PNG"


def test_get_engine_on_linux():
    if sys.platform in ("win32", "darwin"):
        pytest.skip("윈도우·맥에서는 실제 엔진을 쓴다")
    engine, reason = ocr.get_engine()
    assert engine is None and "Windows" in reason


def test_low_vision_confidence_is_flagged():
    paras = lines_to_paragraphs([OcrLine("투자동아리 발표", 0, 0, 100, 20, conf=0.3)])
    assert paras == [("투자동아리 발표", True)]


KOREAN_PNG = Path(__file__).parent / "assets" / "ocr_korean.png"  # 「투자동아리 기업분석 발표 / TOEIC 905점 2026년」


@pytest.mark.skipif(sys.platform not in ("win32", "darwin"), reason="운영체제 내장 OCR")
def test_real_engine_reads_korean():
    """실제 내장 OCR 로 한글 이미지를 읽는다.

    SJH_REQUIRE_KO_OCR=1 이면(윈도우 한글 OCR CI) 엔진이 없을 때 실패로 본다. 아니면 건너뛴다.
    """
    engine, reason = ocr.get_engine()
    if engine is None:
        if os.environ.get("SJH_REQUIRE_KO_OCR"):
            pytest.fail(f"한국어 글자 인식을 쓸 수 없어요: {reason}")
        pytest.skip(reason)
    lines = engine.recognize(KOREAN_PNG.read_bytes())
    text = " ".join(ln.text for ln in lines).replace(" ", "")
    assert "투자동아리" in text and "기업분석" in text
    assert "905" in text and "2026" in text
    paras = lines_to_paragraphs(lines)
    assert 1 <= len(paras) <= 2


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 내장 OCR")
def test_windows_ocr_reads_english_text():
    """실제 Windows OCR 경로 확인. CI 러너에는 영어 OCR 이 있어서 영어로 확인한다."""
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (900, 200), "white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 64)
    except OSError:
        font = ImageFont.load_default()
    draw.text((30, 60), "HELLO OCR 2026", fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    try:   # 영어 글자 인식 언어 팩이 없으면 엔진을 만들 때 바로 알린다
        lines = ocr.WindowsOcr("en-US").recognize(buf.getvalue())
    except ocr.OcrUnavailable as e:   # 영어 글자 인식 언어 팩이 없는 PC(회사 PC 등)
        pytest.skip(str(e))
    text = " ".join(ln.text for ln in lines)
    assert "HELLO" in text and "2026" in text
    assert lines[0].h > 0
