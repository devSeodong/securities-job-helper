"""F-28 노션 내보내기. 노션 API는 httpx.MockTransport 로 흉내 낸다."""

import json

import httpx
import pytest

from app.db.settings import get_setting, set_setting
from app.services.ingest.pipeline import read_folder
from app.services.ledger.update import update_ledger
from app.services.notion import export as notion
from tests.fake_llm import FakeLLM
from tests.fixtures import FAKE_EMAIL, FAKE_PHONE

PARENT = "0123456789abcdef0123456789abcdef"


class FakeNotion:
    """페이지·표(데이터베이스)·블록을 기억하는 가짜 노션."""

    def __init__(self, parent_ok=True, status=None):
        self.pages = {}      # id -> {"parent": {...}, "blocks": [ids], "archived": bool, "properties": {...}}
        self.dbs = {}        # id -> {"parent": page id, "archived": bool}
        self.blocks = {}     # id -> block dict
        self.requests = []
        self.parent_ok = parent_ok
        self.status = status
        self.n = 0

    def _id(self, prefix):
        self.n += 1
        return f"{prefix}{self.n}"

    def _add_blocks(self, owner, blocks):
        ids = []
        for blk in blocks:
            assert blk["type"] in ("paragraph", "heading_2", "heading_3", "callout", "to_do", "toggle",
                                   "bulleted_list_item", "quote", "divider"), blk["type"]
            bid = self._id("b")
            self.blocks[bid] = blk
            owner.append(bid)
            ids.append(bid)
        return ids

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        if self.status:
            return httpx.Response(self.status, json={"message": "x"})
        path = req.url.path.removeprefix("/v1")
        body = json.loads(req.content) if req.content else {}
        parts = path.split("/")
        nf = httpx.Response(404, json={"message": "not found"})
        if req.method == "GET" and path.startswith("/pages/"):
            pid = parts[2]
            if pid.replace("-", "") == PARENT and self.parent_ok:
                return httpx.Response(200, json={"id": pid, "url": "https://notion.so/parent"})
            if pid in self.pages:
                return httpx.Response(200, json={"id": pid, "url": f"https://notion.so/{pid}",
                                                 "archived": self.pages[pid]["archived"]})
            return nf
        if req.method == "GET" and path.startswith("/databases/"):
            d = self.dbs.get(parts[2])
            return httpx.Response(200, json={"id": parts[2], "archived": d["archived"]}) if d else nf
        if req.method == "POST" and path == "/databases":
            assert body["is_inline"] and "분류" in body["properties"]
            did = self._id("db")
            self.dbs[did] = {"parent": body["parent"]["page_id"], "archived": False}
            self.pages[body["parent"]["page_id"]]["blocks"].append(did)
            return httpx.Response(200, json={"id": did})
        if req.method == "POST" and path == "/pages":
            par = body["parent"]
            if "page_id" in par and (par["page_id"].replace("-", "") != PARENT or not self.parent_ok):
                return nf
            if "database_id" in par and par["database_id"] not in self.dbs:
                return nf
            assert len(body.get("children", [])) <= 100
            pid = self._id("page")
            self.pages[pid] = {"parent": par, "blocks": [], "archived": False,
                               "properties": body.get("properties", {}), "icon": body.get("icon")}
            self._add_blocks(self.pages[pid]["blocks"], body.get("children", []))
            return httpx.Response(200, json={"id": pid, "url": f"https://notion.so/{pid}"})
        if req.method == "PATCH" and path.startswith("/pages/"):
            pg = self.pages.get(parts[2])
            if not pg:
                return nf
            pg["archived"] = body.get("archived", pg["archived"])
            pg["properties"].update(body.get("properties", {}))
            return httpx.Response(200, json={"id": parts[2]})
        if req.method == "PATCH" and path.endswith("/children"):
            assert len(body["children"]) <= 100
            ids = self._add_blocks(self.pages[parts[2]]["blocks"], body["children"])
            return httpx.Response(200, json={"results": [{"id": i} for i in ids]})
        if req.method == "PATCH" and path.startswith("/blocks/"):
            if parts[2] not in self.blocks:
                return nf
            blk = self.blocks[parts[2]]
            blk[blk["type"]].update(body[blk["type"]])
            return httpx.Response(200, json={})
        if req.method == "GET" and path.endswith("/children"):
            return httpx.Response(200, json={"results": [{"id": i} for i in self.pages[parts[2]]["blocks"]],
                                             "has_more": False})
        if req.method == "DELETE" and path.startswith("/blocks/"):
            for pg in self.pages.values():
                if parts[2] in pg["blocks"]:
                    pg["blocks"].remove(parts[2])
            if parts[2] in self.dbs:
                self.dbs[parts[2]]["archived"] = True
            return httpx.Response(200, json={})
        return httpx.Response(400, json={"message": f"unexpected {req.method} {path}"})

    def transport(self):
        return httpx.MockTransport(self.handler)

    def rows(self):
        return {pid: p for pid, p in self.pages.items() if "database_id" in p["parent"] and not p["archived"]}

    def text(self, pid):
        out = []
        for bid in self.pages[pid]["blocks"]:
            blk = self.blocks.get(bid)
            if blk:
                out += [t["text"]["content"] for t in blk[blk["type"]].get("rich_text", [])]
        return out


def texts(blocks):
    return [b[b["type"]]["rich_text"][0]["text"]["content"] for b in blocks if b["type"] != "divider"]


def title(row):
    return row["properties"]["이름"]["title"][0]["text"]["content"]


@pytest.fixture
def ledger_db(db, tmp_path):
    folder = tmp_path / "취업"
    folder.mkdir()
    (folder / "메모1.txt").write_text(
        "투자동아리에서 2차전지 기업분석을 맡았어요.\n\n"
        f"연락처 {FAKE_PHONE}, 메일 {FAKE_EMAIL}\n\n"
        "카페 아르바이트에서 발주표를 엑셀로 바꿨어요.", encoding="utf-8")
    read_folder(db, folder)
    assert update_ledger(db, FakeLLM()).error is None
    return db


def test_page_id_from_url():
    assert notion.page_id_from(f"https://www.notion.so/me/경험-{PARENT}?pvs=4") == \
        "01234567-89ab-cdef-0123-456789abcdef"
    assert notion.page_id_from("01234567-89ab-cdef-0123-456789abcdef") == "01234567-89ab-cdef-0123-456789abcdef"
    assert notion.page_id_from("https://www.notion.so/") is None


def test_markdown_written_even_without_notion(ledger_db, paths):
    r = notion.export(ledger_db, paths.outputs_dir, token="")
    assert r.error == "노션이 아직 연결되지 않았어요." and r.notion_url is None
    md = r.markdown_path.read_text(encoding="utf-8")
    assert "### 투자동아리 기업분석" in md and "### 카페 아르바이트 재고 관리" in md and "아직 안 나눔" not in md
    assert "동아리·대외활동 (1)" in md and "아르바이트 (1)" in md      # 분류는 장부 줄의 묶음에서
    assert "메모1.txt" in md
    assert FAKE_PHONE not in md and FAKE_EMAIL not in md


def test_first_export_makes_board_table_then_updates_only_changes(ledger_db, paths):
    fake = FakeNotion()
    set_setting(ledger_db, "notion.parent_id", notion.page_id_from(PARENT))
    ledger_db.execute("UPDATE experiences SET category = '동아리·대외활동' WHERE title LIKE '투자동아리%'")
    ledger_db.commit()
    r = notion.export(ledger_db, paths.outputs_dir, token="ntn_x", transport=fake.transport())
    assert r.error is None and r.notion_url == "https://notion.so/page1"
    page = fake.pages["page1"]
    db_id = get_setting(ledger_db, "notion.db_id")
    assert page["blocks"][-1] == db_id                      # 요약 줄 다음에 표
    head = fake.text("page1")
    assert "경험 2개" in head[0] and "🤝 동아리·대외활동 1" in head[1]
    rows = fake.rows()
    assert len(rows) == 2
    club = next(p for p in rows.values() if title(p).startswith("투자동아리"))
    assert club["properties"]["분류"]["select"]["name"] == "동아리·대외활동" and club["icon"] == {"emoji": "🤝"}
    assert all(FAKE_PHONE not in t and FAKE_EMAIL not in t for pid in rows for t in fake.text(pid))
    assert fake.requests[0].headers["Notion-Version"] == notion.NOTION_VERSION
    assert fake.requests[0].headers["Authorization"] == "Bearer ntn_x"

    # 다시 내보내기: 같은 페이지·같은 표, 바뀐 카드 한 줄만 고친다
    fake.requests.clear()
    ledger_db.execute("UPDATE experiences SET result = '보고서 3건' WHERE title LIKE '투자동아리%'")
    ledger_db.commit()
    r2 = notion.export(ledger_db, paths.outputs_dir, token="ntn_x", transport=fake.transport())
    assert r2.notion_url == "https://notion.so/page1" and len(fake.rows()) == 2 and len(fake.dbs) == 1
    assert not [q for q in fake.requests if q.method == "POST"]
    touched = {q.url.path.split("/")[3] for q in fake.requests if q.method == "PATCH" and "/pages/" in q.url.path}
    assert touched == {next(k for k, p in rows.items() if title(p).startswith("투자동아리"))}
    assert "보고서 3건" in fake.text(next(iter(touched)))

    # 장부에서 빠진 경험은 노션 휴지통으로
    ledger_db.execute("UPDATE experiences SET status = 'removed' WHERE title LIKE '카페%'")
    ledger_db.commit()
    notion.export(ledger_db, paths.outputs_dir, token="ntn_x", transport=fake.transport())
    assert [title(p) for p in fake.rows().values()] == [title(club)]


def test_old_list_page_becomes_table(ledger_db, paths):
    """예전 방식(글 목록) 페이지는 링크를 그대로 두고 표로 바꾼다."""
    fake = FakeNotion()
    set_setting(ledger_db, "notion.parent_id", notion.page_id_from(PARENT))
    fake.pages["old"] = {"parent": {"page_id": PARENT}, "blocks": [], "archived": False, "properties": {}}
    fake._add_blocks(fake.pages["old"]["blocks"], [{"type": "heading_2", "heading_2": {"rich_text": []}}] * 5)
    set_setting(ledger_db, "notion.page_id", "old")
    r = notion.export(ledger_db, paths.outputs_dir, token="t", transport=fake.transport())
    assert r.notion_url == "https://notion.so/old"
    assert len(fake.pages["old"]["blocks"]) == 4 and fake.pages["old"]["blocks"][-1] in fake.dbs


def test_trashed_page_or_table_is_recreated(ledger_db, paths):
    fake = FakeNotion()
    set_setting(ledger_db, "notion.parent_id", notion.page_id_from(PARENT))
    notion.export(ledger_db, paths.outputs_dir, token="t", transport=fake.transport())
    fake.dbs[get_setting(ledger_db, "notion.db_id")]["archived"] = True
    r = notion.export(ledger_db, paths.outputs_dir, token="t", transport=fake.transport())
    assert r.error is None and len(fake.rows()) == 4    # 새 표에 다시 2줄(예전 줄은 지운 표에 남음)
    fake.pages["page1"]["archived"] = True
    r = notion.export(ledger_db, paths.outputs_dir, token="t", transport=fake.transport())
    assert r.error is None and r.notion_url != "https://notion.so/page1"


def test_many_cards_each_get_a_row(ledger_db, paths):
    for i in range(60):
        ledger_db.execute("INSERT INTO experiences(title, period, role) VALUES (?, '2025', '팀원')", (f"경험 {i}",))
    ledger_db.commit()
    fake = FakeNotion()
    set_setting(ledger_db, "notion.parent_id", notion.page_id_from(PARENT))
    r = notion.export(ledger_db, paths.outputs_dir, token="t", transport=fake.transport())
    assert r.error is None and len(fake.rows()) == 62


def test_tags_with_commas_are_safe_options():
    c = notion.Card(id=1, title="t", category="기타", fields={}, extra="", tags=["엑셀, VBA", "엑셀, VBA", ""],
                    missing=["숫자"], conflicts=0, files=["a.pdf"], orphan=False)
    assert notion.card_properties(c)["키워드"]["multi_select"] == [{"name": "엑셀  VBA"}]
    kinds = [b["type"] for b in notion.card_blocks(c)]
    assert "to_do" in kinds and kinds[-1] == "toggle"


def test_rate_limit_retries_then_succeeds(ledger_db, paths):
    fake = FakeNotion()
    set_setting(ledger_db, "notion.parent_id", notion.page_id_from(PARENT))
    hits = []

    def handler(req):
        if not hits:
            hits.append(1)
            return httpx.Response(429, headers={"Retry-After": "1"}, json={"message": "slow"})
        return fake.handler(req)

    r = notion.export(ledger_db, paths.outputs_dir, token="t", transport=httpx.MockTransport(handler))
    assert r.error is None and hits == [1]


def test_long_text_is_split():
    blocks = notion.to_blocks([notion.Node("p", "가" * 4000)])
    parts = blocks[0]["paragraph"]["rich_text"]
    assert len(parts) == 3 and all(len(p["text"]["content"]) <= 2000 for p in parts)


@pytest.mark.parametrize("status,needle", [(401, "다시 로그인"), (429, "1분 뒤"), (500, "500")])
def test_errors_are_friendly(ledger_db, paths, status, needle):
    set_setting(ledger_db, "notion.parent_id", notion.page_id_from(PARENT))
    r = notion.export(ledger_db, paths.outputs_dir, token="t", transport=FakeNotion(status=status).transport())
    assert r.notion_url is None and needle in r.error
    assert r.markdown_path.exists()


def test_parent_not_shared(ledger_db, paths):
    set_setting(ledger_db, "notion.parent_id", notion.page_id_from(PARENT))
    r = notion.export(ledger_db, paths.outputs_dir, token="t", transport=FakeNotion(parent_ok=False).transport())
    assert "연결" in r.error
    with pytest.raises(notion.NotionError):
        notion.check("t", notion.page_id_from(PARENT), transport=FakeNotion(parent_ok=False).transport())


def fake_keyring(monkeypatch):
    import keyring
    store = {}
    monkeypatch.setattr(keyring, "set_password", lambda s, u, v: store.__setitem__("v", v))
    monkeypatch.setattr(keyring, "get_password", lambda s, u: store.get("v"))
    monkeypatch.setattr(keyring, "delete_password", lambda s, u: store.pop("v", None))
    return store


def test_settings_and_export_routes(client, monkeypatch):
    store = fake_keyring(monkeypatch)
    monkeypatch.setattr(notion, "check", lambda token, pid, transport=None: None)

    r = client.post("/settings/notion", data={"token": "ntn_x", "parent": "https://www.notion.so/"})
    assert "알아보지 못했어요" in r.text
    r = client.post("/settings/notion", data={"token": "ntn_x", "parent": f"https://www.notion.so/a-{PARENT}"})
    assert r.status_code == 200 and "노션을 연결했어요" in r.text
    assert json.loads(store["v"])["access_token"] == "ntn_x" and "연결 끊기" in r.text

    # 경험이 없어도 내보내기는 파일을 남기고, 노션 호출이 실패해도 화면은 열린다
    calls = []
    real = notion.export
    monkeypatch.setattr(notion, "export", lambda conn, out, refresher=None: calls.append(out) or real(conn, out, token="",))
    r = client.post("/experiences/export-notion")
    assert r.status_code == 200 and "파일로만 저장했어요" in r.text and calls

    r = client.post("/settings/notion/disconnect")
    assert "연결을 끊었어요" in r.text


def test_old_plain_token_still_loads(monkeypatch):
    store = fake_keyring(monkeypatch)
    store["v"] = "ntn_old"
    assert notion.load_token() == "ntn_old"


def test_oauth_button_flow(client, monkeypatch):
    from app.services.notion import oauth
    store = fake_keyring(monkeypatch)
    r = client.get("/settings/notion/login")
    assert "아직 준비되지 않았어요" in r.text  # 공개 통합 정보가 없을 때

    monkeypatch.setenv("SJH_NOTION_CLIENT_ID", "cid")
    monkeypatch.setenv("SJH_NOTION_CLIENT_SECRET", "csec")
    r = client.get("/settings/notion/login", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(oauth.AUTHORIZE_URL)
    assert "redirect_uri=http%3A%2F%2Ftestserver%2Fsettings%2Fnotion%2Fcallback" in r.headers["location"]
    state = client.app.state.notion_oauth_state

    # state 가 다르면 받지 않는다
    r = client.get("/settings/notion/callback", params={"code": "c", "state": "wrong"})
    assert "맞지 않아요" in r.text

    seen = {}
    def exchange(app, code, redirect_uri, transport=None):
        seen.update(code=code, redirect=redirect_uri, cid=app.client_id)
        return {"access_token": "acc", "refresh_token": "ref", "workspace_name": "동생 노션"}
    monkeypatch.setattr(oauth, "exchange_code", exchange)
    monkeypatch.setattr(notion, "shared_pages", lambda token, transport=None: [
        {"id": "p1", "title": "취업", "url": "https://notion.so/p1"},
        {"id": "p2", "title": "메모", "url": "https://notion.so/p2"}])

    client.get("/settings/notion/login", follow_redirects=False)
    state = client.app.state.notion_oauth_state
    r = client.get("/settings/notion/callback", params={"code": "c1", "state": state})
    assert "페이지를 골라 주세요" in r.text and "이 페이지에 올리기" in r.text
    assert seen == {"code": "c1", "redirect": "http://testserver/settings/notion/callback", "cid": "cid"}
    creds = json.loads(store["v"])
    assert creds["kind"] == "oauth" and creds["refresh_token"] == "ref"

    r = client.post("/settings/notion/parent", data={"page_id": "p2"})
    assert "「메모」 페이지 아래" in r.text and "동생 노션" in r.text and "연결 끊기" in r.text

    r = client.get("/settings/notion/callback", params={"error": "access_denied", "state": "x"})
    assert "취소했어요" in r.text


def test_expired_oauth_token_is_refreshed(ledger_db, paths):
    fake = FakeNotion()
    set_setting(ledger_db, "notion.parent_id", notion.page_id_from(PARENT))
    calls = []

    def handler(req):
        if req.headers["Authorization"] == "Bearer old":
            return httpx.Response(401, json={"message": "expired"})
        return fake.handler(req)

    def refresher():
        calls.append(1)
        return "new"

    r = notion.export(ledger_db, paths.outputs_dir, token="old", transport=httpx.MockTransport(handler),
                      refresher=refresher)
    assert calls == [1] and r.error is None and r.notion_url


def test_shared_pages_skips_our_own_ledger_page():
    def handler(req):
        return httpx.Response(200, json={"results": [
            {"id": "a", "url": "u", "parent": {"type": "workspace"},
             "properties": {"title": {"type": "title", "title": [{"plain_text": "취업"}]}}},
            {"id": "b", "url": "u", "parent": {"type": "page_id"},
             "properties": {"title": {"type": "title", "title": [{"plain_text": "경험 장부"}]}}},
        ]})
    pages = notion.shared_pages("t", transport=httpx.MockTransport(handler))
    assert [p["id"] for p in pages] == ["a"]


def test_token_exchange_uses_basic_auth():
    import base64
    from app.services.notion import oauth
    seen = {}

    def handler(req):
        seen["auth"] = req.headers["Authorization"]
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"access_token": "a"})

    oauth.exchange_code(oauth.OAuthApp("id", "sec"), "code", "http://localhost:47615/settings/notion/callback",
                        transport=httpx.MockTransport(handler))
    assert seen["auth"] == "Basic " + base64.b64encode(b"id:sec").decode()
    assert seen["body"]["grant_type"] == "authorization_code" and seen["body"]["code"] == "code"


def test_redirect_uses_localhost_not_ip():
    from app.services.notion import oauth
    assert oauth.redirect_uri("http://127.0.0.1:47615/") == "http://localhost:47615/settings/notion/callback"
    assert oauth.redirect_uri("http://localhost:47615/") == "http://localhost:47615/settings/notion/callback"


def test_login_blocked_when_preferred_port_busy(paths, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import create_app
    monkeypatch.setenv("SJH_NOTION_CLIENT_ID", "cid")
    monkeypatch.setenv("SJH_NOTION_CLIENT_SECRET", "csec")
    with TestClient(create_app(paths, watch=False), base_url="http://127.0.0.1:50001") as c:
        r = c.get("/settings/notion/login")
        assert "47615 포트를 쓰고 있어서" in r.text
    with TestClient(create_app(paths, watch=False), base_url="http://127.0.0.1:47615") as c:
        r = c.get("/settings/notion/login", follow_redirects=False)
        assert r.status_code == 303 and "redirect_uri=http%3A%2F%2Flocalhost%3A47615" in r.headers["location"]


def test_shared_pages_reads_every_page_not_just_first_50():
    """허용한 페이지가 많으면 검색 결과가 여러 쪽으로 온다. 끝까지 읽고 이름 순으로 준다."""
    calls = []

    def handler(req):
        import json as _j
        body = _j.loads(req.content)
        calls.append(body)
        start = int(body.get("start_cursor") or 0)
        res = [{"id": f"p{i}", "url": "u", "parent": {"type": "workspace"},
                "properties": {"title": {"type": "title", "title": [{"plain_text": f"페이지 {i:03d}"}]}}}
               for i in range(start, min(start + 100, 230))]
        more = start + 100 < 230
        return httpx.Response(200, json={"results": res, "has_more": more, "next_cursor": str(start + 100) if more else None})
    pages = notion.shared_pages("t", transport=httpx.MockTransport(handler))
    assert len(pages) == 230 and len(calls) == 3 and calls[0]["page_size"] == 100
    assert pages[0]["title"] == "페이지 000"


def test_under_finds_every_descendant_of_chosen_pages():
    from app.services.notion.export import under
    pages = [{"id": "a-1", "parent": None}, {"id": "b-2", "parent": "a-1"}, {"id": "c-3", "parent": "b2"},
             {"id": "d-4", "parent": None}, {"id": "e-5", "parent": "d4"}]
    assert under(pages, {"a1"}) == {"b2", "c3"}
    assert under(pages, set()) == set()


def test_settings_page_reuses_the_notion_page_list(monkeypatch):
    """설정 화면을 열 때마다 노션에 허용한 페이지를 끝까지 다시 묻지 않는다(늦게 뜨던 것). fresh 면 다시 묻는다."""
    from app.services.notion import export
    calls = []
    monkeypatch.setattr(export, "shared_pages", lambda t: calls.append(t) or [{"id": "a", "title": "A"}])
    assert export.shared_pages_cached("tok") == [{"id": "a", "title": "A"}]
    export.shared_pages_cached("tok")
    assert len(calls) == 1
    export.shared_pages_cached("tok", fresh=True)
    assert len(calls) == 2


def test_ai_status_is_asked_together_and_remembered(monkeypatch):
    from app.services.llm import connect
    calls = []
    monkeypatch.setattr(connect, "status", lambda n: calls.append(n) or connect.AiStatus(n, n, True, True))
    assert [a.name for a in connect.all_status()] == ["claude", "gemini", "gpt"]
    connect.all_status()
    assert sorted(calls) == ["claude", "gemini", "gpt"]
    connect.forget()
    connect.all_status()
    assert len(calls) == 6
