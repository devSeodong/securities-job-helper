"""F-03 정리·압축.

추출한 Block 을 AI 에 보낼 만한 문단으로 다듬는다.

- PDF 줄바꿈 이어 붙이기: 줄 끝에 공백이 있으면 띄어 쓰고, 없으면 단어 중간에서 끊긴 것으로 보고 붙인다.
- 빈 줄, 소제목([장점] 처럼 대괄호로 시작), 번호 문항(1. 2.) 에서 문단을 나눈다.
- 공백·특수 공백 정리.
- 누락 0 원칙: 아무 문단도 지우지 않는다. 안내문·반복 문단은 excluded 사유만 붙인다.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass

from app.services.ingest.extract import Block

WS_RE = re.compile(r"[ \t 　]+")
# 지원서 양식에 늘 붙는 법적 안내문. 지우지 않고 「AI 에 안 보냄」 표시만 한다.
BOILERPLATE_RE = re.compile(
    r"개인정보|민감정보|제3자|동의함|동의하지 않음|동의를 거부|보유기간|보유 및 이용|허위기재|서약합니다|작성일자|\(인\)"
)
DATE_ONLY_RE = re.compile(r"^\d{4}\s*년\s*\d{1,2}\s*월\s*\d{1,2}\s*일$")
HEADING_RE = re.compile(r"^\s*(\[[^\]]{1,30}\]|\d{1,2}\.\s|[①-⑳])")


@dataclass
class Para:
    page: int | None
    idx: int
    text: str
    is_table: bool
    excluded: str | None = None  # None | 'boilerplate' | 'duplicate'
    text_hash: str = ""
    ocr: bool = False
    low_conf: bool = False


def estimate_tokens(text: str) -> int:
    """대략적인 토큰 수. 한글은 글자당 약 0.7, 나머지는 4글자당 1로 본다."""
    hangul = sum(1 for ch in text if "가" <= ch <= "힣")
    other = len(text) - hangul
    return math.ceil(hangul * 0.7 + other / 4)


def _normalize(text: str) -> str:
    return WS_RE.sub(" ", text).strip()


def split_pdf_page(text: str) -> list[str]:
    paras: list[str] = []
    buf = ""
    label = ""  # 세로로 한 글자씩 쓴 표 제목(학/력/사/항)을 모은다

    def flush_buf():
        nonlocal buf
        if buf.strip():
            paras.append(buf)
        buf = ""

    for raw in text.split("\n"):
        line = raw.rstrip("\r")
        stripped = line.strip()
        if len(stripped) == 1:
            flush_buf()
            label += stripped
            continue
        if not stripped:
            if not label:
                flush_buf()
            continue
        if label:
            paras.append(label)
            label = ""
        if HEADING_RE.match(line):
            flush_buf()
        # 줄 끝 공백이 있으면 단어 경계, 없으면 단어 중간에서 끊긴 줄이라 그대로 붙인다
        buf += stripped + (" " if line.endswith(" ") else "")
    if label:
        paras.append(label)
    flush_buf()
    return [_normalize(p) for p in paras if _normalize(p)]


def is_boilerplate(text: str) -> bool:
    """안내문 문단인지. 자소서 소제목([..])으로 시작하는 문단은 내용이 섞일 수 있어 남긴다."""
    if text.startswith("["):
        return False
    if DATE_ONLY_RE.match(text):
        return True
    return bool(BOILERPLATE_RE.search(text)) or text.startswith("※")


def text_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def blocks_to_paras(blocks: list[Block], from_pdf: bool) -> list[Para]:
    """모든 문단을 돌려준다. 빼는 문단도 지우지 않고 excluded 사유를 붙인다."""
    out: list[Para] = []
    seen: set[str] = set()
    idx = 0
    for b in blocks:
        pieces = split_pdf_page(b.text) if from_pdf and not b.is_table and not b.ocr else [_normalize(b.text)]
        for text in pieces:
            if not text:
                continue
            key = text_hash(text)
            if key in seen:
                excluded = "duplicate"
            elif is_boilerplate(text):
                excluded = "boilerplate"
            else:
                excluded = None
            seen.add(key)
            out.append(Para(page=b.page, idx=idx, text=text, is_table=b.is_table, excluded=excluded, text_hash=key,
                            ocr=b.ocr, low_conf=b.low_conf))
            idx += 1
    return out
