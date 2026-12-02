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
