"""F-05·F-06 공고 자동 모으기 (T-02).

두 곳에서만 모은다. 공고 모음 사이트(링커리어 등)는 약관이 프로그램 수집을 막아서 건드리지 않는다.

1. 공식 채용 API(사람인 오픈 API): 프로그램이 가져가라고 열어 둔 창구. 동생이 받은 access-key 로
   설정 낱말(기본 「증권」)마다 최근 30일 목록을 1번 묻는다(고용24 Open API 는 기업회원 전용이라 못 씀).
2. 증권사 채용 페이지: 동생이 넣은 채용 공고 목록 주소를 하루 1번 읽는다. robots.txt 가 막으면 읽지 않는다.
   목록 화면의 링크 가운데 공고처럼 보이는 것(채용·모집·인턴·신입 같은 낱말)만 후보로 남긴다.
   스크립트로 그리는 화면이라 링크가 안 보이면 화면 없는 크롬으로 한 번 그려서 읽는다.

찾은 공고는 `found_postings` 에 「새로 찾은 공고」로만 쌓고, 동생이 「공고로 저장」을 눌러야 공고가 된다
(요건 카드 AI 는 그때 1번). 같은 주소는 한 번만. 「안 볼래요」는 다시 띄우지 않는다.
AI 는 부르지 않는다.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime, timedelta
from urllib import robotparser
from urllib.parse import urljoin, urlsplit

import httpx
from lxml import html as lhtml

from app.db.settings import get_setting, set_setting
from app.services.postings.fetch import UA, canonical, decode_html, render_html

PAGES = "collect.pages"            # [{"name": "OO증권", "url": "https://..."}]
API_KEY = "collect.saramin_key"
KEYWORDS = "collect.keywords"      # 사람인 검색 낱말
LAST = "collect.last_run"          # {"at", "new", "errors": [...]}
AUTO = "collect.auto"              # 하루 1번 저절로(기본 켬)
DEFAULT_KEYWORDS = ["증권"]
EVERY = timedelta(hours=20)        # 「하루 1번」. 아침에 켜면 어제 저녁 뒤로 한 번 돈다
SARAMIN_URL = "https://oapi.saramin.co.kr/job-search"
SARAMIN_SIGNUP = "https://oapi.saramin.co.kr/guide/info"
COUNT = 110                        # 사람인 한 번에 최대. 하루 500번 한도라 낱말 몇 개 × 하루 1번이면 넉넉하다
UA_NAME = "securities-job-helper/1.0"   # robots.txt 를 볼 때 쓰는 이름

POST_WORDS = re.compile(r"채용|모집|인턴|신입|경력|공채|수시|체험형|채용형|recruit|intern", re.I)
NAV_TEXT = re.compile(r"^(채용\s*(공고|안내|정보|절차|문의|FAQ|소식)?|인재\s*채용|채용\s*공고\s*보기|공고\s*보기|모집\s*요강|"
                      r"recruit(ment)?|careers?|채용\s*홈|지원하기|입사지원|더\s*보기|목록)$", re.I)
MIN_LINKS_BEFORE_RENDER = 1
MIN_TITLE, MAX_TITLE = 6, 120


class CollectError(Exception):
    """화면에 보여 줄 해요체 문장."""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------------- 설정

def pages(conn) -> list[dict]:
    return list(get_setting(conn, PAGES) or [])


def add_page(conn, name: str, url: str) -> str:
    name, url = (name or "").strip(), (url or "").strip()
    if url and not url.startswith(("http://", "https://")):
        url = "https://" + url
    try:
        url = canonical(url)
    except Exception:
        raise CollectError("채용 공고 목록 화면의 주소를 넣어 주세요(https:// 로 시작).")
    name = name or urlsplit(url).netloc
    items = [p for p in pages(conn) if p["url"] != url]
    items.append({"name": name[:40], "url": url})
    set_setting(conn, PAGES, items)
    return f"「{name}」 채용 페이지를 넣었어요. 하루 1번 새 공고를 확인해요."


def remove_page(conn, url: str) -> None:
    set_setting(conn, PAGES, [p for p in pages(conn) if p["url"] != url])


def keywords(conn) -> list[str]:
    return list(get_setting(conn, KEYWORDS) or DEFAULT_KEYWORDS)


def set_api(conn, key: str | None, words: str) -> None:
    if key is not None:
        key = key.strip()
        if key:
            set_setting(conn, API_KEY, key)
        else:
            conn.execute("DELETE FROM settings WHERE key = ?", (API_KEY,))
            conn.commit()
    ws = [w.strip() for w in re.split(r"[,\n、·]", words or "") if w.strip()]
    set_setting(conn, KEYWORDS, ws[:8] or DEFAULT_KEYWORDS)


# ---------------------------------------------------------------- 증권사 채용 페이지

def robots_allows(client: httpx.Client, url: str) -> bool:
    """robots.txt 가 이 주소를 막는지. robots.txt 가 없거나 못 읽으면(404 등) 막지 않은 것으로 본다."""
    s = urlsplit(url)
    try:
        r = client.get(f"{s.scheme}://{s.netloc}/robots.txt")
    except httpx.HTTPError:
        return True
    if r.status_code >= 400:
        return r.status_code not in (401, 403)   # 401·403 이면 다 막은 것으로 본다(표준 해석)
    rp = robotparser.RobotFileParser()
    rp.parse(decode_html(r).splitlines())
    return rp.can_fetch(UA_NAME, url) and rp.can_fetch("*", url)


def _clean(t: str) -> str:
    return re.sub(r"\s+", " ", t or "").strip()


def links_from_html(text: str, base: str) -> list[tuple[str, str]]:
    """목록 화면에서 공고처럼 보이는 (주소, 제목). 메뉴(「채용 공고」 같은 짧은 이름)는 뺀다."""
    doc = lhtml.fromstring(re.sub(r"^\s*<\?xml[^>]*>", "", text) or "<html></html>")
    for bad in doc.xpath("//script|//style|//noscript|//header//nav|//footer"):
        bad.drop_tree()
    out, seen = [], set()
    for a in doc.xpath("//a[@href]"):
        href = (a.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        title = _clean(a.text_content()) or _clean(a.get("title") or "")
        if not (MIN_TITLE <= len(title) <= MAX_TITLE) or NAV_TEXT.match(title):
            continue
        if not POST_WORDS.search(title):
            continue
        try:
            url = canonical(urljoin(base, href))
        except Exception:
            continue
        if url in seen or url == canonical(base):
            continue
        seen.add(url)
        out.append((url, title))
    return out


def check_page(client: httpx.Client, name: str, url: str, render=render_html) -> list[dict]:
    if not robots_allows(client, url):
        raise CollectError(f"{name}: 사이트가 프로그램으로 읽는 걸 막아 두어서(robots.txt) 읽지 않았어요.")
    try:
        r = client.get(url)
    except httpx.HTTPError:
        raise CollectError(f"{name}: 채용 페이지에 연결하지 못했어요.")
    if r.status_code >= 400:
        raise CollectError(f"{name}: 채용 페이지를 열지 못했어요({r.status_code}).")
    found = links_from_html(decode_html(r), str(r.url))
    if len(found) < MIN_LINKS_BEFORE_RENDER and render is not None:
        try:
            found = links_from_html(render(str(r.url)), str(r.url))
        except Exception:
            found = []
    if not found:
        raise CollectError(f"{name}: 공고 목록을 찾지 못했어요. 채용 공고 「목록」 화면 주소인지 확인해 주세요.")
    return [{"source": "page", "source_name": name, "url": u, "title": t, "company": name} for u, t in found]


# ---------------------------------------------------------------- 사람인 채용공고 API
# 고용24 Open API 는 기업회원만 쓸 수 있어서(2026-11-29 확인) 사람인 오픈 API 를 쓴다.
# 약관: 키를 남과 나누지 않기, 되팔거나 돈 받지 않기, 출처를 속이지 않기(화면에 「사람인」으로 보여 준다). 하루 500번.

def _saramin_deadline(job: dict) -> str | None:
    ts = job.get("expiration-timestamp")
    try:
        d = date.fromtimestamp(int(ts))
    except (TypeError, ValueError, OSError):
        return None
    close = ((job.get("close-type") or {}).get("code") or "")
    return None if str(close) in ("2", "3", "4") else d.isoformat()   # 채용시·상시·수시는 마감 미정


def check_saramin(client: httpx.Client, key: str, words: list[str]) -> list[dict]:
    out = []
    since = int((datetime.now() - timedelta(days=30)).timestamp())
    for w in words:
        try:
            r = client.get(SARAMIN_URL, headers={"Accept": "application/json"},
                           params={"access-key": key, "keywords": w, "count": COUNT, "sort": "pd",
                                   "published_min": since, "sr": "directhire"})
        except httpx.HTTPError:
            raise CollectError("사람인에 연결하지 못했어요.")
        try:
            data = r.json()
        except ValueError:
            raise CollectError(f"사람인 답을 읽지 못했어요({r.status_code}).")
        if r.status_code >= 400 or "jobs" not in data:
            code = str(data.get("code", "")) if isinstance(data, dict) else ""
            why = {"1": "access-key 가 맞지 않아요", "3": "access-key 가 맞지 않아요", "4": "오늘 쓸 수 있는 횟수를 다 썼어요"}.get(code)
            raise CollectError(f"사람인: {why or (data.get('message') if isinstance(data, dict) else '') or r.status_code}")
        for j in (data["jobs"].get("job") or []):
            pos = j.get("position") or {}
            title, url = _clean(pos.get("title", "")), j.get("url") or ""
            if not title or not url or str(j.get("active", "1")) == "0":
                continue
            comp = ((j.get("company") or {}).get("detail") or {}).get("name") or (j.get("company") or {}).get("name") or ""
            meta = " · ".join(x for x in (_clean((pos.get("location") or {}).get("name", "")).replace("&gt;", ">"),
                                          _clean((pos.get("experience-level") or {}).get("name", ""))) if x)
            out.append({"source": "saramin", "source_name": "사람인", "url": url, "ext_id": str(j.get("id", "")),
                        "title": title, "company": _clean(comp), "deadline": _saramin_deadline(j), "meta": meta})
    return out


# ---------------------------------------------------------------- 한 번 돌기

def _store(conn, items: list[dict]) -> int:
    new = 0
    for it in items:
        cur = conn.execute(
            """INSERT OR IGNORE INTO found_postings(source, source_name, url, ext_id, title, company, deadline, meta, found_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (it["source"], it["source_name"], it["url"], it.get("ext_id"), it["title"][:200], it.get("company", "")[:80],
             it.get("deadline"), it.get("meta", "")[:120], _now()))
        if cur.rowcount:
            # 이미 공고로 넣은 주소면 바로 「저장함」으로
            p = conn.execute("SELECT id FROM postings WHERE canonical_url = ?", (it["url"],)).fetchone()
            if p:
                conn.execute("UPDATE found_postings SET status='saved', posting_id=? WHERE url=?", (p["id"], it["url"]))
            elif not it.get("deadline") or it["deadline"] >= date.today().isoformat():
                new += 1        # 마감 지난 공고는 세지 않는다(화면에도 안 띄움)
    conn.commit()
    return new


def run(conn: sqlite3.Connection, transport: httpx.BaseTransport | None = None, render=render_html) -> str:
    key = get_setting(conn, API_KEY)
    srcs = pages(conn)
    if not key and not srcs:
        raise CollectError("모을 곳이 없어요. 사람인 access-key 를 넣거나 증권사 채용 페이지를 추가해 주세요.")
    errors, new = [], 0
    with httpx.Client(timeout=20, follow_redirects=True, transport=transport, headers={"User-Agent": UA}) as c:
        if key:
            try:
                new += _store(conn, check_saramin(c, key, keywords(conn)))
            except CollectError as e:
                errors.append(str(e))
        for p in srcs:
            try:
                new += _store(conn, check_page(c, p["name"], p["url"], render=render))
            except CollectError as e:
                errors.append(str(e))
    set_setting(conn, LAST, {"at": _now(), "new": new, "errors": errors})
    msg = f"새 공고 {new}개를 찾았어요." if new else "새로 올라온 공고는 없어요."
    if errors:
        msg += f" {len(errors)}곳은 못 읽었어요."
    return msg


def due(conn, now: datetime | None = None) -> bool:
    if get_setting(conn, AUTO, True) is False:
        return False
    if not (get_setting(conn, API_KEY) or pages(conn)):
        return False
    last = (get_setting(conn, LAST) or {}).get("at")
    if not last:
        return True
    return (now or datetime.now()) - datetime.fromisoformat(last) >= EVERY


def save(conn, fid: int, transport=None, ocr=None, provider=None) -> tuple[int, str]:
    """「공고로 저장」: 주소로 읽어 공고를 만든다(스크립트 화면은 그려서, 이미지 공고는 글자 인식으로). 못 읽으면 FetchError."""
    from app.services.postings import store
    f = conn.execute("SELECT * FROM found_postings WHERE id = ?", (fid,)).fetchone()
    if f is None:
        raise KeyError(fid)
    pid, msg = store.add_posting(conn, url=f["url"], ocr=ocr, transport=transport, provider=provider)
    if f["company"]:
        conn.execute("UPDATE postings SET company = ? WHERE id = ? AND company = ''", (f["company"], pid))
    conn.execute("UPDATE found_postings SET status='saved', posting_id=? WHERE id=?", (pid, fid))
    conn.commit()
    return pid, msg


def hide(conn, fid: int) -> None:
    conn.execute("UPDATE found_postings SET status='hidden' WHERE id=? AND status='new'", (fid,))
    conn.commit()


def _live_errors(conn, errors: list[str]) -> list[str]:
    """지난번 못 읽은 곳 중 지금도 모으는 곳 것만. 뺀 채용 페이지·예전 고용24 기록은 다시 돌기 전에도 숨긴다."""
    names = [p["name"] for p in pages(conn)]
    if get_setting(conn, API_KEY):
        names.append("사람인")
    return [e for e in errors if any(str(e).startswith(n) for n in names)]


def view(conn, today: date | None = None) -> dict:
    from app.services.postings.store import d_day
    rows = []
    for r in conn.execute("SELECT * FROM found_postings WHERE status='new' ORDER BY found_at DESC, id DESC LIMIT 200"):
        n, label = d_day(r["deadline"], today)
        if n is not None and n < 0:
            continue                       # 마감 지난 공고는 안 띄운다
        rows.append({**dict(r), "dday_n": n, "dday": label})
    last = dict(get_setting(conn, LAST) or {})
    last["errors"] = _live_errors(conn, last.get("errors") or [])
    return {"items": rows, "last": last, "pages": pages(conn), "has_key": bool(get_setting(conn, API_KEY)),
            "keywords": keywords(conn), "auto": get_setting(conn, AUTO, True) is not False,
            "signup": SARAMIN_SIGNUP,
            "saved": conn.execute("SELECT COUNT(*) FROM found_postings WHERE status='saved'").fetchone()[0]}


def new_count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM found_postings WHERE status='new' AND "
                        "(deadline IS NULL OR deadline >= ?)", (date.today().isoformat(),)).fetchone()[0]


class Scheduler:
    """앱이 켜져 있는 동안 30분마다 「하루 1번」이 됐는지 보고, 됐으면 뒤에서 한 번 돈다.
    켤 때 1분 기다리는 건 폴더 따라잡기와 겹치지 않게."""

    def __init__(self, db_path, first: float = 60.0, every: float = 1800.0):
        import threading
        self.db_path, self.first, self.every = db_path, first, every
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="collect-scheduler", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def tick(self) -> bool:
        from app.db import connect
        from app.services import jobs
        conn = connect(self.db_path)
        try:
            if not due(conn):
                return False
        finally:
            conn.close()
        return jobs.start("collect", "새 공고를 찾고 있어요", self.db_path, lambda c: run(c),
                          hint="모을 곳마다 몇 초씩 걸려요", short="공고 찾는 중")

    def _loop(self) -> None:
        import logging
        wait = self.first
        while not self._stop.wait(wait):
            try:
                self.tick()
            except Exception:
                logging.getLogger(__name__).exception("공고 자동 모으기 확인 실패")
            wait = self.every
