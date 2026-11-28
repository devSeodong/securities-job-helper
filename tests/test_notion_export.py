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
    """페이지 하나와 그 아래 블록을 기억하는 가짜 노션."""

    def __init__(self, parent_ok=True, status=None):
        self.pages = {}  # id -> {"blocks": [...], "archived": bool}
        self.requests = []
        self.parent_ok = parent_ok
        self.status = status
        self.n = 0

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        if self.status:
            return httpx.Response(self.status, json={"message": "x"})
        path = req.url.path.removeprefix("/v1")
        body = json.loads(req.content) if req.content else {}
        if req.method == "GET" and path.startswith("/pages/"):
            pid = path.split("/")[2]
            if pid.replace("-", "") == PARENT and self.parent_ok:
                return httpx.Response(200, json={"id": pid, "url": "https://notion.so/parent"})
            if pid in self.pages:
                return httpx.Response(200, json={"id": pid, "url": f"https://notion.so/{pid}",
                                                 "archived": self.pages[pid]["archived"]})
            return httpx.Response(404, json={"message": "not found"})
        if req.method == "POST" and path == "/pages":
            if body["parent"]["page_id"].replace("-", "") != PARENT or not self.parent_ok:
                return httpx.Response(404, json={"message": "not found"})
            assert len(body["children"]) <= 100
            self.n += 1
            pid = f"page{self.n}"
            self.pages[pid] = {"blocks": list(body["children"]), "archived": False}
            return httpx.Response(200, json={"id": pid, "url": f"https://notion.so/{pid}"})
        if req.method == "PATCH" and path.endswith("/children"):
            assert len(body["children"]) <= 100
            self.pages[path.split("/")[2]]["blocks"] += body["children"]
            return httpx.Response(200, json={})
        if req.method == "GET" and path.endswith("/children"):
            blocks = self.pages[path.split("/")[2]]["blocks"]
            return httpx.Response(200, json={"results": [{"id": f"{path.split('/')[2]}:{i}"} for i in range(len(blocks))],
                                             "has_more": False})
        if req.method == "DELETE" and path.startswith("/blocks/"):
            return httpx.Response(200, json={})
        return httpx.Response(400, json={"message": f"unexpected {req.method} {path}"})

    def transport(self):
        return httpx.MockTransport(self.handler)


def texts(blocks):
    return [b[b["type"]]["rich_text"][0]["text"]["content"] for b in blocks if b["type"] != "divider"]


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
    assert "## 투자동아리 기업분석" in md and "## 카페 아르바이트 재고 관리" in md
    assert "메모1.txt" in md
    assert FAKE_PHONE not in md and FAKE_EMAIL not in md


def test_first_export_creates_page_then_replaces_content(ledger_db, paths):
    fake = FakeNotion()
    set_setting(ledger_db, "notion.parent_id", notion.page_id_from(PARENT))
    r = notion.export(ledger_db, paths.outputs_dir, token="ntn_x", transport=fake.transport())
    assert r.error is None and r.notion_url == "https://notion.so/page1"
    assert get_setting(ledger_db, "notion.page_id") == "page1"
    body = texts(fake.pages["page1"]["blocks"])
    assert "투자동아리 기업분석" in body
    assert all(FAKE_PHONE not in t for t in body)
    assert fake.requests[0].headers["Notion-Version"] == notion.NOTION_VERSION
    assert fake.requests[0].headers["Authorization"] == "Bearer ntn_x"

    # 두 번째: 새 페이지를 만들지 않고 같은 페이지 블록을 지우고 다시 붙인다
    fake.requests.clear()
    r2 = notion.export(ledger_db, paths.outputs_dir, token="ntn_x", transport=fake.transport())
    assert r2.notion_url == "https://notion.so/page1" and len(fake.pages) == 1
    methods = [q.method for q in fake.requests]
    assert "POST" not in methods and "DELETE" in methods and "PATCH" in methods


def test_trashed_page_is_recreated(ledger_db, paths):
    fake = FakeNotion()
    set_setting(ledger_db, "notion.parent_id", notion.page_id_from(PARENT))
    notion.export(ledger_db, paths.outputs_dir, token="t", transport=fake.transport())
    fake.pages["page1"]["archived"] = True
    r = notion.export(ledger_db, paths.outputs_dir, token="t", transport=fake.transport())
    assert r.notion_url == "https://notion.so/page2"


def test_long_ledger_split_into_100_block_requests(ledger_db, paths):
    for i in range(60):
        ledger_db.execute("INSERT INTO experiences(title, period, role) VALUES (?, '2025', '팀원')", (f"경험 {i}",))
    ledger_db.commit()
    fake = FakeNotion()
    set_setting(ledger_db, "notion.parent_id", notion.page_id_from(PARENT))
    r = notion.export(ledger_db, paths.outputs_dir, token="t", transport=fake.transport())
    assert r.error is None and len(fake.pages["page1"]["blocks"]) > 100
    assert sum(1 for q in fake.requests if q.method == "PATCH") >= 1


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
