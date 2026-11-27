"""F-02 텍스트 추출.

파일을 Block(쪽, 텍스트, 표 여부) 목록으로 바꾼다. 서식은 버리고 표는 행 단위로 남긴다.

- PDF: pypdf 텍스트 레이어. 글자가 거의 없는 쪽은 스캔본으로 보고 NeedsOcr 를 낸다.
- DOCX: 문단 + 표(행마다 '칸 | 칸').
- HWPX: Contents/section*.xml 의 문단·표.
- HWP, 이미지: 아직 지원하지 않음 (HWP 변환·OCR 은 별도 작업).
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


class ExtractError(Exception):
    """읽을 수 없는 파일."""


class NeedsOcr(ExtractError):
    """텍스트 레이어가 없어 OCR 이 필요한 파일."""


class Unsupported(ExtractError):
    """아직 지원하지 않는 형식."""


def extract(path: Path, kind: str) -> list[Block]:
    path = Path(path)
    if kind == "pdf":
        return extract_pdf(path)
    if kind == "docx":
        return extract_docx(path)
    if kind == "hwpx":
        return extract_hwpx(path)
    if kind == "image":
        raise NeedsOcr("이미지 파일은 OCR 로 읽어야 해요.")
    raise Unsupported(f"아직 읽을 수 없는 형식이에요: {kind}")


# PDF ------------------------------------------------------------------

def extract_pdf(path: Path) -> list[Block]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(str(path))
    except PdfReadError as e:
        raise ExtractError(f"PDF 를 열 수 없어요: {e}") from e

    blocks: list[Block] = []
    empty_pages = 0
    for no, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        if len(text.strip()) < MIN_CHARS_PER_PAGE:
            empty_pages += 1
            continue
        blocks.append(Block(page=no, text=text))
    if not blocks or empty_pages > len(reader.pages) / 2:
        raise NeedsOcr("글자를 뽑을 수 없는 쪽이 많아요. 스캔본으로 보여요.")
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
