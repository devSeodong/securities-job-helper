"""F-28 경험 장부를 동생의 노션 페이지로 내보낸다. 같은 내용은 데이터 폴더 outputs/ 에 마크다운으로도 남긴다.

- 연결: 동생이 만든 노션 「내부 통합」 토큰 + 내보낼 부모 페이지(통합과 공유한 페이지).
  토큰은 DB에 두지 않고 운영체제 비밀번호 보관함(keyring, Windows 자격 증명 관리자)에 둔다.
- 처음엔 부모 아래에 「경험 장부」 페이지를 만들고, 다음부터는 같은 페이지의 내용을 새로 바꾼다(링크 유지).
- 연락처·주민번호·주소 같은 프로필 정보는 넣지 않는다. 경험 카드만 내보낸다.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import httpx

from app.db.settings import get_setting, set_setting
from app.services.ledger.update import field_label

API = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"
KEYRING_SERVICE = "SecuritiesJobHelper"
KEYRING_USER = "notion"
PAGE_TITLE = "경험 장부"
MAX_TEXT = 1900  # 노션 rich_text 한 조각 2,000자 제한
MAX_CHILDREN = 100  # 요청 한 번에 붙일 수 있는 블록 수
MD_NAME = "경험장부.md"
CARD_ORDER = ["period", "situation", "role", "action", "result", "metrics"]


class NotionError(Exception):
    """동생에게 그대로 보여 줄 수 있는 해요체 문장."""


class Unauthorized(NotionError):
    pass


# 토큰 보관 ----------------------------------------------------------------

def save_credentials(creds: dict) -> None:
    """creds: {"kind": "oauth"|"internal", "access_token", "refresh_token"?, "workspace_name"?}"""
    import keyring
    from keyring.errors import KeyringError
    try:
        keyring.set_password(KEYRING_SERVICE, KEYRING_USER, json.dumps(creds))
    except (KeyringError, RuntimeError) as e:
        raise NotionError("이 PC의 비밀번호 보관함을 쓸 수 없어서 노션 연결 정보를 저장하지 못했어요.") from e


def save_token(token: str) -> None:
    save_credentials({"kind": "internal", "access_token": token})


def load_credentials() -> dict | None:
    import keyring
    from keyring.errors import KeyringError
    try:
        raw = keyring.get_password(KEYRING_SERVICE, KEYRING_USER)
    except (KeyringError, RuntimeError):
        return None
    if not raw:
        return None
    try:
        d = json.loads(raw)
        return d if isinstance(d, dict) and d.get("access_token") else None
    except ValueError:  # 예전 형식: 토큰 문자열만
        return {"kind": "internal", "access_token": raw}


def load_token() -> str | None:
    c = load_credentials()
    return c["access_token"] if c else None


def delete_token() -> None:
    import keyring
    from keyring.errors import KeyringError, PasswordDeleteError
    try:
        keyring.delete_password(KEYRING_SERVICE, KEYRING_USER)
    except (PasswordDeleteError, KeyringError, RuntimeError):
        pass


def page_id_from(text: str) -> str | None:
    """노션 페이지 주소나 ID에서 32자리 ID를 꺼낸다."""
    text = (text or "").strip().split("?")[0].split("#")[0]
    m = re.findall(r"[0-9a-fA-F]{32}|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", text)
    if not m:
        return None
    h = m[-1].replace("-", "").lower()
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


# 내용 만들기 --------------------------------------------------------------

@dataclass
class Node:
    kind: str  # h1 | h2 | h3 | p | li | quote | divider
    text: str = ""
    children: list["Node"] = field(default_factory=list)


def build_nodes(conn: sqlite3.Connection, now: datetime | None = None) -> list[Node]:
    now = now or datetime.now()
    exps = conn.execute("SELECT * FROM experiences ORDER BY id").fetchall()
    open_conf = dict(conn.execute(
        "SELECT experience_id, COUNT(*) FROM experience_conflicts WHERE status = 'open' GROUP BY experience_id"
    ).fetchall())
    nodes = [Node("quote", f"{now:%Y-%m-%d %H:%M}에 증권사 취업 도우미에서 내보냈어요. 경험 {len(exps)}개. "
                           "앱에서 다시 내보내면 이 페이지 내용이 새로 바뀌어요.")]
    if not exps:
        nodes.append(Node("p", "아직 정리된 경험이 없어요."))
    for e in exps:
        title = e["title"] + (" (근거 자료가 폴더에서 사라졌어요)" if e["status"] == "orphan" else "")
        nodes.append(Node("h2", title))
        for k in CARD_ORDER:
            if e[k]:
                nodes.append(Node("li", f"{field_label(k)}: {e[k]}"))
        if "extra" in e.keys() and e["extra"]:
            nodes.append(Node("li", f"보충: {e['extra']}"))
        tags = json.loads(e["tags_json"] or "[]")
        if tags:
            nodes.append(Node("li", "태그: " + ", ".join(tags)))
        missing = json.loads(e["missing_json"] or "[]")
        if missing:
            nodes.append(Node("h3", "채워 주세요"))
            nodes.extend(Node("li", m) for m in missing)
        if open_conf.get(e["id"]):
            nodes.append(Node("p", f"자료마다 다르게 적힌 값이 {open_conf[e['id']]}개 있어요. 앱에서 골라 주세요."))
        files = [Path(r[0]).name for r in conn.execute(
            """SELECT DISTINCT f.path FROM experience_sources s JOIN chunks c ON c.text_hash = s.text_hash
                 JOIN source_files f ON f.id = c.file_id
                WHERE s.experience_id = ? AND f.dup_of_id IS NULL ORDER BY f.path""", (e["id"],))]
        if files:
            nodes.append(Node("p", "근거 자료: " + ", ".join(files)))
    return nodes


def to_markdown(nodes: list[Node]) -> str:
    out = [f"# {PAGE_TITLE}", ""]
    for n in nodes:
        line = {"h1": "# ", "h2": "## ", "h3": "### ", "li": "- ", "quote": "> "}.get(n.kind, "") + n.text
        if n.kind == "divider":
            line = "---"
        if n.kind in ("h2", "h3") and out[-1] != "":
            out.append("")
        out.append(line)
        if n.kind in ("h2", "h3", "p", "quote"):
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def _rich(text: str) -> list[dict]:
    parts = [text[i:i + MAX_TEXT] for i in range(0, len(text), MAX_TEXT)] or [""]
    return [{"type": "text", "text": {"content": p}} for p in parts]


def to_blocks(nodes: list[Node]) -> list[dict]:
    kinds = {"h1": "heading_1", "h2": "heading_2", "h3": "heading_3", "p": "paragraph",
             "li": "bulleted_list_item", "quote": "quote"}
    blocks = []
    for n in nodes:
        if n.kind == "divider":
            blocks.append({"object": "block", "type": "divider", "divider": {}})
            continue
        t = kinds[n.kind]
        blocks.append({"object": "block", "type": t, t: {"rich_text": _rich(n.text)}})
    return blocks


# 노션 API ----------------------------------------------------------------

class NotionClient:
    def __init__(self, token: str, transport: httpx.BaseTransport | None = None):
        self.http = httpx.Client(
            base_url=API, timeout=30, transport=transport,
            headers={"Authorization": f"Bearer {token}", "Notion-Version": NOTION_VERSION},
        )

    def close(self) -> None:
        self.http.close()

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        try:
            r = self.http.request(method, path, json=body)
        except httpx.HTTPError as e:
            raise NotionError("노션에 연결하지 못했어요. 인터넷 연결을 확인해 주세요.") from e
        if r.status_code == 401:
            raise Unauthorized("노션 연결이 풀렸어요. 설정에서 노션에 다시 로그인해 주세요.")
        if r.status_code == 404:
            raise LookupError(path)
        if r.status_code == 429:
            raise NotionError("노션 요청이 많아 잠시 막혔어요. 1분 뒤에 다시 눌러 주세요.")
        if r.status_code >= 400:
            msg = ""
            try:
                msg = r.json().get("message", "")
            except ValueError:
                pass
            raise NotionError(f"노션이 요청을 받지 않았어요. ({r.status_code} {msg})".replace(" )", ")"))
        return r.json()

    def append(self, block_id: str, blocks: list[dict]) -> None:
        for i in range(0, len(blocks), MAX_CHILDREN):
            self.call("PATCH", f"/blocks/{block_id}/children", {"children": blocks[i:i + MAX_CHILDREN]})

    def children(self, block_id: str) -> list[str]:
        ids, cursor = [], None
        while True:
            q = f"/blocks/{block_id}/children?page_size=100" + (f"&start_cursor={cursor}" if cursor else "")
            data = self.call("GET", q)
            ids += [b["id"] for b in data.get("results", [])]
            if not data.get("has_more"):
                return ids
            cursor = data.get("next_cursor")


def shared_pages(token: str, transport: httpx.BaseTransport | None = None) -> list[dict]:
    """로그인할 때 동생이 허용한 페이지 목록(부모 페이지 고르기용)."""
    client = NotionClient(token, transport)
    try:
        data = client.call("POST", "/search", {"filter": {"property": "object", "value": "page"}, "page_size": 50})
    finally:
        client.close()
    pages = []
    for r in data.get("results", []):
        if r.get("archived") or r.get("in_trash"):
            continue
        title = ""
        for prop in (r.get("properties") or {}).values():
            if prop.get("type") == "title":
                title = "".join(t.get("plain_text", "") for t in prop.get("title", []))
        if title == PAGE_TITLE and r.get("parent", {}).get("type") == "page_id":
            continue  # 우리가 만든 「경험 장부」 페이지는 부모 후보에서 뺀다
        pages.append({"id": r["id"], "title": title or "제목 없음", "url": r.get("url")})
    return pages


@dataclass
class ExportResult:
    markdown_path: Path
    notion_url: str | None = None
    error: str | None = None
    count: int = 0
    unauthorized: bool = False


def export(conn: sqlite3.Connection, outputs_dir: Path, token: str | None = None,
           transport: httpx.BaseTransport | None = None, now: datetime | None = None,
           refresher=None) -> ExportResult:
    """refresher: 토큰이 만료됐을 때 새 토큰을 돌려주는 함수(OAuth). 없거나 None 을 돌려주면 다시 로그인하라고 알린다."""
    first = _export(conn, outputs_dir, token, transport, now)
    if first.unauthorized and refresher:
        new = refresher()
        if new:
            return _export(conn, outputs_dir, new, transport, now)
    return first


def _export(conn, outputs_dir, token, transport, now) -> ExportResult:
    now = now or datetime.now()
    nodes = build_nodes(conn, now)
    count = conn.execute("SELECT COUNT(*) FROM experiences").fetchone()[0]
    outputs_dir.mkdir(parents=True, exist_ok=True)
    md = outputs_dir / MD_NAME
    md.write_text(to_markdown(nodes), encoding="utf-8")
    result = ExportResult(markdown_path=md, count=count)

    token = token if token is not None else load_token()
    parent = get_setting(conn, "notion.parent_id")
    if not token or not parent:
        result.error = "노션이 아직 연결되지 않았어요."
        return result

    client = NotionClient(token, transport)
    try:
        blocks = to_blocks(nodes)
        page_id = get_setting(conn, "notion.page_id")
        page = None
        if page_id:
            try:
                page = client.call("GET", f"/pages/{page_id}")
                if page.get("archived") or page.get("in_trash"):
                    page = None
            except LookupError:
                page = None
        if page is None:
            try:
                page = client.call("POST", "/pages", {
                    "parent": {"page_id": parent},
                    "properties": {"title": {"title": _rich(PAGE_TITLE)}},
                    "children": blocks[:MAX_CHILDREN],
                })
            except LookupError:
                raise NotionError("내보낼 노션 페이지를 찾지 못했어요. 그 페이지 「연결」 메뉴에서 앱 통합을 추가해 주세요.")
            client.append(page["id"], blocks[MAX_CHILDREN:])
        else:
            # 같은 페이지를 유지하고 내용만 바꾼다. 지운 블록은 노션 휴지통에 남는다.
            for bid in client.children(page["id"]):
                try:
                    client.call("DELETE", f"/blocks/{bid}")
                except LookupError:
                    pass
            client.append(page["id"], blocks)
        set_setting(conn, "notion.page_id", page["id"])
        set_setting(conn, "notion.page_url", page.get("url"))
        set_setting(conn, "notion.last_export", f"{now:%Y-%m-%d %H:%M}")
        result.notion_url = page.get("url")
    except NotionError as e:
        result.error = str(e)
        result.unauthorized = isinstance(e, Unauthorized)
    finally:
        client.close()
    return result


def check(token: str, parent_id: str, transport: httpx.BaseTransport | None = None) -> None:
    """설정 저장 전에 토큰과 부모 페이지 공유 여부를 확인한다."""
    client = NotionClient(token, transport)
    try:
        client.call("GET", f"/pages/{parent_id}")
    except LookupError:
        raise NotionError("그 페이지를 볼 수 없어요. 노션 페이지 오른쪽 위 「…」 → 「연결」에서 만든 통합을 추가해 주세요.")
    finally:
        client.close()
