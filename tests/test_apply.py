"""F-16·F-23 웹 지원서: 가짜 지원서 화면(로컬 HTML)을 실제 브라우저(화면 없이)로 열어 읽고 채운다."""

import json
import os
from pathlib import Path

import pytest

from app.services.apply import browser, web
from app.services.llm.providers import Reply
from app.services.postings import essays
from tests.fixtures import FAKE_EMAIL, FAKE_NAME, FAKE_PHONE

pw = pytest.importorskip("playwright.sync_api")

FORM = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<h2>인적사항</h2>
<table>
 <tr><th>성명 *</th><td><input name="nm" required></td></tr>
 <tr><th>생년월일</th><td><input type="date" name="bd"></td></tr>
 <tr><th>휴대폰</th><td><input name="hp"></td></tr>
 <tr><th>이메일 주소</th><td><input name="em"></td></tr>
 <tr><th>희망 근무지</th><td><select name="loc"><option value="">선택</option><option value="S">서울</option><option value="B">부산</option></select></td></tr>
 <tr><th>보훈 여부</th><td><label><input type="radio" name="bh" value="Y">대상</label><label><input type="radio" name="bh" value="N">비대상</label></td></tr>
 <tr><th>추천인</th><td><input name="ref"></td></tr>
 <tr><th>비밀번호</th><td><input type="password" name="pw"></td></tr>
 <tr><th>보안문자</th><td><input name="cap"></td></tr>
 <tr><th>이미 적은 칸</th><td><input name="done" value="그대로"></td></tr>
</table>
<h3>자격증</h3>
<table><thead><tr><th>자격증명</th><th>발급기관</th><th>취득일</th></tr></thead>
 <tr><td><input name="c1"></td><td><input name="i1"></td><td><input name="d1"></td></tr>
 <tr><td><input name="c2"></td><td><input name="i2"></td><td><input name="d2"></td></tr>
</table>
<h3>자기소개서</h3>
<div><p>1. 우리 회사에 지원한 동기를 구체적으로 작성해 주세요 (최대 1000자)</p><textarea name="e1" maxlength="1000"></textarea></div>
<div><p>2. 가장 힘들었던 경험과 극복 과정을 작성해 주세요 (최대 800자)</p><textarea name="e2" maxlength="800"></textarea></div>
<label><input type="checkbox" name="agree"> 개인정보 수집에 동의합니다</label>
<input type="file" name="photo">
<button type="submit">제출</button>
</body></html>"""


class MapLLM:
    name = "claude"
    model = "fake"

    def __init__(self):
        self.prompts = []

    def available(self):
        return True, None

    def run(self, prompt):
        self.prompts.append(prompt)
        n = next(int(ln.split(":")[0]) for ln in prompt.splitlines() if ln.endswith(": 이메일 주소"))
        return Reply(text=json.dumps({"map": {str(n): "email"}}))


def _launcher(p):
    exe = "/opt/pw-browsers/chromium"
    b = p.chromium.launch(executable_path=exe) if os.path.exists(exe) else p.chromium.launch()
    return b.new_context()


@pytest.fixture
def sess():
    s = browser.Session(_launcher)
    try:
        s.call(lambda ctx: ctx.new_page())
    except Exception as e:   # 브라우저가 없는 곳
        pytest.skip(f"브라우저를 띄우지 못함: {e}")
    browser.set_session(s)
    web.SCANS.clear()
    yield s
    s.close()
    browser.set_session(None)


def _seed(db):
    db.execute("INSERT INTO postings(id, company, title) VALUES (1, '가나증권', 'IB 인턴')")
    db.execute("INSERT INTO essay_questions(id, posting_id, no, text, char_limit) VALUES (11, 1, 1, '우리 회사에 지원한 동기를 구체적으로 작성해 주세요', 1000)")
    db.executemany("INSERT INTO profile_fields(key, value) VALUES (?, ?)",
                   [("name", FAKE_NAME), ("phone", FAKE_PHONE), ("email", FAKE_EMAIL), ("birth", "1999.01.05")])
    from app.db.settings import set_setting
    set_setting(db, "profile.credentials", {"hash": "x", "version": "v", "langs": [], "certs": [
        {"name": "투자자산운용사", "issuer": "금융투자협회", "date": "2024-05"},
        {"name": "SQLD", "issuer": "한국데이터산업진흥원", "date": "2025-12-12"}]})
    db.commit()
    essays.save(db, 1, 11, "증권사의 IB 업무를 배우고 싶어 지원했습니다.", [])


def test_scan_plan_fill(client, tmp_path, sess, monkeypatch):
    db = client.app.state.db
    _seed(db)
    llm = MapLLM()
    from app.services.forms import mapping
    monkeypatch.setattr(mapping, "pick_provider", lambda conn, purpose: llm)
    page_file = tmp_path / "apply.html"
    page_file.write_text(FORM, encoding="utf-8")

    r = client.get("/postings/1/apply")
    assert "지원서 화면을 열고 칸을 읽어 올게요" in r.text
    r = client.post("/postings/1/apply/open", data={"url": page_file.as_uri()})
    assert "지원서 창을 열었어요" in r.text
    r = client.post("/postings/1/apply/scan")
    assert "칸" in r.text and "개를 읽었어요" in r.text

    rows = {x["f"]["label"]: x for x in web.SCANS[1]["rows"]}
    assert rows["비밀번호"]["status"] == "skip" and rows["비밀번호"]["f"]["value"] == ""   # 자리만 알고 값은 안 읽음
    assert rows["성명 *"]["value"] == FAKE_NAME and rows["휴대폰"]["status"] == "ready"
    assert rows["이메일 주소"]["key"] == "email"                          # 규칙에 없는 이름표는 AI 가 짝지음
    assert FAKE_NAME not in llm.prompts[0] and FAKE_EMAIL not in llm.prompts[0]   # 값은 AI 에 안 보냄
    assert rows["생년월일"]["value"] == "1999-01-05"                       # 날짜 칸 형식
    assert rows["보안문자"]["status"] == "skip" and rows["이미 적은 칸"]["status"] == "filled"
    assert rows["추천인"]["status"] == "ask" and rows["희망 근무지"]["status"] == "ask"
    e1 = next(x for x in web.SCANS[1]["rows"] if x["f"]["kind"] == "essay" and "동기" in x["f"]["label"])
    assert e1["status"] == "ready" and e1["key"] == "essay.11"
    certs = [x for x in web.SCANS[1]["rows"] if x["f"]["section"] == "자격증"]
    assert [c["value"] for c in certs[:6]] == ["투자자산운용사", "금융투자협회", "2024-05", "SQLD", "한국데이터산업진흥원", "2025-12-12"]

    sj = {lab: x["f"]["sjh"] for lab, x in rows.items()}
    r = client.post("/postings/1/apply/fill", data={f"v_{sj['추천인']}": "없음", f"v_{sj['희망 근무지']}": "서울"})
    assert "칸을 넣었어요" in r.text and "제출은 직접" in r.text

    def read(ctx):
        pg = browser.current_page(ctx)
        return pg.evaluate("""() => Object.fromEntries([...document.querySelectorAll('input,textarea,select')]
            .map(e => [e.name, e.type === 'checkbox' ? String(e.checked) : e.value]))""")
    v = sess.call(read)
    assert v["nm"] == FAKE_NAME and v["em"] == FAKE_EMAIL and v["bd"] == "1999-01-05"
    assert v["loc"] == "S" and v["ref"] == "없음" and v["done"] == "그대로"
    assert v["c2"] == "SQLD" and v["d1"] == "2024-05"
    assert v["e1"].startswith("증권사의 IB") and v["e2"] == ""
    assert v["agree"] == "false" and v["cap"] == "" and v["pw"] == ""     # 동의·보안 문자·비밀번호는 안 건드림
    from app.db.settings import get_setting
    assert get_setting(db, web.ANSWERS)["추천인"] == "없음"                # 다음 지원서에서 다시 씀
    assert db.execute("SELECT status FROM postings WHERE id = 1").fetchone()[0] == "writing"


def test_import_essays_from_screen(client, tmp_path, sess):
    db = client.app.state.db
    db.execute("INSERT INTO postings(id, company, title) VALUES (2, '다라증권', '리서치')")
    db.commit()
    page_file = tmp_path / "apply.html"
    page_file.write_text(FORM, encoding="utf-8")
    client.post("/postings/2/apply/open", data={"url": page_file.as_uri()})
    r = client.post("/postings/2/apply/essays")
    assert "자소서 문항 2개를 가져왔어요" in r.text
    qs = db.execute("SELECT no, text, char_limit FROM essay_questions WHERE posting_id = 2 ORDER BY no").fetchall()
    assert [tuple(q) for q in qs] == [(1, "1. 우리 회사에 지원한 동기를 구체적으로 작성해 주세요", 1000),
                                     (2, "2. 가장 힘들었던 경험과 극복 과정을 작성해 주세요", 800)]
    assert "새 자소서 문항을 찾지 못했어요" in client.post("/postings/2/apply/essays").text   # 두 번 넣지 않음


def test_needs_open_window(client):
    browser.set_session(browser.Session(lambda p: (_ for _ in ()).throw(RuntimeError("no"))))
    client.app.state.db.execute("INSERT INTO postings(id, company, title) VALUES (3, '마바증권', '인턴')")
    client.app.state.db.commit()
    assert "먼저 「지원서 창 열기」를 눌러 주세요" in client.post("/postings/3/apply/scan").text
    assert "/postings/3/apply" in client.get("/postings/3").text
    browser.set_session(None)


POSTING = """<!doctype html><html><head><meta charset="utf-8"><title>가나증권 2027 상반기 IB 인턴 채용</title></head><body>
<nav>홈 채용 커뮤니티</nav>
<iframe srcdoc="<p>가나증권 IB본부 인턴 모집. 지원 자격: 2027년 2월 졸업 예정자, 투자자산운용사 우대. 마감 2027-03-10. 자기소개서 1. 지원 동기 (700자) 2. 협업 경험 (500자)</p>"></iframe>
</body></html>"""


def test_save_posting_from_browser(client, tmp_path, sess):
    import functools
    import http.server
    import threading
    (tmp_path / "posting.html").write_text(POSTING, encoding="utf-8")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/posting.html"
    try:
        assert "보고 있는 공고 저장하기" in client.get("/").text
        assert "공고 화면이 아니에요" in client.post("/postings/from-browser").text   # 빈 탭
        sess.call(lambda ctx: ctx.pages[-1].goto(url))
        sess.call(lambda ctx: ctx.pages[-1].wait_for_timeout(300))
        client.post("/postings/from-browser")
        db = client.app.state.db
        row = db.execute("SELECT title, body_text, canonical_url, added_by FROM postings").fetchone()
        assert "가나증권 2027 상반기" in row["body_text"] and "투자자산운용사 우대" in row["body_text"]   # iframe 글도
        assert row["canonical_url"] == url and row["added_by"] == "paste"
        assert "이미 넣은 공고예요" in client.post("/postings/from-browser").text
    finally:
        srv.shutdown()


def test_new_tab_links_open_in_same_tab(sess, tmp_path):
    target = tmp_path / "post.html"
    target.write_text("<html><body>공고 본문</body></html>", encoding="utf-8")
    lst = tmp_path / "list.html"
    lst.write_text(f'<html><body><input name=q><a id=go href="{target.as_uri()}" target="_blank">공고</a></body></html>',
                   encoding="utf-8")
    form = tmp_path / "form.html"
    form.write_text(f'<html><body><textarea></textarea><a id=go href="{target.as_uri()}" target="_blank">약관</a></body></html>',
                    encoding="utf-8")

    def click(url):
        def go(ctx):
            browser.same_tab(ctx)   # 테스트 창은 Session 이 아니라 직접 띄워서 여기서 붙인다
            for extra in ctx.pages[1:]:
                extra.close()
            pg = ctx.pages[0]
            pg.goto(url)
            pg.click("#go")
            pg.wait_for_timeout(500)
            return len(ctx.pages), pg.url
        return sess.call(go)

    n, url = click(lst.as_uri())
    assert n == 1 and url.endswith("post.html")           # 공고 목록: 같은 탭에서 열림
    n, url = click(form.as_uri())
    assert n == 2 and url.endswith("form.html")           # 쓰던 칸이 있는 화면: 그대로 새 탭
def test_missing_playwright_message(client):
    class NoTool:
        def call(self, fn, timeout=60):
            raise browser.BrowserError(browser.MISSING)

        def is_open(self):
            return False

    browser.set_session(NoTool())
    try:
        r = client.post("/postings/browser/open", follow_redirects=True)
        assert "pip install -e ." in r.text and "크롬이 깔려 있는지" not in r.text
    finally:
        browser.set_session(None)


ENTRY = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<h2>지원서 작성 시작</h2>
<label><input type="checkbox" name="a1"> 개인정보 수집·이용에 동의합니다 (필수)</label>
<label><input type="checkbox" name="a2"> 민감정보 처리에 동의합니다</label>
<table>
 <tr><th>성명</th><td><input name="nm"></td></tr>
 <tr><th>휴대폰 번호</th><td><input name="hp"></td></tr>
 <tr><th>이메일</th><td><input name="em"></td></tr>
 <tr><th>비밀번호</th><td><input type="password" name="pw" value="secret-typed"></td></tr>
 <tr><th>비밀번호 확인</th><td><input type="password" name="pw2"></td></tr>
</table><button>다음</button></body></html>"""


def test_entry_screen_fills_contact_not_password_or_consent(client, sess, tmp_path):
    db = client.app.state.db
    _seed(db)
    pid = 1
    page = tmp_path / "entry.html"
    page.write_text(ENTRY, encoding="utf-8")
    sess.call(lambda ctx: ctx.pages[0].goto(page.as_uri()))
    r = client.post(f"/postings/{pid}/apply/scan", follow_redirects=True)
    assert "지원서 시작 화면이에요" in r.text and "동의 체크 2개" in r.text and "비밀번호 2칸" in r.text
    assert "secret-typed" not in r.text                      # 비밀번호 값은 읽지 않는다
    rows = web.SCANS[pid]["rows"]
    form = {f"k_{x['f']['sjh']}": x["key"] for x in rows if x["status"] == "ready"}
    client.post(f"/postings/{pid}/apply/fill", data=form)
    got = sess.call(lambda ctx: ctx.pages[0].evaluate(
        "() => [...document.querySelectorAll('input')].map(e => e.type === 'checkbox' ? e.checked : e.value)"))
    assert got[0] is False and got[1] is False                # 동의는 직접
    assert got[2] == FAKE_NAME and got[3] and got[4] == FAKE_EMAIL
    assert got[5] == "secret-typed" and got[6] == ""          # 비밀번호 칸은 건드리지 않음
