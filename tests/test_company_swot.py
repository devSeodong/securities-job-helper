"""회사 분석(SWOT): 뉴스·DART 읽기, AI 1번, 마크다운, 고치기·기록·되돌리기. 진짜 인터넷·AI 는 안 부른다."""

import io
import json
import zipfile

import httpx

from app.services.company import sources, swot
from app.services.llm import client as llm_client
from app.services.llm.providers import Reply

RSS = """<?xml version="1.0"?><rss><channel>
<item><title>가나증권, IB 부문 최대 실적 - 가나일보</title><link>https://news.example/1</link><pubDate>Mon, 30 Nov 2026 09:00:00 GMT</pubDate><source>가나일보</source></item>
<item><title>가나증권, IB 부문 최대 실적 - 다라경제</title><link>https://news.example/2</link><pubDate>Sun, 29 Nov 2026 09:00:00 GMT</pubDate><source>다라경제</source></item>
<item><title>증권업계 금리 부담 커져 - 마바신문</title><link>https://news.example/3</link><pubDate>Fri, 20 Nov 2026 09:00:00 GMT</pubDate><source>마바신문</source></item>
</channel></rss>"""


def _corp_zip():
    xml = ("<result><list><corp_code>00000001</corp_code><corp_name>가나증권</corp_name><stock_code>000001</stock_code></list>"
           "<list><corp_code>00000002</corp_code><corp_name>가나증권서비스</corp_name><stock_code> </stock_code></list></result>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("CORPCODE.xml", xml)
    return buf.getvalue()


def fake_get(url, params=None, timeout=15):
    req = httpx.Request("GET", url)
    if "news.google.com" in url:
        return httpx.Response(200, content=RSS.encode(), request=req)
    if url.endswith("corpCode.xml"):
        return httpx.Response(200, content=_corp_zip(), request=req)
    if url.endswith("list.json"):
        assert params["corp_code"] == "00000001"
        return httpx.Response(200, json={"status": "000", "list": [{"rcept_dt": "20261115", "report_nm": "주요사항보고서(유상증자결정)", "rcept_no": "2026111500001"}]}, request=req)
    if url.endswith("fnlttSinglAcnt.json"):
        return httpx.Response(200, json={"status": "000", "list": [
            {"fs_div": "CFS", "account_nm": "영업이익", "thstrm_amount": "1,000", "frmtrm_amount": "800", "bfefrmtrm_amount": "700"},
            {"fs_div": "OFS", "account_nm": "영업이익", "thstrm_amount": "900", "frmtrm_amount": "1", "bfefrmtrm_amount": "1"}]}, request=req)
    raise AssertionError(url)


class FakeSwotLLM:
    name, model = "claude", "fake"

    def __init__(self):
        self.prompts = []

    def available(self):
        return True, ""

    def run(self, prompt):
        self.prompts.append(prompt)
        item = lambda p, s: {"point": p, "detail": p + " 설명", "src": s}
        return Reply(text=json.dumps({
            "one_line": "IB 강한 중형 증권사", "S": [item("IB 최대 실적", ["N1"])], "W": [item("자본 부담", ["D1"])],
            "O": [item("영업이익 증가", ["F"])], "T": [item("금리 부담", ["N2", "일반"])],
            "for_essay": [item("IB 확대", ["N1"])], "check": ["리테일 전략"]}, ensure_ascii=False))


def test_norm_same_company():
    assert sources.norm("(주)가나증권") == sources.norm("가나 증권 주식회사") == sources.norm("㈜가나증권")


def test_refresh_reads_sources_and_renders(db, paths, monkeypatch):
    from app.db.settings import set_setting
    monkeypatch.setattr(sources, "_get", fake_get)
    set_setting(db, sources.DART_KEY, "k" * 40)
    db.execute("INSERT INTO postings(company, title, role) VALUES ('(주)가나증권', '2027 신입', 'IB')")
    db.commit()
    llm = FakeSwotLLM()
    sid = swot.get_or_create(db, "가나증권")
    assert swot.get_or_create(db, "가나 증권") == sid             # 같은 회사는 하나
    msg = swot.refresh(db, paths.data_dir, sid, llm)
    assert "뉴스 2건" in msg and "공시 1건" in msg               # 같은 제목 기사는 하나로
    p = llm.prompts[0]
    assert "N1. 2026-11-30 가나증권, IB 부문 최대 실적 (가나일보)" in p
    assert "D1. 2026-11-15 공시: 주요사항보고서(유상증자결정)" in p and "영업이익: 1000 / 800 / 700" in p   # 연결재무제표
    assert "2027 신입 · IB" in p
    sw = swot.get(db, sid)
    assert "# 가나증권 SWOT" in sw["md"] and "**IB 최대 실적**" in sw["md"] and "[N1](https://news.example/1)" in sw["md"]
    assert "rcpNo=2026111500001" in sw["md"] and "재무" in sw["md"] and "## 더 확인할 것" in sw["md"]
    assert swot.chips(sw)["kinds"][0] == ("S", "강점", ["IB 최대 실적"])
    # 고치면 앞 글은 기록에, 최신화하면 고친 글도 기록에
    assert swot.save_md(db, sid, sw["md"] + "\n- 내가 더한 줄")
    assert not swot.save_md(db, sid, swot.get(db, sid)["md"])
    swot.refresh(db, paths.data_dir, sid, llm)
    h = swot.history(db, sid)
    assert [x["kind"] for x in h] == ["edit", "ai"]
    swot.restore(db, sid, h[0]["id"])
    assert "내가 더한 줄" in swot.get(db, sid)["md"]


def test_missing_dart_key_and_offline_news(db, paths, monkeypatch):
    def offline(url, params=None, timeout=15):
        raise sources.SourceError("news.google.com 를 읽지 못했어요")
    monkeypatch.setattr(sources, "_get", offline)
    sid = swot.get_or_create(db, "다라전자")
    swot.refresh(db, paths.data_dir, sid, FakeSwotLLM())
    md = swot.get(db, sid)["md"]
    assert "## 못 읽은 자료" in md and "DART 인증키가 없어서" in md


def test_pages(client, monkeypatch):
    monkeypatch.setattr(sources, "_get", fake_get)
    monkeypatch.setattr(llm_client, "pick_provider", lambda conn, purpose: FakeSwotLLM())
    r = client.post("/companies/open", data={"company": "가나증권", "refresh": "1"}, follow_redirects=True)
    assert "가나증권 분석" in r.text and "IB 최대 실적" in r.text and "DART 공시 ↗" in r.text
    assert "dart.fss.or.kr" in r.text
    r = client.get("/companies")
    assert "가나증권" in r.text and "IB 최대 실적" in r.text
    r = client.get("/companies/1?edit=1")
    assert "data-mdedit" in r.text and "SWOT 틀" in r.text
    r = client.post("/companies/1/md", data={"md": "# 가나증권 SWOT\n## S 강점\n- 직접 씀"}, follow_redirects=True)
    assert "직접 씀" in r.text and "이전 버전 1개" in r.text
    r = client.post("/companies/dart-key", data={"key": "abc", "back": "/companies/1"}, follow_redirects=True)
    assert "DART 인증키를 저장했어요" in r.text


def test_merge_and_split(db, paths):
    db.execute("INSERT INTO postings(company, title) VALUES ('NH투자증권', '신입'), ('엔에이치투자증권', '인턴')")
    db.commit()
    a = swot.get_or_create(db, "NH투자증권")
    b = swot.get_or_create(db, "엔에이치투자증권")
    swot.save_md(db, b, "# 엔에이치 분석")
    assert len(swot.all_companies(db)) == 2
    swot.merge(db, a, "엔에이치투자증권")
    assert len(swot.all_companies(db)) == 1 and len(swot.all_companies(db)[0]["postings"]) == 2
    assert swot.get_or_create(db, "엔에이치 투자증권") == a          # 다음에 나와도 여기로
    assert any("엔에이치 분석" in r[0] for r in db.execute("SELECT md FROM company_swot_history WHERE swot_id = ?", (a,)))
    assert [m["name"] for m in swot.names_of(db, a)] == ["엔에이치투자증권"]
    swot.split(db, swot.names_of(db, a)[0]["norm"])
    assert len(swot.all_companies(db)) == 2


class WebSwotLLM(FakeSwotLLM):
    """웹 검색을 켠 가짜 공급자: 웹에서 읽은 글을 W번호로 돌려준다."""
    name, model = "gpt", "fake"

    def run(self, prompt):
        self.prompts.append(prompt)
        item = lambda p, s: {"point": p, "detail": p + " 설명", "src": s}
        return Reply(text=json.dumps({
            "one_line": "IB 강한 중형 증권사", "S": [item("해외 IB 확대", ["W1"])], "W": [item("자본 부담", ["D1"])],
            "O": [item("영업이익 증가", ["F", "W2"])], "T": [item("금리 부담", ["N2"])], "for_essay": [], "check": [],
            "web": [{"n": "W1", "title": "가나증권 IR 자료", "url": "https://ir.example/1", "date": "2026-11-20"},
                    {"n": "W2", "title": "리포트 [요약]", "url": "https://report.example/2"},
                    {"n": "W3", "title": "주소 없는 글", "url": "javascript:alert(1)"}]}, ensure_ascii=False))


def test_deep_web_search(db, paths, monkeypatch):
    """「심층 웹 서치」: 앱이 읽은 자료에 더해 AI 가 웹을 직접 찾아 읽고, 읽은 글을 W번호 링크로 남긴다."""
    monkeypatch.setattr(sources, "_get", fake_get)
    sid = swot.get_or_create(db, "가나증권")
    llm = WebSwotLLM()
    msg = swot.deep(db, paths.data_dir, sid, llm)
    assert "심층 웹 서치" in msg and "웹 자료 2건" in msg
    assert "심층 웹 서치" in llm.prompts[0] and '"web"' in llm.prompts[0] and "N1." in llm.prompts[0]
    md = swot.get(db, sid)["md"]
    assert "[W1](https://ir.example/1)" in md and "[W2](https://report.example/2)" in md
    assert "## 웹에서 읽은 자료" in md and "javascript:" not in md and "W3" not in md
    assert "*심층 웹 서치" in md and "웹 자료 2건" in md
    # 같은 회사의 보통 「최신화」는 다른 캐시(웹 지시 없음)
    plain = FakeSwotLLM()
    swot.refresh(db, paths.data_dir, sid, plain)
    assert "심층 웹 서치" not in plain.prompts[0] and "## 웹에서 읽은 자료" not in swot.get(db, sid)["md"]


def test_web_provider_order_and_commands(db, monkeypatch):
    """웹 서치 공급자는 ChatGPT → Gemini → Claude 순서, 웹 도구는 이때만 켠다."""
    from app.services.llm import providers as P

    class Off:
        web = False

        def __init__(self, model=""):
            self.model, self._model_flag = model or "default", model

        def available(self):
            return False, "없음"

    class On(Off):
        def available(self):
            return True, None
    monkeypatch.setattr(llm_client, "PROVIDERS", {"gpt": Off, "gemini": On, "claude": On})
    p = llm_client.real_web_provider(db)
    assert isinstance(p, On) and p.web and On.web is False

    monkeypatch.setattr(P, "which", lambda name: "/bin/" + name)
    c = P.CodexCli()
    assert 'web_search="live"' not in c._cmd()
    c.web = True
    assert c._cmd()[-3:] == ["-c", 'web_search="live"', "-"]
    seen = {}

    def fake_run(cmd, prompt, timeout=None):
        seen["cmd"], seen["timeout"] = cmd, timeout
        import subprocess
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"result": "{}", "usage": {}}), "")
    monkeypatch.setattr(P, "_run_cli", fake_run)
    cl = P.ClaudeCli()
    cl.run("x")
    assert seen["cmd"][seen["cmd"].index("--tools") + 1] == "" and seen["timeout"] is None
    cl.web = True
    cl.run("x")
    assert seen["cmd"][seen["cmd"].index("--tools") + 1] == "WebSearch,WebFetch" and "--allowedTools" in seen["cmd"]
    assert seen["timeout"] == P.WEB_TIMEOUT


def test_deep_page_button(client, monkeypatch):
    monkeypatch.setattr(sources, "_get", fake_get)
    client.app.state.llm_provider = WebSwotLLM()
    client.post("/companies/open", data={"company": "가나증권"})
    assert "심층 웹 서치" in client.get("/companies/1").text
    r = client.post("/companies/1/deep", follow_redirects=True)
    assert "W1" in r.text and "웹에서 읽은 자료" in r.text


class RecentLLM(FakeSwotLLM):
    name, model = "gpt", "fake"

    def run(self, prompt):
        from datetime import date, timedelta
        self.prompts.append(prompt)
        d = lambda n: (date.today() - timedelta(days=n)).isoformat()
        return Reply(text=json.dumps({"summary": "IB 실적 기대와 야근 이야기", "words": ["IB 실적", "야근"], "items": [
            {"kind": "기사", "source": "가나일보", "date": d(3), "say": "3분기 IB 수수료가 늘었어요.", "tone": "좋음", "url": "https://news.example/a"},
            {"kind": "커뮤니티", "source": "블라인드", "date": d(10), "say": "야근이 많다는 반응이 많아요.", "tone": "나쁨", "url": "https://talk.example/b"},
            {"kind": "기사", "source": "옛날일보", "date": d(90), "say": "오래된 기사", "url": "https://news.example/old"},
            {"kind": "기사", "source": "주소없음", "date": d(1), "say": "주소 없는 글", "url": ""},
            {"kind": "이상한", "source": "다라", "date": d(20), "say": "분류를 모르는 글", "tone": "??", "url": "https://x.example/c"}]},
            ensure_ascii=False))


def test_recent_30_days(client, monkeypatch):
    """「최근 30일 소식」: 웹 검색 AI 가 찾은 기사·커뮤니티 반응을 최근 것부터 말풍선으로. 오래된 글·주소 없는 글은 버린다."""
    from app.services.company import recent
    monkeypatch.setattr(sources, "_get", fake_get)
    llm = RecentLLM()
    client.app.state.llm_provider = llm
    client.post("/companies/open", data={"company": "가나증권"})
    page = client.get("/companies/1").text
    assert "최근 30일 소식" in page and "찾아 보기" in page
    r = client.post("/companies/1/recent", follow_redirects=True)
    assert "최근 30일" in llm.prompts[0] and "블라인드" in llm.prompts[0] and "개인 이름" in llm.prompts[0]
    sw = swot.get(client.app.state.db, 1)
    items = recent.view(sw)["items"]
    assert [x["source"] for x in items] == ["가나일보", "블라인드", "다라"]          # 최근 것부터, 오래된·주소 없는 글 빠짐
    assert items[2]["kind"] == "기사" and items[2]["tone"] == "보통"
    assert "chat__bubble--up" in r.text and "chat__bubble--down" in r.text and "야근이 많다는 반응" in r.text
    assert "다시 찾기" in r.text and "IB 실적" in r.text
    assert sw["md"] == ""                                                       # SWOT 글과 따로
