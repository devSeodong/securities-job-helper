"""F-31 주소로 넣기: 블로그 글·GitHub 저장소·공개 웹 페이지를 읽어 취업 폴더 「링크/」에 md 로 남긴다.

그다음은 폴더에 직접 넣은 파일처럼 장부 정리가 읽는다. 읽은 글은 이 PC 에만 남는다.
- 블로그(티스토리·벨로그·네이버 블로그 …) 글 주소면 그 글의 본문만, 블로그 첫 화면 주소면 RSS 글 목록을 돌려줘 고르게 한다.
- GitHub 저장소는 공개 API 로 설명·주제·언어·기간·README 를, 사용자 주소면 저장소 목록(포크 빼고)을 돌려준다.
- 그 밖의 공개 페이지는 공고 읽기와 같은 부품(`postings.fetch`: 인코딩, 글이 없으면 화면 없는 크롬, 본문 이미지 OCR)으로.
- 로그인해야 보이는 곳은 읽지 않는다(노션은 앱의 노션 연결 `notion.read`, 그 밖은 크롬 확장 저장).
같은 주소를 다시 넣으면 글이 바뀌었을 때만 앱이 만든 그 파일을 새 글로 바꾼다(설정 `links.saved`).
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx

from app.db.settings import get_setting, set_setting
from app.services.ingest.inbox import safe_name, unique_path
from app.services.postings import fetch as pf

LINK_DIR = "링크"
SAVED = "links.saved"          # {정리한 주소: {"path": 취업 폴더 안 경로, "hash", "title", "at"}}
GITHUB_API = "https://api.github.com"
MAX_PICK = 50                  # 목록에서 한 번에 고를 수 있는 글
MIN_TEXT = 80

# 블로그 본문 칸(먼저 맞는 것). 메뉴·댓글·추천 글을 빼고 글만 읽는다
ARTICLE_XPATHS = (
    "//*[contains(@class,'se-main-container')]",          # 네이버 블로그(스마트에디터)
    "//*[@id='postViewArea']",                              # 네이버 블로그(옛 에디터)
    "//*[contains(@class,'tt_article_useless_p_margin')]",  # 티스토리
    "//*[contains(@class,'entry-content')]", "//*[@id='article-view']", "//*[contains(@class,'article-view')]",
    "//*[contains(@class,'atom-one')]",                      # 벨로그
    "//article", "//main",
)


class LinkError(Exception):
    """화면에 그대로 보여 줄 해요체 문장."""


@dataclass
class Page:
    url: str
    title: str
    text: str
    kind: str = "웹 페이지"
    facts: list[tuple[str, str]] = field(default_factory=list)   # 맨 위 목록(GitHub 언어·기간 …)


@dataclass
class Pick:
    """목록 주소(블로그 첫 화면·GitHub 사용자)에서 고를 글."""
    url: str
    title: str
    note: str = ""


# ---------------------------------------------------------------- 주소 가르기

def classify(url: str) -> tuple[str, dict]:
    """(종류, 값). 종류: notion · github_repo · github_user · blog_home · page."""
    s = urlsplit(url.strip())
    if s.scheme not in ("http", "https") or not s.netloc:
        raise LinkError("http 나 https 로 시작하는 주소를 넣어 주세요.")
    host, parts = s.netloc.lower().removeprefix("www."), [p for p in s.path.split("/") if p]
    if host.endswith("notion.so") or host.endswith("notion.site") or host == "app.notion.com":
        return "notion", {}
    if host == "github.com":
        if len(parts) >= 2 and parts[0] not in ("orgs", "settings", "topics"):
            return "github_repo", {"owner": parts[0], "repo": parts[1].removesuffix(".git")}
        if len(parts) == 1:
            return "github_user", {"owner": parts[0]}
    feed = _feed_of(host, parts, s)
    if feed:
        return "blog_home", {"feed": feed}
    return "page", {}


def _feed_of(host: str, parts: list[str], s) -> str | None:
    """블로그 첫 화면이면 그 블로그의 RSS 주소."""
    if host in ("blog.naver.com", "m.blog.naver.com"):
        q = parse_qs(s.query)
        if len(parts) == 1 and parts[0] not in ("PostView.naver", "PostList.naver") and "logNo" not in q:
            return f"https://rss.blog.naver.com/{parts[0]}.xml"
        return None
    if host == "velog.io":
        if len(parts) == 1 and parts[0].startswith("@") or len(parts) == 2 and parts[1] in ("posts", "series"):
            return f"https://v2.velog.io/rss/{parts[0]}"
        return None
    if host.endswith(".tistory.com") and (not parts or parts[0] == "category"):
        return f"https://{host}/rss"
    return None


def _naver_post(url: str) -> str:
    """네이버 블로그 글은 틀(iframe) 안에 있어서 모바일 글 주소로 읽는다."""
    s = urlsplit(url)
    host = s.netloc.lower().removeprefix("www.")
    if host not in ("blog.naver.com", "m.blog.naver.com"):
        return url
    q = parse_qs(s.query)
    parts = [p for p in s.path.split("/") if p]
    if q.get("blogId") and q.get("logNo"):
        return f"https://m.blog.naver.com/{q['blogId'][0]}/{q['logNo'][0]}"
    if len(parts) == 2 and parts[1].isdigit():
        return f"https://m.blog.naver.com/{parts[0]}/{parts[1]}"
    return url


# ---------------------------------------------------------------- 읽기

def _client(transport):
    return httpx.Client(timeout=20, follow_redirects=True, transport=transport, headers={"User-Agent": pf.UA})


def blog_list(feed: str, transport: httpx.BaseTransport | None = None) -> list[Pick]:
    """RSS 글 목록(최근 것부터)."""
    from lxml import etree
    try:
        with _client(transport) as c:
            r = c.get(feed)
    except httpx.HTTPError as e:
        raise LinkError("블로그 글 목록을 열지 못했어요. 인터넷 연결이나 주소를 확인해 주세요.") from e
    if r.status_code >= 400:
        raise LinkError(f"블로그 글 목록을 열지 못했어요({r.status_code}). 글 하나의 주소를 넣어 주세요.")
    try:
        root = etree.fromstring(r.content, parser=etree.XMLParser(recover=True, resolve_entities=False, no_network=True))
    except etree.XMLSyntaxError as e:
        raise LinkError("블로그 글 목록을 읽지 못했어요. 글 하나의 주소를 넣어 주세요.") from e
    out = []
    for it in root.iter("item") if root is not None else []:
        link = (it.findtext("link") or "").strip()
        if link.startswith("http"):
            out.append(Pick(url=link, title=(it.findtext("title") or "제목 없음").strip(),
                            note=_date((it.findtext("pubDate") or "").strip())))
    if not out:
        raise LinkError("이 블로그에서 글 목록을 찾지 못했어요. 글 하나의 주소를 넣어 주세요.")
    return out


def _date(rfc: str) -> str:
    from email.utils import parsedate_to_datetime
    try:
        return parsedate_to_datetime(rfc).strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        return ""


def read_page(url: str, ocr=None, transport: httpx.BaseTransport | None = None) -> Page:
    """글 한 편. 블로그면 본문 칸만, 아니면 화면 글 전체(공고 읽기와 같은 부품)."""
    real = _naver_post(url)
    try:
        with _client(transport) as c:
            r = c.get(real)
            if r.status_code in (401, 403):
                raise LinkError("이 페이지는 로그인이 필요하거나 앱이 읽는 걸 막고 있어요. 크롬에서 연 뒤 확장 패널로 저장해 주세요.")
            if r.status_code >= 400:
                raise LinkError(f"페이지를 열지 못했어요({r.status_code}). 주소를 확인해 주세요.")
            doc = pf._parse(pf.decode_html(r))
            title = _title(doc)
            body = _article(doc)
            if body is not None:
                text = pf.html_to_text(body)
                images = pf._image_urls(body, str(r.url))
                kind = "블로그 글"
            else:
                text = ""
            if body is None or len(text) < MIN_TEXT:
                got = pf.fetch(real, ocr=ocr, transport=transport)   # 스크립트 화면은 그려서, 이미지 글은 OCR
                return Page(url=url, title=title or got.title, text=got.text)
            if ocr is not None and images and len(text) < pf.OCR_TEXT_MAX:
                parts = pf.ocr_images(c, images, ocr)
                if parts:
                    text += "\n\n" + "\n\n".join(parts)
    except pf.FetchError as e:
        raise LinkError(str(e).replace("공고 ", "")) from e
    except httpx.HTTPError as e:
        raise LinkError("페이지에 연결하지 못했어요. 인터넷 연결이나 주소를 확인해 주세요.") from e
    return Page(url=url, title=title, text=text, kind=kind)


def _title(doc) -> str:
    for xp in ("//meta[@property='og:title']/@content", "//title/text()"):
        v = doc.xpath(xp)
        if v and str(v[0]).strip():
            return re.sub(r"\s*[|:-]\s*(네이버 블로그|velog|티스토리)\s*$", "", str(v[0]).strip())
    return ""


def _article(doc):
    for xp in ARTICLE_XPATHS:
        found = doc.xpath(xp)
        if found:
            return max(found, key=lambda e: len(e.text_content()))
    return None


# ---------------------------------------------------------------- GitHub

def _gh(c: httpx.Client, path: str, raw: bool = False):
    r = c.get(GITHUB_API + path, headers={"Accept": "application/vnd.github.raw" if raw else "application/vnd.github+json"})
    if r.status_code == 404:
        return None
    if r.status_code == 403 and r.headers.get("x-ratelimit-remaining") == "0":
        raise LinkError("GitHub 가 잠시 요청을 막았어요(한 시간에 60번). 조금 뒤에 다시 넣어 주세요.")
    if r.status_code >= 400:
        raise LinkError(f"GitHub 에서 읽지 못했어요({r.status_code}).")
    return r.text if raw else r.json()


def github_repo(owner: str, repo: str, transport: httpx.BaseTransport | None = None) -> Page:
    try:
        with _client(transport) as c:
            info = _gh(c, f"/repos/{owner}/{repo}")
            if not info:
                raise LinkError("이 저장소를 찾지 못했어요. 공개 저장소인지 확인해 주세요.")
            langs = _gh(c, f"/repos/{owner}/{repo}/languages") or {}
            readme = _gh(c, f"/repos/{owner}/{repo}/readme", raw=True) or ""
    except httpx.HTTPError as e:
        raise LinkError("GitHub 에 연결하지 못했어요. 인터넷 연결을 확인해 주세요.") from e
    total = sum(langs.values()) or 1
    facts = [("저장소", info.get("full_name") or f"{owner}/{repo}")]
    if info.get("description"):
        facts.append(("설명", info["description"]))
    if langs:
        facts.append(("언어", ", ".join(f"{k} {round(100 * v / total)}%" for k, v in list(langs.items())[:6])))
    if info.get("topics"):
        facts.append(("주제", ", ".join(info["topics"])))
    facts.append(("기간", f"{(info.get('created_at') or '')[:10]} ~ {(info.get('pushed_at') or '')[:10]}"))
    if info.get("homepage"):
        facts.append(("사이트", info["homepage"]))
    if info.get("fork"):
        facts.append(("포크", "다른 저장소를 복사해 온 것"))
    return Page(url=info.get("html_url") or f"https://github.com/{owner}/{repo}", title=info.get("name") or repo,
                text=readme.strip(), kind="GitHub 저장소", facts=facts)


def github_user(owner: str, transport: httpx.BaseTransport | None = None) -> list[Pick]:
    try:
        with _client(transport) as c:
            repos = _gh(c, f"/users/{owner}/repos?per_page=100&sort=pushed") or []
    except httpx.HTTPError as e:
        raise LinkError("GitHub 에 연결하지 못했어요. 인터넷 연결을 확인해 주세요.") from e
    out = [Pick(url=r["html_url"], title=r["name"],
                note=" · ".join(x for x in (r.get("language") or "", (r.get("pushed_at") or "")[:10], r.get("description") or "") if x))
           for r in repos if not r.get("fork") and r.get("html_url")]
    if not out:
        raise LinkError("이 사용자의 공개 저장소를 찾지 못했어요(포크는 빼요).")
    return out


# ---------------------------------------------------------------- 저장

def to_markdown(p: Page, now: datetime | None = None) -> str:
    now = now or datetime.now()
    head = [f"# {p.title or '제목 없음'}", "", f"- 원본: {p.url}", f"- 종류: {p.kind}"]
    head += [f"- {k}: {v}" for k, v in p.facts]
    head += [f"- 가져온 날: {now:%Y-%m-%d}", "", "---", ""]
    return "\n".join(head) + (p.text.strip() or "(본문 없음)") + "\n"


def _key(url: str) -> str:
    s = urlsplit(url.strip())
    return f"{s.netloc.lower().removeprefix('www.')}{s.path.rstrip('/')}" + (f"?{s.query}" if s.query else "")


def save(conn: sqlite3.Connection, folder: Path, p: Page, asked_url: str | None = None) -> tuple[Path, str]:
    """(파일, 「new」·「updated」·「same」). 같은 주소는 앱이 만든 그 파일을 바꾼다(글이 같으면 그대로)."""
    folder = Path(folder)
    text = to_markdown(p)
    body_hash = hashlib.sha256((p.title + "\n" + p.text + repr(p.facts)).encode()).hexdigest()
    saved = get_setting(conn, SAVED) or {}
    key = _key(asked_url or p.url)
    old = saved.get(key)
    if old and (folder / old["path"]).is_file():
        path = folder / old["path"]
        if old.get("hash") == body_hash:
            return path, "same"
        state = "updated"
    else:
        d = folder / LINK_DIR
        d.mkdir(parents=True, exist_ok=True)
        path = unique_path(d, f"{datetime.now():%Y-%m-%d}_{safe_name(p.title or 'link', 50)}.md")
        state = "new"
    # 메모장에서도 바로 열리게 UTF-8(BOM)·Windows 줄바꿈
    path.write_text(text, encoding="utf-8-sig", newline="\r\n")
    saved[key] = {"path": path.relative_to(folder).as_posix(), "hash": body_hash, "title": p.title,
                  "url": p.url, "at": datetime.now().isoformat(timespec="seconds")}
    set_setting(conn, SAVED, saved)
    return path, state


def saved_links(conn: sqlite3.Connection) -> list[dict]:
    rows = [dict(v, key=k) for k, v in (get_setting(conn, SAVED) or {}).items()]
    return sorted(rows, key=lambda r: r.get("at") or "", reverse=True)


def add(conn: sqlite3.Connection, folder: Path, url: str, ocr=None, transport=None) -> dict:
    """주소 하나. {"saved": [(파일, 상태)]} 또는 고를 목록 {"pick": [Pick], "from": 종류}."""
    kind, v = classify(url)
    if kind == "notion":
        raise LinkError("노션 주소는 설정의 노션 연결로 읽어요. 「설정 › 노션」에서 「읽어 올 페이지」로 넣어 주세요.")
    if kind == "github_user":
        return {"pick": github_user(v["owner"], transport), "from": "GitHub 저장소"}
    if kind == "blog_home":
        return {"pick": blog_list(v["feed"], transport)[:MAX_PICK], "from": "블로그 글"}
    page = github_repo(v["owner"], v["repo"], transport) if kind == "github_repo" else read_page(url, ocr, transport)
    return {"saved": [save(conn, folder, page, url)]}


def refresh(conn: sqlite3.Connection, folder: Path, ocr=None, transport=None) -> tuple[int, int, list[str]]:
    """넣은 주소를 모두 다시 읽는다. (바뀐 수, 그대로인 수, 못 읽은 까닭)."""
    changed = same = 0
    errors = []
    for row in saved_links(conn):
        url = row.get("url") or ("https://" + row["key"])
        kind, v = classify(url)
        try:
            page = github_repo(v["owner"], v["repo"], transport) if kind == "github_repo" else read_page(url, ocr, transport)
            _p, st = save(conn, folder, page, url)
        except LinkError as e:
            errors.append(f"{row.get('title') or url}: {e}")
            continue
        changed += st != "same"
        same += st == "same"
    return changed, same, errors


def join(base: str, href: str) -> str:   # 화면 링크용
    return urljoin(base, href)
