"""F-02 텍스트 추출.

파일을 Block(쪽, 텍스트, 표 여부) 목록으로 바꾼다. 서식은 버리고 표는 행 단위로 남긴다.

- PDF: pypdf 텍스트 레이어. 글자가 없는 쪽은 needs_ocr 블록으로 남기고, 전부 비었으면 NeedsOcr.
- DOCX: 문단 + 표(행마다 '칸 | 칸').
- HWPX: Contents/section*.xml 의 문단·표.
- HWP(구 형식): OLE 안의 BodyText 레코드에서 문단 텍스트.
- XLSX: 시트별 행마다 '칸 | 칸'. PPTX: 슬라이드별 텍스트 상자·표·발표자 노트.
- TXT·MD: 그대로.
- 이미지·스캔 PDF 쪽: 글자 인식 엔진(ocr.py)이 있으면 OCR, 없으면 NeedsOcr / needs_ocr 표시.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

MIN_CHARS_PER_PAGE = 20  # 이보다 적으면 스캔본으로 본다


@dataclass
class Block:
    page: int | None
    text: str
    is_table: bool = False
    needs_ocr: bool = False  # 글자가 없어 OCR 로 다시 읽어야 하는 쪽
    ocr: bool = False        # OCR 로 읽은 글자
    low_conf: bool = False   # OCR 결과가 확실하지 않은 줄이 있음


class ExtractError(Exception):
    """읽을 수 없는 파일."""


class NeedsOcr(ExtractError):
    """텍스트 레이어가 없어 OCR 이 필요한 파일."""


class Unsupported(ExtractError):
    """아직 지원하지 않는 형식."""


class NoText(ExtractError):
    """글자가 없는 사진. 버리지 않고 「어떤 경험인지 메모해 주세요」로 알린다."""


def extract(path: Path, kind: str, ocr=None) -> list[Block]:
    """ocr: 글자 인식 엔진(ocr.OcrEngine). None 이면 사진·스캔 쪽은 OCR 필요로 표시만 한다."""
    path = Path(path)
    if kind == "pdf":
        return extract_pdf(path, ocr)
    if kind == "docx":
        return extract_docx(path)
    if kind == "hwpx":
        return extract_hwpx(path)
    if kind == "hwp":
        return extract_hwp(path)
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        return extract_xlsx(path)
    if suffix == ".pptx":
        return extract_pptx(path)
    if suffix in (".txt", ".md"):
        return extract_text_file(path)
    if kind == "image":
        if ocr is None:
            raise NeedsOcr("이미지 파일은 OCR 로 읽어야 해요.")
        blocks = ocr_blocks(ocr, path.read_bytes(), page=None)
        if not blocks:
            raise NoText("사진에서 글자를 찾지 못했어요.")
        return blocks
    raise Unsupported(f"아직 읽을 수 없는 형식이에요: {kind}")


# PDF ------------------------------------------------------------------

def ocr_blocks(ocr, data: bytes, page: int | None) -> list[Block]:
    from app.services.ingest.ocr import OcrUnavailable, lines_to_paragraphs

    try:
        lines = ocr.recognize(data)
    except OcrUnavailable as e:
        raise NeedsOcr(str(e)) from e
    return [Block(page=page, text=t, ocr=True, low_conf=u) for t, u in lines_to_paragraphs(lines)]


def _ocr_pdf_page(ocr, page, no: int) -> list[Block]:
    """스캔 쪽: 쪽 안에 든 이미지를 꺼내 OCR 한다(스캔본은 보통 쪽마다 이미지 1장)."""
    out: list[Block] = []
    try:
        images = list(page.images)
    except Exception:  # 이미지를 꺼낼 수 없는 쪽
        return out
    for img in images:
        out.extend(ocr_blocks(ocr, img.data, page=no))
    return out


def extract_pdf(path: Path, ocr=None) -> list[Block]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(str(path))
    except PdfReadError as e:
        raise ExtractError(f"PDF 를 열 수 없어요: {e}") from e

    blocks: list[Block] = []
    for no, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        if len(text.strip()) >= MIN_CHARS_PER_PAGE:
            blocks.append(Block(page=no, text=text))
            continue
        # 쪽을 버리지 않는다. 남은 글자도 보존하고, 엔진이 있으면 OCR, 없으면 OCR 대상으로 표시한다.
        found = _ocr_pdf_page(ocr, page, no) if ocr is not None else []
        if text.strip():
            blocks.append(Block(page=no, text=text.strip(), needs_ocr=not found))
        elif not found:
            blocks.append(Block(page=no, text="", needs_ocr=True))
        blocks.extend(found)
    if all(b.needs_ocr for b in blocks):
        raise NeedsOcr("글자를 뽑을 수 없어요. 스캔본으로 보여요.")
    return blocks


# DOCX -----------------------------------------------------------------

def extract_docx(path: Path) -> list[Block]:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        document = docx.Document(str(path))
    except Exception as e:  # python-docx 는 여러 종류의 예외를 낸다
        raise ExtractError(f"DOCX 를 열 수 없어요: {e}") from e

    blocks: list[Block] = []
    for child in document.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            text = Paragraph(child, document).text.strip()
            if text:
                blocks.append(Block(page=None, text=text))
        elif tag == "tbl":
            for row in Table(child, document).rows:
                cells = _dedupe_merged([c.text.strip() for c in row.cells])
                line = " | ".join(c for c in cells if c)
                if line:
                    blocks.append(Block(page=None, text=line, is_table=True))
    return blocks


def _dedupe_merged(cells: list[str]) -> list[str]:
    """병합된 칸은 python-docx 가 같은 값을 여러 번 돌려주므로 연속 중복을 지운다."""
    out: list[str] = []
    for c in cells:
        if not out or out[-1] != c:
            out.append(c)
    return out


# HWPX -----------------------------------------------------------------

SECTION_RE = re.compile(r"^Contents/section(\d+)\.xml$")


def extract_hwpx(path: Path) -> list[Block]:
    from lxml import etree

    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as e:
        raise ExtractError("HWPX 파일이 손상됐어요.") from e

    sections = sorted(
        (int(m.group(1)), name) for name in zf.namelist() if (m := SECTION_RE.match(name))
    )
    if not sections:
        raise ExtractError("HWPX 안에 본문이 없어요.")

    blocks: list[Block] = []
    for _, name in sections:
        root = etree.fromstring(zf.read(name))
        _walk_hwpx(root, blocks)
    return blocks


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _hwpx_text(el) -> str:
    return "".join(t.text or "" for t in el.iter() if _local(t.tag) == "t").strip()


def _walk_hwpx(el, blocks: list[Block]) -> None:
    for child in el:
        name = _local(child.tag)
        if name == "tbl":
            for tr in (c for c in child.iter() if _local(c.tag) == "tr"):
                cells = [_hwpx_text(tc) for tc in tr if _local(tc.tag) == "tc"]
                line = " | ".join(c for c in cells if c)
                if line:
                    blocks.append(Block(page=None, text=line, is_table=True))
        elif name == "p" and not any(_local(d.tag) == "tbl" for d in child.iter()):
            text = _hwpx_text(child)
            if text:
                blocks.append(Block(page=None, text=text))
        else:
            _walk_hwpx(child, blocks)


# HWP (구 형식) ------------------------------------------------------------

HWPTAG_PARA_TEXT = 67
# 컨트롤 문자: 1글자짜리와 8글자(16바이트)짜리
_HWP_CHAR_CTRLS = {0, 10, 13, 24, 25, 26, 27, 28, 29, 30, 31}


def hwp_records(data: bytes):
    """HWP 레코드(tag, payload)를 순서대로 돌려준다."""
    import struct

    pos = 0
    while pos + 4 <= len(data):
        (header,) = struct.unpack_from("<I", data, pos)
        pos += 4
        tag = header & 0x3FF
        size = (header >> 20) & 0xFFF
        if size == 0xFFF:
            (size,) = struct.unpack_from("<I", data, pos)
            pos += 4
        yield tag, data[pos:pos + size]
        pos += size


def hwp_para_text(payload: bytes) -> str:
    out = []
    i = 0
    n = len(payload) // 2
    while i < n:
        code = payload[2 * i] | (payload[2 * i + 1] << 8)
        if code < 32:
            if code in (10, 13):
                out.append("\n")
            elif code == 9:
                out.append("\t")
            i += 1 if code in _HWP_CHAR_CTRLS else 8
            continue
        out.append(chr(code))
        i += 1
    return "".join(out).strip()


def extract_hwp(path: Path) -> list[Block]:
    import zlib

    try:
        import olefile
    except ImportError as e:  # pragma: no cover
        raise Unsupported("HWP 를 읽으려면 olefile 이 필요해요.") from e

    if not olefile.isOleFile(str(path)):
        raise ExtractError("HWP 파일 형식이 아니에요.")
    ole = olefile.OleFileIO(str(path))
    try:
        header = ole.openstream("FileHeader").read()
        flags = int.from_bytes(header[36:40], "little")
        if flags & 0x2:
            raise ExtractError("암호가 걸린 HWP 예요. 암호를 풀고 다시 넣어 주세요.")
        compressed = bool(flags & 0x1)
        sections = sorted(
            (e for e in ole.listdir() if len(e) == 2 and e[0] == "BodyText" and e[1].startswith("Section")),
            key=lambda e: int(e[1][7:] or 0),
        )
        blocks: list[Block] = []
        for entry in sections:
            data = ole.openstream(entry).read()
            if compressed:
                data = zlib.decompress(data, -15)
            for tag, payload in hwp_records(data):
                if tag == HWPTAG_PARA_TEXT:
                    text = hwp_para_text(payload)
                    if text:
                        blocks.append(Block(page=None, text=text))
    finally:
        ole.close()
    if not blocks:
        raise ExtractError("HWP 안에서 글자를 찾지 못했어요.")
    return blocks


# XLSX · PPTX · TXT -------------------------------------------------------

def extract_xlsx(path: Path) -> list[Block]:
    import openpyxl

    try:
        wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    except Exception as e:
        raise ExtractError(f"엑셀 파일을 열 수 없어요: {e}") from e
    blocks: list[Block] = []
    for sheet_no, ws in enumerate(wb.worksheets, start=1):
        blocks.append(Block(page=sheet_no, text=f"[시트] {ws.title}"))
        for row in ws.iter_rows(values_only=True):
            cells = [str(c).strip() for c in row if c is not None and str(c).strip()]
            if cells:
                blocks.append(Block(page=sheet_no, text=" | ".join(cells), is_table=True))
    wb.close()
    return blocks


def extract_pptx(path: Path) -> list[Block]:
    from pptx import Presentation

    try:
        prs = Presentation(str(path))
    except Exception as e:
        raise ExtractError(f"파워포인트 파일을 열 수 없어요: {e}") from e
    blocks: list[Block] = []
    for no, slide in enumerate(prs.slides, start=1):
        for shape in slide.shapes:
            if shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    text = "".join(r.text for r in para.runs).strip()
                    if text:
                        blocks.append(Block(page=no, text=text))
            if getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    cells = [c.text.strip() for c in row.cells if c.text.strip()]
                    if cells:
                        blocks.append(Block(page=no, text=" | ".join(cells), is_table=True))
        if slide.has_notes_slide:
            note = slide.notes_slide.notes_text_frame.text.strip()
            if note:
                blocks.append(Block(page=no, text=f"[발표자 노트] {note}"))
    return blocks


def extract_text_file(path: Path) -> list[Block]:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp949", "utf-16"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ExtractError("글자 인코딩을 알 수 없어요.")
    return [Block(page=None, text=p.strip()) for p in re.split(r"\n\s*\n", text) if p.strip()]
