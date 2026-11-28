"""F-02 텍스트 추출.

파일을 Block(쪽, 텍스트, 표 여부) 목록으로 바꾼다. 서식은 버리고 표는 행 단위로 남긴다.

- PDF: pypdf 텍스트 레이어. 글자가 없는 쪽은 needs_ocr 블록으로 남기고, 전부 비었으면 NeedsOcr.
- DOCX: 문단 + 표(행마다 '칸 | 칸', 표 안 표 포함) + 글상자 + 머리말·꼬리말·각주·미주·메모.
- HWPX: Contents/section*.xml 의 문단·표. 표가 든 문단의 나머지 글도 남긴다.
- HWP(구 형식): OLE 안의 BodyText 레코드에서 문단 텍스트.
- HWP·HWPX 는 syhwp 로 한 번 더 읽어 우리 판독기가 놓친 글(배포용 문서 등)을 더한다.
- XLSX: 시트별 행마다 '칸 | 칸'. PPTX: 슬라이드별 텍스트 상자(그룹 안 포함)·표·발표자 노트.

누락 0 원칙: 형식별로 읽은 뒤 원본 XML 의 모든 글 조각과 대조해(fill_missing),
읽은 결과에 없는 글은 문단으로 덧붙인다. 서식이 어긋나도 글은 버리지 않는다.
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


# 누락 대조 ---------------------------------------------------------------

_WS_RE = re.compile(r"[\s|]+")  # 공백과 표 칸 구분자는 비교에서 뺀다
_PLACEHOLDERS = {"[그림]", "[image]", "[이미지]"}


def _nospace(text: str) -> str:
    return _WS_RE.sub("", text)


def fill_missing(blocks: list[Block], texts, page: int | None = None) -> list[Block]:
    """texts 가운데 blocks 에 아직 없는 글을 문단으로 덧붙인다(공백 무시 비교).

    texts 의 항목은 글 하나이거나, 표 한 행처럼 (글, [칸 글...]) 짝이다.
    짝이면 칸이 하나라도 없을 때만 행 전체를 덧붙인다.
    """
    have = "".join(_nospace(b.text) for b in blocks)
    for item in texts:
        text, parts = item if isinstance(item, tuple) else (item, None)
        text = (text or "").strip()
        if text in _PLACEHOLDERS:
            continue
        keys = [_nospace(x) for x in (parts if parts else [text])]
        keys = [k for k in keys if k and k not in _PLACEHOLDERS]
        if keys and any(k not in have for k in keys):
            blocks.append(Block(page=page, text=text, is_table=bool(parts)))
            have += _nospace(text)
    return blocks


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


# DOCX -----------------------------------------------------------------

_DOCX_PARTS = (
    ("header", "[머리말]"),
    ("footer", "[꼬리말]"),
    ("footnotes", "[각주]"),
    ("endnotes", "[미주]"),
    ("comments", "[메모]"),
)


def _w_text(el, skip=("txbxContent", "Fallback", "tbl")) -> str:
    """w:t 글을 모은다. 탭·줄바꿈은 공백으로. skip 에 든 하위 요소는 건너뛴다."""
    out: list[str] = []

    def walk(e):
        for c in e:
            name = _local(c.tag)
            if name in skip:
                continue
            if name == "t":  # 지운 글(delText)·필드 코드(instrText)는 빼고
                out.append(c.text or "")
            elif name in ("tab", "br", "cr"):
                out.append(" ")
            else:
                walk(c)

    walk(el)
    return "".join(out).strip()


def _docx_cell_text(tc) -> str:
    # 칸 안의 표·글상자까지 모두(표 안 표가 칸 글에 들어간다)
    return _w_text(tc, skip=("Fallback",))


def _row_cells(tr):
    """행의 칸. 병합으로 이어지는 칸은 빈 칸이라 뒤에서 빠진다. 내용 컨트롤(sdt)로 싼 칸도."""
    for c in tr:
        name = _local(c.tag)
        if name == "tc":
            yield c
        elif name in ("sdt", "sdtContent", "customXml"):
            yield from _row_cells(c)


def _walk_docx(el, blocks: list[Block], prefix: str = "") -> None:
    for child in el:
        name = _local(child.tag)
        if name == "p":
            text = _w_text(child)
            if text:
                blocks.append(Block(page=None, text=prefix + text))
            # 글상자(문단 안에 든 도형)의 문단은 따로 남긴다
            for box in (d for d in child.iter() if _local(d.tag) == "txbxContent"):
                if any(_local(a.tag) == "Fallback" for a in box.iterancestors()):
                    continue
                _walk_docx(box, blocks, prefix or "[글상자] ")
        elif name == "tbl":
            for tr in (c for c in child if _local(c.tag) == "tr"):
                cells = [_docx_cell_text(tc) for tc in _row_cells(tr)]
                line = " | ".join(c for c in cells if c)
                if line:
                    blocks.append(Block(page=None, text=prefix + line, is_table=True))
        elif name in ("sdt", "sdtContent", "customXml", "smartTag", "ins", "moveTo"):
            _walk_docx(child, blocks, prefix)


def _all_paragraph_texts(root, ns_p: str):
    """원본 대조용: 모든 문단(가장 안쪽 문단 기준)의 글."""
    for p in root.iter():
        if _local(p.tag) != ns_p:
            continue
        if any(_local(a.tag) == "Fallback" for a in p.iterancestors()):
            continue
        yield _w_text(p, skip=("Fallback", "txbxContent"))


def extract_docx(path: Path) -> list[Block]:
    import docx

    try:
        document = docx.Document(str(path))
    except Exception as e:  # python-docx 는 여러 종류의 예외를 낸다
        raise ExtractError(f"DOCX 를 열 수 없어요: {e}") from e

    blocks: list[Block] = []
    body = document.element.body
    _walk_docx(body, blocks)
    fill_missing(blocks, _all_paragraph_texts(body, "p"))

    # 머리말·꼬리말·각주·미주·메모. 같은 머리말이 구역마다 반복되면 한 번만.
    from lxml import etree

    seen: set[str] = set()
    parts = sorted(document.part.package.iter_parts(), key=lambda p: str(p.partname))
    for kind, label in _DOCX_PARTS:
        for part in parts:
            name = str(part.partname).rsplit("/", 1)[-1]
            if not re.fullmatch(kind + r"\d*\.xml", name):
                continue
            try:
                root = part.element if hasattr(part, "element") else etree.fromstring(part.blob)
            except Exception:
                continue
            extra: list[Block] = []
            _walk_docx(root, extra, label + " ")
            for note in (c for c in root if _local(c.tag) in ("footnote", "endnote", "comment")):
                _walk_docx(note, extra, label + " ")
            for b in extra:
                if b.text not in seen:
                    seen.add(b.text)
                    blocks.append(b)
    return blocks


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
    roots = []
    for _, name in sections:
        root = etree.fromstring(zf.read(name))
        roots.append(root)
        _walk_hwpx(root, blocks)
    for root in roots:
        fill_missing(blocks, _hwpx_paragraph_texts(root))
    return syhwp_fill(path, blocks)


def _t_text(t) -> str:
    """hp:t 한 개. 안에 든 탭·줄바꿈 요소 뒤의 글(tail)까지 모은다."""
    parts = [t.text or ""]
    for c in t:
        name = _local(c.tag)
        if name == "tab":
            parts.append("\t")
        elif name == "lineBreak":
            parts.append("\n")
        parts.append(c.tail or "")
    return "".join(parts)


def _hwpx_text(el, skip_tbl: bool = False) -> str:
    out: list[str] = []

    def walk(e):
        for c in e:
            name = _local(c.tag)
            if name == "t":
                out.append(_t_text(c))
            elif skip_tbl and name == "tbl":
                continue
            else:
                walk(c)

    walk(el)
    return "".join(out).strip()


def _outer_tables(el):
    """el 아래의 표 가운데 다른 표 안에 들지 않은 것."""
    for c in el:
        if _local(c.tag) == "tbl":
            yield c
        else:
            yield from _outer_tables(c)


def _hwpx_table(tbl, blocks: list[Block]) -> None:
    for tr in (c for c in tbl if _local(c.tag) == "tr"):
        cells = [_hwpx_text(tc) for tc in tr if _local(tc.tag) == "tc"]
        line = " | ".join(c for c in cells if c)
        if line:
            blocks.append(Block(page=None, text=line, is_table=True))


def _walk_hwpx(el, blocks: list[Block]) -> None:
    for child in el:
        name = _local(child.tag)
        if name == "tbl":
            _hwpx_table(child, blocks)
        elif name == "p":
            tables = list(_outer_tables(child))
            # 표가 든 문단도 표 밖의 글(제목·설명·글상자)은 남긴다
            text = _hwpx_text(child, skip_tbl=bool(tables))
            if text:
                blocks.append(Block(page=None, text=text))
            for tbl in tables:
                _hwpx_table(tbl, blocks)
        else:
            _walk_hwpx(child, blocks)


def _hwpx_paragraph_texts(root):
    """원본 대조용: 문단마다 그 문단에 직접 든 글(안쪽 문단 제외)."""
    for p in root.iter():
        if _local(p.tag) != "p":
            continue
        out: list[str] = []

        def walk(e):
            for c in e:
                name = _local(c.tag)
                if name == "p":
                    continue
                if name == "t":
                    out.append(_t_text(c))
                else:
                    walk(c)

        walk(p)
        yield "".join(out)


# syhwp 로 한 번 더 읽기 ------------------------------------------------------

def syhwp_texts(path: Path) -> list | None:
    """syhwp 가 읽은 문단 글과 표 행((행 글, [칸 글]) 짝). 없거나 못 읽으면 None."""
    try:
        import syhwp
    except ImportError:  # pragma: no cover
        return None
    try:
        doc = syhwp.open(str(path))
    except Exception:  # syhwp 가 못 읽는 파일이면 우리 판독 결과만 쓴다
        return None
    texts: list = []
    for block in doc.blocks:
        cells = getattr(block, "cells", None)
        if cells is not None:
            rows: dict[int, list[str]] = {}
            for cell in cells:
                if (cell.text or "").strip():
                    rows.setdefault(cell.row, []).append(cell.text.strip())
            texts.extend((" | ".join(v), v) for _, v in sorted(rows.items()))
        elif getattr(block, "text", None):
            texts.append(block.text)
        elif getattr(block, "script", None):
            texts.append(f"[수식] {block.script}")
    return texts


def syhwp_fill(path: Path, blocks: list[Block]) -> list[Block]:
    texts = syhwp_texts(path)
    if texts:
        fill_missing(blocks, texts)
    return blocks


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
    try:
        blocks = _extract_hwp_records(path)
    except ExtractError as own_error:
        # 배포용 문서처럼 우리 판독기가 못 여는 파일은 syhwp 결과로 읽는다
        texts = syhwp_texts(path)
        if not texts:
            raise
        blocks = fill_missing([], texts)
        if not blocks:
            raise own_error
        return blocks
    return syhwp_fill(path, blocks)


def _extract_hwp_records(path: Path) -> list[Block]:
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
                try:
                    data = zlib.decompress(data, -15)
                except zlib.error as e:
                    raise ExtractError("HWP 본문을 풀 수 없어요.") from e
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


def _pptx_shapes(shapes):
    """그룹 도형 안까지 모든 도형."""
    for shape in shapes:
        if getattr(shape, "shape_type", None) == 6 or hasattr(shape, "shapes"):  # 6 = GROUP
            sub = getattr(shape, "shapes", None)
            if sub is not None:
                yield from _pptx_shapes(sub)
                continue
        yield shape


def extract_pptx(path: Path) -> list[Block]:
    from pptx import Presentation

    try:
        prs = Presentation(str(path))
    except Exception as e:
        raise ExtractError(f"파워포인트 파일을 열 수 없어요: {e}") from e
    blocks: list[Block] = []
    for no, slide in enumerate(prs.slides, start=1):
        slide_blocks: list[Block] = []
        for shape in _pptx_shapes(slide.shapes):
            if shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    text = "".join(r.text for r in para.runs).strip()
                    if text:
                        slide_blocks.append(Block(page=no, text=text))
            if getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    cells = [c.text.strip() for c in row.cells if c.text.strip()]
                    if cells:
                        slide_blocks.append(Block(page=no, text=" | ".join(cells), is_table=True))
        # 원본 대조: 슬라이드의 모든 문단(a:p) 글
        paras = ("".join(t.text or "" for t in p.iter() if _local(t.tag) == "t")
                 for p in slide._element.iter() if _local(p.tag) == "p" and p.tag.endswith("}p")
                 and "drawingml" in p.tag)
        fill_missing(slide_blocks, paras, page=no)
        blocks.extend(slide_blocks)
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
