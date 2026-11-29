"""F-05·F-06 공고 자동 모으기: 사람인 API·증권사 채용 페이지(가짜 서버), robots.txt, 같은 주소 한 번만."""

from datetime import date, datetime, timedelta

import httpx

from app.db.settings import get_setting, set_setting
from app.services.postings import collect

LIST_HTML = """<html><body>
<header><nav><a href="/recruit">채용 공고</a></nav></header>
<ul>
  <li><a href="/recruit/view?id=11">2026년 하반기 신입사원 공개채용 (IB·리서치)</a></li>
  <li><a href="/recruit/view?id=12">리서치센터 RA 체험형 인턴 모집</a></li>
  <li><a href="/about">회사 소개</a></li>
  <li><a href="/recruit">채용 안내</a></li>
</ul></body></html>"""

FUTURE_TS = str(int((datetime.now() + timedelta(days=10)).timestamp()))
PAST_TS = str(int(datetime(2020, 1, 1).timestamp()))
SARAMIN = {"jobs": {"count": 3, "start": 0, "total": "3", "job": [
    {"url": "https://www.saramin.co.kr/zf_user/jobs/relay/view?rec_idx=1", "active": 1, "id": "1",
     "company": {"detail": {"name": "가나증권"}},
     "position": {"title": "IB본부 신입 채용", "location": {"name": "서울 &gt; 영등포구"},
                  "experience-level": {"code": 1, "name": "신입"}},
     "close-type": {"code": "1", "name": "접수마감일"}, "expiration-timestamp": FUTURE_TS},
    {"url": "https://www.saramin.co.kr/zf_user/jobs/relay/view?rec_idx=2", "active": 1, "id": "2",
     "company": {"detail": {"name": "다라투자증권"}}, "position": {"title": "지점 영업 인턴"},
     "close-type": {"code": "1"}, "expiration-timestamp": PAST_TS},
    {"url": "https://www.saramin.co.kr/zf_user/jobs/relay/view?rec_idx=3", "active": 1, "id": "3",
     "company": {"detail": {"name": "마바증권"}}, "position": {"title": "리스크관리 상시 채용"},
     "close-type": {"code": "3", "name": "상시"}, "expiration-timestamp": PAST_TS},
]}}
POSTING_PAGE = "<html><body><h1>가나증권 IB본부 신입 채용</h1><p>" + "기업공개(IPO) 실사 지원과 밸류에이션 모델 작성 업무입니다. " * 6 + "</p></body></html>"


def make_transport(robots="User-agent: *\nAllow: /\n", list_html=LIST_HTML, calls=None):
    def handler(req: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(str(req.url))
        path = req.url.path
        if path == "/robots.txt":
            return httpx.Response(200, text=robots) if robots is not None else httpx.Response(404)
        if req.url.host == "oapi.saramin.co.kr":
            assert req.url.params["access-key"] == "test-key"
            return httpx.Response(200, json=SARAMIN)
        if req.url.host == "www.saramin.co.kr":
            return httpx.Response(200, text=POSTING_PAGE, headers={"content-type": "text/html; charset=utf-8"})
        if path == "/recruit/list":
            return httpx.Response(200, text=list_html, headers={"content-type": "text/html; charset=utf-8"})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def test_links_from_list_page_skip_menus():
    got = collect.links_from_html(LIST_HTML, "https://recruit.example.com/recruit/list")
    assert [t for _, t in got] == ["2026년 하반기 신입사원 공개채용 (IB·리서치)", "리서치센터 RA 체험형 인턴 모집"]
    assert got[0][0] == "https://recruit.example.com/recruit/view?id=11"


def test_run_pages_and_saramin_once(db):
    collect.add_page(db, "가나증권", "https://recruit.example.com/recruit/list")
    collect.set_api(db, "test-key", "증권, 투자증권")
    msg = collect.run(db, transport=make_transport(), render=None)
    rows = {r["ext_id"] or r["url"]: r for r in db.execute("SELECT * FROM found_postings")}
    assert "https://recruit.example.com/recruit/view?id=12" in rows
    assert rows["1"]["company"] == "가나증권" and rows["1"]["source_name"] == "사람인"
    assert rows["1"]["meta"] == "서울 > 영등포구 · 신입"
    assert rows["3"]["deadline"] is None                 # 상시 채용은 마감 미정
    # 두 낱말에서 같은 공고가 와도 한 번만. 공고 페이지 2 + 사람인 3, 마감 지난 2번은 안 셈
    assert len(rows) == 5 and "새 공고 4개" in msg
    assert collect.run(db, transport=make_transport(), render=None) == "새로 올라온 공고는 없어요."
    v = collect.view(db)
    assert [i["title"] for i in v["items"]].count("지점 영업 인턴") == 0     # 마감 지난 건 안 띄움
    assert get_setting(db, collect.LAST)["errors"] == []


def test_robots_disallow_skips_page(db):
    collect.add_page(db, "막힌증권", "https://recruit.example.com/recruit/list")
    calls = []
    collect.run(db, transport=make_transport(robots="User-agent: *\nDisallow: /recruit\n", calls=calls), render=None)
    assert not any(c.endswith("/recruit/list") for c in calls)     # 목록 화면은 열지도 않는다
    assert "robots.txt" in get_setting(db, collect.LAST)["errors"][0]
    assert db.execute("SELECT COUNT(*) FROM found_postings").fetchone()[0] == 0


def test_script_page_uses_render(db):
    collect.add_page(db, "스크립트증권", "https://recruit.example.com/recruit/list")
    rendered = []

    def render(url):
        rendered.append(url)
        return LIST_HTML

    collect.run(db, transport=make_transport(robots=None, list_html="<html><body><div id=app></div></body></html>"),
                render=render)
    assert rendered and db.execute("SELECT COUNT(*) FROM found_postings").fetchone()[0] == 2


def test_saramin_error_message(db):
    collect.set_api(db, "bad-key", "증권")

    def handler(req):
        return httpx.Response(400, json={"code": 3, "message": "invalid access key"})

    collect.run(db, transport=httpx.MockTransport(handler), render=None)
    assert "access-key 가 맞지 않아요" in get_setting(db, collect.LAST)["errors"][0]


def test_save_reads_posting_page_and_hide(db):
    collect.set_api(db, "test-key", "증권")
    t = make_transport()
    collect.run(db, transport=t, render=None)
    k1 = db.execute("SELECT id FROM found_postings WHERE ext_id='1'").fetchone()["id"]
    pid, _ = collect.save(db, k1, transport=t)
    p = db.execute("SELECT * FROM postings WHERE id=?", (pid,)).fetchone()
    assert p["company"] == "가나증권" and "밸류에이션 모델" in p["body_text"]
    assert all(i["id"] != k1 for i in collect.view(db)["items"])
    k2 = db.execute("SELECT id FROM found_postings WHERE ext_id='2'").fetchone()["id"]
    collect.hide(db, k2)
    assert db.execute("SELECT status FROM found_postings WHERE id=?", (k2,)).fetchone()[0] == "hidden"


def test_due_once_a_day(db):
    assert not collect.due(db)                       # 모을 곳이 없으면 안 돈다
    collect.add_page(db, "가나증권", "https://recruit.example.com/recruit/list")
    assert collect.due(db)
    set_setting(db, collect.LAST, {"at": datetime.now().isoformat(timespec="seconds"), "new": 0, "errors": []})
    assert not collect.due(db)
    assert collect.due(db, now=datetime.now() + timedelta(hours=21))
    set_setting(db, collect.AUTO, False)
    assert not collect.due(db, now=datetime.now() + timedelta(hours=21))


def test_pages(client, monkeypatch):
    r = client.get("/")
    assert "공고 자동으로 모으기" in r.text and 'href="/postings/found"' in r.text
    r = client.get("/postings/found")
    assert "공고를 모을 곳을 알려 주세요" in r.text
    r = client.post("/postings/found/pages", data={"name": "가나증권", "url": "recruit.example.com/recruit/list"},
                    follow_redirects=True)
    assert "하루 1번" in r.text and "https://recruit.example.com/recruit/list" in r.text
    real = collect.run
    monkeypatch.setattr(collect, "run", lambda conn: real(conn, transport=make_transport(), render=None))
    r = client.post("/postings/found/run", follow_redirects=True)
    assert "새 공고 2개를 찾았어요" in r.text and "체험형 인턴" in r.text
    assert "새로 찾은 공고가 있어요" in client.get("/").text
    r = client.post("/postings/found/api", data={"key": "test-key", "keywords": "증권"}, follow_redirects=True)
    assert "access-key 있음" in r.text and "test-key" not in r.text      # 키는 화면에 다시 안 보인다
    r = client.post("/postings/found/pages/remove", data={"url": "https://recruit.example.com/recruit/list"},
                    follow_redirects=True)
    assert "채용 페이지를 뺐어요" in r.text


def test_old_errors_of_removed_sources_are_hidden(db):
    """예전 고용24 실행 기록이나 뺀 채용 페이지의 「못 읽었어요」는 다시 돌기 전에도 안 보인다."""
    set_setting(db, collect.LAST, {"at": "2026-11-29T22:41:36", "new": 0, "errors": [
        "고용24: 개인회원은 사용할 수 없는 OPEN-API입니다.", "가나증권: 채용 페이지를 열지 못했어요(500).",
        "사람인: 인증키가 맞지 않아요."]})
    assert collect.view(db)["last"]["errors"] == []
    collect.add_page(db, "가나증권", "https://recruit.example.com/recruit/list")
    collect.set_api(db, "test-key", "증권")
    assert collect.view(db)["last"]["errors"] == ["가나증권: 채용 페이지를 열지 못했어요(500).", "사람인: 인증키가 맞지 않아요."]
