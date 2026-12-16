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


# 한글 사이에 영문·기호가 끼어 낱말이 깨진 조각(「접털시l무뎥02602」「카페에서•은행치|용•」). 「1위」「IBK」「2025년」은 아님
_BROKEN_RE = re.compile(r"[가-힣][A-Za-z|•^`{}\\]+[가-힣0-9]|[가-힣][|•^`{}\\]|[|•^`{}\\][가-힣]|[가-힣][0-9]{4,}[^0-9\s년월일원명개회위차%,.)]")


def garbled(text: str) -> bool:
    """문단이 글자 인식에서 엉망으로 읽혔는가(배너·장식 글씨). 낱말 넷 중 하나 넘게 깨졌으면 그렇다고 본다."""
    words = text.split()
    if not words:
        return False
    if line_uncertain(text):
        return True
    broken = sum(1 for w in words if _BROKEN_RE.search(w))
    return broken >= 2 and broken / len(words) > 0.25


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


# 빈 구간 다시 읽기 ------------------------------------------------------

GAPS_VERSION = "gaps1"
GAP_LINES = 0.8      # 줄 사이가 보통 줄 간격 + 줄 높이의 이만큼보다 벌어지면(줄이 빠졌을 수 있음) 다시 읽어 본다
MAX_GAPS = 8         # 이미지 하나에 다시 읽는 구간은 많아야


PAD = 24
PREP_MAX = 2600      # 키운 조각이 이보다 크면 덜 키운다(Windows 글자 인식이 큰 그림은 줄여서 읽음)


def _prep(img):
    """색 바탕·형광펜·옅은 글씨도 글씨만 남게: 흑백 → 명암 늘림 → 키움 → 검은 글씨/흰 바탕 둘로 나눔 → 흰 테두리.
    (다듬은 그림, 키운 배율)."""
    from PIL import ImageOps
    g = ImageOps.autocontrast(img.convert("L"), cutoff=1)
    hist = g.histogram()
    if sum(hist[:128]) > sum(hist[128:]):      # 어두운 바탕에 밝은 글씨면 뒤집는다
        g = ImageOps.invert(g)
    k = max(1.0, min(2.0, PREP_MAX / max(g.width, g.height)))
    g = g.resize((round(g.width * k), round(g.height * k)))
    hist = g.histogram()
    total, acc, cut, best = sum(hist), 0, 128, -1.0
    mean = sum(i * n for i, n in enumerate(hist)) / max(total, 1)
    for t in range(1, 255):                    # 오츠 방식 문턱: 글씨(어두움)와 바탕(밝음)이 가장 잘 갈리는 밝기
        acc += hist[t - 1]
        if acc == 0 or acc == total:
            continue
        m0 = sum(i * hist[i] for i in range(t)) / acc
        m1 = (mean * total - m0 * acc) / (total - acc)
        var = acc * (total - acc) * (m0 - m1) ** 2
        if var > best:
            best, cut = var, t
    g = g.point(lambda v: 255 if v >= cut else 0)
    return ImageOps.expand(g, border=PAD, fill=255), k


def _ink(img) -> float:
    """다듬은(흑백 둘) 조각에서 검은 점의 몫. 빈 바탕이면 0 에 가깝다."""
    hist = img.histogram()
    return hist[0] / max(1, sum(hist))


def _holes(got: list[OcrLine], width: int, height: int) -> list[tuple[tuple[int, int, int, int], OcrLine | None]]:
    """다시 읽어 볼 구간: (자를 상자, 그 상자가 앞에 붙는 줄). 붙는 줄이 없으면 세로 구간.
    ① 줄 사이가 보통 간격보다 크게 벌어진 곳 ② 줄이 글 칸 왼쪽 끝보다 한참 오른쪽에서 시작하는 곳(줄 앞부분만 못 읽음)."""
    h = statistics.median(ln.h for ln in got)
    left = statistics.median(ln.x for ln in got)
    pairs = [(a.y + a.h, b.y) for a, b in zip(got, got[1:])]
    usual = statistics.median(max(0.0, b - t) for t, b in pairs)
    out = []
    for t, b in pairs:
        if b - t > usual + GAP_LINES * h:
            y0, y1 = int(t + h * 0.2), int(b - h * 0.2)
            if y1 - y0 >= h:
                out.append(((0, max(0, y0), width, min(height, y1)), None))
    for ln in got:
        if ln.x - left > 3 * h:
            box = (max(0, int(left - h)), max(0, int(ln.y - h * 0.3)), int(ln.x - h * 0.2), min(height, int(ln.y + ln.h * 1.3)))
            out.append((box, ln))
    return out


def fill_gaps(engine: OcrEngine, data: bytes, lines: list[OcrLine]) -> list[OcrLine]:
    """글자 인식이 줄이나 줄 앞부분을 통째로 건너뛰는 일이 있다(색 바탕·형광펜·굵은 강조 글씨).
    읽은 줄 사이가 크게 벌어진 곳, 줄이 글 칸 왼쪽 끝보다 한참 뒤에서 시작하는 곳만 잘라, 그 조각에 글씨가 있으면
    글씨만 남게 다듬어 다시 읽고 새로 읽힌 줄을 그 자리에 끼운다(줄 앞부분은 그 줄과 같은 높이로 붙임).
    이미 읽은 줄은 건드리지 않는다. 이미지를 못 열거나 줄이 둘보다 적으면 그대로."""
    got = sorted((ln for ln in lines if ln.text.strip() and ln.h > 0), key=lambda ln: ln.y)
    if len(got) < 2:
        return lines
    try:
        import io
        from PIL import Image
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception:
        return lines
    h = statistics.median(ln.h for ln in got)
    added: list[OcrLine] = []
    tries = 0
    for (x0, y0, x1, y1), anchor in _holes(got, img.width, img.height):
        if x1 - x0 < h or y1 - y0 < h * 0.8:
            continue
        crop, k = _prep(img.crop((x0, y0, x1, y1)))
        if _ink(crop) < 0.004:      # 빈 바탕(문단 사이·가운데 맞춘 제목 앞)은 다시 읽지 않는다
            continue
        tries += 1
        if tries > MAX_GAPS:
            break
        buf = io.BytesIO()
        crop.save(buf, format="PNG")
        try:
            new = engine.recognize(buf.getvalue())
        except Exception:
            continue
        piece = []
        for ln in sorted(new, key=lambda ln: (ln.y, ln.x)):
            # 다듬은 조각(k 배 + 테두리) → 원래 이미지 자리로. 옆 줄이 잘려 걸친 조각·엉망인 줄은 버린다
            back = OcrLine(text=ln.text.strip(), x=x0 + (ln.x - PAD) / k, y=y0 + (ln.y - PAD) / k,
                           w=ln.w / k, h=ln.h / k, conf=ln.conf)
            if back.text and back.h >= h * 0.6 and not line_uncertain(back.text):
                piece.append(back)
        if anchor is not None and piece:   # 줄 앞부분: 한 줄로 합쳐 그 줄과 같은 높이에(위→아래·왼→오 순서가 맞게)
            piece = [OcrLine(text=" ".join(p.text for p in piece), x=piece[0].x, y=anchor.y,
                             w=anchor.x - piece[0].x, h=anchor.h, conf=None)]
        added += piece
    return lines + added if added else lines


# 캐시 ------------------------------------------------------------------

class CachedOcr:
    """같은 이미지(sha256)는 다시 읽지 않는다."""

    def __init__(self, engine: OcrEngine, conn: sqlite3.Connection):
        self.engine = engine
        self.name = f"{engine.name}+{GAPS_VERSION}"   # 빈 구간 다시 읽기 전 결과는 다시 읽는다
        self.conn = conn

    def recognize(self, data: bytes) -> list[OcrLine]:
        sha = hashlib.sha256(data).hexdigest()
        row = self.conn.execute(
            "SELECT lines_json FROM ocr_cache WHERE sha256 = ? AND engine = ?", (sha, self.name)
        ).fetchone()
        if row:
            return [OcrLine(**d) for d in json.loads(row[0])]
        lines = fill_gaps(self.engine, data, self.engine.recognize(data))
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
        back = 1.0
        if max(width, height) > limit:
            scale = limit / max(width, height)
            transform.scaled_width = int(width * scale)
            transform.scaled_height = int(height * scale)
            back = scale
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
            # 줄여 읽었으면 원래 그림의 자리로 되돌린다(빈 구간을 원래 그림에서 잘라 다시 읽으려고)
            out.append(OcrLine(text=_join_korean(line.text), x=x0 / back, y=y0 / back, w=(x1 - x0) / back, h=(y1 - y0) / back))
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
        try:   # 그림 픽셀 자리로(빈 구간을 잘라 다시 읽으려고). 못 열면 0~1000
            import io
            from PIL import Image
            W, H = Image.open(io.BytesIO(data)).size
        except Exception:
            W = H = 1000
        out: list[OcrLine] = []
        for obs in req.results() or []:
            cands = obs.topCandidates_(1)
            if not cands:
                continue
            best = cands[0]
            box = obs.boundingBox()  # 0~1, 왼쪽 아래가 원점
            h = box.size.height * H
            y = (1 - box.origin.y - box.size.height) * H
            out.append(OcrLine(text=_join_korean(str(best.string())), x=box.origin.x * W, y=y,
                               w=box.size.width * W, h=h, conf=float(best.confidence())))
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
