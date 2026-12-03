"""F-31 주소로 넣기(블로그·GitHub·웹 페이지)와 노션에서 읽어 오기. 바깥 사이트는 모두 가짜(httpx.MockTransport)."""

import json

import httpx
import pytest

from app.services.ingest import inbox, links
from app.services.notion import read as nread

POST = """<html><head><title>교내 해커톤 회고 :: 내 블로그</title>
<meta property="og:title" content="교내 해커톤 회고"></head><body>
<nav>카테고리 메뉴 글 목록 구독하기</nav>
<div class="tt_article_useless_p_margin"><p>2024년 5월 교내 해커톤에서 화면을 맡았다.</p>
<p>팀원 4명과 48시간 동안 일정 관리 앱을 만들어 3등을 했다. 처음 써 본 React 로 달력 화면을 만들었고,
발표 자료도 내가 맡아 정리했다.</p></div>
<div class="comments">댓글 3개 · 좋은 글이네요</div></body></html>"""

RSS = """<?xml version="1.0"?><rss><channel><title>내 블로그</title>
<item><title>교내 해커톤 회고</title><link>https://me.tistory.com/12</link><pubDate>Tue, 21 May 2024 10:00:00 +0900</pubDate></item>
<item><title>SQLD 합격 후기</title><link>https://me.tistory.com/9</link><pubDate>Mon, 01 Apr 2024 10:00:00 +0900</pubDate></item>
</channel></rss>"""


def site(routes: dict):
    def handler(req: httpx.Request):
        key = str(req.url).split("?")[0]
        body = routes.get(key)
        if body is None:
            return httpx.Response(404)
        if isinstance(body, (dict, list)):
            return httpx.Response(200, json=body)
        if isinstance(body, bytes):
            return httpx.Response(200, content=body)
        return httpx.Response(200, text=body, headers={"content-type": "text/html; charset=utf-8"})
    return httpx.MockTransport(handler)


@pytest.mark.parametrize("url,kind", [
    ("https://github.com/me/hackathon", "github_repo"),
    ("https://github.com/me", "github_user"),
    ("https://me.tistory.com/", "blog_home"),
    ("https://me.tistory.com/12", "page"),
    ("https://blog.naver.com/me", "blog_home"),
    ("https://blog.naver.com/me/22334455", "page"),
    ("https://velog.io/@me", "blog_home"),
    ("https://velog.io/@me/hackathon-retro", "page"),
    ("https://www.notion.so/abc-0123456789abcdef0123456789abcdef", "notion"),
    ("https://example.com/about", "page"),
])
def test_classify(url, kind):
    assert links.classify(url)[0] == kind


def test_bad_address():
    with pytest.raises(links.LinkError):
        links.classify("me.tistory.com")


def test_blog_post_reads_article_only_and_saves_once(db, tmp_path):
    t = site({"https://me.tistory.com/12": POST})
    folder = tmp_path / "취업"
    got = links.add(db, folder, "https://me.tistory.com/12", transport=t)
    path, state = got["saved"][0]
    text = path.read_text(encoding="utf-8-sig")
    assert state == "new" and path.parent.name == "링크" and "교내 해커톤 회고" in path.name
    assert "- 원본: https://me.tistory.com/12" in text and "3등을 했다" in text
    assert "댓글" not in text and "카테고리 메뉴" not in text          # 본문 칸만
    # 같은 주소·같은 글이면 그대로, 글이 바뀌면 그 파일을 고친다(새 파일을 만들지 않음)
    assert links.add(db, folder, "https://me.tistory.com/12", transport=t)["saved"][0][1] == "same"
    t2 = site({"https://me.tistory.com/12/": POST.replace("3등", "2등")})
    p2, st2 = links.add(db, folder, "https://me.tistory.com/12/", transport=t2)["saved"][0]
    assert st2 == "updated" and p2 == path and "2등" in p2.read_text(encoding="utf-8-sig")
    assert len(list((folder / "링크").iterdir())) == 1


def test_blog_home_lists_posts(db, tmp_path):
    t = site({"https://me.tistory.com/rss": RSS})
    got = links.add(db, tmp_path, "https://me.tistory.com/", transport=t)
    assert [p.title for p in got["pick"]] == ["교내 해커톤 회고", "SQLD 합격 후기"]
    assert got["pick"][0].note == "2024-05-21"


def test_naver_post_uses_mobile_page(db, tmp_path):
    mobile = "<html><head><title>자격증 후기 : 네이버 블로그</title></head><body><div class='se-main-container'>" \
             + "<p>정보처리기사 실기를 두 번 만에 붙었다. 하루 3시간씩 기출을 풀었다. 오답 노트를 만들어 매일 다시 봤다.</p>" * 2 + "</div></body></html>"
    t = site({"https://m.blog.naver.com/me/22334455": mobile})
    path, _ = links.add(db, tmp_path, "https://blog.naver.com/PostView.naver?blogId=me&logNo=22334455", transport=t)["saved"][0]
    assert "정보처리기사 실기" in path.read_text(encoding="utf-8-sig") and "자격증 후기" in path.name


def test_github_repo_and_user(db, tmp_path):
    api = "https://api.github.com"
    t = site({
        f"{api}/repos/me/hackathon": {"name": "hackathon", "full_name": "me/hackathon", "description": "일정 관리 앱",
                                       "topics": ["react"], "created_at": "2024-05-01T00:00:00Z", "pushed_at": "2024-05-20T00:00:00Z",
                                       "html_url": "https://github.com/me/hackathon", "fork": False},
        f"{api}/repos/me/hackathon/languages": {"TypeScript": 900, "CSS": 100},
        f"{api}/repos/me/hackathon/readme": b"# Hackathon\n\nReact calendar app. 3rd place.",
        f"{api}/users/me/repos": [{"name": "hackathon", "html_url": "https://github.com/me/hackathon", "fork": False, "language": "TypeScript"},
                                  {"name": "copied", "html_url": "https://github.com/me/copied", "fork": True}],
    })
    path, _ = links.add(db, tmp_path, "https://github.com/me/hackathon", transport=t)["saved"][0]
    text = path.read_text(encoding="utf-8-sig")
    assert "- 언어: TypeScript 90%, CSS 10%" in text and "- 기간: 2024-05-01 ~ 2024-05-20" in text and "3rd place" in text
    assert [p.title for p in links.add(db, tmp_path, "https://github.com/me", transport=t)["pick"]] == ["hackathon"]  # 포크는 뺌


def test_notion_address_points_to_settings(db, tmp_path):
    with pytest.raises(links.LinkError, match="설정"):
        links.add(db, tmp_path, "https://www.notion.so/x-0123456789abcdef0123456789abcdef")


def test_link_route_saves_and_reads(client, tmp_path, monkeypatch):
    folder = tmp_path / "취업"
    folder.mkdir()
    client.post("/materials/folder", data={"folder": str(folder)})
    real = links.add
    monkeypatch.setattr(links, "add", lambda conn, f, url, ocr=None: real(conn, f, url, transport=site({"https://me.tistory.com/12": POST, "https://me.tistory.com/rss": RSS})))
    r = client.post("/materials/link", data={"url": "https://me.tistory.com/12"})
    assert "주소의 글을 폴더에 저장하고 읽었어요" in r.text and "넣은 주소 1개" in r.text
    assert "3등을 했다" in " ".join(x[0] for x in client.app.state.db.execute("SELECT text_clean FROM chunks"))
    r = client.post("/materials/link", data={"url": "https://me.tistory.com/"})
    assert "블로그 글 2개를 찾았어요" in r.text and 'name="urls" value="https://me.tistory.com/9"' in r.text


# ---------------------------------------------------------------- 노션에서 읽어 오기

ROOT = "11111111111111111111111111111111"
CHILD = "22222222222222222222222222222222"
DB = "33333333333333333333333333333333"
ROW = "44444444444444444444444444444444"
LEDGER = "55555555555555555555555555555555"


def _id(h):
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def _page(h, title, parent="page_id", props=None):
    return {"object": "page", "id": _id(h), "url": f"https://www.notion.so/{h}", "last_edited_time": "2026-11-30T00:00:00Z",
            "parent": {"type": parent}, "properties": {"이름": {"type": "title", "title": [{"plain_text": title}]}, **(props or {})}}


def _t(s, **a):
    return [{"plain_text": s, "annotations": a}]


def fake_notion():
    calls = []
    pages = {ROOT: _page(ROOT, "취뽀 본부"), CHILD: _page(CHILD, "경력기술서"),
             ROW: _page(ROW, "가나증권 IB", "database_id", {"마감": {"type": "date", "date": {"start": "2026-12-10"}},
                                                         "상태": {"type": "select", "select": {"name": "준비 중"}},
                                                         "담당": {"type": "people", "people": [{"id": "x"}]}})}
    blocks = {
        ROOT: [{"type": "heading_2", "id": "b1", "heading_2": {"rich_text": _t("이력")}},
               {"type": "bulleted_list_item", "id": "b2", "has_children": True, "bulleted_list_item": {"rich_text": _t("인턴", bold=True)}},
               {"type": "child_page", "id": _id(CHILD), "child_page": {"title": "경력기술서"}},
               {"type": "child_database", "id": _id(DB), "child_database": {"title": "공고 목록"}},
               {"type": "child_page", "id": _id(LEDGER), "child_page": {"title": "경험 장부"}},
               {"type": "image", "id": "b3", "image": {"type": "file", "file": {"url": "https://files.notion.test/cert.png?sig=1"}, "caption": []}}],
        "b2": [{"type": "bulleted_list_item", "id": "b4", "bulleted_list_item": {"rich_text": _t("다라증권 리서치 6개월")}}],
        CHILD: [{"type": "paragraph", "id": "b5", "paragraph": {"rich_text": _t("산업 자료 정리와 모델링을 맡았다.")}},
                {"type": "table", "id": "tb", "has_children": True, "table": {}}],
        "tb": [{"type": "table_row", "table_row": {"cells": [_t("기간"), _t("한 일")]}},
               {"type": "table_row", "table_row": {"cells": [_t("2025.01"), _t("RA 업무")]}}],
        ROW: [{"type": "paragraph", "id": "b6", "paragraph": {"rich_text": _t("자소서 3문항, 1,000자")}}],
    }

    def handler(req: httpx.Request):
        path = req.url.path
        calls.append(path)
        if req.url.host == "files.notion.test":
            return httpx.Response(200, content=b"\x89PNG\r\n\x1a\n" + b"0" * 64)
        h = path.split("/")[3].replace("-", "") if path.count("/") >= 3 else ""
        if path.startswith("/v1/pages/"):
            return httpx.Response(200, json=pages[h]) if h in pages else httpx.Response(404, json={})
        if path.startswith("/v1/blocks/") and path.endswith("/children"):
            key = path.split("/")[3]
            return httpx.Response(200, json={"results": blocks.get(key.replace("-", ""), blocks.get(key, [])), "has_more": False})
        if path == f"/v1/databases/{_id(DB)}/query":
            return httpx.Response(200, json={"results": [pages[ROW]], "has_more": False})
        return httpx.Response(404, json={})
    return httpx.MockTransport(handler), calls


def test_notion_pages_become_md_files(db, tmp_path):
    from app.db.settings import set_setting
    set_setting(db, "notion.page_id", _id(LEDGER))      # 앱이 경험 장부를 쓰는 곳
    nread.add_page(db, f"https://www.notion.so/{ROOT}", "취뽀 본부")
    t, calls = fake_notion()
    msg = nread.read_all(db, tmp_path, "tok", transport=t)
    root = tmp_path / "노션"
    top = (root / "취뽀 본부.md").read_text(encoding="utf-8-sig")
    assert "### 이력" in top and "- **인턴**" in top and "  - 다라증권 리서치 6개월" in top
    assert "- 하위 페이지: 경력기술서" in top and "- 표: 공고 목록 (1줄)" in top and "경험 장부" not in top
    assert "[cert.png](<취뽀 본부_첨부/cert.png>)" in top
    child = (root / "취뽀 본부" / "경력기술서.md").read_text(encoding="utf-8-sig")
    assert "산업 자료 정리" in child and "| 2025.01 | RA 업무 |" in child
    row = (root / "취뽀 본부" / "공고 목록" / "가나증권 IB.md").read_text(encoding="utf-8-sig")
    assert "- 마감: 2026-12-10" in row and "- 상태: 준비 중" in row and "담당" not in row
    assert not any(LEDGER in c.replace("-", "") for c in calls)   # 앱이 쓰는 곳은 열어 보지도 않는다
    att = root / "취뽀 본부_첨부" / "cert.png"
    assert att.exists() and inbox.attached_to(att) == "취뽀 본부.md"
    assert "노션 페이지 3개를 읽었어요" in msg and "받은 첨부 1개" in msg
    # 다시 가져오면 바뀐 게 없으니 다시 쓰지 않는다
    assert "바뀐 파일 0개" in nread.read_all(db, tmp_path, "tok", transport=fake_notion()[0])


def test_notion_refuses_export_page(db):
    from app.db.settings import set_setting
    from app.services.notion.export import NotionError
    set_setting(db, "notion.page_id", _id(LEDGER))
    with pytest.raises(NotionError, match="앱이 경험 장부를 쓰는 곳"):
        nread.add_page(db, LEDGER)


def test_notion_page_not_shared(db, tmp_path):
    nread.add_page(db, "99999999999999999999999999999999", "숨은 페이지")
    msg = nread.read_all(db, tmp_path, "tok", transport=fake_notion()[0])
    assert "볼 수 없어요" in msg and "연결" in msg


def test_props_text():
    assert nread.prop_text({"type": "multi_select", "multi_select": [{"name": "IB"}, {"name": "리서치"}]}) == "IB, 리서치"
    assert nread.prop_text({"type": "number", "number": 3.0}) == "3"
    assert nread.prop_text({"type": "relation", "relation": [{"id": "x"}]}) == ""
    assert json.dumps(nread.prop_text({"type": "checkbox", "checkbox": True}), ensure_ascii=False) == '"예"'


def test_notion_read_settings_flow(client, tmp_path, monkeypatch):
    """설정 「노션에서 읽어 오기」: 앱이 볼 수 있는 페이지에서 고르고(경험 장부 쪽은 목록에 없음) 지금 가져오기."""
    from tests.test_notion_export import fake_keyring
    from app.db.settings import set_setting
    from app.services.notion import export as notion
    store = fake_keyring(monkeypatch)
    store["v"] = json.dumps({"kind": "oauth", "access_token": "tok"})
    db = client.app.state.db
    set_setting(db, "notion.page_id", _id(LEDGER))
    set_setting(db, "notion.parent_id", _id(ROOT))          # 경험 장부는 「취뽀 본부」 아래에 올림(읽기도 같은 페이지)
    monkeypatch.setattr(notion, "shared_pages", lambda token, transport=None: [
        {"id": _id(ROOT), "title": "취뽀 본부", "url": ""}, {"id": _id(LEDGER), "title": "경험 장부", "url": ""}])
    r = client.get("/settings")
    assert "노션에서 읽어 오기" in r.text and f'value="{_id(ROOT)}"' in r.text and f'value="{_id(LEDGER)}"' not in r.text
    assert 'name="url"' in r.text                          # 목록이 있어도 주소 붙여 넣기 칸이 같이 있다
    r = client.post("/settings/notion/read/add", data={"page": "", "url": ""}, follow_redirects=True)
    assert "주소를 붙여 넣어 주세요" in r.text
    r = client.post("/settings/notion/read/add", data={"page": _id(ROOT), "title": "취뽀 본부"}, follow_redirects=True)
    assert "읽어 올 페이지에 넣었어요" in r.text and "지금 가져오기" in r.text
    folder = tmp_path / "취업"
    folder.mkdir()
    client.post("/materials/folder", data={"folder": str(folder)})
    real = nread.read_all
    monkeypatch.setattr(nread, "read_all", lambda c, f, token: real(c, f, token, transport=fake_notion()[0]))
    r = client.post("/settings/notion/read/run", follow_redirects=True)
    assert "노션 페이지 3개를 읽었어요" in r.text
    assert (folder / "노션" / "취뽀 본부.md").exists()
    assert "산업 자료 정리" in " ".join(x[0] for x in db.execute("SELECT text_clean FROM chunks"))
