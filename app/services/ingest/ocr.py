"""F-02 글자 인식(OCR). 사진과 스캔 PDF 쪽을 글자로 옮긴다.

스크립트가 이미지를 열어 운영체제 내장 OCR 로 글자를 뽑는다. AI 는 이미지를 보지 않고, 옮긴 글자만 본다.

- Windows: Windows.Media.Ocr (한국어). 한국어 Windows 에는 기본으로 들어 있다. 동생 PC 는 이것.
- macOS: Vision(VNRecognizeTextRequest, 한국어). 개발하는 맥에서 같은 흐름을 써 보기 위한 것.
- 줄마다 「확실하지 않음」을 판단한다. Windows 는 신뢰도 점수가 없어 글자 모양(깨진 자모, 이상한 기호 비율)으로,
  macOS 는 Vision 의 신뢰도까지 함께 본다. 그런 줄이 있는 문단은 화면에서 확인해 달라고 표시한다.
- 같은 이미지는 다시 읽지 않는다(ocr_cache, 이미지 sha256).
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import statistics
import sys
from dataclasses import asdict, dataclass
from functools import lru_cache
from typing import Protocol


@dataclass
class OcrLine:
    text: str
    x: float = 0.0
    y: float = 0.0
    w: float = 0.0
    h: float = 0.0
    conf: float | None = None  # 엔진이 주는 신뢰도(0~1). Windows 는 없음


class OcrUnavailable(Exception):
    """이 PC 에서 글자 인식을 쓸 수 없음. 메시지는 화면에 그대로 보여 준다."""


class OcrEngine(Protocol):
    name: str

    def recognize(self, data: bytes) -> list[OcrLine]: ...


# 줄 판단 ---------------------------------------------------------------

_OK_CHAR_RE = re.compile(r"[가-힣A-Za-z0-9一-鿿.,·()\[\]{}\-~%/:;'\"!?@&+#*=<>₩$_|…‘’“”「」『』○●□■※→]")
_JAMO_RE = re.compile(r"[ㄱ-ㅎㅏ-ㅣ]")
MIN_CONF = 0.5  # 이보다 낮은 신뢰도의 줄은 확인 요청


def line_uncertain(text: str) -> bool:
    """OCR 이 잘못 읽었을 가능성이 큰 줄."""
    chars = [c for c in text if not c.isspace()]
    if not chars:
        return False
    if _JAMO_RE.search(text):  # 한글이 자모로 쪼개짐 (ㅎㅏㄴ)
        return True
    ok = sum(1 for c in chars if _OK_CHAR_RE.match(c))
    return ok / len(chars) < 0.85


def lines_to_paragraphs(lines: list[OcrLine]) -> list[tuple[str, bool]]:
    """위에서 아래로 줄을 이어 문단으로 묶는다. 줄 간격이 크게 벌어지면 새 문단.

    (문단 글, 확실하지 않은 줄이 있는지) 목록을 돌려준다.
    """
    lines = [ln for ln in lines if ln.text.strip()]
    if not lines:
        return []
    lines.sort(key=lambda ln: (ln.y, ln.x))
    heights = [ln.h for ln in lines if ln.h > 0]
    line_h = statistics.median(heights) if heights else 0
    paras: list[tuple[list[str], bool]] = []
    prev: OcrLine | None = None
    for ln in lines:
        gap = ln.y - (prev.y + prev.h) if prev and line_h else 0
        if prev is None or (line_h and gap > 0.9 * line_h):
            paras.append(([], False))
        texts, unsure = paras[-1]
        texts.append(ln.text.strip())
        low = line_uncertain(ln.text) or (ln.conf is not None and ln.conf < MIN_CONF)
        paras[-1] = (texts, unsure or low)
        prev = ln
    return [(" ".join(t), u) for t, u in paras]


# 캐시 ------------------------------------------------------------------

class CachedOcr:
    """같은 이미지(sha256)는 다시 읽지 않는다."""

    def __init__(self, engine: OcrEngine, conn: sqlite3.Connection):
        self.engine = engine
        self.name = engine.name
        self.conn = conn

    def recognize(self, data: bytes) -> list[OcrLine]:
        sha = hashlib.sha256(data).hexdigest()
        row = self.conn.execute(
            "SELECT lines_json FROM ocr_cache WHERE sha256 = ? AND engine = ?", (sha, self.name)
        ).fetchone()
        if row:
            return [OcrLine(**d) for d in json.loads(row[0])]
        lines = self.engine.recognize(data)
        self.conn.execute(
            "INSERT OR REPLACE INTO ocr_cache(sha256, engine, lines_json) VALUES (?, ?, ?)",
            (sha, self.name, json.dumps([asdict(ln) for ln in lines], ensure_ascii=False)),
        )
        self.conn.commit()   # 바로 닫는다. 안 닫으면 다음 쪽을 읽는 몇 분 동안 DB 쓰기를 막아 「database is locked」
        return lines


# Windows 내장 OCR ---------------------------------------------------------

NO_KOREAN_MSG = (
    "이 PC에 한국어 글자 인식 기능이 없어요. Windows 설정 > 시간 및 언어 > 언어 및 지역에서 "
    "한국어를 추가하고, 언어 옵션에서 「광학 문자 인식」을 설치해 주세요."
)


class WindowsOcr:
    name = "windows"

    def __init__(self, lang: str = "ko"):
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine as WinOcrEngine

        self._Win = WinOcrEngine
        language = Language(lang)
        if not WinOcrEngine.is_language_supported(language):
            raise OcrUnavailable(NO_KOREAN_MSG if lang == "ko" else f"{lang} 글자 인식 기능이 없어요.")
        self._engine = WinOcrEngine.try_create_from_language(language)
        if self._engine is None:
            raise OcrUnavailable(NO_KOREAN_MSG)
        self.name = f"windows-{lang}"

    def recognize(self, data: bytes) -> list[OcrLine]:
        import asyncio
        from concurrent.futures import ThreadPoolExecutor

        try:
            asyncio.get_running_loop()
        except RuntimeError:  # 보통: 감시 스레드나 일반 함수에서 부름
            return asyncio.run(self._recognize(data))
        # 이미 이벤트 루프 안(예: async 라우트)이면 별도 스레드에서 돌린다
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, self._recognize(data)).result()

    async def _recognize(self, data: bytes) -> list[OcrLine]:
        from winrt.windows.graphics.imaging import (
            BitmapAlphaMode,
            BitmapDecoder,
            BitmapPixelFormat,
            BitmapTransform,
            ColorManagementMode,
            ExifOrientationMode,
        )
        from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

        stream = InMemoryRandomAccessStream()
        writer = DataWriter(stream)
        writer.write_bytes(data)
        await writer.store_async()
        writer.detach_stream()
        stream.seek(0)

        try:
            decoder = await BitmapDecoder.create_async(stream)
        except OSError as e:  # 윈도우가 못 여는 형식 (HEIC 확장 없음 등)
            raise OcrUnavailable("이 사진 형식은 윈도우가 열지 못해요. JPG나 PNG로 저장해서 넣어 주세요.") from e
        width, height = decoder.oriented_pixel_width, decoder.oriented_pixel_height
        transform = BitmapTransform()
        limit = self._Win.max_image_dimension
        if max(width, height) > limit:
            scale = limit / max(width, height)
            transform.scaled_width = int(width * scale)
            transform.scaled_height = int(height * scale)
        bitmap = await decoder.get_software_bitmap_transformed_async(
            BitmapPixelFormat.BGRA8,
            BitmapAlphaMode.PREMULTIPLIED,
            transform,
            ExifOrientationMode.RESPECT_EXIF_ORIENTATION,
            ColorManagementMode.DO_NOT_COLOR_MANAGE,
        )
        result = await self._engine.recognize_async(bitmap)
        out: list[OcrLine] = []
        for line in result.lines:
            rects = [w.bounding_rect for w in line.words]
            if rects:
                x0 = min(r.x for r in rects)
                y0 = min(r.y for r in rects)
                x1 = max(r.x + r.width for r in rects)
                y1 = max(r.y + r.height for r in rects)
            else:
                x0 = y0 = x1 = y1 = 0.0
            out.append(OcrLine(text=_join_korean(line.text), x=x0, y=y0, w=x1 - x0, h=y1 - y0))
        return out


def _join_korean(text: str) -> str:
    """Windows OCR 은 한글 낱말 사이에도 공백을 넣는 경우가 있어 그대로 둔다. 연속 공백만 줄인다."""
    return re.sub(r"\s+", " ", text).strip()


# macOS 내장 OCR (개발용) -------------------------------------------------

class MacVisionOcr:
    def __init__(self, lang: str = "ko"):
        import Vision

        self._Vision = Vision
        self.languages = ["ko-KR", "en-US"] if lang == "ko" else [lang]
        req = Vision.VNRecognizeTextRequest.alloc().init()
        req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        supported, _ = req.supportedRecognitionLanguagesAndReturnError_(None)
        if self.languages[0] not in (supported or []):
            raise OcrUnavailable("이 맥의 글자 인식이 한국어를 지원하지 않아요. macOS 13 이상이 필요해요.")
        self.name = f"macos-{lang}"

    def recognize(self, data: bytes) -> list[OcrLine]:
        from Foundation import NSData

        Vision = self._Vision
        req = Vision.VNRecognizeTextRequest.alloc().init()
        req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        req.setRecognitionLanguages_(self.languages)
        req.setUsesLanguageCorrection_(True)
        handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(
            NSData.dataWithBytes_length_(data, len(data)), None
        )
        ok, err = handler.performRequests_error_([req], None)
        if not ok:
            raise OcrUnavailable("이 사진은 맥에서 열지 못했어요. JPG나 PNG로 저장해서 넣어 주세요.")
        out: list[OcrLine] = []
        for obs in req.results() or []:
            cands = obs.topCandidates_(1)
            if not cands:
                continue
            best = cands[0]
            box = obs.boundingBox()  # 0~1, 왼쪽 아래가 원점
            h = box.size.height * 1000
            y = (1 - box.origin.y - box.size.height) * 1000
            out.append(OcrLine(text=_join_korean(str(best.string())), x=box.origin.x * 1000, y=y,
                               w=box.size.width * 1000, h=h, conf=float(best.confidence())))
        return out


@lru_cache(maxsize=1)
def _windows_engine(lang: str) -> WindowsOcr:
    return WindowsOcr(lang)


@lru_cache(maxsize=1)
def _mac_engine(lang: str) -> MacVisionOcr:
    return MacVisionOcr(lang)


def get_engine(lang: str = "ko") -> tuple[OcrEngine | None, str | None]:
    """(엔진, 못 쓰는 이유). 이 PC 에서 글자 인식을 쓸 수 없으면 엔진은 None."""
    try:
        if sys.platform == "win32":
            return _windows_engine(lang), None
        if sys.platform == "darwin":
            return _mac_engine(lang), None
        return None, "글자 인식은 Windows나 macOS에서만 돼요."
    except ImportError:
        return None, "글자 인식 부품이 설치되지 않았어요. 앱을 다시 설치해 주세요."
    except OcrUnavailable as e:
        return None, str(e)
