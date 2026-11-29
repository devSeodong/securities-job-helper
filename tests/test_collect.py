"""F-05·F-06 공고 자동 모으기: 고용24 API·증권사 채용 페이지(가짜 서버), robots.txt, 같은 주소 한 번만."""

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

FUTURE = (date.today() + timedelta(days=10)).strftime("%Y%m%d")
WORK24_XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<wantedRoot><total>2</total><startPage>1</startPage><display>100</display>
<wanted><wantedAuthNo>K1</wantedAuthNo><company>가나증권</company><title>IB본부 신입 채용</title>
  <region>서울 영등포구</region><career>신입</career><closeDt>{FUTURE}</closeDt>
  <wantedInfoUrl>https://www.work24.go.kr/wanted/K1</wantedInfoUrl></wanted>
<wanted><wantedAuthNo>K2</wantedAuthNo><company>다라투자증권</company><title>지점 영업 인턴</title>
  <closeDt>20200101</closeDt><wantedInfoUrl>https://www.work24.go.kr/wanted/K2</wantedInfoUrl></wanted>
</wantedRoot>"""
DETAIL_XML = """<?xml version="1.0" encoding="UTF-8"?>
<wantedDtl><corpInfo><corpNm>가나증권</corpNm></corpInfo><wantedInfo><jobsNm>투자은행 업무</jobsNm>
<jobCont>기업공개(IPO) 실사 지원, 밸류에이션 모델 작성, 공모 구조 검토 보조 업무를 담당합니다.
지원 자격: 학사 이상, 재무·회계 지식 보유자 우대. 전형: 서류 → 인적성 → 면접.</jobCont>
<receiptCloseDt>2026-12-31</receiptCloseDt></wantedInfo></wantedDtl>"""


def make_transport(robots="User-agent: *\nAllow: /\n", list_html=LIST_HTML, calls=None):
    def handler(req: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(str(req.url))
        path = req.url.path
        if path == "/robots.txt":
            return httpx.Response(200, text=robots) if robots is not None else httpx.Response(404)
        if req.url.host == "www.work24.go.kr" and "210L01" in path:
            assert req.url.params["authKey"] == "test-key"
            return httpx.Response(200, content=WORK24_XML.encode(), headers={"content-type": "text/xml"})
        if req.url.host == "www.work24.go.kr" and "210D01" in path:
            return httpx.Response(200, content=DETAIL_XML.encode(), headers={"content-type": "text/xml"})
        if path == "/recruit/list":
            return httpx.Response(200, text=list_html, headers={"content-type": "text/html; charset=utf-8"})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def test_links_from_list_page_skip_menus():
    got = collect.links_from_html(LIST_HTML, "https://recruit.example.com/recruit/list")
    assert [t for _, t in got] == ["2026년 하반기 신입사원 공개채용 (IB·리서치)", "리서치센터 RA 체험형 인턴 모집"]
    assert got[0][0] == "https://recruit.example.com/recruit/view?id=11"


def test_run_pages_and_work24_once(db):
    collect.add_page(db, "가나증권", "https://recruit.example.com/recruit/list")
    collect.set_api(db, "test-key", "증권, 투자증권")
    msg = collect.run(db, transport=make_transport(), render=None)
    rows = {r["url"]: r for r in db.execute("SELECT * FROM found_postings")}
    assert "https://recruit.example.com/recruit/view?id=12" in rows
    assert rows["https://www.work24.go.kr/wanted/K1"]["company"] == "가나증권"
    assert rows["https://www.work24.go.kr/wanted/K1"]["meta"] == "서울 영등포구 · 신입"
    # 두 낱말에서 같은 공고가 와도 한 번만. 공고 페이지 2 + 고용24 2
    assert len(rows) == 4 and "새 공고 3개" in msg       # 마감 지난 K2 는 안 셈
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


def test_work24_error_message(db):
    collect.set_api(db, "test-key", "증권")

    def handler(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, content="<wantedRoot><messageCd>006</messageCd><message>인증키가 유효하지 않습니다</message></wantedRoot>".encode())

    collect.run(db, transport=httpx.MockTransport(handler), render=None)
    assert "인증키가 유효하지 않습니다" in get_setting(db, collect.LAST)["errors"][0]


def test_save_work24_uses_detail_and_hide(db):
    collect.set_api(db, "test-key", "증권")
    t = make_transport()
    collect.run(db, transport=t, render=None)
    k1 = db.execute("SELECT id FROM found_postings WHERE ext_id='K1'").fetchone()["id"]
    pid, _ = collect.save(db, k1, transport=t)
    p = db.execute("SELECT * FROM postings WHERE id=?", (pid,)).fetchone()
    assert p["company"] == "가나증권" and "밸류에이션 모델" in p["body_text"]
    assert p["canonical_url"] == "https://www.work24.go.kr/wanted/K1"
    assert all(i["id"] != k1 for i in collect.view(db)["items"])
    k2 = db.execute("SELECT id FROM found_postings WHERE ext_id='K2'").fetchone()["id"]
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
    assert "인증키 있음" in r.text and "test-key" not in r.text      # 인증키는 화면에 다시 안 보인다
    r = client.post("/postings/found/pages/remove", data={"url": "https://recruit.example.com/recruit/list"},
                    follow_redirects=True)
    assert "채용 페이지를 뺐어요" in r.text
