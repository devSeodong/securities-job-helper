"""F-07 공고 주소에서 본문 글을 가져온다.

- 페이지 글만 꺼낸다(스크립트·메뉴 제외). 글이 거의 없고 공고가 이미지로 올라온 경우가 많아서,
  그때는 본문 이미지 몇 장을 내려받아 글자 인식(OCR)으로 읽는다.
- 로그인이 필요한 페이지, 캡차는 건드리지 않는다. 못 읽으면 본문을 붙여 넣어 달라고 한다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from lxml import html as lhtml

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
MIN_TEXT = 200          # 이보다 짧으면 공고 본문을 못 읽은 것으로 본다(메뉴만 있는 화면, 이미지 공고)
MAX_IMAGES = 6
MIN_IMAGE_BYTES = 15_000
OCR_TEXT_MAX = 3000     # 글이 이보다 적고 본문 이미지가 있으면 이미지도 읽는다(옆 메뉴 글만 있고 공고 본문은 이미지인 화면)
BLOCK_TAGS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "table", "dt", "dd"}
DROP_TAGS = ("script", "style", "noscript", "svg", "iframe", "form", "button", "select")


class FetchError(Exception):
    """화면에 그대로 보여 줄 해요체 문장."""


@dataclass
class Fetched:
    url: str
    title: str
    text: str
    ocr_used: bool = False


def canonical(url: str) -> str:
    """같은 공고를 한 번만 넣으려고 주소를 정리한다(조각·끝 슬래시 제거, 호스트 소문자)."""
    s = urlsplit(url.strip())
    if s.scheme not in ("http", "https"):
        raise FetchError("http 나 https 로 시작하는 공고 주소를 넣어 주세요.")
    path = s.path.rstrip("/") or "/"
    return urlunsplit((s.scheme, s.netloc.lower(), path, s.query, ""))


def html_to_text(doc) -> str:
    for bad in doc.xpath("|".join(f"//{t}" for t in DROP_TAGS)):
        bad.drop_tree()
    for el in doc.iter():
        if isinstance(el.tag, str) and el.tag.lower() in BLOCK_TAGS:
            el.tail = "\n" + (el.tail or "")
    raw = doc.text_content()
    lines = [re.sub(r"[ \t 　]+", " ", ln).strip() for ln in raw.splitlines()]
    out, blank = [], False
    for ln in lines:
        if not ln:
            if not blank and out:
                out.append("")
            blank = True
            continue
        out.append(ln)
        blank = False
    return "\n".join(out).strip()


def _image_urls(doc, base: str) -> list[str]:
    urls = []
    for img in doc.xpath("//img[@src or @data-src]"):
        src = img.get("data-src") or img.get("src")
        if not src or src.startswith("data:"):
            continue
        if re.search(r"(logo|icon|btn|banner_s|sprite|blank)", src, re.I):
            continue
        u = urljoin(base, src)
        if u not in urls:
            urls.append(u)
    return urls


_META_CHARSET = re.compile(rb"""<meta[^>]+charset=["']?([\w-]+)""", re.I)


def decode_html(r: httpx.Response) -> str:
    """국내 채용 사이트는 아직 EUC-KR 이 많다. 헤더 → meta → UTF-8 → CP949 순서로 고른다."""
    m = re.search(r"charset=([\w-]+)", r.headers.get("content-type", ""), re.I)
    cands = [m.group(1)] if m else []
    mm = _META_CHARSET.search(r.content[:4096])
    if mm:
        cands.append(mm.group(1).decode("ascii", "ignore"))
    cands += ["utf-8", "cp949"]
    for enc in cands:
        enc = "cp949" if enc.lower() in ("euc-kr", "ks_c_5601-1987", "ksc5601") else enc
        try:
            return r.content.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return r.content.decode("utf-8", "replace")


def render_html(url: str) -> str:
    """스크립트로 그리는 화면(채용 솔루션 페이지 등)을 화면 없는 크롬으로 한 번 그려 HTML 을 돌려준다.
    동생 PC 에 깔린 크롬 → 엣지 → Playwright 번들 순. 로그인·캡차는 건드리지 않는다."""
    import os
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = None
        if exe := os.environ.get("SJH_CHROME"):
            b = p.chromium.launch(executable_path=exe, headless=True)
        else:
            for ch in ("chrome", "msedge", None):
                try:
                    b = p.chromium.launch(channel=ch, headless=True) if ch else p.chromium.launch(headless=True)
                    break
                except Exception:
                    continue
        if b is None:
            raise FetchError("화면을 그릴 크롬을 찾지 못했어요.")
        try:
            page = b.new_page(user_agent=UA)
            page.goto(url, wait_until="networkidle", timeout=30000)
            return page.content()
        finally:
            b.close()


RENDER = render_html   # 테스트는 끈다(conftest)


def _parse(html: str):
    return lhtml.fromstring(re.sub(r"^\s*<\?xml[^>]*>", "", html) or "<html></html>")


def ocr_images(client: httpx.Client, urls: list[str], ocr) -> list[str]:
    """본문 이미지(작은 아이콘·로고는 뺌)를 내려받아 글자 인식. 문단 목록."""
    return [p for ps in ocr_each(client, urls, ocr) for p in ps]


def ocr_each(client: httpx.Client, urls: list[str], ocr) -> list[list[str]]:
    """이미지마다 글자 인식 문단 목록(주소 순서 그대로, 못 읽은 이미지는 빈 목록)."""
    from app.services.ingest.ocr import lines_to_paragraphs
    out: list[list[str]] = []
    for i, u in enumerate(urls):
        out.append([])
        if i >= MAX_IMAGES or not u:
            continue
        try:
            ir = client.get(u)
        except httpx.HTTPError:
            continue
        if ir.status_code != 200 or len(ir.content) < MIN_IMAGE_BYTES:
            continue
        try:
            lines = ocr.recognize(ir.content)
        except Exception:   # 읽을 수 없는 그림 형식 등
            continue
        if lines:
            out[-1] = [p for p, _ in lines_to_paragraphs(lines)]
    return out


def fetch(url: str, ocr=None, transport: httpx.BaseTransport | None = None, render="default") -> Fetched:
    """글이 거의 없으면 ① 화면 없는 크롬으로 그려 다시 읽고 ② 그래도 짧으면 본문 이미지를 글자 인식."""
    if render == "default":
        render = RENDER if transport is None else None
    try:
        with httpx.Client(timeout=20, follow_redirects=True, transport=transport, headers={"User-Agent": UA}) as c:
            r = c.get(url)
            if r.status_code in (401, 403):
                raise FetchError("이 공고 페이지는 로그인이 필요하거나 앱이 읽는 걸 막고 있어요. 공고 본문을 복사해 붙여 넣어 주세요.")
            if r.status_code >= 400:
                raise FetchError(f"공고 페이지를 열지 못했어요({r.status_code}). 주소를 확인하거나 본문을 붙여 넣어 주세요.")
            doc = _parse(decode_html(r))
            title = (doc.findtext(".//title") or "").strip()
            images = _image_urls(doc, str(r.url))
            text = html_to_text(doc)
            if len(text) < MIN_TEXT and render is not None:
                try:
                    doc2 = _parse(render(str(r.url)))
                    title = (doc2.findtext(".//title") or "").strip() or title
                    images = _image_urls(doc2, str(r.url)) or images
                    text2 = html_to_text(doc2)
                    text = text2 if len(text2) > len(text) else text
                except Exception:   # 크롬이 없거나 막힌 경우: 이미지 글자 인식으로 넘어간다
                    pass
            ocr_used = False
            if ocr is not None and images and len(text) < OCR_TEXT_MAX:
                parts = ocr_images(c, images, ocr)
                if parts:
                    text = (text + "\n\n" + "\n\n".join(parts)).strip()
                    ocr_used = True
    except httpx.HTTPError as e:
        raise FetchError("공고 페이지에 연결하지 못했어요. 인터넷 연결이나 주소를 확인해 주세요.") from e
    if len(text) < MIN_TEXT:
        raise FetchError("이 페이지에서 공고 글을 거의 찾지 못했어요(이미지나 스크립트로 된 화면일 수 있어요). "
                         "공고 본문을 복사해 붙여 넣어 주세요.")
    return Fetched(url=str(r.url), title=title, text=text, ocr_used=ocr_used)
