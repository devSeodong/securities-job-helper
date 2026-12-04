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


ICONS = {"경력·인턴": "💼", "아르바이트": "🧾", "학교·학회": "🎓", "동아리·대외활동": "🤝", "공모전·수상": "🏆",
         "자격·어학·교육": "📜", "개인 프로젝트": "🛠️", "기타": "📌"}
COLORS = {"경력·인턴": "blue", "아르바이트": "orange", "학교·학회": "green", "동아리·대외활동": "purple",
          "공모전·수상": "yellow", "자격·어학·교육": "brown", "개인 프로젝트": "pink", "기타": "gray"}
NO_CATEGORY = "아직 안 나눔"
BODY_FIELDS = ["situation", "action", "result", "metrics"]   # 기간·역할은 표 칸(속성)으로


@dataclass
class Card:
    """노션 표 한 줄 = 경험 카드 하나."""
    id: int
    title: str
    category: str
    fields: dict
    extra: str
    tags: list
    missing: list
    conflicts: int
    files: list
    orphan: bool


def load_cards(conn: sqlite3.Connection) -> list[Card]:
    from app.services.ledger.category import CATEGORIES
    open_conf = dict(conn.execute(
        "SELECT experience_id, COUNT(*) FROM experience_conflicts WHERE status = 'open' GROUP BY experience_id"
    ).fetchall())
    cards = []
    for e in conn.execute("SELECT * FROM experiences WHERE status != 'removed' ORDER BY id").fetchall():
        files = [Path(r[0]).name for r in conn.execute(
            """SELECT DISTINCT f.path FROM experience_sources s JOIN chunks c ON c.text_hash = s.text_hash
                 JOIN source_files f ON f.id = c.file_id
                WHERE s.experience_id = ? AND f.dup_of_id IS NULL ORDER BY f.path""", (e["id"],))]
        cat = e["category"] if "category" in e.keys() and e["category"] in CATEGORIES else NO_CATEGORY
        cards.append(Card(
            id=e["id"], title=e["title"], category=cat, fields={k: e[k] for k in CARD_ORDER if e[k]},
            extra=(e["extra"] if "extra" in e.keys() else "") or "", tags=json.loads(e["tags_json"] or "[]"),
            missing=json.loads(e["missing_json"] or "[]"), conflicts=open_conf.get(e["id"], 0), files=files,
            orphan=e["status"] == "orphan"))
    return cards


def grouped(cards: list[Card]) -> list[tuple[str, list[Card]]]:
    from app.services.ledger.category import CATEGORIES
    order = CATEGORIES + [NO_CATEGORY]
    return [(c, [x for x in cards if x.category == c]) for c in order if any(x.category == c for x in cards)]


def summary_line(cards: list[Card]) -> str:
    return " · ".join(f"{ICONS.get(c, '📄')} {c} {len(xs)}" for c, xs in grouped(cards))


def build_nodes(conn: sqlite3.Connection, now: datetime | None = None) -> list[Node]:
    """마크다운 사본(outputs/경험장부.md). 노션과 같은 분류 순서로 묶는다."""
    now = now or datetime.now()
    cards = load_cards(conn)
    nodes = [Node("quote", f"{now:%Y-%m-%d %H:%M}에 커리어원장에서 내보냈어요. 경험 {len(cards)}개.")]
    if not cards:
        nodes.append(Node("p", "아직 정리된 경험이 없어요."))
    else:
        nodes.append(Node("p", summary_line(cards)))
    for cat, xs in grouped(cards):
        nodes.append(Node("h2", f"{ICONS.get(cat, '📄')} {cat} ({len(xs)})"))
        for c in xs:
            nodes.append(Node("h3", c.title + (" (근거 자료가 폴더에서 사라졌어요)" if c.orphan else "")))
            for k, v in c.fields.items():
                nodes.append(Node("li", f"{field_label(k)}: {v}"))
            if c.extra:
                nodes.append(Node("li", f"보충: {c.extra}"))
            if c.tags:
                nodes.append(Node("li", "키워드: " + ", ".join(c.tags)))
            for m in c.missing:
                nodes.append(Node("li", f"채워 주세요: {m}"))
            if c.conflicts:
                nodes.append(Node("li", f"자료마다 다르게 적힌 값 {c.conflicts}개, 앱에서 골라 주세요"))
            if c.files:
                nodes.append(Node("li", "근거 자료: " + ", ".join(c.files)))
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


def _b(kind: str, text: str = "", **extra) -> dict:
    body = {"rich_text": _rich(text)} if kind not in ("divider",) else {}
    body.update(extra)
    return {"object": "block", "type": kind, kind: body}


def _clip(text: str, n: int = MAX_TEXT) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[:n - 1] + "…"


def _option(name: str) -> str:
    """노션 선택지 이름에는 쉼표를 못 쓰고 100자까지."""
    return _clip(name.replace(",", " ").strip(), 100)


def db_schema() -> dict:
    from app.services.ledger.category import CATEGORIES
    return {
        "이름": {"title": {}},
        "분류": {"select": {"options": [{"name": c, "color": COLORS.get(c, "default")} for c in CATEGORIES]
                                       + [{"name": NO_CATEGORY, "color": "default"}]}},
        "기간": {"rich_text": {}},
        "역할": {"rich_text": {}},
        "키워드": {"multi_select": {}},
        "채울 칸": {"number": {}},
        "다른 값": {"number": {}},
        "근거 자료": {"rich_text": {}},
    }


def card_properties(c: Card) -> dict:
    return {
        "이름": {"title": _rich(_clip(c.title, 200))},
        "분류": {"select": {"name": c.category}},
        "기간": {"rich_text": _rich(_clip(c.fields.get("period", ""), 200))},
        "역할": {"rich_text": _rich(_clip(c.fields.get("role", ""), 300))},
        "키워드": {"multi_select": [{"name": n} for n in dict.fromkeys(_option(t) for t in c.tags) if n][:20]},
        "채울 칸": {"number": len(c.missing)},
        "다른 값": {"number": c.conflicts},
        "근거 자료": {"rich_text": _rich(_clip(", ".join(c.files), 500))},
    }


def card_blocks(c: Card) -> list[dict]:
    """카드 페이지 안. 칸마다 짧은 제목 + 내용, 채울 것은 체크리스트, 근거는 접어 둔다."""
    out = []
    if c.orphan:
        out.append(_b("callout", "근거 자료가 폴더에서 사라졌어요.", icon={"emoji": "🗂️"}, color="gray_background"))
    if c.conflicts:
        out.append(_b("callout", f"자료마다 다르게 적힌 값이 {c.conflicts}개 있어요. 앱에서 골라 주세요.",
                      icon={"emoji": "⚠️"}, color="yellow_background"))
    for k in BODY_FIELDS:
        if c.fields.get(k):
            out += [_b("heading_3", field_label(k)), _b("paragraph", c.fields[k])]
    if c.extra:
        out += [_b("heading_3", "보충"), _b("paragraph", c.extra)]
    if c.missing:
        out.append(_b("heading_3", "채워 주세요"))
        out += [_b("to_do", m, checked=False) for m in c.missing]
    if c.files:
        out.append(_b("toggle", f"근거 자료 {len(c.files)}개", children=[_b("bulleted_list_item", f) for f in c.files]))
    return out


def page_blocks(cards: list[Card], now: datetime) -> list[dict]:
    """「경험 장부」 페이지 맨 위 3줄(늘 3개라 다시 내보낼 때 그 자리에서 고친다). 표는 이 아래."""
    head = f"{now:%Y-%m-%d %H:%M}에 내보냈어요 · 경험 {len(cards)}개"
    out = [_b("callout", head, icon={"emoji": "📒"}, color="blue_background")]
    todo = sum(1 for c in cards if c.missing)
    line = summary_line(cards) if cards else "아직 정리된 경험이 없어요."
    out.append(_b("paragraph", line + (f"\n채울 칸이 남은 경험 {todo}개" if todo else "")))
    out.append(_b("paragraph", "표 위 「+」에서 보드를 고르고 「분류」로 묶으면 분류별 카드로 한눈에 볼 수 있어요. "
                                 "앱에서 다시 내보내면 바뀐 카드만 새로 고쳐요."))
    return out


def _card_hash(c: Card) -> str:
    import hashlib
    raw = json.dumps([card_properties(c), card_blocks(c), ICONS.get(c.category)], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


# 노션 API ----------------------------------------------------------------

class NotionClient:
    def __init__(self, token: str, transport: httpx.BaseTransport | None = None):
        self.http = httpx.Client(
            base_url=API, timeout=30, transport=transport,
            headers={"Authorization": f"Bearer {token}", "Notion-Version": NOTION_VERSION},
        )
        self.backoff = 0 if transport is not None else 1   # 테스트(가짜 노션)는 기다리지 않는다

    def close(self) -> None:
        self.http.close()

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        import time
        for attempt in range(4):   # 노션은 초당 3번 정도만 받는다. 429 면 잠깐 쉬고 다시
            try:
                r = self.http.request(method, path, json=body)
            except httpx.HTTPError as e:
                raise NotionError("노션에 연결하지 못했어요. 인터넷 연결을 확인해 주세요.") from e
            if r.status_code != 429 or attempt == 3:
                break
            try:
                wait = float(r.headers.get("Retry-After", "1"))
            except ValueError:
                wait = 1.0
            time.sleep(min(wait, 10) * self.backoff)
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

    def append(self, block_id: str, blocks: list[dict]) -> list[str]:
        ids = []
        for i in range(0, len(blocks), MAX_CHILDREN):
            data = self.call("PATCH", f"/blocks/{block_id}/children", {"children": blocks[i:i + MAX_CHILDREN]})
            ids += [b["id"] for b in data.get("results", []) if "id" in b]
        return ids

    def clear(self, block_id: str, keep: set[str] = frozenset()) -> None:
        """안의 블록을 지운다(노션 휴지통에 남는다). keep 은 남길 블록(표)."""
        for bid in self.children(block_id):
            if bid.replace("-", "") in {k.replace("-", "") for k in keep}:
                continue
            try:
                self.call("DELETE", f"/blocks/{bid}")
            except LookupError:
                pass

    def alive(self, kind: str, obj_id: str | None) -> dict | None:
        """kind: pages | databases. 없거나 휴지통이면 None."""
        if not obj_id:
            return None
        try:
            o = self.call("GET", f"/{kind}/{obj_id}")
        except LookupError:
            return None
        return None if o.get("archived") or o.get("in_trash") else o

    def children(self, block_id: str) -> list[str]:
        ids, cursor = [], None
        while True:
            q = f"/blocks/{block_id}/children?page_size=100" + (f"&start_cursor={cursor}" if cursor else "")
            data = self.call("GET", q)
            ids += [b["id"] for b in data.get("results", [])]
            if not data.get("has_more"):
                return ids
            cursor = data.get("next_cursor")


SHARED_MAX = 1000


def shared_pages(token: str, transport: httpx.BaseTransport | None = None) -> list[dict]:
    """로그인할 때 동생이 허용한 페이지 목록(부모 페이지 고르기용)."""
    client = NotionClient(token, transport)
    results: list[dict] = []
    try:   # 한 번에 100개씩 끝까지(많아야 SHARED_MAX). 처음 50개만 읽어 허용한 페이지가 목록에서 빠지던 것
        cursor = None
        while len(results) < SHARED_MAX:
            body = {"filter": {"property": "object", "value": "page"}, "page_size": 100}
            if cursor:
                body["start_cursor"] = cursor
            data = client.call("POST", "/search", body)
            results += data.get("results", [])
            if not data.get("has_more") or not data.get("next_cursor"):
                break
            cursor = data["next_cursor"]
    finally:
        client.close()
    pages = []
    for r in results:
        if r.get("archived") or r.get("in_trash"):
            continue
        title = ""
        for prop in (r.get("properties") or {}).values():
            if prop.get("type") == "title":
                title = "".join(t.get("plain_text", "") for t in prop.get("title", []))
        if title == PAGE_TITLE and r.get("parent", {}).get("type") == "page_id":
            continue  # 우리가 만든 「경험 장부」 페이지는 부모 후보에서 뺀다
        if r.get("parent", {}).get("type") == "database_id":
            continue  # 표의 한 줄(경험 카드 페이지)도 뺀다
        pages.append({"id": r["id"], "title": title or "제목 없음", "url": r.get("url"),
                      "parent": (r.get("parent") or {}).get("page_id")})
    return sorted(pages, key=lambda p: p["title"])


_SHARED: dict[str, tuple[float, list[dict]]] = {}
SHARED_TTL = 300


def shared_pages_cached(token: str, fresh: bool = False) -> list[dict]:
    """설정 화면용. 허용한 페이지를 끝까지 읽으면 노션에 여러 번 물어 몇 초 걸려서 5분 기억한다(「목록 새로 고침」은 fresh)."""
    import time
    hit = _SHARED.get(token)
    if hit and not fresh and time.monotonic() - hit[0] < SHARED_TTL:
        return hit[1]
    pages = shared_pages(token)
    _SHARED.clear()
    _SHARED[token] = (time.monotonic(), pages)
    return pages


def under(pages: list[dict], roots: set[str]) -> set[str]:
    """roots(하이픈 뺀 id) 아래에 있는 페이지 id 들. 고른 페이지의 하위는 그 페이지를 읽을 때 같이 읽혀서 목록에서 뺀다."""
    parent = {p["id"].replace("-", ""): (p.get("parent") or "").replace("-", "") for p in pages}
    out = set()
    for pid in parent:
        seen, cur = set(), parent[pid]
        while cur and cur not in seen:
            if cur in roots:
                out.add(pid)
                break
            seen.add(cur)
            cur = parent.get(cur, "")
    return out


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
    cards = load_cards(conn)
    outputs_dir.mkdir(parents=True, exist_ok=True)
    md = outputs_dir / MD_NAME
    md.write_text(to_markdown(nodes), encoding="utf-8")
    result = ExportResult(markdown_path=md, count=len(cards))

    token = token if token is not None else load_token()
    parent = get_setting(conn, "notion.parent_id")
    if not token or not parent:
        result.error = "노션이 아직 연결되지 않았어요."
        return result

    client = NotionClient(token, transport)
    try:
        page = _sync_page(conn, client, parent, cards, now)
        _sync_rows(conn, client, cards)
        set_setting(conn, "notion.last_export", f"{now:%Y-%m-%d %H:%M}")
        result.notion_url = page.get("url")
    except NotionError as e:
        result.error = str(e)
        result.unauthorized = isinstance(e, Unauthorized)
    finally:
        client.close()
    return result


def _sync_page(conn, client: NotionClient, parent: str, cards: list[Card], now: datetime) -> dict:
    """「경험 장부」 페이지: 맨 위 요약 3줄 + 그 아래 경험 카드 표(인라인 데이터베이스). 링크는 유지한다."""
    head = page_blocks(cards, now)
    page = client.alive("pages", get_setting(conn, "notion.page_id"))
    if page is None:
        try:
            page = client.call("POST", "/pages", {
                "parent": {"page_id": parent}, "icon": {"emoji": "📒"},
                "properties": {"title": {"title": _rich(PAGE_TITLE)}},
            })
        except LookupError:
            raise NotionError("내보낼 노션 페이지를 찾지 못했어요. 그 페이지 「연결」 메뉴에서 앱 통합을 추가해 주세요.")
        set_setting(conn, "notion.db_id", None)
    set_setting(conn, "notion.page_id", page["id"])
    set_setting(conn, "notion.page_url", page.get("url"))

    db = client.alive("databases", get_setting(conn, "notion.db_id"))
    head_ids = get_setting(conn, "notion.head_ids") or []
    if db is None:
        # 새 표: 페이지를 비우고(예전 글 목록 방식 포함) 요약 → 표 순서로 만든다
        client.clear(page["id"])
        head_ids = client.append(page["id"], head)
        db = client.call("POST", "/databases", {
            "parent": {"type": "page_id", "page_id": page["id"]}, "is_inline": True,
            "icon": {"emoji": "🗂️"}, "title": _rich("경험 카드"), "properties": db_schema(),
        })
        set_setting(conn, "notion.db_id", db["id"])
        set_setting(conn, "notion.rows", {})
    else:
        try:
            if len(head_ids) != len(head):
                raise LookupError("head")
            for bid, blk in zip(head_ids, head):
                t = blk["type"]
                client.call("PATCH", f"/blocks/{bid}", {t: blk[t]})
        except LookupError:   # 요약 줄을 동생이 지웠으면 표는 두고 요약만 다시 붙인다
            client.clear(page["id"], keep={db["id"]})
            head_ids = client.append(page["id"], head)
    set_setting(conn, "notion.head_ids", head_ids)
    return page


def _sync_rows(conn, client: NotionClient, cards: list[Card]) -> None:
    """경험 카드 하나 = 표 한 줄. 바뀐 카드만 고치고, 장부에서 빠진 카드는 노션 휴지통으로."""
    db_id = get_setting(conn, "notion.db_id")
    rows = dict(get_setting(conn, "notion.rows") or {})
    for c in cards:
        h, key = _card_hash(c), str(c.id)
        r = rows.get(key)
        if r and r.get("hash") == h:
            continue
        props, icon, blocks = card_properties(c), {"emoji": ICONS.get(c.category, "📄")}, card_blocks(c)
        pid = None
        if r:
            try:
                client.call("PATCH", f"/pages/{r['page']}", {"properties": props, "icon": icon, "archived": False})
                client.clear(r["page"])
                client.append(r["page"], blocks)
                pid = r["page"]
            except LookupError:
                pid = None
        if pid is None:
            p = client.call("POST", "/pages", {"parent": {"database_id": db_id}, "properties": props,
                                               "icon": icon, "children": blocks[:MAX_CHILDREN]})
            client.append(p["id"], blocks[MAX_CHILDREN:])
            pid = p["id"]
        rows[key] = {"page": pid, "hash": h}
        set_setting(conn, "notion.rows", rows)   # 중간에 끊겨도 한 일은 남긴다
    live = {str(c.id) for c in cards}
    for key in [k for k in rows if k not in live]:
        try:
            client.call("PATCH", f"/pages/{rows[key]['page']}", {"archived": True})
        except LookupError:
            pass
        rows.pop(key)
    set_setting(conn, "notion.rows", rows)


def check(token: str, parent_id: str, transport: httpx.BaseTransport | None = None) -> None:
    """설정 저장 전에 토큰과 부모 페이지 공유 여부를 확인한다."""
    client = NotionClient(token, transport)
    try:
        client.call("GET", f"/pages/{parent_id}")
    except LookupError:
        raise NotionError("그 페이지를 볼 수 없어요. 노션 페이지 오른쪽 위 「…」 → 「연결」에서 만든 통합을 추가해 주세요.")
    finally:
        client.close()
