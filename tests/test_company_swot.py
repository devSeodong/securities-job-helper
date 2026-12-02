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
    assert "가나증권 SWOT" in r.text and "IB 최대 실적" in r.text and "DART 공시 ↗" in r.text
    assert "dart.fss.or.kr" in r.text
    r = client.get("/companies")
    assert "가나증권" in r.text and "IB 최대 실적" in r.text
    r = client.get("/companies/1?tab=swot&edit=1")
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
    assert "심층 웹 서치" in client.get("/companies/1?tab=swot").text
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
            {"kind": "공시", "source": "DART", "date": d(12), "say": "자사주 매입을 공시했어요.", "tone": "좋음", "url": "https://dart.example/d"},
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
    page = client.get("/companies/1?tab=swot").text
    assert "최근 30일 소식" in page and "찾아 보기" in page
    r = client.post("/companies/1/recent", follow_redirects=True)
    assert "최근 30일" in llm.prompts[0] and "블라인드" in llm.prompts[0] and "개인 이름" in llm.prompts[0]
    sw = swot.get(client.app.state.db, 1)
    items = recent.view(sw)["items"]
    assert [x["source"] for x in items] == ["가나일보", "블라인드", "DART", "다라"]          # 최근 것부터, 오래된·주소 없는 글 빠짐
    assert items[3]["kind"] == "기사" and items[3]["tone"] == "보통"
    assert "chat__bubble--up" in r.text and "chat__bubble--down" in r.text and "야근이 많다는 반응" in r.text
    assert r.text.count("chat__row--me") == 1                                   # 회사가 낸 공시만 오른쪽(카톡처럼)
    assert r.text.index('class="swside"') < r.text.index('id="recent"')        # 오른쪽 칸에
    # 누른 탭에 머문다: 기업 분석 탭(기본)에서 누르면 기업 분석, SWOT 탭에서 누르면 SWOT
    assert client.post("/companies/1/recent", follow_redirects=False).headers["location"] == "/companies/1?tab=report#recent"
    assert client.post("/companies/1/recent", data={"tab": "swot"}, follow_redirects=False).headers["location"] == "/companies/1?tab=swot#recent"
    assert 'name="tab" value="report"' in client.get("/companies/1").text
    assert "m.stock.naver.com" not in client.get("/companies/1").text            # PC 주소로
    assert "다시 찾기" in r.text and "IB 실적" in r.text
    assert sw["md"] == ""                                                       # SWOT 글과 따로


class ReportLLM(FakeSwotLLM):
    def run(self, prompt):
        self.prompts.append(prompt)
        item = lambda p, s: {"point": p, "detail": p + " 설명", "src": s}
        return Reply(text=json.dumps({
            "one_line": "IB에 강한 중형 증권사",
            "business": [{"name": "IB", "detail": "인수·주선 수수료", "share": "영업수익 40%", "src": ["B1"]}, {"name": "리테일", "detail": "위탁매매"}],
            "peers": ["다라증권", "마바증권"],
            "position": [item("중형사 상위", ["일반"])], "results": [item("영업이익 증가", ["K"])],
            "drivers": [item("DCM 확대", ["B1"])], "risks": [item("PF 충당금", ["N3"])], "deals": [item("회사채 대표 주관", ["B1", "D1"])],
            "finance_view": [item("IB 비중 큼", ["K"])],
            "interview": [{"q": "우리 회사 IB 강점은?", "point": "DCM 주관 실적"}], "check": ["리그테이블 순위"]}, ensure_ascii=False))


B = 10 ** 8   # 억


def _row(sj, nm, now, prev=None, prev2=None, add=None, aid=""):
    r = {"sj_div": sj, "account_nm": nm, "account_id": aid, "thstrm_amount": str(now), "ord": "1"}
    if prev is not None:
        r["frmtrm_amount"] = str(prev)
    if prev2 is not None:
        r["bfefrmtrm_amount"] = str(prev2)
    if add is not None:
        r["thstrm_add_amount"] = str(add)
    return r


def _annual(y):
    """연도 y 사업보고서: 매출 = 1000억 × (y-2018), 영업이익은 그 10%."""
    sales = lambda yy: 1000 * B * (yy - 2018)
    return [_row("IS", "영업수익", sales(y), sales(y - 1), sales(y - 2)),
            _row("IS", "영업이익", sales(y) // 10, sales(y - 1) // 10, sales(y - 2) // 10),
            _row("IS", "당기순이익", sales(y) // 20, sales(y - 1) // 20, sales(y - 2) // 20),
            _row("IS", "수수료수익", 300 * B), _row("IS", "이자수익", 200 * B), _row("IS", "금융상품평가및처분이익", 100 * B),
            _row("BS", "자산총계", 50000 * B, 45000 * B, 40000 * B), _row("BS", "부채총계", 40000 * B, 36000 * B, 32000 * B),
            _row("BS", "자본총계", 10000 * B, 9000 * B, 8000 * B),
            _row("CF", "영업활동현금흐름", 800 * B, 700 * B, 600 * B)]


def _quarter(y, rp):
    """분기 매출 = 100억 × 분기 번호, 손익은 3개월(thstrm) + 누적(add)."""
    qn = {"11013": 1, "11012": 2, "11014": 3}[rp]
    cum = sum(100 * B * k for k in range(1, qn + 1))
    return [_row("IS", "영업수익", 100 * B * qn, add=cum), _row("IS", "영업이익", 10 * B * qn, add=cum // 10),
            _row("BS", "자산총계", 50000 * B), _row("BS", "부채총계", 40000 * B), _row("BS", "자본총계", 10000 * B),
            _row("CF", "영업활동현금흐름", 50 * B * qn)]


def fake_fin(url, params=None, timeout=15):
    req = httpx.Request("GET", url)
    ok = lambda rows: httpx.Response(200, json={"status": "000", "list": rows}, request=req)
    none = httpx.Response(200, json={"status": "013", "message": "조회된 데이타가 없습니다."}, request=req)
    if url.endswith("fnlttSinglAcntAll.json"):
        y, rp = int(params["bsns_year"]), params["reprt_code"]
        if params["fs_div"] != "CFS":
            return none
        if rp == "11011":
            if y == 2025:
                return ok(_annual(2025))
            if y == 2022:
                return ok(_annual(2022))
            if y == 2024:   # 분기 계산용 2024 연간(매출 4,000억 = 1~3분기 600억 + 4분기 3,400억)
                return ok([_row("IS", "영업수익", 4000 * B), _row("IS", "영업이익", 400 * B), _row("CF", "영업활동현금흐름", 1000 * B)])
            return none
        if y in (2024, 2025, 2026):
            return ok(_quarter(y, rp))
        return none
    if url.endswith("empSttus.json"):
        y = int(params["bsns_year"])
        return ok([{"fo_bbm": "전사", "sexdstn": "남", "sm": "600", "avrg_cnwk_sdytrn": "12.5", "fyer_salary_totamt": str(600 * 100_000_000 // 1)},
                   {"fo_bbm": "전사", "sexdstn": "여", "sm": "400", "avrg_cnwk_sdytrn": "10", "fyer_salary_totamt": str(400 * 80_000_000)}]
                  if y == 2025 else [{"fo_bbm": "합계", "sexdstn": "", "sm": "900", "avrg_cnwk_sdytrn": "11", "jan_salary_am": "90,000,000"}])
    if url.endswith("hyslrSttus.json"):
        return ok([{"nm": "가나금융지주", "relate": "최대주주", "trmend_posesn_stock_qota_rt": "40.5"},
                   {"nm": "홍길동", "relate": "특수관계인", "trmend_posesn_stock_qota_rt": "1.2"},
                   {"nm": "가나장학재단", "relate": "특수관계인", "trmend_posesn_stock_qota_rt": "0.8"},
                   {"nm": "계", "relate": "", "trmend_posesn_stock_qota_rt": "42.5"}])
    if url.endswith("alotMatter.json"):
        return ok([{"se": "주당 현금배당금(원)", "stock_knd": "보통주", "thstrm": "500", "frmtrm": "400", "lwfr": "300"},
                   {"se": "(연결)현금배당성향(%)", "thstrm": "30.1", "frmtrm": "28", "lwfr": "25"}])
    if url.endswith("fnlttMultiAcnt.json"):
        assert params["corp_code"] == "00000003"
        return ok([{"corp_code": "00000003", "fs_div": "CFS", "account_nm": "영업수익", "thstrm_amount": str(5000 * B)},
                   {"corp_code": "00000003", "fs_div": "CFS", "account_nm": "영업이익", "thstrm_amount": str(250 * B)},
                   {"corp_code": "00000003", "fs_div": "CFS", "account_nm": "당기순이익", "thstrm_amount": str(200 * B)},
                   {"corp_code": "00000003", "fs_div": "CFS", "account_nm": "자본총계", "thstrm_amount": str(4000 * B)}])
    if "getStockPriceInfo" in url:
        items = [{"basDt": "20261127", "srtnCd": "000001", "clpr": "10,000", "mrktTotAmt": str(7000 * B)},
                 {"basDt": "20261130", "srtnCd": "000001", "clpr": "10500", "mrktTotAmt": str(7350 * B)},
                 {"basDt": "20261130", "srtnCd": "0000019", "clpr": "1", "mrktTotAmt": "1"}]
        return httpx.Response(200, json={"response": {"body": {"items": {"item": items}}}}, request=req)
    if url.endswith("corpCode.xml"):
        xml = ("<result><list><corp_code>00000001</corp_code><corp_name>가나증권</corp_name><stock_code>000001</stock_code></list>"
               "<list><corp_code>00000003</corp_code><corp_name>다라증권</corp_name><stock_code>000003</stock_code></list></result>")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("CORPCODE.xml", xml)
        return httpx.Response(200, content=buf.getvalue(), request=req)
    return fake_get(url, params, timeout)


def test_fin_collect(db, paths, monkeypatch):
    """DART 연간 6년·분기(4분기 = 연간 − 3분기 누적)·금융사 수익 구성·직원·주주·배당·주가를 받아 앱이 계산한다."""
    from datetime import date as real_date

    from app.db.settings import set_setting
    from app.services.company import fin

    class D(real_date):
        @classmethod
        def today(cls):
            return real_date(2026, 12, 2)
    monkeypatch.setattr(fin, "date", D)
    monkeypatch.setattr(sources, "_get", fake_fin)
    monkeypatch.setattr(fin, "_get", fake_fin)
    set_setting(db, sources.DART_KEY, "k")
    set_setting(db, fin.PRICE_KEY, "p")
    f = fin.collect(db, paths.data_dir, "가나증권")
    assert [a["p"] for a in f["annual"]] == ["2020", "2021", "2022", "2023", "2024", "2025"]
    assert f["annual"][-1]["sales"] == 7000 * B and f["annual"][0]["sales"] == 2000 * B
    q = {x["p"]: x for x in f["quarterly"]}
    assert q["2024.1Q"]["sales"] == 100 * B and q["2024.3Q"]["sales"] == 300 * B
    assert q["2024.4Q"]["sales"] == 3400 * B and q["2024.4Q"]["ocf"] == 1000 * B - 150 * B
    assert "2026.4Q" not in q and q["2026.3Q"]["equity"] == 10000 * B
    assert [m["name"] for m in f["mix"]] == ["수수료수익", "이자수익", "금융상품평가및처분이익"]
    emp = {e["p"]: e for e in f["employees"]}
    assert emp["2025"] == {"p": "2025", "head": 1000, "pay": 92_000_000, "tenure": 11.5}
    assert emp["2024"]["head"] == 900 and emp["2024"]["pay"] == 90_000_000
    assert [h["name"] for h in f["holders"]] == ["가나금융지주", "가나장학재단", "특수관계인 등"]   # 개인 이름은 묶는다
    assert f["dividends"][-1] == {"p": "2025", "dps": 500, "payout": 30.1}
    assert f["prices"] == [["2026-11-27", 10000, 7000 * B], ["2026-11-30", 10500, 7350 * B]]
    s = fin.summary(f)
    assert s["sales_chg"] == 16.7 and s["margin"] == 10.0 and s["roe"] == 3.5 and s["debt"] == 400.0
    assert s["per"] == 21.0 and s["pbr"] == 0.7 and s["head"] == 1000
    fin.add_peers(db, paths.data_dir, f, ["다라증권", "가나증권", "없는회사"])
    assert [p["name"] for p in f["peers"]] == ["가나증권", "다라증권"] and f["peers"][0]["me"]
    lines = "\n".join(fin.lines(f))
    assert "영업수익 구성: 수수료수익 50%" in lines and "직원 1,000명" in lines and "PER 21.0배" in lines
    assert fin.money(12 * 10 ** 11) == "1.2조" and fin.money(3456 * B) == "3,456억" and fin.money(None) == "-"
    # 키가 없으면 숫자는 빼고 까닭만
    set_setting(db, sources.DART_KEY, "")
    assert "DART 인증키가 없어서" in fin.collect(db, paths.data_dir, "가나증권")["notes"][0]


class ReportLLM(FakeSwotLLM):
    def run(self, prompt):
        self.prompts.append(prompt)
        item = lambda p, s: {"point": p, "detail": p + " 설명", "src": s}
        return Reply(text=json.dumps({
            "one_line": "IB에 강한 중형 증권사",
            "business": [{"name": "IB", "detail": "인수·주선 수수료", "share": "영업수익 40%", "src": ["B1"]}, {"name": "리테일", "detail": "위탁매매"}],
            "peers": ["다라증권", "마바증권"],
            "position": [item("중형사 상위", ["일반"])], "results": [item("영업이익 증가", ["K"])],
            "drivers": [item("DCM 확대", ["B1"])], "risks": [item("PF 충당금", ["N3"])], "deals": [item("회사채 대표 주관", ["B1", "D1"])],
            "finance_view": [item("IB 비중 큼", ["K"])],
            "interview": [{"q": "우리 회사 IB 강점은?", "point": "DCM 주관 실적"}], "check": ["리그테이블 순위"],
            "news_sum": [{"src": "N1", "say": "IB 수수료가 실적을 끌었어요"}]}, ensure_ascii=False))


def test_company_report_tab(client, monkeypatch):
    """「기업 분석」이 회사 화면 첫 탭: 큰 숫자·차트 자리·최근 기사(최신 먼저, 한 줄 요약)·AI 키워드·자세히 보기·PDF. SWOT 과 따로."""
    from app.db.settings import set_setting
    from app.services.company import fin, report
    urls = []

    def get(url, params=None, timeout=15):
        urls.append(url)
        return fake_fin(url, params, timeout)
    monkeypatch.setattr(sources, "_get", get)
    monkeypatch.setattr(fin, "_get", get)
    set_setting(client.app.state.db, sources.DART_KEY, "k")
    client.app.state.db.commit()
    llm = ReportLLM()
    client.app.state.llm_provider = llm
    client.post("/companies/open", data={"company": "가나증권"})
    page = client.get("/companies/1").text
    assert "기업 분석 만들기" in page and "딜사이트 ↗" in page and "dealsite.co.kr/search?LIKE=" in page and "더벨 ↗" in page
    assert page.index(">기업 분석</a>") < page.index(">SWOT</a>")                 # 기업 분석이 앞
    assert "주가 키" in page
    r = client.post("/companies/1/report", follow_redirects=True)
    assert any("site%3Athebell.co.kr" in u for u in urls)
    p = llm.prompts[0]
    assert "finance_view" in p and "목표 주가는 내지 마요" in p and "B1." in p and "K. 앱이 DART" in p and "news_sum" in p
    for s_ in ('data-chart="perf"', 'data-chart="bs"', 'data-chart="mix"', 'data-chart="people"', 'data-chart="holders"',
               'data-chart="div"', 'data-chart="peer-roe"', 'id="rdata"', "rchart.js", "연간", "분기", "5년",
               "IB에 강한 중형 증권사", "7,000억", "DCM 확대", "우리 회사 IB 강점은?", "IB 수수료가 실적을 끌었어요", "자세히 보기", "PDF로 저장"):
        assert s_ in r.text, s_
    news = r.text[r.text.index('class="rnews__list"'):]
    assert news.index("가나증권, IB 부문 최대 실적") < news.index("증권업계 금리 부담")      # 최신 먼저
    full = client.get("/companies/1?tab=report&full=1").text
    for s_ in ("사업 구조", "금융업 관점", "업계 위치·경쟁", "최근 딜·자본시장 소식", "면접에서 나올 질문", "다라증권 · 마바증권", "숫자로 보기"):
        assert s_ in full, s_
    pr = client.get("/companies/1?print=1").text
    assert "data-print" in pr and "숫자로 보기" in pr
    sw = swot.get(client.app.state.db, 1)
    assert sw["md"] == "" and sw["report_md"].startswith("# 가나증권 기업 분석")   # SWOT 글과 따로
    assert "SWOT 분석 전" in client.get("/companies/1?tab=swot").text
    assert "7,000억" in client.get("/companies").text                             # 회사 목록에 숫자
    # 고치기·기록·되돌리기도 기업 분석 쪽만
    r = client.post("/companies/1/report/md", data={"md": "# 가나증권 기업 분석\n- 직접 씀"}, follow_redirects=True)
    assert "직접 씀" in r.text and "이전 버전 1개" in r.text
    assert "이전 버전" not in client.get("/companies/1?tab=swot").text
    hid = swot.history(client.app.state.db, 1, "report")[0]["id"]
    r = client.post(f"/companies/1/restore/{hid}", follow_redirects=True)
    assert "회사채 대표 주관" in r.text
    assert report.view_sources(swot.get(client.app.state.db, 1))["deals"]
    # 금융사가 아니면 금융업 관점을 묻지 않는다
    client.post("/companies/open", data={"company": "다라전자"})
    client.post("/companies/2/report")
    assert "finance_view" not in llm.prompts[-1]


def test_essay_report_toggle(client, monkeypatch):
    """자소서 화면 「기업 분석 참고」: 지원 동기 문항은 처음부터 켜지고, 켜면 초안 프롬프트에 기업 분석(R)이 들어간다."""
    from app.db.settings import set_setting
    from app.services.company import fin, report
    monkeypatch.setattr(sources, "_get", fake_fin)
    monkeypatch.setattr(fin, "_get", fake_fin)
    db = client.app.state.db
    set_setting(db, sources.DART_KEY, "k")
    db.execute("INSERT INTO postings(company, title) VALUES ('가나증권', '신입')")
    db.execute("INSERT INTO essay_questions(posting_id, no, text) VALUES (1, 1, '지원 동기를 적어 주세요'), (1, 2, '팀워크 경험')")
    db.commit()
    client.app.state.llm_provider = ReportLLM()
    client.post("/companies/open", data={"company": "가나증권", "report": "1"})
    q1 = dict(db.execute("SELECT * FROM essay_questions WHERE id = 1").fetchone())
    q2 = dict(db.execute("SELECT * FROM essay_questions WHERE id = 2").fetchone())
    lines = "\n".join(report.essay_lines(db, "가나증권", q1))
    assert "기업 분석 (R" in lines and "7,000억" in lines and "DCM 확대" in lines
    assert report.essay_lines(db, "가나증권", q2) == []
    page = client.get("/postings/1/essays/1").text
    assert "기업 분석 참고" in page and "가나증권 한눈에" in page and "영업이익률" in page
    client.post("/postings/1/essays/2/report", data={"on": "1"})
    q2 = dict(db.execute("SELECT * FROM essay_questions WHERE id = 2").fetchone())
    assert report.essay_lines(db, "가나증권", q2)
    from app.services.postings import draft
    assert any("기업 분석 (R" in x for x in draft._swot(db, db.execute("SELECT * FROM postings WHERE id = 1").fetchone(), q2))


def test_prices_v2_then_old_and_key_error(db, monkeypatch):
    """주가는 V2 주소를 먼저, 안 되면 옛 주소. 키 오류(XML)는 까닭과 신청할 곳을 알려 준다. Encoding 키는 풀어서 보낸다."""
    import httpx
    from app.db.settings import set_setting
    from app.services.company import fin
    from app.services.company.sources import SourceError
    set_setting(db, fin.PRICE_KEY, "ab%2Bcd")
    calls = []
    bad = '<OpenAPI_ServiceResponse><cmmMsgHeader><returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</returnAuthMsg></cmmMsgHeader></OpenAPI_ServiceResponse>'

    def get(url, params=None, timeout=15):
        calls.append((url, params["serviceKey"]))
        req = httpx.Request("GET", url)
        if "_V2" in url:
            return httpx.Response(200, text=bad, request=req)
        return httpx.Response(200, json={"response": {"header": {"resultCode": "00"}, "body": {"items": {"item": [
            {"basDt": "20261130", "srtnCd": "000001", "clpr": "10500", "mrktTotAmt": "7"}]}}}}, request=req)

    monkeypatch.setattr(fin, "_get", get)
    assert fin.prices(db, "000001") == [["2026-11-30", 10500, 7]]
    assert [u for u, _ in calls] == [fin.PRICE_API, fin.PRICE_API_OLD] and calls[0][1] == "ab+cd"

    monkeypatch.setattr(fin, "_get", lambda url, params=None, timeout=15: httpx.Response(200, text=bad, request=httpx.Request("GET", url)))
    try:
        fin.prices(db, "000001")
        raise AssertionError("키 오류가 나야 해요")
    except SourceError as e:
        assert "SERVICE_KEY_IS_NOT_REGISTERED" in str(e) and "금융위원회_주식시세정보" in str(e)


def test_open_company_choice(client, monkeypatch):
    """다른 회사 분석하기는 기업 분석·SWOT·둘 다 중에 고른다."""
    from app.routes import companies as rc
    calls = []
    monkeypatch.setattr(rc, "_start", lambda request, sid: calls.append(("swot", sid)))
    monkeypatch.setattr(rc, "_start_report", lambda request, sid: calls.append(("report", sid)))
    page = client.get("/companies").text
    assert "기업 분석 · AI 1번" in page and "SWOT · AI 1번" in page and "둘 다 · AI 2번" in page
    r = client.post("/companies/open", data={"company": "가나증권", "report": "1"}, follow_redirects=False)
    assert calls == [("report", 1)] and r.headers["location"] == "/companies/1"
    r = client.post("/companies/open", data={"company": "가나증권", "refresh": "1"}, follow_redirects=False)
    assert calls[-1] == ("swot", 1) and r.headers["location"] == "/companies/1?tab=swot"
    calls.clear()
    client.post("/companies/open", data={"company": "가나증권", "both": "1"}, follow_redirects=False)
    assert sorted(calls) == [("report", 1), ("swot", 1)]


def test_find_corp_names_and_pick(client, paths, monkeypatch):
    """공시 이름이 다른 회사: 영문 이름·괄호 안팎으로 찾고, 그래도 없으면 화면에서 골라 다음부터 그 회사로 읽는다."""
    import json as _json
    from app.db.settings import set_setting
    from app.routes import companies as rc
    rows = [{"code": "1", "name": "케이티앤지", "stock": "033780", "eng": "KT&G Corporation"},
            {"code": "2", "name": "더즌", "stock": "462860", "eng": "Dozn Co.,Ltd."},
            {"code": "3", "name": "더존비즈온", "stock": "012510", "eng": "DOUZONE BIZON"},
            {"code": "4", "name": "더존테크", "stock": "", "eng": ""}]
    assert sources.find_corp(rows, "KT&G")["code"] == "1"
    assert sources.find_corp(rows, "더즌(dozn)")["code"] == "2"
    assert sources.find_corp(rows, "더존") is None                 # 비슷한 이름으로 짐작하지 않는다
    assert [r["code"] for r in sources.candidates(rows, "더존")] == ["3", "4"]   # 상장사 먼저

    db = client.app.state.db
    set_setting(db, sources.DART_KEY, "k")
    (paths.data_dir / "dart_corp.json").write_text(_json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    calls = []
    monkeypatch.setattr(rc, "_start_report", lambda request, sid: calls.append(sid))
    client.post("/companies/open", data={"company": "더존"})
    page = client.get("/companies/1").text
    assert "DART 에서 「더존」를 찾지 못했어요" in page and "더존비즈온" in page and "더존테크" in page
    assert "케이티앤지" in client.get("/companies/1?dq=KT%26G").text
    client.post("/companies/1/dart-pick", data={"code": "3"})
    assert calls == [1] and sources.resolve(db, rows, "더존")["code"] == "3"
    assert "지금 <b>더존비즈온</b>" in client.get("/companies/1").text
    client.post("/companies/1/dart-pick", data={"code": ""})
    assert sources.resolve(db, rows, "더존") is None


def test_josa():
    """회사·칸 이름 뒤 조사는 받침에 맞춘다(삼성전자는, 현대퓨처넷은)."""
    from app.services.josa import attach
    assert [attach(w, "은") for w in ("삼성전자", "현대퓨처넷", "KT&G", "SK")] == ["삼성전자는", "현대퓨처넷은", "KT&G는", "SK는"]
    assert attach("서울", "으로") == "서울로" and attach("부산", "로") == "부산으로" and attach("한글", "을") == "한글을"


AUDIT_DOC = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<P>우리는 별첨된 주식회사 가나충전의 재무제표를 감사하였습니다. 해당 재무제표는 2024년 12월 31일 현재의 재무상태표, 동일로 종료되는 보고기간의 포괄손익계산서로 구성되어 있습니다.</P>
<TITLE ATOC="Y">재 무 상 태 표</TITLE>
<TABLE><TR><TD>제 5 기 2024년 12월 31일 현재</TD></TR><TR><TD>(단위 : 원)</TD></TR></TABLE>
<TABLE>
<TR><TH>과 목</TH><TH>주석</TH><TH colspan="2">제 5(당) 기</TH><TH colspan="2">제 4(전) 기</TH></TR>
<TR><TD>자 산 총 계</TD><TD></TD><TD></TD><TD>5,000,000,000</TD><TD></TD><TD>4,000,000,000</TD></TR>
<TR><TD>부 채 총 계</TD><TD></TD><TD></TD><TD>3,000,000,000</TD><TD></TD><TD>2,500,000,000</TD></TR>
<TR><TD>자 본 총 계</TD><TD></TD><TD></TD><TD>2,000,000,000</TD><TD></TD><TD>1,500,000,000</TD></TR>
</TABLE>
<TITLE ATOC="Y">포 괄 손 익 계 산 서</TITLE>
<TABLE><TR><TD>(단위 : 천원)</TD></TR></TABLE>
<TABLE>
<TR><TH>과 목</TH><TH>주석</TH><TH>제 5(당) 기</TH><TH>제 4(전) 기</TH></TR>
<TR><TD>Ⅰ. 매출액</TD><TD>3,24</TD><TD>8,000,000</TD><TD>6,000,000</TD></TR>
<TR><TD>Ⅲ. 영업이익(손실)</TD><TD></TD><TD>(500,000)</TD><TD>(900,000)</TD></TR>
<TR><TD>Ⅶ. 당기순이익(손실)</TD><TD></TD><TD>(700,000)</TD><TD>-</TD></TR>
</TABLE>
<TITLE ATOC="Y">현 금 흐 름 표</TITLE>
<TABLE><TR><TD>(단위 : 원)</TD></TR></TABLE>
<TABLE>
<TR><TH>과 목</TH><TH colspan="2">당기</TH><TH colspan="2">전기</TH></TR>
<TR><TD>Ⅰ. 영업활동으로 인한 현금흐름</TD><TD></TD><TD>(100,000,000)</TD><TD></TD><TD>50,000,000</TD></TR>
</TABLE>
<TITLE>주석</TITLE><P>1. 일반사항 매출액 100</P>
</BODY></DOCUMENT>"""


def test_audit_annual_from_report(monkeypatch):
    """사업보고서가 없는 비상장사는 감사보고서 원문 표에서 당기·전기를 읽는다(단위 곱하기, 주석 칸 빼기, 괄호는 음수)."""
    from app.services.company import fin

    v = fin.parse_audit(AUDIT_DOC)
    assert v["assets"] == (5_000_000_000, 4_000_000_000) and v["equity"] == (2_000_000_000, 1_500_000_000)
    assert v["sales"] == (8_000_000_000, 6_000_000_000) and v["op"] == (-500_000_000, -900_000_000)
    assert v["net"] == (-700_000_000, None) and v["ocf"] == (-100_000_000, 50_000_000)
    # 제목이 머리 표 칸 안에 있고 음수를 △ 로 쓴 보고서
    d = AUDIT_DOC.replace('<TITLE ATOC="Y">포 괄 손 익 계 산 서</TITLE>\n<TABLE><TR><TD>(단위 : 천원)',
                          '<TABLE><TR><TD>포 괄 손 익 계 산 서</TD></TR><TR><TD>(단위 : 천원)').replace("(500,000)", "△500,000")
    assert fin.parse_audit(d)["op"] == (-500_000_000, -900_000_000)

    asked = []

    def fake_dart(path, params):
        asked.append(params["pblntf_detail_ty"])
        if params["pblntf_detail_ty"] == "F002":
            return []
        return [{"report_nm": "감사보고서 (2024.12)", "rcept_no": "b", "rcept_dt": "20250401"},
                {"report_nm": "감사보고서 (2023.12)", "rcept_no": "a", "rcept_dt": "20240401"}]
    monkeypatch.setattr(fin, "_dart", fake_dart)
    monkeypatch.setattr(fin, "_audit_doc", lambda key, no: AUDIT_DOC.replace("8,000,000", "9,000,000") if no == "a" else AUDIT_DOC)
    rows = fin.audit_annual("k", "0001")
    assert asked == ["F002", "F001"]
    assert [r["p"] for r in rows] == ["2022", "2023", "2024"]
    by = {r["p"]: r for r in rows}
    assert by["2024"]["sales"] == 8_000_000_000          # 최신 보고서 값이 먼저
    assert by["2023"]["sales"] == 6_000_000_000          # 2024 보고서의 전기가 2023 보고서 당기보다 먼저
    assert by["2022"]["sales"] == 6_000_000_000


def test_fin_collect_falls_back_to_audit(db, paths, monkeypatch):
    """사업보고서 재무가 없으면 감사보고서로 그리고, 사업보고서에만 있는 직원·배당은 묻지 않는다."""
    from app.db.settings import set_setting
    from app.services.company import fin

    monkeypatch.setattr(sources, "_get", fake_fin)
    monkeypatch.setattr(fin, "_get", fake_fin)
    set_setting(db, sources.DART_KEY, "k")
    monkeypatch.setattr(fin, "annual", lambda key, corp: ([], []))
    monkeypatch.setattr(fin, "quarterly", lambda key, corp: [])
    monkeypatch.setattr(fin, "audit_annual", lambda key, corp: [{"p": "2024", "sales": 5 * B}])
    monkeypatch.setattr(fin, "employees", lambda *a: (_ for _ in ()).throw(AssertionError("안 불러야 함")))
    f = fin.collect(db, paths.data_dir, "가나증권")
    assert f["basis"] == "audit" and f["annual"][0]["sales"] == 5 * B and f["employees"] == []
    assert any("감사보고서" in n for n in f["notes"])
