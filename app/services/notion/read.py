"""F-31 노션에서 읽어 오기: 앱의 노션 연결(내보내기와 같은 토큰)로 동생이 고른 페이지와 그 하위 페이지·DB 줄을
취업 폴더 「노션/」에 md 로 옮긴다. 그다음은 폴더에 직접 넣은 파일처럼 장부 정리가 읽는다.

- 앱이 볼 수 있는 건 노션 로그인 때 허용했거나 페이지 「연결」에 앱을 더한 페이지와 그 하위뿐이다.
- 앱이 내보내는 「경험 장부」 페이지와 그 표는 읽지 않는다(앱이 쓴 결과를 다시 자료로 읽는 고리를 막음).
- 페이지마다 md 하나: 「노션/<페이지>.md」, 하위는 「노션/<페이지>/<하위>.md」, DB 줄은 「…/<DB 이름>/<줄>.md」(맨 위에 속성).
  노션에 올린 사진·PDF 는 그 페이지 옆 「<페이지>_첨부/」 에 받아 둔다(장부는 그 페이지의 첨부로 읽음, `inbox.attached_to`).
- 다시 가져오면 글이 바뀐 파일만 다시 쓴다. 앱이 만든 파일만 건드린다(설정 `notion.read_files`).
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

import httpx

from app.db.settings import get_setting, set_setting
from app.services.ingest.inbox import ATTACH_SUFFIX, MAX_FILE_BYTES, safe_name
from app.services.notion.export import NotionClient, NotionError, page_id_from

NOTION_DIR = "노션"
READ_PAGES = "notion.read_pages"    # [{"id", "title"}] 동생이 고른 읽어 올 페이지
READ_FILES = "notion.read_files"    # {페이지 id: 취업 폴더 안 경로} 앱이 만든 파일
LAST_READ = "notion.last_read"
MAX_PAGES = 400                     # 한 번에 읽는 페이지(무한히 깊은 하위 막기)
FILE_TYPES = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".heic", ".pdf", ".docx", ".hwp", ".hwpx",
              ".xlsx", ".pptx", ".txt", ".md"}


def _norm(i: str | None) -> str:
    return (i or "").replace("-", "")


def excluded_ids(conn: sqlite3.Connection) -> set[str]:
    """앱이 쓰는 곳(경험 장부 페이지·그 표)."""
    return {_norm(get_setting(conn, k)) for k in ("notion.page_id", "notion.db_id") if get_setting(conn, k)}


def add_page(conn: sqlite3.Connection, text: str, title: str = "") -> dict:
    pid = page_id_from(text)
    if not pid:
        raise NotionError("노션 페이지 주소를 확인해 주세요.")
    if _norm(pid) in excluded_ids(conn):
        raise NotionError("여기는 앱이 경험 장부를 쓰는 곳이라 읽어 오지 않아요.")
    pages = [p for p in get_setting(conn, READ_PAGES) or [] if _norm(p["id"]) != _norm(pid)]
    pages.append({"id": pid, "title": title or ""})
    set_setting(conn, READ_PAGES, pages)
    return pages[-1]


def remove_page(conn: sqlite3.Connection, pid: str) -> None:
    set_setting(conn, READ_PAGES, [p for p in get_setting(conn, READ_PAGES) or [] if _norm(p["id"]) != _norm(pid)])


# ---------------------------------------------------------------- 블록 → 마크다운

def _rt(items: list[dict] | None) -> str:
    out = []
    for t in items or []:
        s = t.get("plain_text", "")
        a = t.get("annotations") or {}
        if s.strip() and a.get("bold"):
            s = f"**{s}**"
        if t.get("href") and s.strip():
            s = f"[{s}]({t['href']})"
        out.append(s)
    return "".join(out)


def prop_text(p: dict) -> str:
    """DB 속성 값 하나를 글로. 사람·관계처럼 id 만 있는 값은 뺀다."""
    t = p.get("type")
    v = p.get(t)
    if t in ("title", "rich_text"):
        return _rt(v)
    if t == "number":
        return "" if v is None else f"{v:g}"
    if t in ("select", "status"):
        return (v or {}).get("name", "")
    if t == "multi_select":
        return ", ".join(o.get("name", "") for o in v or [])
    if t == "date" and v:
        return v.get("start", "") + (f" ~ {v['end']}" if v.get("end") else "")
    if t == "checkbox":
        return "예" if v else "아니요"
    if t in ("url", "email", "phone_number"):
        return v or ""
    if t == "formula" and v:
        return str(v.get(v.get("type")) or "")
    if t == "files":
        return ", ".join(f.get("name", "") for f in v or [])
    if t in ("created_time", "last_edited_time"):
        return (v or "")[:10]
    return ""


def page_title(page: dict) -> str:
    for p in (page.get("properties") or {}).values():
        if p.get("type") == "title":
            return _rt(p.get("title")).replace("**", "").strip()
    return ""


class Reader:
    def __init__(self, client: NotionClient, folder: Path, skip: set[str], http: httpx.Client | None = None):
        self.c, self.folder, self.skip = client, Path(folder), skip
        self.http = http
        self.written: dict[str, str] = {}
        self.changed = self.same = self.files = 0
        self.errors: list[str] = []
        self.seen: set[str] = set()

    # ---- 노션 읽기
    def blocks(self, bid: str) -> list[dict]:
        out, cursor = [], None
        while True:
            q = f"/blocks/{bid}/children?page_size=100" + (f"&start_cursor={cursor}" if cursor else "")
            data = self.c.call("GET", q)
            out += data.get("results", [])
            if not data.get("has_more"):
                return out
            cursor = data.get("next_cursor")

    def rows(self, dbid: str) -> list[dict]:
        out, cursor = [], None
        while True:
            body = {"page_size": 100} | ({"start_cursor": cursor} if cursor else {})
            data = self.c.call("POST", f"/databases/{dbid}/query", body)
            out += data.get("results", [])
            if not data.get("has_more"):
                return out
            cursor = data.get("next_cursor")

    # ---- 페이지 하나 → 파일
    def page(self, pid: str, where: Path, page: dict | None = None, top: bool = False) -> str | None:
        if _norm(pid) in self.skip or _norm(pid) in self.seen or len(self.seen) >= MAX_PAGES:
            return None
        self.seen.add(_norm(pid))
        try:
            page = page or self.c.call("GET", f"/pages/{pid}")
        except LookupError:
            if not top:   # 고른 페이지는 read_all 이 이름을 대고 알린다
                self.errors.append("앱이 볼 수 없는 하위 페이지가 있어요(노션에서 그 페이지 「연결」에 앱을 더해 주세요).")
            return None
        if page.get("archived") or page.get("in_trash"):
            return None
        title = page_title(page) or "제목 없음"
        name = safe_name(title, 60)
        md_path = where / f"{name}.md"
        lines = [f"# {title}", "", f"- 원본: {page.get('url') or ''}", f"- 노션에서 고친 날: {(page.get('last_edited_time') or '')[:10]}"]
        if page.get("parent", {}).get("type") == "database_id":   # DB 줄: 속성을 맨 위 목록으로
            for k, p in (page.get("properties") or {}).items():
                if p.get("type") != "title" and (v := prop_text(p)):
                    lines.append(f"- {k}: {v}")
        lines += ["", "---", ""]
        body = self.render(self.blocks(pid), where / name, md_path)
        self.write(pid, md_path, "\n".join(lines) + body)
        return title

    def render(self, blocks: list[dict], sub: Path, md_path: Path, depth: int = 0) -> str:
        out: list[str] = []
        pad = "  " * depth
        n = 0
        for b in blocks:
            t = b.get("type")
            v = b.get(t) or {}
            text = _rt(v.get("rich_text"))
            n = n + 1 if t == "numbered_list_item" else 0
            if t == "paragraph":
                out.append(pad + text if text else "")
            elif t in ("heading_1", "heading_2", "heading_3"):
                out.append(f"{'#' * (int(t[-1]) + 1)} {text}")
            elif t == "bulleted_list_item":
                out.append(f"{pad}- {text}")
            elif t == "numbered_list_item":
                out.append(f"{pad}{n}. {text}")
            elif t == "to_do":
                out.append(f"{pad}- [{'x' if v.get('checked') else ' '}] {text}")
            elif t in ("quote", "callout"):
                out.append(f"{pad}> {text}")
            elif t == "toggle":
                out.append(f"{pad}- {text}")
            elif t == "code":
                out.append(f"```\n{text}\n```")
            elif t == "divider":
                out.append("---")
            elif t == "equation":
                out.append(v.get("expression", ""))
            elif t in ("bookmark", "embed", "link_preview"):
                out.append(f"{pad}- 링크: {_rt(v.get('caption')) or ''} {v.get('url', '')}".rstrip())
            elif t == "table":
                out += self.table(b)
                continue
            elif t == "child_page":
                got = self.page(b["id"], sub)
                if got:
                    out.append(f"{pad}- 하위 페이지: {got}")
                continue
            elif t == "child_database":
                got = self.database(b["id"], v.get("title") or "표", sub)
                if got:
                    out.append(f"{pad}- 표: {got}")
                continue
            elif t in ("image", "file", "pdf"):
                out.append(pad + self.attachment(v, md_path))
                continue
            if b.get("has_children") and t not in ("child_page", "child_database"):
                try:
                    kids = self.blocks(b["id"])
                except LookupError:
                    kids = []
                # 열(column)·동기화 블록은 안쪽을 그대로, 목록·토글은 한 단 들여서
                inner = depth + (1 if t in ("bulleted_list_item", "numbered_list_item", "to_do", "toggle") else 0)
                out.append(self.render(kids, sub, md_path, inner))
        return "\n".join(out).strip("\n") + "\n"

    def table(self, b: dict) -> list[str]:
        rows = [[_rt(c) for c in (r.get("table_row") or {}).get("cells", [])] for r in self.blocks(b["id"])]
        if not rows:
            return []
        w = max(len(r) for r in rows)
        rows = [r + [""] * (w - len(r)) for r in rows]
        fix = lambda r: "| " + " | ".join(c.replace("|", "/").replace("\n", " ") for c in r) + " |"
        return [fix(rows[0]), "|" + " --- |" * w] + [fix(r) for r in rows[1:]]

    def database(self, dbid: str, title: str, where: Path) -> str | None:
        if _norm(dbid) in self.skip:
            return None
        try:
            rows = self.rows(dbid)
        except (LookupError, NotionError):
            self.errors.append(f"표 「{title}」를 읽지 못했어요.")
            return None
        d = where / safe_name(title, 60)
        for r in rows:
            self.page(r["id"], d, r)
        return f"{title} ({len(rows)}줄)"

    def attachment(self, v: dict, md_path: Path) -> str:
        """노션에 올린 파일은 받아서 페이지 옆 「_첨부」 폴더에, 바깥 링크는 주소만."""
        cap = _rt(v.get("caption"))
        if v.get("type") != "file":
            return f"- 첨부 링크: {cap} {(v.get('external') or {}).get('url', '')}".rstrip()
        url = (v.get("file") or {}).get("url", "")
        name = safe_name(Path(httpx.URL(url).path).name if url else "", 80) if url else ""
        if not name or Path(name).suffix.lower() not in FILE_TYPES or self.http is None:
            return f"- 첨부: {name or cap or '파일'}"
        adir = md_path.parent / (md_path.stem + ATTACH_SUFFIX)
        target = adir / name
        rel = f"{adir.name}/{name}"
        if target.exists():
            return f"- 첨부: [{name}](<{rel}>)"
        try:
            r = self.http.get(url)
        except httpx.HTTPError:
            return f"- 첨부: {name} (받지 못함)"
        if r.status_code != 200 or not r.content or len(r.content) > MAX_FILE_BYTES:
            return f"- 첨부: {name} (받지 못함)"
        adir.mkdir(parents=True, exist_ok=True)
        target.write_bytes(r.content)
        self.files += 1
        return f"- 첨부: [{name}](<{rel}>)"

    def write(self, pid: str, path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        rel = path.relative_to(self.folder).as_posix()
        self.written[_norm(pid)] = rel
        old = path.read_text(encoding="utf-8-sig") if path.is_file() else None
        if old is not None and old.replace("\r\n", "\n") == text.replace("\r\n", "\n"):
            self.same += 1
            return
        path.write_text(text, encoding="utf-8-sig", newline="\r\n")
        self.changed += 1


def read_all(conn: sqlite3.Connection, folder: Path, token: str, transport: httpx.BaseTransport | None = None) -> str:
    """고른 페이지를 모두 읽어 폴더에 쓴다. 알림 문장을 돌려준다."""
    pages = get_setting(conn, READ_PAGES) or []
    if not pages:
        return "읽어 올 노션 페이지를 먼저 골라 주세요."
    folder = Path(folder)
    root = folder / NOTION_DIR
    client = NotionClient(token, transport)
    http = httpx.Client(timeout=60, follow_redirects=True, transport=transport)
    reader = Reader(client, folder, excluded_ids(conn), http)
    try:
        for p in pages:
            try:
                got = reader.page(p["id"], root, top=True)
            except LookupError:
                got = None
            if got is None and _norm(p["id"]) not in reader.written:
                reader.errors.append(f"「{p.get('title') or p['id']}」 페이지를 볼 수 없어요. 노션에서 그 페이지 「연결」에 앱을 더해 주세요.")
            elif got and got != p.get("title"):
                p["title"] = got
    finally:
        client.close()
        http.close()
    set_setting(conn, READ_PAGES, pages)
    known = get_setting(conn, READ_FILES) or {}
    set_setting(conn, READ_FILES, known | reader.written)
    set_setting(conn, LAST_READ, datetime.now().isoformat(timespec="seconds"))
    msg = f"노션 페이지 {len(reader.written)}개를 읽었어요. 새로 쓰거나 바뀐 파일 {reader.changed}개"
    msg += f", 받은 첨부 {reader.files}개" if reader.files else ""
    msg += "." if not reader.errors else ". " + " ".join(dict.fromkeys(reader.errors))
    return msg
