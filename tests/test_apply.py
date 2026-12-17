"""F-16·F-23·F-07 크롬 확장: 확장의 화면 스크립트(app/extension/content.js)를 실제 브라우저(화면 없이)의
가짜 지원서에 붙여 읽고, 앱 창구(/ext/…)로 짝을 맞춘 뒤 다시 화면에 넣는다."""

import json
import os
from pathlib import Path

import pytest

from app.routes import ext
from app.services.apply import web
from app.services.llm.providers import Reply
from app.services.postings import essays
from app.services.postings import store
from tests.fixtures import FAKE_EMAIL, FAKE_NAME, FAKE_PHONE

CONTENT = Path(__file__).resolve().parent.parent / "app" / "extension" / "content.js"
H = {"X-SJH": "1", "Origin": ext.ORIGIN}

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


@pytest.fixture
def page():
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as p:
        exe = "/opt/pw-browsers/chromium"
        try:
            b = p.chromium.launch(executable_path=exe) if os.path.exists(exe) else p.chromium.launch()
        except Exception as e:   # 브라우저가 없는 곳
            if os.environ.get("SJH_REQUIRE_BROWSER") == "1":
                pytest.fail(f"배포 검증에는 Chromium이 필요해요: {e}")
            pytest.skip(f"브라우저를 띄우지 못함: {e}")
        pg = b.new_page()
        yield pg
        b.close()


def _open(page, tmp_path, html):
    f = tmp_path / "apply.html"
    f.write_text(html, encoding="utf-8")
    page.goto(f.as_uri())
    page.add_script_tag(path=str(CONTENT))
    return page.evaluate("() => window.__sjh.scan('f')")


def _fill(page, rows, extra=None):
    items = [{"sjh": r["sjh"], "value": r["value"]} for r in rows if r["status"] == "ready"]
    items += [{"sjh": k, "value": v} for k, v in (extra or {}).items()]
    return page.evaluate("(items) => window.__sjh.fill(items)", items)


def _values(page):
    return page.evaluate("""() => Object.fromEntries([...document.querySelectorAll('input,textarea,select')]
        .map(e => [e.name, e.type === 'checkbox' ? String(e.checked) : e.value]))""")


def _seed(db):
    db.execute("INSERT INTO postings(id, company, title) VALUES (1, '가나증권', 'IB 인턴')")
    db.execute("INSERT INTO essay_questions(id, posting_id, no, text, char_limit) VALUES (11, 1, 1, '우리 회사에 지원한 동기를 구체적으로 작성해 주세요', 1000)")
    db.executemany("INSERT INTO profile_fields(key, value) VALUES (?, ?)",
                   [("name", FAKE_NAME), ("phone", FAKE_PHONE), ("email", FAKE_EMAIL), ("birth", "1999.01.05")])
    from app.services.ledger import items as ledger_items   # 자격증은 중심 장부 줄에서
    ledger_items.add(db, "자격증", {"자격증명": "투자자산운용사", "발급기관": "금융투자협회", "취득일": "2024-05"})
    ledger_items.add(db, "자격증", {"자격증명": "SQLD", "발급기관": "한국데이터산업진흥원", "취득일": "2025-12-12"})
    db.commit()
    essays.save(db, 1, 11, "증권사의 IB 업무를 배우고 싶어 지원했습니다.", [])


def test_scan_plan_fill(client, tmp_path, page, monkeypatch):
    db = client.app.state.db
    _seed(db)
    llm = MapLLM()
    from app.services.forms import mapping
    monkeypatch.setattr(mapping, "pick_provider", lambda conn, purpose: llm)
    fields = _open(page, tmp_path, FORM)
    assert all(f["value"] == "" for f in fields if f["type"] == "password")
    r = client.post("/ext/plan", json={"pid": 1, "url": "https://recruit.gana.example/apply", "fields": fields}, headers=H)
    j = r.json()
    assert j["ok"] and "개를 내 자료로 채울 수 있어요" in j["msg"] and j["essays"] == 2

    rows = {x["label"]: x for x in j["rows"]}
    assert rows["비밀번호"]["status"] == "skip"
    assert rows["성명 *"]["value"] == FAKE_NAME and rows["휴대폰"]["status"] == "ready"
    assert rows["이메일 주소"]["key"] == "email"                          # 규칙에 없는 이름표는 AI 가 짝지음
    assert FAKE_NAME not in llm.prompts[0] and FAKE_EMAIL not in llm.prompts[0]   # 값은 AI 에 안 보냄
    assert rows["생년월일"]["value"] == "1999-01-05"                       # 날짜 칸 형식
    assert rows["보안문자"]["status"] == "skip" and rows["이미 적은 칸"]["status"] == "filled"
    assert rows["추천인"]["status"] == "ask" and rows["추천인"]["value"] == ""
    assert rows["희망 근무지"]["status"] == "ask"
    e1 = next(x for x in j["rows"] if x["kind"] == "essay" and "동기" in x["label"])
    assert e1["status"] == "ready" and e1["key"] == "essay.11"
    certs = [x for x in j["rows"] if x["section"].split(" > ")[-1] == "자격증"]
    assert [c["value"] for c in certs[:6]] == ["SQLD", "한국데이터산업진흥원", "2025-12-12", "투자자산운용사", "금융투자협회", "2024-05"]   # 최근 취득부터

    res = _fill(page, j["rows"], {rows["희망 근무지"]["sjh"]: "서울"})
    # 비밀번호·체크·파일 칸은 값을 줘도 화면 스크립트가 넣지 않는다
    res.update(page.evaluate("(items) => window.__sjh.fill(items)", [
        {"sjh": rows["비밀번호"]["sjh"], "value": "x"},
        {"sjh": next(x["sjh"] for x in j["rows"] if x["type"] == "checkbox"), "value": "체크함"}]))
    v = _values(page)
    assert v["nm"] == FAKE_NAME and v["em"] == FAKE_EMAIL and v["bd"] == "1999-01-05"
    assert v["loc"] == "S" and v["done"] == "그대로"
    assert v["c2"] == "투자자산운용사" and v["d1"] == "2025-12-12"   # 최근 취득부터
    assert v["e1"].startswith("증권사의 IB") and v["e2"] == ""
    assert v["agree"] == "false" and v["cap"] == "" and v["pw"] == ""     # 동의·보안 문자·비밀번호는 안 건드림

    # 동생이 화면에 직접 적은 값은 기억해서 다음 지원서에 쓴다. 민감한 칸·자소서는 안 남긴다.
    assert client.post("/ext/typed", json={"confirmed": True, "label": "추천인", "value": "없음", "kind": "text", "type": "text"}, headers=H).json()["kept"]
    assert not client.post("/ext/typed", json={"confirmed": True, "label": "주민등록번호", "value": "000000", "kind": "text"}, headers=H).json()["kept"]
    assert not client.post("/ext/typed", json={"confirmed": True, "label": "비밀번호", "value": "x", "type": "password"}, headers=H).json()["kept"]
    from app.db.settings import get_setting
    assert get_setting(db, web.ANSWERS) == {"추천인": "없음"}
    client.post("/ext/filled", json={"pid": 1}, headers=H)
    assert db.execute("SELECT status FROM postings WHERE id = 1").fetchone()[0] == "writing"
    # 같은 사이트를 다시 열면 이 공고를 먼저 골라 둔다
    h = client.get("/ext/hello", params={"url": "https://recruit.gana.example/apply/step2"}, headers=H).json()
    assert h["match"] == 1 and h["postings"][0]["label"].startswith("가나증권")
    assert "칸 " in client.get("/postings/1/apply").text


def test_guide_points_and_reports_done(tmp_path, page):
    """직접 할 칸: 주황 테두리·말풍선으로 짚고, 채우면 끝났다고 알린다. 비밀번호는 값 없이 「채움」만."""
    fields = _open(page, tmp_path, FORM)
    pw = next(f for f in fields if f["type"] == "password")
    page.evaluate("""() => { window.__done = [];
        window.chrome = { runtime: { sendMessage: (m) => window.__done.push(m) } }; }""")
    assert page.evaluate("([s]) => window.__sjh.point(s, '비밀번호는 직접 입력해 주세요', 3, true)", [pw["sjh"]])
    assert "비밀번호는 직접" in page.inner_text("[data-sjh-layer]")
    page.fill("input[name=pw]", "secret-typed")
    page.focus("input[name=nm]")
    done = page.evaluate("() => window.__done")
    assert done == [{"type": "sjh-done", "sjh": pw["sjh"], "step": 3, "value": ""}]   # 비밀번호 값은 안 보냄
    page.evaluate("() => window.__sjh.clear()")
    assert page.query_selector("[data-sjh-layer]") is None


def test_import_essays_from_screen(client, tmp_path, page):
    db = client.app.state.db
    db.execute("INSERT INTO postings(id, company, title) VALUES (2, '다라증권', '리서치')")
    db.commit()
    fields = _open(page, tmp_path, FORM)
    r = client.post("/ext/essays", json={"pid": 2, "fields": fields}, headers=H).json()
    assert r["msg"] == "자소서 문항 2개를 앱에 가져왔어요."
    qs = db.execute("SELECT no, text, char_limit FROM essay_questions WHERE posting_id = 2 ORDER BY no").fetchall()
    assert [tuple(q) for q in qs] == [(1, "1. 우리 회사에 지원한 동기를 구체적으로 작성해 주세요", 1000),
                                     (2, "2. 가장 힘들었던 경험과 극복 과정을 작성해 주세요", 800)]
    assert client.post("/ext/essays", json={"pid": 2, "fields": fields}, headers=H).json()["n"] == 0   # 두 번 넣지 않음


def test_only_our_extension_can_call(client):
    assert client.get("/ext/hello").status_code == 403                              # 머리글 없음
    assert client.get("/ext/hello", headers={"X-SJH": "1", "Origin": "https://evil.example"}).status_code == 403
    pre = client.options("/ext/plan", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert pre.status_code == 403
    pre = client.options("/ext/plan", headers={"Origin": ext.ORIGIN, "Access-Control-Request-Method": "POST",
                                               "Access-Control-Request-Headers": "content-type,x-sjh"})
    assert pre.status_code == 204 and pre.headers["access-control-allow-origin"] == ext.ORIGIN
    r = client.get("/ext/hello", headers=H)
    assert r.status_code == 200 and r.headers["access-control-allow-origin"] == ext.ORIGIN
    assert "/postings" in client.get("/").text    # 다른 화면은 그대로


def test_extension_id_matches_manifest_key():
    import base64
    import hashlib
    man = json.loads((CONTENT.parent / "manifest.json").read_text(encoding="utf-8"))
    h = hashlib.sha256(base64.b64decode(man["key"])).hexdigest()[:32]
    assert "".join(chr(ord("a") + int(c, 16)) for c in h) == ext.EXT_ID
    assert set(man["permissions"]) == {"sidePanel", "scripting", "storage"}


POSTING = """<!doctype html><html><head><meta charset="utf-8"><title>가나증권 2027 상반기 IB 인턴 채용</title></head><body>
<nav>홈 채용 커뮤니티</nav>
<iframe srcdoc="<p>가나증권 IB본부 인턴 모집. 지원 자격: 2027년 2월 졸업 예정자, 투자자산운용사 우대. 마감 2027-03-10. 자기소개서 1. 지원 동기 (700자) 2. 협업 경험 (500자)</p>"></iframe>
</body></html>"""


def test_save_posting_from_extension(client):
    text = ("가나증권 IB본부 인턴 모집. 지원 자격: 2027년 2월 졸업 예정자, 투자자산운용사 우대. 마감 2027-03-10. "
            "자기소개서 1. 지원 동기 (700자) 2. 협업 경험 (500자)")
    url = "https://linkareer.example/activity/1"
    assert client.post("/ext/posting", json={"url": "chrome://newtab/", "text": text}, headers=H).status_code == 400
    r = client.post("/ext/posting", json={"url": url, "title": "가나증권 2027 상반기 IB 인턴 채용", "text": text}, headers=H).json()
    assert r["ok"] and r["open"] == f"/postings/{r['pid']}"
    db = client.app.state.db
    row = db.execute("SELECT body_text, canonical_url, added_by FROM postings").fetchone()
    assert "가나증권 2027 상반기" in row["body_text"] and "투자자산운용사 우대" in row["body_text"]
    assert row["canonical_url"] == url and row["added_by"] == "paste"
    assert "이미 넣은 공고예요" in client.post("/ext/posting", json={"url": url, "text": text}, headers=H).json()["msg"]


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


def test_entry_screen_fills_contact_not_password_or_consent(client, page, tmp_path):
    db = client.app.state.db
    _seed(db)
    fields = _open(page, tmp_path, ENTRY)
    assert "secret-typed" not in json.dumps(fields, ensure_ascii=False)      # 비밀번호 값은 읽지 않는다
    j = client.post("/ext/plan", json={"pid": 1, "url": "https://x.example/start", "fields": fields}, headers=H).json()
    assert j["entry"]["consent"] == 2 and j["entry"]["password"] == 2 and "시작하는 화면" in j["msg"]
    _fill(page, j["rows"])
    got = page.evaluate("() => [...document.querySelectorAll('input')].map(e => e.type === 'checkbox' ? e.checked : e.value)")
    assert got[0] is False and got[1] is False                # 동의는 직접
    assert got[2] == FAKE_NAME and got[3] and got[4] == FAKE_EMAIL
    assert got[5] == "secret-typed" and got[6] == ""          # 비밀번호 칸은 건드리지 않음


def test_settings_shows_extension_install(client):
    r = client.get("/settings")
    assert "chrome://extensions" in r.text and "압축해제된 확장 프로그램 로드" in r.text and "extension" in r.text
    assert "크롬 확장 깔기" in client.get("/").text or "크롬 확장" in client.get("/postings").text


def test_save_posting_reads_page_images(client, monkeypatch):
    """공고 본문이 이미지인 화면: 확장이 보낸 큰 이미지를 글자 인식해 붙이고, 이미 넣은 공고면 본문을 바꾼다."""
    import httpx
    from app.routes import postings as postings_route
    from tests.test_postings import FakeOcr
    img = "https://img.recruiter.example/body.png"
    monkeypatch.setattr(ext, "TRANSPORT", httpx.MockTransport(
        lambda req: httpx.Response(200, content=b"\x89PNG" + b"0" * 20000) if str(req.url) == img else httpx.Response(404)))
    monkeypatch.setattr(postings_route, "_ocr", lambda conn: FakeOcr())
    url = "https://ktng.recruiter.example/career/jobs/1"
    side = "채용 구분 수시 · 채용 형태 일반채용 · 신입 · 마감일 2026.12.06 오후 5:00 · 지원하기 · 지원서 수정 · 마이페이지"
    r = client.post("/ext/posting", json={"url": url, "title": "2026년 하반기 계약사원 채용", "text": side}, headers=H).json()
    db = client.app.state.db
    assert "리서치센터" not in db.execute("SELECT body_text FROM postings").fetchone()[0]
    r = client.post("/ext/posting", json={"url": url, "title": "2026년 하반기 계약사원 채용", "text": side,
                                          "images": [img, "javascript:alert(1)"]}, headers=H).json()
    assert "이미지 글자" in r["msg"]
    row = db.execute("SELECT body_text, ocr_used FROM postings WHERE id = ?", (r["pid"],)).fetchone()
    assert "리서치센터" in row["body_text"] and "마감일" in row["body_text"] and row["ocr_used"] == 1
    assert db.execute("SELECT COUNT(*) FROM postings").fetchone()[0] == 1


def test_reading_essay_screen_imports_questions(client, tmp_path, page):
    """지원서 안쪽 자소서 화면을 읽으면 따로 누르지 않아도 문항을 앱에 넣는다. 다시 읽어도 두 번 넣지 않는다."""
    db = client.app.state.db
    db.execute("INSERT INTO postings(id, company, title) VALUES (3, '마바증권', '리테일')")
    db.commit()
    fields = _open(page, tmp_path, FORM)
    j = client.post("/ext/plan", json={"pid": 3, "url": "https://apply.maba.example/step3", "fields": fields}, headers=H).json()
    assert j["essays_added"] == 2 and "자소서 문항 2개를 앱에 가져왔어요" in j["msg"] and j["open"] == "/postings/3"
    assert db.execute("SELECT COUNT(*) FROM essay_questions WHERE posting_id = 3 AND source = 'paste'").fetchone()[0] == 2
    j = client.post("/ext/plan", json={"pid": 3, "url": "https://apply.maba.example/step3", "fields": fields}, headers=H).json()
    assert j["essays_added"] == 0 and "자소서 문항" not in j["msg"]


def test_placeholder_names_date_fields():
    """「재학기간 [입학일] ~ [졸업일]」은 칸 안 안내 글을 이름표로 쓴다."""
    fs = web.fields_from([{"sjh": "a", "label": "재학기간", "ph": "입학일", "type": "text", "section": "고등학교"},
                          {"sjh": "b", "label": "재학기간", "ph": "졸업일", "type": "text", "section": "고등학교"}])
    assert [f.label for f in fs] == ["입학일", "졸업일"]


def test_school_sections_names_and_date_format(client):
    """채용 솔루션 지원서: 칸 name(highschool.entranceDate)과 「고등학교 > 재학기간」 묶음으로 고등학교·대학교 칸을 가르고,
    달력 칸(YM)에는 2015.03 모양으로 넣는다. 학점은 점수 칸·만점 칸으로 나눈다."""
    db = client.app.state.db
    db.execute("INSERT INTO postings(id, company, title) VALUES (4, '사아증권', '영업')")
    for k, v in (("hs_admission", "2015-03"), ("hs_graduation", "2018-02"), ("admission", "2018-03"),
                 ("graduation", "2024-08"), ("gpa", "3.95/4.5")):
        db.execute("INSERT INTO profile_fields(key, value, status) VALUES (?, ?, 'ok')", (k, v))
    db.commit()
    raw = [{"sjh": "a", "label": "재학기간", "ph": "입학일", "fmt": "YM", "type": "text", "name": "highschool.entranceDate",
            "section": "고등학교 > 재학기간"},
           {"sjh": "b", "label": "재학기간", "ph": "졸업일", "fmt": "YM", "type": "text", "name": "highschool.graduationDate",
            "section": "고등학교 > 재학기간"},
           {"sjh": "c", "label": "재학기간", "ph": "입학일", "type": "text", "name": "", "section": "대학교 > 재학기간"},
           {"sjh": "d", "label": "평점", "ph": "평점", "type": "text", "name": "college[0].score", "section": "대학교 > 성적"},
           {"sjh": "e", "label": "만점", "type": "select-one", "tag": "select", "name": "college[0].perfectScore",
            "options": ["4.5", "4.3"], "section": "대학교 > 성적"}]
    rows = {r["f"]["sjh"]: r for r in web.plan(db, 4, web.fields_from(raw), use_ai=False)}
    assert rows["a"]["value"] == "2015.03" and rows["b"]["value"] == "2018.02"
    assert rows["c"]["key"] == "admission" and rows["c"]["value"] == "2018.03"
    assert rows["d"]["value"] == "3.95" and rows["e"]["value"] == "4.5"


GATED = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<h3>고등학교</h3>
<label><input type="radio" name="highschool.graduationTypeCode" value="" checked>작성안함</label>
<label><input type="radio" name="highschool.graduationTypeCode" value="01">졸업</label>
<label><input type="radio" name="highschool.graduationTypeCode" value="07">재학</label>
<div><label for="hsn">학교명</label><input id="hsn" name="highschool.schoolName" disabled></div>
<div><label for="hse">입학년월</label><input id="hse" name="highschool.entranceDate" disabled></div>
<script>
for (const r of document.querySelectorAll('[name="highschool.graduationTypeCode"]'))
  r.addEventListener('change', () => { for (const i of document.querySelectorAll('#hsn, #hse')) i.disabled = !r.value; });
</script></body></html>"""


def test_fields_turned_on_by_a_choice_are_read_and_filled(page, tmp_path):
    """recruiter.co.kr 처럼 「졸업 구분」을 골라야 학교 칸이 켜지는 화면: 꺼진 칸도 읽고, 구분부터 넣으면 이어서 채운다."""
    fields = _open(page, tmp_path, GATED)
    by = {f["name"]: f for f in fields}
    assert by["highschool.schoolName"]["off"] and by["highschool.entranceDate"]["off"]
    assert by["highschool.graduationTypeCode"]["value"] == ""            # 「작성안함」은 빈 칸으로 본다
    items = [{"sjh": by["highschool.graduationTypeCode"]["sjh"], "value": "졸업"},
             {"sjh": by["highschool.schoolName"]["sjh"], "value": "가나고등학교"},
             {"sjh": by["highschool.entranceDate"]["sjh"], "value": "2015.03"}]
    res = page.evaluate("(items) => window.__sjh.fillSteps(items)", items)
    assert set(res.values()) == {"ok"}
    assert page.evaluate("() => document.getElementById('hsn').value") == "가나고등학교"
    assert page.evaluate("() => document.getElementById('hse').value") == "2015.03"


def test_panel_follows_app_theme(client):
    # 확장 패널은 브라우저 설정이 아니라 앱의 화면 설정(밝게·어둡게)을 따른다
    assert client.get("/ext/hello", headers=H).json()["theme"] == "light"
    client.post("/settings/theme", data={"theme": "dark"})
    assert client.get("/ext/hello", headers=H).json()["theme"] == "dark"
    assert 'data-theme="dark"' in client.get("/settings").text
    client.post("/settings/theme", data={"theme": "system"})           # 없는 값은 밝게
    assert client.get("/ext/hello", headers=H).json()["theme"] == "light"
    assert "prefers-color-scheme" not in (Path(ext.__file__).parents[1] / "static" / "app.css").read_text(encoding="utf-8")


def test_print_page_is_always_light(client):
    # 인쇄·PDF 화면은 어두운 화면 설정이어도 밝게(흰 종이에 밝은 글씨가 남지 않게), Ctrl+P 도 찍을 때만 밝게
    client.post("/settings/theme", data={"theme": "dark"})
    assert 'data-theme="dark"' in client.get("/settings").text
    assert 'data-theme="light"' in client.get("/settings?print=1").text
    js = (Path(ext.__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
    assert "beforeprint" in js and "afterprint" in js
    # 「PDF로 저장」은 보던 화면을 밝게 바꾸지 않게 보이지 않는 창(iframe)에 인쇄 화면을 열어 찍는다
    assert "data-printframe" in js
    tpl = (Path(ext.__file__).parents[1] / "templates" / "_company_report.html").read_text(encoding="utf-8")
    assert "print=1" in tpl and "data-printframe" in tpl


def test_nav_theme_button_returns_to_page(client):
    r = client.post("/settings/theme", data={"theme": "dark", "next": "/experiences"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/experiences"
    assert 'value="light"' in client.get("/experiences").text                    # 지금 어두우니 버튼은 밝게로
    r = client.post("/settings/theme", data={"theme": "light", "next": "//evil.example"}, follow_redirects=False)
    assert r.headers["location"] == "/settings"


GATED_SEARCH = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<section><h3>고등학교</h3>
<label><input type="radio" name="hs.type" value="" checked>작성안함</label>
<label><input type="radio" name="hs.type" value="01">졸업</label>
<div><label for="hsn">학교명</label><input id="hsn" name="hs.schoolName" readonly>
  <button type="button" id="find" disabled>학교검색</button></div>
<div><label for="loc">학교소재지</label><select id="loc" name="hs.location" disabled><option value="">선택</option><option>서울</option></select></div>
</section>
<script>
for (const r of document.querySelectorAll('[name="hs.type"]'))
  r.addEventListener('change', () => { for (const i of document.querySelectorAll('#find, #loc')) i.disabled = !r.value; });
</script></body></html>"""


def test_school_search_waits_for_the_choice_that_turns_it_on(page, tmp_path):
    """「졸업 구분」을 안 고르면 학교검색이 안 눌린다: 앱은 헛누르지 않고 학교·소재지를 「꺼진 칸」으로 돌려주고,
    구분 칸을 짚고 기다렸다가 고르면 돌아온다(그다음 패널이 다시 채운다)."""
    fields = _open(page, tmp_path, GATED_SEARCH)
    by = {f["name"]: f for f in fields}
    items = [{"sjh": by["hs.schoolName"]["sjh"], "value": "가나고등학교"},
             {"sjh": by["hs.location"]["sjh"], "value": "서울"}]
    res = page.evaluate("(items) => window.__sjh.fillSteps(items)", items)
    assert set(res.values()) == {"off"}
    page.evaluate("""(sjh) => { window.__done = null; window.__sjh.waitOn(sjh, '먼저 골라 주세요').then(v => window.__done = v); }""",
                  by["hs.schoolName"]["sjh"])
    page.wait_for_timeout(500)
    assert page.evaluate("() => window.__done") is None                       # 아직 안 골랐으니 기다린다
    page.check('input[name="hs.type"][value="01"]')
    page.wait_for_function("() => window.__done === true", timeout=5000)
    assert page.evaluate("() => !document.getElementById('find').disabled")


# recruiter.co.kr 대학교 칸 모양: 「학위」를 골라야 학교검색(치고 Enter, 칸 아래 결과 목록)·소재지·졸업 구분이 켜진다
DEGREE_GATED = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<section><h3>고등학교</h3>
<label><input type="radio" name="highschool.graduationTypeCode" value="" checked>작성안함</label>
<label><input type="radio" name="highschool.graduationTypeCode" value="01">졸업</label>
</section>
<section><h3>대학교</h3>
<label><input type="radio" name="college[0].degreeTypeCode" value="40">전문학사</label>
<label><input type="radio" name="college[0].degreeTypeCode" value="50">학사</label>
<div class="search"><label><input type="search" class="text" placeholder='키워드 입력 후 "Enter"로 검색' disabled><span class="label">학교검색</span></label>
  <div class="searchResult"></div></div>
<select name="college[0].locationCode" disabled><option value="">선택</option><option>서울</option><option>부산</option></select>
<label><input type="radio" name="college[0].graduationTypeCode" value="01" disabled>졸업</label>
<label><input type="radio" name="college[0].graduationTypeCode" value="02" disabled>졸업예정</label>
</section>
<div style="height:2000px"></div>
<section><h3>경력</h3><label>회사명 <input name="career[0].company"></label></section>
<script>
const box = document.querySelector('input[type=search]'), out = document.querySelector('.searchResult');
for (const r of document.querySelectorAll('[name="college[0].degreeTypeCode"]'))
  r.addEventListener('change', () => { for (const i of document.querySelectorAll('input[type=search], [name^="college[0]"]:not([name$=degreeTypeCode])')) i.disabled = false; });
box.addEventListener('keyup', (e) => {
  if (e.keyCode !== 13) return;
  out.innerHTML = ['가나대학교', '가나대학교 세종캠퍼스', '다라대학교'].filter((n) => n.includes(box.value))
    .map((n) => `<li><button type="button" class="ellipsis" title="${n}"><strong>${n}</strong> <em>(본교·서울)</em></button></li>`).join('');
  out.innerHTML = '<ul class="searchResultList">' + out.innerHTML + '</ul>';
  for (const a of out.querySelectorAll('button')) a.addEventListener('click', () => { box.value = a.title; out.innerHTML = ''; });
});
</script></body></html>"""


def _degree_items(by, school_sjh, degree=True):
    items = [{"sjh": by["college[0].degreeTypeCode"]["sjh"], "value": "학사"}] if degree else []
    return items + [{"sjh": school_sjh, "value": "가나대학교"},
                    {"sjh": by["college[0].locationCode"]["sjh"], "value": "서울"},
                    {"sjh": by["college[0].graduationTypeCode"]["sjh"], "value": "졸업"},
                    {"sjh": by["career[0].company"]["sjh"], "value": "가나증권"}]


def test_inline_school_search_is_read_as_search_field(page, tmp_path):
    fields = _open(page, tmp_path, DEGREE_GATED)
    school = next(f for f in fields if f["type"] == "search")
    assert school["search"] == "학교검색" and school["label"] == "학교" and school["off"]
    from app.services.profile import resume
    assert resume.key_by_label(school["label"], "대학교") == "r.대학교.1.학교명"


def test_degree_first_then_inline_school_pick(page, tmp_path):
    """앱이 학위를 알면 학위부터 고르고, 켜진 학교검색에 이름을 넣고 Enter → 이름이 똑같은 결과 하나를 고른다."""
    fields = _open(page, tmp_path, DEGREE_GATED)
    by = {f["name"]: f for f in fields}
    school = next(f for f in fields if f["type"] == "search")["sjh"]
    res = page.evaluate("(items) => window.__sjh.fillSteps(items, true)", _degree_items(by, school))
    assert set(res.values()) == {"ok"}, res
    assert page.evaluate("() => document.querySelector('input[type=search]').value") == "가나대학교"
    assert page.evaluate("() => document.querySelector('[name=\"college[0].graduationTypeCode\"][value=\"01\"]').checked")


def test_inline_pick_ignores_highlighted_query_in_longer_names(page, tmp_path):
    """recruiter 학교검색: 결과마다 검색어를 굵게 칠해서(「<b>가나대학교</b> 문화대학원」) 굵은 글만 보면 다 같아 보인다.
    줄 글이 이름과 똑같은 하나를 고른다."""
    html = DEGREE_GATED.replace(
        "`<li><button type=\"button\" class=\"ellipsis\" title=\"${n}\"><strong>${n}</strong> <em>(본교·서울)</em></button></li>`",
        "`<li><button type=\"button\"><b>가나대학교</b>${n.slice(5)}</button></li>`").replace(
        "['가나대학교', '가나대학교 세종캠퍼스', '다라대학교']", "['가나대학교', '가나대학교 문화대학원', '가나대학교 뷰티대학원']").replace(
        "box.value = a.title", "box.value = a.innerText")
    assert "<b>가나대학교</b>" in html
    fields = _open(page, tmp_path, html)
    by = {f["name"]: f for f in fields}
    school = next(f for f in fields if f["type"] == "search")["sjh"]
    res = page.evaluate("(items) => window.__sjh.fillSteps(items, true)", _degree_items(by, school))
    assert res[school] == "ok", res
    assert page.evaluate("() => document.querySelector('input[type=search]').value") == "가나대학교"


def test_stops_at_gated_field_and_leaves_the_rest_for_later(page, tmp_path):
    """학위를 모르면(동생이 골라야 함) 꺼진 학교 칸에서 멈춘다: 뒤 칸(경력까지)을 먼저 훑지 않고 「later」로 돌려준다.
    화면도 아래로 내려가지 않는다."""
    fields = _open(page, tmp_path, DEGREE_GATED)
    by = {f["name"]: f for f in fields}
    school = next(f for f in fields if f["type"] == "search")["sjh"]
    res = page.evaluate("(items) => window.__sjh.fillSteps(items, true)", _degree_items(by, school, degree=False))
    assert res[school] == "off"
    assert {res[by[n]["sjh"]] for n in ("college[0].locationCode", "college[0].graduationTypeCode", "career[0].company")} == {"later"}
    assert page.evaluate("() => window.scrollY") == 0
    assert page.evaluate("() => document.querySelector('[name=\"career[0].company\"]').value") == ""


# 설문형 「두 가지 고르기」: 접히는 드롭다운 안의 체크 칸들. 닫혀 있을 때는 칸으로 읽지 않는다
DROPDOWN_CHECKS = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<div class="subject"><p>입사지원을 선택한 이유 2가지를 고르세요</p>
<div class="dropdown"><button type="button">답변을 선택하세요.</button>
<div class="dropdown-menu" style="display:none">
""" + "".join(f'<label class="checkbox"><input type="checkbox" name="extra[0].item" value="{i}">보기{i}</label>' for i in range(7)) + """
</div></div></div>
<div><p>이렇게 펼쳐진 보기는 한 칸으로</p>
""" + "".join(f'<label><input type="checkbox" name="extra[1].item" value="{i}">항목{i}</label>' for i in range(4)) + """
</div>
<label><input type="checkbox" name="agree1">개인정보 수집에 동의합니다</label>
</body></html>"""


def test_closed_dropdown_choices_are_one_question(page, tmp_path):
    fields = _open(page, tmp_path, DROPDOWN_CHECKS)
    names = [f["name"] for f in fields]
    assert names.count("extra[0].item") == 1                 # 접힌 목록 안 보기 7개는 한 칸(질문 하나)
    closed = next(f for f in fields if f["name"] == "extra[0].item")
    assert closed["label"] == "입사지원을 선택한 이유 2가지를 고르세요" and len(closed["options"]) == 7
    assert names.count("extra[1].item") == 1                 # 펼쳐진 보기 4개는 한 칸
    group = next(f for f in fields if f["name"] == "extra[1].item")
    assert len(group["options"]) == 4
    assert names.count("agree1") == 1                        # 동의 체크는 그대로 하나씩


MILITARY = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<div class="subject"><h2>병역사항</h2>
 <div class="row"><label class="span">병역구분</label>
  <div class="span"><label><input type="radio" name="military.militaryTypeCode" value="0"><span>비대상</span></label>
   <label><input type="radio" name="military.militaryTypeCode" value="1"><span>군필</span></label></div></div>
 <div class="row"><label class="span">계급</label>
  <label class="span"><select name="military.militaryPositionCode" disabled><option value="">계급을 선택하세요.</option><option>이병</option><option>일병</option></select></label>
  <label class="span">복무기간</label>
  <label class="span"><input name="military.militaryStartDate" disabled><input name="military.militaryEndDate" disabled></label></div>
</div></body></html>"""


def test_select_inside_label_is_named_by_its_row_and_off_fields_are_not_asked(client, page, tmp_path):
    """recruiter.co.kr: 목록 칸을 <label> 이 감싸서 보기 글(「계급을 선택하세요. 이병 일병 …」)이 이름표가 되던 것.
    꺼진 칸(앞 구분 칸을 골라야 켜짐)인데 넣을 값이 없으면 묻지 않는다."""
    fields = _open(page, tmp_path, MILITARY)
    by = {f["name"]: f for f in fields}
    assert by["military.militaryPositionCode"]["label"] == "계급"
    assert by["military.militaryStartDate"]["label"] == "복무기간"
    assert by["military.militaryTypeCode"]["label"] == "병역구분"
    db = client.app.state.db
    db.execute("INSERT INTO postings(id, company, title) VALUES (5, '자차증권', '영업')")
    db.commit()
    rows = {r["f"]["name"]: r for r in web.plan(db, 5, web.fields_from(fields), use_ai=False)}
    for n in ("military.militaryPositionCode", "military.militaryStartDate", "military.militaryEndDate"):
        assert rows[n]["status"] == "none", n
    assert rows["military.militaryTypeCode"]["status"] in ("ask", "ready")
    # 서약 예/아니오는 전에 고른 값이 있어도 앱이 넣지 않는다
    web.remember(db, "본인은 해외여행에 결격사유가 없음을 서약합니다.", "예")
    pledge = web.fields_from([{"sjh": "p", "label": "본인은 해외여행에 결격사유가 없음을 서약합니다.", "type": "select-one",
                               "tag": "select", "options": ["답변을 선택하세요.", "예", "아니오"]}])
    assert web.plan(db, 5, pledge, use_ai=False)[0]["status"] == "ask"


QUESTIONS = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<div class="subject"><h2>지원분야</h2>
 <div class="row"><label class="span">직무</label>
  <label class="span"><select name="applySector[0].depth0"><option value="">----------</option><option>영업</option></select></label></div></div>
<div class="subject"><h2>추가질문</h2>
 <div class="row">
  <div class="span">입사지원을 선택한 가장 주요한 이유 2가지를 선택하여 주세요</div>
  <div class="span"><button type="button">답변을 선택하세요.</button>
   <div class="dropdown-menu" style="display:none">
""" + "".join(f'<label class="checkbox"><input type="checkbox" name="additionalInfo[0].selectedItem" value="{i}"><span>이유{i}</span></label>' for i in range(7)) + """
   </div></div>
  <div class="span">""" + "".join(f'<label class="selectedCheckbox"><input type="checkbox"><span style="display:none">이유{i}</span></label>' for i in range(6)) + """</div>
 </div>
 <div class="row">
  <div class="span">근무를 희망하는 지역을 선택하여 주시기 바랍니다.</div>
  <label class="span"><select name="additionalInfo[1].selectedItem"><option value="">답변을 선택하세요.</option><option>서울</option><option>대전</option></select></label>
 </div></div>
<div class="subject"><h2>주소</h2>
 <div class="wrapGuide"><div class="guide">현재 실제로 거주하는 주소를 입력하여 주세요</div></div>
 <div class="row"><label class="span">현주소</label>
  <div class="span"><div class="row"><div class="span"><button type="button">우편번호</button><input type="hidden" name="currentAddress.zipCode"></div></div>
   <div class="row"><div class="span"><input name="currentAddress.address" title="주소" readonly></div></div>
   <div class="row"><div class="span"><input name="currentAddress.detailAddress" title="상세 주소"></div></div></div></div></div>
<div class="subject"><h2>장애여부</h2>
 <div class="wrapGuide"><div class="guide hasTitle">취업보호 법령에 의거 우대합니다.</div></div>
 <div class="row">
  <div class="span"><label><input type="radio" name="handicap.handicapYn" value="N"><span>비대상</span></label>
   <label><input type="radio" name="handicap.handicapYn" value="Y"><span>대상</span></label></div>
  <label class="span"><select name="handicap.handicapGradeCode" disabled><option value="">장애정도</option><option>심한 장애인</option></select></label>
 </div></div>
</body></html>"""


def test_recruiter_question_rows_are_named_by_the_question(client, page, tmp_path):
    """recruiter.co.kr 추가질문·장애여부: 질문 문장이 이름표, 「답변을 선택하세요」·「-----」 같은 안내 글은 이름표가 아니다.
    고른 답을 보여 주는 이름 없는 체크(글 숨김)는 칸이 아니고, 접힌 목록의 보기는 질문 한 칸이다."""
    fields = _open(page, tmp_path, QUESTIONS)
    by = {f["name"]: f for f in fields}
    assert len(fields) == 7, [f["label"] for f in fields]
    assert by["currentAddress.address"]["search"] == "우편번호"          # 우편번호 버튼으로 고르는 칸
    plan = {r["f"]["name"]: r for r in web.plan(client.app.state.db, 1, web.fields_from(fields), use_ai=False)}
    assert plan["currentAddress.address"]["status"] == "ask" and "우편번호" in plan["currentAddress.address"]["why"]
    assert by["currentAddress.detailAddress"]["label"] == "상세 주소"
    assert by["applySector[0].depth0"]["label"] == "직무"
    assert by["additionalInfo[0].selectedItem"]["label"].startswith("입사지원을 선택한 가장 주요한 이유")
    assert by["additionalInfo[1].selectedItem"]["label"].startswith("근무를 희망하는 지역")
    assert by["handicap.handicapYn"]["label"] == "장애여부"
    assert by["handicap.handicapGradeCode"]["label"] == "장애정도"
    # 숨은 보기 묶음을 짚으면 보이는 목록 단추 쪽을 짚는다
    assert page.evaluate("(s) => window.__sjh.point(s, '골라 주세요', 0, false)", by["additionalInfo[0].selectedItem"]["sjh"])


def test_label_memory_does_not_fill_graduate_school_without_history(client):
    """「만점기준」「본교/분교」를 전에 손으로 골라 이름표로 기억해 둬도, 장부에 대학원 줄이 없으면 대학원 칸엔 안 쓴다."""
    db = client.app.state.db
    db.execute("INSERT INTO postings(id, company, title) VALUES (6, '카타증권', '영업')")
    db.commit()
    web.remember(db, "만점기준", "4.5")
    web.remember(db, "본교/분교", "본교")
    raw = [{"sjh": "g1", "label": "만점기준", "type": "select-one", "tag": "select", "name": "graduateSchool[0].perfectScore",
            "options": ["만점기준", "4.5"], "section": "대학원 > 성적", "off": True},
           {"sjh": "g2", "label": "본교/분교", "type": "radio", "name": "graduateSchool[0].headOrBranch",
            "options": ["본교", "분교"], "section": "대학원"}]
    rows = {r["f"]["sjh"]: r for r in web.plan(db, 6, web.fields_from(raw), use_ai=False)}
    assert rows["g1"]["status"] == "none" and rows["g2"]["status"] == "none", rows


def test_fill_steps_ends_with_a_blank_background_click(page, tmp_path):
    """다 넣고 멈추기 전에 빈 바탕을 한 번 누른 것처럼: 마지막 칸은 놓이고(blur) 바탕 누름이 사이트에 간다. 버튼은 안 눌림."""
    html = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<table><tr><th>성명</th><td><input name="nm"></td></tr></table>
<button type="button" id="next" onclick="window.pressed = true">다음</button>
<script>
window.outside = 0; window.left = 0;
document.addEventListener('click', (e) => { if (e.target === document.body) window.outside++; });
document.querySelector('[name=nm]').addEventListener('blur', () => window.left++);
</script></body></html>"""
    fields = _open(page, tmp_path, html)
    nm = next(f for f in fields if f["name"] == "nm")
    res = page.evaluate("(items) => window.__sjh.fillSteps(items, true)", [{"sjh": nm["sjh"], "value": "홍길동"}])
    assert res[nm["sjh"]] == "ok"
    assert page.evaluate("() => window.outside") == 1
    assert page.evaluate("() => window.left") >= 1
    assert page.evaluate("() => document.activeElement === document.body")
    assert not page.evaluate("() => window.pressed")


def test_off_field_turned_on_by_a_background_click_is_filled(page, tmp_path):
    """recruiter 만점기준: 앞 칸(평점)을 넣고 칸 밖(바탕)을 눌러야 켜진다. 꺼진 칸을 만나면 바탕을 한 번 눌러 보고 이어 채운다."""
    html = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<h3>대학교</h3>
<div><label>평점</label><input name="college[0].score" type="number"></div>
<div><label>졸업구분</label><label><input type="radio" name="gt" value="1">졸업</label><label><input type="radio" name="gt" value="2">재학</label></div>
<div><label>만점기준</label><select name="college[0].perfectScore" disabled><option value="">만점기준</option><option>4.5</option></select></div>
<script>
document.addEventListener('click', (e) => {
  if (e.target === document.body && document.querySelector('[name="college[0].score"]').value)
    document.querySelector('[name="college[0].perfectScore"]').disabled = false;
});
</script></body></html>"""
    fields = _open(page, tmp_path, html)
    by = {f["name"]: f for f in fields}
    items = [{"sjh": by["college[0].score"]["sjh"], "value": "3.5"},
             {"sjh": by["college[0].perfectScore"]["sjh"], "value": "4.5"}]
    res = page.evaluate("(items) => window.__sjh.fillSteps(items, true)", items)
    assert set(res.values()) == {"ok"}, res
    assert page.evaluate("() => document.getElementsByName('college[0].perfectScore')[0].value") == "4.5"


EXAM_SEARCH = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<div class="subject"><h2>공인외국어시험 <span class="guide">24.12.06 이후 점수만 인정</span></h2>
<div class="row"><label class="title">시험</label>
<div class="search"><label><input type="search" class="text" placeholder='키워드 입력 후 "Enter"로 검색'><span class="label">시험검색</span></label>
  <div class="searchResult"></div></div></div></div>
<script>
const box = document.querySelector('input[type=search]'), out = document.querySelector('.searchResult');
box.addEventListener('keyup', (e) => {
  if (e.keyCode !== 13) return;
  out.innerHTML = '<ul>' + ['OPIc(러시아어)', 'OPIc(영어)', 'OPIc(영어) - 2년이상 직접등록', 'OPIc(일본어)', 'OPIc(일본어) - 2년이상 직접등록']
    .filter((n) => n.includes(box.value))
    .map((n) => `<li><button type="button" title="${n}"><strong>${box.value}</strong>${n.slice(box.value.length)}</button></li>`).join('') + '</ul>';
  for (const a of out.querySelectorAll('button')) a.addEventListener('click', () => { box.value = a.title; out.innerHTML = ''; });
});
</script></body></html>"""


def test_exam_search_picks_the_row_with_the_ledger_language(page, tmp_path):
    """시험검색 「OPIc」: 결과가 언어별로 여럿이다. 장부 같은 줄의 언어(영어)가 든 줄 중 기본 항목(OPIc(영어))을 고른다.
    가릴 값이 없으면 고르지 않고 묻는다. 제목 옆 안내 글은 묶음 이름에 안 든다."""
    fields = _open(page, tmp_path, EXAM_SEARCH)
    exam = next(f for f in fields if f["type"] == "search")
    assert exam["section"] == "공인외국어시험", exam
    res = page.evaluate("(s) => window.__sjh.fillSteps([{sjh: s, value: 'OPIc'}], true)", exam["sjh"])
    assert res[exam["sjh"]] == "many"
    res = page.evaluate("(s) => window.__sjh.fillSteps([{sjh: s, value: 'OPIc', hint: ['영어', 'IH']}], true)", exam["sjh"])
    assert res[exam["sjh"]] == "ok", res
    assert page.evaluate("() => document.querySelector('input[type=search]').value") == "OPIc(영어)"


def test_search_field_plan_carries_other_values_of_the_same_row(client):
    db = client.app.state.db
    db.execute("INSERT INTO postings(id, company, title) VALUES (7, '카타증권', '영업')")
    db.commit()
    from app.services.ledger import items as ledger_items
    ledger_items.add(db, "공인외국어시험", {"언어": "영어", "시험명": "OPIc", "등급": "IH"})
    db.commit()
    raw = [{"sjh": "x1", "label": "시험", "type": "search", "tag": "input", "name": "", "search": "시험검색",
            "section": "공인외국어시험"}]
    row = web.plan(db, 7, web.fields_from(raw), use_ai=False)[0]
    assert row["value"] == "OPIc" and "영어" in row.get("hint", []), row


AWARD_AND_SW = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<div class="subject"><h2>컴퓨터활용능력</h2>
 <label>컴퓨터활용 <select name="softwareSkill[0].softwareCategoryCodeSn"><option value="">활용능력 구분</option><option>OA</option><option>언어</option></select></label>
 <input name="softwareSkill[0].softwareName" title="프로그램명" disabled></div>
<div class="subject"><h2>수상경력</h2>
 <input name="award[0].awardName" title="상훈명">
 <input name="award[0].organization" title="수여기관" disabled>
 <input name="award[0].awardDate" title="수상일자" disabled></div>
<script>
// 상훈명을 적고 칸을 떠나야(blur) 뒤 칸이 켜진다. 창에 초점이 없을 때를 흉내 내려고 앱이 보낸 신호(isTrusted 아님)만 센다
document.hasFocus = () => false;
document.querySelector('[name="award[0].awardName"]').addEventListener('blur', (e) => {
  if (e.isTrusted || !e.target.value) return;
  for (const i of document.querySelectorAll('[name^="award[0]"]')) i.disabled = false;
});
</script></body></html>"""


def test_award_fields_open_after_leaving_the_name_and_gate_stays_in_its_block(page, tmp_path):
    """수상: 상훈명을 적고 떠나야 수여기관·수상일자가 켜진다(패널을 누르고 있어 창에 초점이 없어도).
    켜는 앞 칸은 같은 묶음 안에서만 찾는다: 위 컴퓨터활용 목록을 「먼저 고를 칸」으로 짚지 않는다."""
    fields = _open(page, tmp_path, AWARD_AND_SW)
    by = {f["name"]: f["sjh"] for f in fields}
    res = page.evaluate("(items) => window.__sjh.fillSteps(items, true)", [
        {"sjh": by["award[0].awardName"], "value": "우수상"}, {"sjh": by["award[0].awardDate"], "value": "2025.11"}])
    assert res[by["award[0].awardDate"]] == "ok", res
    # 다시 꺼 두면: 켜는 칸이 같은 묶음에 없으니 「직접」(dead). 위 컴퓨터활용 목록을 켜는 칸(off)으로 보지 않는다
    page.evaluate("() => { const o = document.querySelector('[name=\"award[0].organization\"]'); o.disabled = true; o.value = ''; }")
    res = page.evaluate("(s) => window.__sjh.fillSteps([{sjh: s, value: '가나재단'}], true)", by["award[0].organization"])
    assert res[by["award[0].organization"]] == "dead", res


def test_computer_skill_rows_come_from_nearby_ledger_groups(client):
    """장부는 Excel 을 「OA 활용능력」, Python 을 「프로그래밍 언어」에 둔다. 지원서 「컴퓨터활용」 칸은 그 줄을 읽고,
    구분(OA·언어)은 그 묶음에서, 수준(상)은 목록의 「고급」으로 맞춘다."""
    db = client.app.state.db
    db.execute("INSERT INTO postings(id, company, title) VALUES (8, '카타증권', '영업')")
    from app.services.ledger import items as ledger_items
    ledger_items.add(db, "OA 활용능력", {"프로그램명": "Excel", "숙련도": "상"})
    ledger_items.add(db, "프로그래밍 언어", {"언어명": "Python", "숙련도": "중"})
    ledger_items.add(db, "공모전 수상", {"공모전명": "데이터 공모전", "등급": "우수상", "주최기관": "가나재단"})
    db.commit()
    raw = [{"sjh": "a", "label": "컴퓨터활용", "type": "select-one", "tag": "select", "name": "softwareSkill[0].softwareCategoryCodeSn",
            "options": ["활용능력 구분", "OA", "언어", "그래픽", "공학용", "기타"], "section": "컴퓨터활용능력"},
           {"sjh": "b", "label": "프로그램명", "type": "text", "tag": "input", "name": "softwareSkill[0].softwareName",
            "section": "컴퓨터활용능력", "off": True},
           {"sjh": "c", "label": "활용수준", "type": "select-one", "tag": "select", "name": "softwareSkill[0].softwareLevelCodeSn",
            "options": ["활용수준 선택", "특급", "고급", "중급", "초급", "입문"], "section": "컴퓨터활용능력", "off": True},
           {"sjh": "d", "label": "컴퓨터활용", "type": "select-one", "tag": "select", "name": "softwareSkill[1].softwareCategoryCodeSn",
            "options": ["활용능력 구분", "OA", "언어"], "section": "컴퓨터활용능력"},
           {"sjh": "e", "label": "상훈명", "type": "text", "tag": "input", "name": "award[0].awardName", "section": "수상경력"},
           {"sjh": "f", "label": "수여기관", "type": "text", "tag": "input", "name": "award[0].organization", "section": "수상경력"}]
    rows = {r["f"]["sjh"]: r for r in web.plan(db, 8, web.fields_from(raw), use_ai=False)}
    assert [rows[k]["value"] for k in "abcdef"] == ["OA", "Excel", "고급", "언어", "데이터 공모전", "가나재단"], rows


class ChooseLLM:
    name = "claude"
    model = "fake"

    def __init__(self):
        self.prompts = []

    def available(self):
        return True, None

    def run(self, prompt):
        self.prompts.append(prompt)
        if "map" in prompt and "pick" not in prompt:
            return Reply(text=json.dumps({"map": {}}))
        picks = {}
        for ln in prompt.splitlines():
            if "Tableau →" in ln:
                picks[ln.split(":")[0]] = "기타"
            if "능숙함 →" in ln:
                picks[ln.split(":")[0]] = "고급"
        return Reply(text=json.dumps({"pick": picks}))


def test_unknown_program_kind_and_unmatched_level_are_chosen_by_ai(client):
    """목록에 없는 프로그램(Tableau)의 구분과 보기에 없는 수준 말(능숙함)은 값·보기 글만 AI 1번에 보내 고른다."""
    db = client.app.state.db
    db.execute("INSERT INTO postings(id, company, title) VALUES (9, '카타증권', '영업')")
    from app.services.ledger import items as ledger_items
    ledger_items.add(db, "컴퓨터활용", {"프로그램명": "Tableau", "수준": "능숙함"})
    db.commit()
    raw = [{"sjh": "a", "label": "컴퓨터활용", "type": "select-one", "tag": "select", "name": "softwareSkill[0].softwareCategoryCodeSn",
            "options": ["활용능력 구분", "OA", "언어", "그래픽", "공학용", "기타"], "section": "컴퓨터활용능력"},
           {"sjh": "c", "label": "활용수준", "type": "select-one", "tag": "select", "name": "softwareSkill[0].softwareLevelCodeSn",
            "options": ["활용수준 선택", "특급", "고급", "중급", "초급", "입문"], "section": "컴퓨터활용능력"}]
    llm = ChooseLLM()
    rows = {r["f"]["sjh"]: r for r in web.plan(db, 9, web.fields_from(raw), provider=llm)}
    assert rows["a"]["value"] == "기타" and rows["c"]["value"] == "고급", rows
    choose = [p for p in llm.prompts if "pick" in p]
    assert len(choose) == 1 and "Tableau" in choose[0]
    rows = {r["f"]["sjh"]: r for r in web.plan(db, 9, web.fields_from(raw), use_ai=False)}
    assert rows["a"]["status"] == "ask"                      # AI 없이는 모르는 프로그램 구분을 지어내지 않는다


LICENSE_ROWS = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<div class="subject"><h2>자격증 / 면허증</h2><div id="rows">
 <div class="row"><button type="button" class="btn btn-icon btn-add"></button><button type="button" class="btn btn-icon btn-remove"></button>
  <input name="license[0].organization" title="발급기관"><input name="license[0].registNumber" title="등록번호"></div>
</div></div>
<div class="subject"><h2>수상경력</h2><div class="row"><button type="button" class="btn btn-icon btn-add"></button>
 <input name="award[0].awardName" title="상훈명"></div></div>
<script>
// 줄마다 「+」. 누르면 그 줄 뒤에 다음 번호 줄이 생긴다(최대 4건)
document.getElementById('rows').addEventListener('click', (e) => {
  if (!e.target.classList.contains('btn-add')) return;
  const all = document.querySelectorAll('#rows .row');
  if (all.length >= 4) return;
  const row = all[all.length - 1].cloneNode(true), n = all.length;
  for (const i of row.querySelectorAll('input')) { i.name = i.name.replace(/\\[\\d+\\]/, '[' + n + ']'); i.value = ''; i.removeAttribute('data-sjh'); }
  document.getElementById('rows').appendChild(row);
  e.target.style.display = 'none';   // 「+」는 마지막 줄에만 보인다(recruiter)
});
</script></body></html>"""


def test_plus_button_adds_rows_up_to_what_the_ledger_has(page, tmp_path):
    """장부 자격증이 5개인데 화면은 1줄: 같은 묶음의 「+」를 눌러 줄을 만든다. 사이트 최대(4건)에서 멈추고. 「+」가 마지막 줄에만 보여도 누를 때마다 다시 찾는다, 다른 묶음 「+」는 안 누른다."""
    fields = _open(page, tmp_path, LICENSE_ROWS)
    org = next(f for f in fields if f["name"] == "license[0].organization")["sjh"]
    added = page.evaluate("(s) => window.__sjh.addRows(s, 5, 'license')", org)
    assert added == 3
    assert page.evaluate("() => document.querySelectorAll('[name^=\"license[\"][name$=\"organization\"]').length") == 4
    assert page.evaluate("() => document.querySelectorAll('[name^=\"award[\"]').length") == 1


class IssuerLLM(ChooseLLM):
    def run(self, prompt):
        self.prompts.append(prompt)
        if "발급(시행)기관" in prompt:
            n = next(ln.split(":")[0] for ln in prompt.splitlines() if ln.endswith(": SQLD"))
            return Reply(text=json.dumps({"issuer": {n: "한국데이터산업진흥원"}}))
        return Reply(text=json.dumps({"map": {}, "pick": {}}))


def test_more_rows_and_public_issuer(client):
    """장부 자격증 2개 · 화면 1줄이면 「+」 1번을 알려 준다. 비어 있는 발급기관은 자격 이름만 AI 에 보내 채우고, 등록번호는 묻는다."""
    db = client.app.state.db
    db.execute("INSERT INTO postings(id, company, title) VALUES (10, '카타증권', '영업')")
    from app.services.ledger import items as ledger_items
    ledger_items.add(db, "자격증", {"자격증명": "SQLD", "취득일": "2025-12"})
    ledger_items.add(db, "자격증", {"자격증명": "컴퓨터활용능력 1급", "발급기관": "대한상공회의소"})
    db.commit()
    raw = [{"sjh": "o", "label": "발급기관", "type": "text", "tag": "input", "name": "license[0].organization", "section": "자격증 / 면허증"},
           {"sjh": "r", "label": "등록번호", "type": "text", "tag": "input", "name": "license[0].registNumber", "section": "자격증 / 면허증"}]
    llm = IssuerLLM()
    rows = web.plan(db, 10, web.fields_from(raw), provider=llm)
    by = {r["f"]["sjh"]: r for r in rows}
    assert by["o"]["value"] == "한국데이터산업진흥원" and by["o"]["status"] == "ready", by["o"]
    assert by["r"]["status"] == "ask"
    assert web.more_rows(db, rows) == [{"prefix": "license", "sjh": "r", "add": 1, "section": "자격증"}]
    assert not any("010" in p for p in llm.prompts)


def test_certificates_merge_aliases_sort_recent_first_and_lang_exam_columns(client):
    """같은 자격을 다른 이름으로 쓴 줄(SQLD · SQL개발자 (SQLD))은 하나로, 자격증은 최근 취득부터,
    한 줄에 여럿 적은 프로그램은 나눠 넣는다. 어학 응시일·등급(IH → Intermediate High)·등록번호 칸도 장부에서."""
    db = client.app.state.db
    db.execute("INSERT INTO postings(id, company, title) VALUES (11, '카타증권', '영업')")
    from app.services.ledger import items as ledger_items
    ledger_items.add(db, "자격증", {"자격증명": "SQLD", "취득일": "2025-12-12"})
    ledger_items.add(db, "자격증", {"자격증명": "정보처리기사", "취득일": "2023-06-01"})
    ledger_items.add(db, "자격증", {"자격증명": "SQL개발자 (SQLD)", "발급기관": "한국데이터산업진흥원"})
    ledger_items.add(db, "자격증", {"자격증명": "ADsP", "취득일": "2024-03-01"})
    ledger_items.add(db, "공인외국어시험", {"시험명": "OPIc", "언어": "영어", "점수": "IH", "취득일": "2025-01-10", "등록번호": "X1"})
    ledger_items.add(db, "데이터베이스", {"DBMS명": "MariaDB / MySQL / Oracle"})
    db.commit()
    from app.services.profile import resume
    items = resume.items(db)
    assert [r["자격증명"] for r in resume.rows_of(items, "자격증")] == ["SQLD", "ADsP", "정보처리기사"]
    assert resume.rows_of(items, "자격증")[0]["발급기관"] == "한국데이터산업진흥원"
    assert [r["프로그램명"] for r in resume.rows_of(items, "컴퓨터활용")] == ["MariaDB", "MySQL", "Oracle"]
    raw = [{"sjh": f"o{i}", "label": "발급기관", "type": "text", "tag": "input", "name": f"license[{i}].organization",
            "section": "자격증"} for i in range(3)]
    raw += [{"sjh": "rn", "label": "등록번호", "type": "text", "tag": "input", "name": "languageExam[0].registNumber", "section": "공인외국어시험"},
            {"sjh": "ed", "label": "응시일", "type": "text", "tag": "input", "name": "languageExam[0].examDate", "section": "공인외국어시험"},
            {"sjh": "gr", "label": "등급", "type": "select-one", "tag": "select", "name": "languageExam[0].gradeCode",
             "options": ["등급선택", "Advanced Low", "Intermediate High", "Intermediate Mid 3"], "section": "공인외국어시험"}]
    rows = {r["f"]["sjh"]: r for r in web.plan(db, 11, web.fields_from(raw), use_ai=False)}
    assert rows["o0"]["value"] == "한국데이터산업진흥원" and rows["o1"]["status"] != "ready"
    assert (rows["rn"]["value"], rows["gr"]["value"]) == ("X1", "Intermediate High")
    assert rows["ed"]["value"].startswith("2025")


def test_starred_labels_are_required(page, tmp_path):
    """「* 발급기관」처럼 별표나 required 표시가 붙은 이름표의 칸은 필수로 읽는다(남은 빈 칸을 셀 때 필수로 알려 줌)."""
    html = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<div class="row"><label class="title"><span class="required">*</span> 발급기관</label><input name="a" title="발급기관"></div>
<div class="row"><label class="title">★ 취득일</label><input name="b"></div>
<div class="row"><label class="title">등록번호</label><input name="c"></div>
</body></html>"""
    by = {f["name"]: f for f in _open(page, tmp_path, html)}
    assert by["a"]["required"] and by["b"]["required"] and not by["c"]["required"]


def test_description_textareas_fill_from_experience_story(client):
    """「교육내용」「본인역할」처럼 이력서 묶음 안의 짧은 이름표 긴 글 칸은 자소서 문항이 아니라 장부 칸이고,
    장부 줄에 그 칸이 비어 있으면 이어진 경험 카드 이야기로 채운다. 부트캠프 같은 가까운 교육 묶음 줄도 교육이수 칸에 들어간다."""
    db = client.app.state.db
    db.execute("INSERT INTO postings(id, company, title) VALUES (12, '카타증권', '영업')")
    db.execute("INSERT INTO experiences(id, title, situation, role, action, result) VALUES "
               "(70, '가나 SW 아카데미', '비전공자 대상 1년 과정', '교육생', 'Java·Spring 으로 웹 서비스 3개 개발', '우수 수료')")
    from app.services.ledger import items as ledger_items
    ledger_items.add(db, "부트캠프", {"과정명": "가나 SW 아카데미", "운영기관": "가나전자", "종료일": "2026-06"}, exp_id=70)
    db.commit()
    raw = [{"sjh": "n", "label": "교육명", "type": "text", "tag": "input", "name": "education[0].name", "section": "교육이수"},
           {"sjh": "o", "label": "교육기관", "type": "text", "tag": "input", "name": "education[0].organization", "section": "교육이수"},
           {"sjh": "c", "label": "교육내용", "type": "textarea", "tag": "textarea", "name": "education[0].content",
            "maxlength": 1000, "section": "교육이수"},
           {"sjh": "q", "label": "지원 동기를 작성해 주세요", "type": "textarea", "tag": "textarea", "maxlength": 1000, "section": "자기소개서"}]
    fields = web.fields_from(raw)
    kinds = {f.sjh: f.kind for f in fields}
    assert kinds["c"] == "text" and kinds["q"] == "essay"
    rows = {r["f"]["sjh"]: r for r in web.plan(db, 12, fields, use_ai=False)}
    assert rows["n"]["value"] == "가나 SW 아카데미" and rows["o"]["value"] == "가나전자"
    assert "Java·Spring" in rows["c"]["value"] and rows["c"]["status"] == "ready"


def test_period_fits_year_options():
    """사용기간 보기가 「N년」뿐이면 장부의 기간(2022-02 ~ 2022-07)·「2년 6개월」을 연수로 맞춘다."""
    opts = ["사용기간 선택", "1년", "2년", "3년", "10년", "10년이상"]
    f = web.WebField(sjh="p", label="사용기간", type="select-one", tag="select", options=opts)
    assert web._fit(f, "2022-02 ~ 2022-07") == "1년"
    assert web._fit(f, "2년 6개월") == "2년"
    assert web._fit(f, "2010.01 ~ 2024.01") == "10년이상"
    assert web._fit(f, "3년") == "3년"


def test_saving_essay_screen_adds_questions_to_saved_posting(client, tmp_path, page):
    """「지원하기」 뒤 자소서 화면에서 「공고로 저장」을 누르면 새 공고를 만들지 않고 저장해 둔 공고에 문항을 더한다."""
    db = client.app.state.db
    text = "가나증권 2027 상반기 리테일 인턴 채용. 지원 자격: 2027년 2월 졸업 예정자. 마감 2027-03-10. 우대: 투자자산운용사 보유자."
    r = client.post("/ext/posting", json={"url": "https://ganna.example/recruit/1", "title": "가나증권 리테일 인턴", "text": text},
                    headers=H).json()
    pid = r["pid"]
    assert "자소서 문항은 아직 없어요" in r["msg"]
    fields = _open(page, tmp_path, FORM)
    apply_url = "https://apply.ganna.example/step3"

    # 어느 공고인지 모르면(다른 사이트, 마지막 저장 공고도 모름) 새로 만들지 않고 고르게 한다
    j = client.post("/ext/posting", json={"url": apply_url, "text": "자기소개서 작성", "fields": fields}, headers=H).json()
    assert j["ok"] is False and j["pick"] and db.execute("SELECT COUNT(*) FROM postings").fetchone()[0] == 1

    # 마지막 저장 공고라도 그 회사 이름이 이 화면에 없으면 짐작으로 붙이지 않는다(다른 회사 공고에 문항이 들어가지 않게)
    db.execute("UPDATE postings SET company = '(주)가나증권' WHERE id = ?", (pid,))
    db.commit()
    j = client.post("/ext/posting", json={"url": "https://kt.recruiter.example/apply", "title": "다라그룹 채용",
                                          "text": "다라서비스 신입 채용 지원하기", "fields": fields, "last": pid}, headers=H).json()
    assert j["ok"] is False and j["pick"] and "「공고로 저장」" in j["msg"]
    assert db.execute("SELECT COUNT(*) FROM essay_questions WHERE posting_id = ?", (pid,)).fetchone()[0] == 0

    # 패널이 기억한 마지막 저장 공고로 더한다(화면에 그 회사 이름이 있을 때)
    j = client.post("/ext/posting", json={"url": apply_url, "text": "가나 증권 자기소개서 작성", "fields": fields, "last": pid},
                    headers=H).json()
    assert j["ok"] and j["pid"] == pid and j["essays"] == 2 and "자소서 문항 2개" in j["msg"]
    assert db.execute("SELECT COUNT(*) FROM postings").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM essay_questions WHERE posting_id = ?", (pid,)).fetchone()[0] == 2

    # 같은 지원 사이트는 이제 그 공고로 알아보고, 두 번 넣지 않는다
    j = client.post("/ext/posting", json={"url": apply_url, "text": "가나증권 자기소개서 작성", "fields": fields}, headers=H).json()
    assert j["pid"] == pid and j["essays"] == 0 and "이미" in j["msg"]
    assert db.execute("SELECT COUNT(*) FROM postings").fetchone()[0] == 1

    # 동생이 공고를 골랐는데 이 화면에 문항 칸이 없으면 새 공고를 만들지 않고 알린다
    j = client.post("/ext/posting", json={"url": "https://kt.recruiter.example/notice/9", "text": "다라서비스 채용 " * 30,
                                          "pid": pid}, headers=H).json()
    assert j["ok"] is False and "문항 칸을 못 찾았어요" in j["msg"]
    assert db.execute("SELECT COUNT(*) FROM postings").fetchone()[0] == 1

    # 동생이 「새 공고로 저장」을 고르면 칸이 있어도 공고로 저장한다
    j = client.post("/ext/posting", json={"url": "https://kt.recruiter.example/notice/9", "title": "다라그룹 채용",
                                          "text": "다라서비스 2026년 11월 신입 채용 IT 분야. 지원 자격 학사 이상. 마감 2026-12-06. " * 3,
                                          "fields": fields, "pid": "new"}, headers=H).json()
    assert j["ok"] and j["pid"] != pid and db.execute("SELECT COUNT(*) FROM postings").fetchone()[0] == 2


def test_same_company_and_title_merges_into_saved_posting(client, monkeypatch):
    """지원서 화면의 칸을 문항으로 못 알아봐 새 공고가 생겨도, 요건 카드의 회사·공고 이름이 같으면 먼저 저장한 공고에 문항만 더한다."""
    db = client.app.state.db
    db.execute("INSERT INTO postings(id, company, title) VALUES (7, '가나퓨처넷', '2027년 상반기 신입사원 채용(IT서비스 사업운영/지원)')")
    db.execute("INSERT INTO essay_questions(posting_id, no, text, char_limit) VALUES (7, 1, '지원 동기를 적어 주세요', 700)")
    db.commit()

    def fake_card(conn, pid, provider=None):
        conn.execute("UPDATE postings SET company = '가나퓨처넷', title = '2027년 상반기 신입사원 채용 (IT서비스 사업운영 / 지원)' WHERE id = ?", (pid,))
        for no, t in ((1, "지원 동기를 적어 주세요"), (2, "협업 경험을 적어 주세요")):
            conn.execute("INSERT INTO essay_questions(posting_id, no, text, char_limit) VALUES (?, ?, ?, 500)", (pid, no, t))
        conn.commit()
        return True
    monkeypatch.setattr(store, "make_card", fake_card)
    text = "가나퓨처넷 지원서 작성. 자기소개서 1. 지원 동기를 적어 주세요 (700자) 2. 협업 경험을 적어 주세요 (500자) " * 3
    j = client.post("/ext/posting", json={"url": "https://apply.gana.example/resume", "text": text}, headers=H).json()
    assert j["pid"] == 7 and j["essays"] == 1 and "새로 만들지 않고" in j["msg"]
    assert db.execute("SELECT COUNT(*) FROM postings").fetchone()[0] == 1
    assert [r[0] for r in db.execute("SELECT text FROM essay_questions WHERE posting_id = 7 ORDER BY no")] == \
        ["지원 동기를 적어 주세요", "협업 경험을 적어 주세요"]


RANGE = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<h3>고등학교</h3>
<div class="row"><div class="th">입학/졸업 연도 *</div>
 <div class="td"><select name="y1"><option value="">선택</option><option>2015년</option><option>2016년</option><option>2017년</option><option>2018년</option><option>2019년</option></select>
 <select name="m1"><option value="">선택</option>""" + "".join(f"<option>{m}월</option>" for m in range(1, 13)) + """</select>
 <span>~</span>
 <select name="y2"><option value="">선택</option><option>2015년</option><option>2016년</option><option>2017년</option><option>2018년</option><option>2019년</option></select>
 <select name="m2"><option value="">선택</option>""" + "".join(f"<option>{m}월</option>" for m in range(1, 13)) + """</select></div></div>
<div class="row"><div class="th">휴대폰</div><div class="td"><input name="p1"> - <input name="p2"> - <input name="p3"></div></div>
</body></html>"""


def test_range_separator_splits_start_and_end(page, tmp_path, client):
    """「입학/졸업 연도 [년][월] ~ [년][월]」: 「~」는 이름표가 아니고, 앞 두 칸은 입학, 뒤 두 칸은 졸업으로 읽어 연·월을 고른다.
    전화번호 칸 사이 「-」는 기간으로 보지 않는다."""
    fields = _open(page, tmp_path, RANGE)
    by = {f["name"]: f["label"].rstrip(" *") for f in fields}
    assert by["y1"] == by["m1"] == "입학 연도" and by["y2"] == by["m2"] == "졸업 연도"
    assert "시작" not in by["p2"] and "종료" not in by["p2"] and "~" not in "".join(by.values())
    db = client.app.state.db
    db.execute("INSERT INTO postings(id, company, title) VALUES (5, '자차증권', '영업')")
    for k, v in (("high_school", "가나고등학교"), ("hs_admission", "2015-03"), ("hs_graduation", "2018-02")):
        db.execute("INSERT INTO profile_fields(key, value, status) VALUES (?, ?, 'ok')", (k, v))
    db.commit()
    rows = {r["f"]["name"]: r for r in web.plan(db, 5, web.fields_from(fields), use_ai=False)}
    assert [rows[n]["value"] for n in ("y1", "m1", "y2", "m2")] == ["2015년", "3월", "2018년", "2월"]


def test_period_halves_without_slash():
    from app.services.profile import resume
    assert resume.key_by_label("재학기간 시작", "고등학교") == "r.고등학교.1.입학일"
    assert resume.key_by_label("재학기간 종료", "고등학교") == "r.고등학교.1.졸업일"
    assert resume.key_by_label("근무기간 종료", "경력사항") == "r.직장경력.1.퇴사일"
    assert resume.key_by_label("졸업 연도", "대학교") == "r.대학교.1.졸업일"


def test_review_live_side_cards_have_gap_and_plain_step_names():
    """모의 심사 실시간 화면: 오른쪽 칸 카드 사이를 띄우고, 단계 이름은 「각자 읽기」로 쉽게(설명은 ?)."""
    from pathlib import Path
    from app.services.review import panel
    root = Path(__file__).resolve().parents[1]
    assert ".arena > div { display: flex; flex-direction: column; gap: 20px;" in (root / "app/static/app.css").read_text(encoding="utf-8")
    html = (root / "app/templates/review_live.html").read_text(encoding="utf-8")
    assert "혼자 심사" not in html and "rounds.items()" in html
    assert panel.ROUND_LABEL[1] == "각자 읽기" and set(panel.ROUND_TIP) == set(panel.ROUND_LABEL)


def test_fix_prompt_keeps_original_content():
    """고친 문장은 원래 구절을 살려 짚은 곳만 고친다. 새로 알려 준 사실도 원래 구절을 갈아 끼우지 않는다."""
    from app.services.review import panel, quick
    p = panel.fix_prompt("P", [{"n": 1, "quote": "q", "title": "t", "detail": "d"}], "", "새 사실")
    assert panel.KEEP_RULE in p and "원래 구절의 내용은 살린 채" in p
    assert "원래 구절을 손보는 것이지 새로 쓰는 게 아니다" in quick.INSTRUCTIONS


def test_hidden_copy_textarea_is_not_an_essay(tmp_path, page):
    """공고 화면의 주소 복사용 칸(화면 밖·투명)은 자소서 문항 칸으로 읽지 않는다. 진짜 문항 칸만 읽는다."""
    html = """<html><body><h1>다라서비스 신입 채용</h1>
    <textarea style="position:absolute;left:-9999px;top:0;width:200px;height:50px" aria-label="공유할 주소를 복사해 주세요">https://x</textarea>
    <textarea style="opacity:0;width:200px;height:50px" aria-label="이 공고에 대해 하고 싶은 말을 적어 주세요"></textarea>
    <label for="q1">지원 동기를 적어 주세요 (700자)</label><textarea id="q1" maxlength="700" style="width:400px;height:120px"></textarea>
    </body></html>"""
    fields = _open(page, tmp_path, html)
    got = [f.label for f in web.fields_from(fields) if f.kind == "essay"]
    assert got == ["지원 동기를 적어 주세요 (700자)"]


ROWS5 = """<!doctype html><html><head><meta charset="utf-8"></head><body style="height:2000px">
<table>
 <tr><th>성명</th><td><input name="a1"></td></tr>
 <tr><th>영문 성명</th><td><input name="a2"></td></tr>
 <tr><th>학교명</th><td><input name="a3"></td></tr>
 <tr><th>전공</th><td><input name="a4"></td></tr>
 <tr><th>취득일</th><td><input name="a5"></td></tr>
</table>%s</body></html>"""


def _items(fields, vals):
    by = {f["name"]: f for f in fields}
    return [{"sjh": by[k]["sjh"], "value": v} for k, v in vals.items()]


def test_fill_stops_the_moment_a_person_touches_the_page(page, tmp_path):
    """앱이 채우는 동안 동생이 화면을 누르면(진짜 누름) 그 칸부터 멈추고 남은 칸은 「human」으로 돌려준다. 앱이 누르는 건 안 멈춤."""
    fields = _open(page, tmp_path, ROWS5 % "")
    items = _items(fields, {"a1": "가나다", "a2": "GANADA", "a3": "가나대학교", "a4": "경영학", "a5": "2020.02"})
    page.evaluate("(items) => { window.__p = window.__sjh.fillSteps(items, true); }", items)
    page.wait_for_timeout(500)
    page.mouse.click(5, 1500)          # 사람 누름
    res = page.evaluate("() => window.__p")
    vals = list(res.values())
    assert vals[0] == "ok" and "human" in vals, res
    assert vals[-1] == "human"
    assert page.eval_on_selector("[name=a5]", "e => e.value") == ""      # 멈춘 뒤 칸은 안 건드림
    # 다시 부르면(「이어서 채우기」) 남은 칸부터 들어간다
    rest = [it for it in items if res[it["sjh"]] == "human"]
    res2 = page.evaluate("(items) => window.__sjh.fillSteps(items, true)", rest)
    assert set(res2.values()) == {"ok"}, res2


def test_fill_does_not_type_under_an_open_modal(page, tmp_path):
    """사이트가 띄운 창(모달)이 있으면 칸을 넣지 않고 「blocked」로 멈춘다. 창을 닫으면 이어서 넣는다."""
    modal = """<div id="m" role="dialog" aria-modal="true" style="position:fixed;inset:20% 20%;background:#fff;border:1px solid #000;z-index:10">
    <p>지원 전 꼭 읽어 주세요</p><button onclick="document.getElementById('m').remove()">닫기</button></div>"""
    fields = _open(page, tmp_path, ROWS5 % modal)
    items = _items(fields, {"a1": "가나다", "a2": "GANADA"})
    res = page.evaluate("(items) => window.__sjh.fillSteps(items, true)", items)
    assert set(res.values()) == {"blocked"}, res
    assert page.eval_on_selector("[name=a1]", "e => e.value") == ""
    page.click("text=닫기")
    res = page.evaluate("(items) => window.__sjh.fillSteps(items, true)", items)
    assert set(res.values()) == {"ok"}, res


def test_field_covered_by_a_dim_layer_is_blocked(page, tmp_path):
    """role 없는 덮개(화면 전체 반투명 층)가 칸을 가리면 그 칸 앞에서 멈춘다."""
    dim = """<div class="dim" style="position:fixed;inset:0;background:rgba(0,0,0,.4);z-index:50"></div>"""
    fields = _open(page, tmp_path, ROWS5 % dim)
    res = page.evaluate("(items) => window.__sjh.fillSteps(items, true)", _items(fields, {"a1": "가나다"}))
    assert set(res.values()) == {"blocked"}, res


def test_search_popup_opens_once_and_closes_when_nothing_matches(page, tmp_path):
    """검색 창은 칸 하나에 한 번만 연다. 못 고르면 앱이 연 창을 닫아 다음 칸이 막히지 않고, 같은 칸을 또 열지 않는다."""
    html = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<table><tr><th>학교명</th><td><input name="sch" readonly><button type="button" onclick="openPop()">학교검색</button></td></tr>
<tr><th>전공</th><td><input name="maj"></td></tr></table>
<div id="pop" class="popup" style="display:none;position:fixed;inset:10%;background:#fff;z-index:9">
 <input id="q" type="text"><button type="button" onclick="find()">검색</button><ul id="res"></ul>
 <button type="button" onclick="document.getElementById('pop').style.display='none'">닫기</button></div>
<script>window.opened = 0;
function openPop(){ window.opened++; document.getElementById('pop').style.display='block'; }
function find(){ document.getElementById('res').innerHTML = '<li><a href="#">가나대학교 (서울)</a></li><li><a href="#">가나대학교 (부산)</a></li>'; }
</script></body></html>"""
    fields = _open(page, tmp_path, html)
    items = _items(fields, {"sch": "가나대학교", "maj": "경영학"})
    page.evaluate("() => { const b = document.querySelector('[name=sch]'); b.setAttribute('data-sjh-search', '1'); }")
    res = page.evaluate("(items) => window.__sjh.fillSteps(items, true)", items)
    by = {f["name"]: f["sjh"] for f in fields}
    assert res[by["sch"]] == "many" and res[by["maj"]] == "ok", res
    assert page.evaluate("() => document.getElementById('pop').style.display") == "none"   # 앱이 연 창은 닫음
    page.evaluate("(items) => window.__sjh.fillSteps(items, true)", items[:1])
    assert page.evaluate("() => window.opened") == 1                                         # 같은 칸은 다시 안 염


def test_date_is_retyped_in_the_shape_the_site_keeps(page, tmp_path):
    """글자 틀이 「2020.02」를 지우는 화면이면 다른 모양(2020-02 …)으로 다시 넣고, 먹힌 모양을 요령으로 돌려준다."""
    html = ROWS5 % """<script>document.querySelector('[name=a5]').addEventListener('change', e => {
      if (!/^\\d{4}-\\d{2}$/.test(e.target.value)) setTimeout(() => { e.target.value = ''; }, 50); });</script>"""
    fields = _open(page, tmp_path, html)
    res = page.evaluate("(items) => window.__sjh.fillSteps(items, true)", _items(fields, {"a5": "2020.02"}))
    assert set(res.values()) == {"ok"}, res
    assert page.eval_on_selector("[name=a5]", "e => e.value") == "2020-02"
    tips = page.evaluate("() => window.__sjh.tips()")
    assert len(tips) == 1 and next(iter(tips)).startswith("date:") and list(tips.values()) == ["dash"]


DLG = """(() => {   // panel.js inject() 의 MAIN 세계 알림창 가로채기와 같은 코드
    const on = () => document.documentElement.dataset.sjhRun === "1";
    const note = (kind, m) => { const h = document.documentElement, old = JSON.parse(h.dataset.sjhDlg || "[]");
      old.push([kind, String(m)]); h.dataset.sjhDlg = JSON.stringify(old.slice(-10)); };
    const A = window.alert, C = window.confirm;
    window.alert = function (m) { if (on()) { note("alert", m); return undefined; } return A.apply(this, arguments); };
    window.confirm = function (m) { if (on()) { note("confirm", m); return false; } return C.apply(this, arguments); };
})()"""


def test_site_confirm_stops_the_fill_and_alert_does_not(page, tmp_path):
    """채우는 동안 사이트 alert 는 글만 남기고 넘어가고, confirm 은 「아니요」로 두고 그 칸 뒤에서 멈춘다."""
    script = """<script>
document.querySelector('[name=a1]').addEventListener('change', () => alert('저장되었습니다'));
document.querySelector('[name=a2]').addEventListener('change', e => { if (!confirm('학력 정보를 지울까요?')) e.target.dataset.kept = '1'; });
</script>"""
    fields = _open(page, tmp_path, ROWS5 % script)
    assert 'world: "MAIN"' in (Path(__file__).resolve().parent.parent / "app/extension/panel.js").read_text(encoding="utf-8")
    page.evaluate(DLG)
    items = _items(fields, {"a1": "가나다", "a2": "GANADA", "a3": "가나대학교"})
    res = page.evaluate("(items) => window.__sjh.fillSteps(items, true)", items)
    vals = list(res.values())
    assert vals[:2] == ["ok", "ok"] and vals[2] == "confirm", res
    assert page.eval_on_selector("[name=a2]", "e => e.dataset.kept") == "1"          # confirm 은 「아니요」
    assert page.evaluate("() => window.__sjh.dialogs()") == [["alert", "저장되었습니다"], ["confirm", "학력 정보를 지울까요?"]]
    # 채우지 않을 땐 원래 알림창 그대로(가로채지 않음)
    assert page.evaluate("() => document.documentElement.dataset.sjhRun") is None


def test_fields_inside_open_shadow_dom_are_read_and_filled(page, tmp_path):
    """웹 컴포넌트(열린 shadow DOM) 안쪽 칸도 읽고 채운다."""
    html = """<!doctype html><html><head><meta charset="utf-8"></head><body><h3>인적사항</h3><x-form></x-form>
<script>customElements.define('x-form', class extends HTMLElement { constructor() { super();
  this.attachShadow({mode: 'open'}).innerHTML = '<label for="n">성명</label><input id="n" name="nm">'; } });</script></body></html>"""
    fields = _open(page, tmp_path, html)
    nm = next(f for f in fields if f["name"] == "nm")
    assert nm["label"] == "성명"
    res = page.evaluate("(s) => window.__sjh.fillSteps([{sjh: s, value: '가나다'}], true)", nm["sjh"])
    assert res == {nm["sjh"]: "ok"}
    assert page.evaluate("() => document.querySelector('x-form').shadowRoot.querySelector('input').value") == "가나다"


def test_banned_marks_in_essay_rules_are_left_out_of_resume_values(client):
    """자소서 규칙 「가운뎃점 쓰지 않기」는 지원서 이력서 값에도: 가운뎃점은 쉼표로. 보기 칸·자소서 문항은 그대로."""
    from app.db.settings import set_setting
    from app.services.postings import rules
    db = client.app.state.db
    db.execute("INSERT INTO postings(id, company, title) VALUES (7, '파하증권', '영업')")
    db.commit()
    set_setting(db, rules.GLOBAL_KEY, "가운뎃점 쓰지 않기")
    web.remember(db, "교육 내용", "Python·SQL ・ 엑셀 실습")
    web.remember(db, "활용 분야", "OA·사무")
    raw = [{"sjh": "t1", "label": "교육 내용", "type": "text", "tag": "input", "name": "x1"},
           {"sjh": "t2", "label": "활용 분야", "type": "select-one", "tag": "select", "name": "x2", "options": ["선택", "OA·사무", "개발"]}]
    rows = {r["f"]["sjh"]: r for r in web.plan(db, 7, web.fields_from(raw), use_ai=False)}
    assert rows["t1"]["value"] == "Python, SQL, 엑셀 실습", rows
    assert rows["t2"]["value"] == "OA·사무"
    set_setting(db, rules.GLOBAL_KEY, "")
    rows = {r["f"]["sjh"]: r for r in web.plan(db, 7, web.fields_from(raw), use_ai=False)}
    assert rows["t1"]["value"] == "Python·SQL ・ 엑셀 실습"   # 규칙이 없으면 그대로


def test_label_shared_by_many_fields_is_not_remembered_or_used(client):
    """이름표를 못 찾아 여러 칸(글 칸·라디오)이 화면 제목 「지원서 작성」을 같이 받으면, 그 이름표로 기억한 값은 쓰지도 새로 남기지도 않는다."""
    from app.db.settings import get_setting, set_setting
    from app.services.apply import web
    db = client.app.state.db
    db.execute("INSERT INTO postings(id, company, title) VALUES (7, '가나증권', 'IB')")
    set_setting(db, web.ANSWERS, {web.norm_label("지원서 작성"): "WRONG"})
    db.commit()
    fields = [{"sjh": "a", "label": "지원서 작성", "type": "text", "tag": "input", "section": "지원서 작성"},
              {"sjh": "b", "label": "지원서 작성", "type": "radio", "tag": "input", "options": ["해당", "해당없음"]}]
    rows = client.post("/ext/plan", json={"pid": 7, "url": "https://apply.example.test/f", "fields": fields}, headers=H).json()["rows"]
    assert all(r["value"] != "WRONG" for r in rows)
    client.post("/ext/typed", json={"confirmed": True, "pid": 7, "label": "지원서 작성", "value": "NEW", "kind": "text", "type": "text"}, headers=H)
    assert get_setting(db, web.ANSWERS)[web.norm_label("지원서 작성")] == "WRONG"


def test_site_dropdown_reads_options_after_a_miss_and_skips_header_menus(page, tmp_path):
    """사이트가 만든 펼침 목록: 맞는 보기가 없으면 고르지 않고 목록을 닫으며, 본 보기 글은 다음 읽기 때 보기로 보낸다.
    머리글 메뉴의 펼침 단추는 칸이 아니다. 이미 고른 단추는 값으로 읽는다."""
    html = """<!doctype html><meta charset="utf-8"><header><div class="ant-dropdown-trigger">내 정보 ▾</div></header>
    <div class="blk"><div class="label">병역사항</div>
      <div class="ant-dropdown-trigger" id="mil"><span>병역구분</span></div></div>
    <div class="blk"><div class="label">보훈여부</div>
      <div class="ant-dropdown-trigger" id="vet"><span>비대상</span></div></div>
    <script>
    document.getElementById("mil").addEventListener("click", () => {
      let p = document.getElementById("pop");
      if (!p) { p = document.createElement("div"); p.id = "pop"; p.className = "ant-dropdown";
        p.innerHTML = '<ul role="menu"><li role="menuitem">군필</li><li role="menuitem">미필</li><li role="menuitem">면제</li></ul>';
        document.body.appendChild(p); }
      p.classList.remove("ant-dropdown-hidden");
    });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") document.getElementById("pop").classList.add("ant-dropdown-hidden"); });
    </script><style>.ant-dropdown-hidden{display:none}</style>"""
    f = tmp_path / "d.html"
    f.write_text(html, encoding="utf-8")
    page.goto(f.as_uri())
    page.add_script_tag(path=str(CONTENT))
    got = {x["label"]: x for x in page.evaluate("() => window.__sjh.scan('t')")}
    assert set(got) == {"병역사항", "보훈여부"}
    assert got["병역사항"]["value"] == "" and got["병역사항"]["options"] == [] and got["병역사항"]["tag"] == "select"
    assert got["보훈여부"]["value"] == "비대상"
    res = page.evaluate("(s) => window.__sjh.fillSteps([{sjh: s, value: '병역필'}], false, {})", got["병역사항"]["sjh"])
    assert res[got["병역사항"]["sjh"]] == "nomatch"
    assert page.evaluate("() => getComputedStyle(document.getElementById('pop')).display") == "none"
    again = {x["label"]: x for x in page.evaluate("() => window.__sjh.scan('t')")}
    assert again["병역사항"]["options"] == ["병역구분", "군필", "미필", "면제"] and again["병역사항"]["value"] == ""


def test_posting_page_frame_fields_are_not_essays(client, tmp_path, page):
    """공고 화면 바닥글의 주소 표시 글 칸·머리글 검색창은 지원서 칸이 아니다. 글만 있는 공고는 그대로 공고로 저장된다."""
    html = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<header><input type="search" placeholder="제목과 내용으로 검색할 수 있어요."></header>
<main><h1>컨설팅부문 인턴 채용</h1><p>가나컨설팅 2027 인턴 채용. 지원 자격: 2027년 졸업 예정자. 마감 2027-03-10.</p></main>
<footer role="contentinfo"><button>개인정보 처리방침</button><button>이메일무단수집거부</button>
<textarea disabled>서울특별시 가나구 가나로 1, 2-8F ⓒ 2026 Copyright 가나컨설팅</textarea></footer>
</body></html>"""
    fields = _open(page, tmp_path, html)
    assert fields == []
    text = "가나컨설팅 2027 인턴 채용. 지원 자격: 2027년 졸업 예정자. 마감 2027-03-10. 담당 업무: 데이터 분석 컨설팅 지원."
    j = client.post("/ext/posting", json={"url": "https://ganna.example/job/7", "title": "컨설팅부문 인턴",
                                          "text": text, "fields": fields}, headers=H).json()
    assert j["ok"] and j["pid"]


def test_unknown_essay_screen_can_still_be_saved_as_posting(client, tmp_path, page):
    """앱이 문항 화면으로 봐도 동생이 「공고로 저장」(pid new)을 누르면 공고로 저장한다."""
    fields = _open(page, tmp_path, FORM)
    text = ("가나증권 2027 상반기 리테일 인턴 채용. 지원 자격: 2027년 2월 졸업 예정자. 마감 2027-03-10. "
            "담당 업무: 리테일 영업 지원, 고객 상담 보조, 투자 상품 자료 정리. 우대: 투자자산운용사 보유자. ") * 2
    j = client.post("/ext/posting", json={"url": "https://ganna.example/recruit/9", "text": text, "fields": fields},
                    headers=H).json()
    assert j["ok"] is False and j["pick"] and "「공고로 저장」" in j["msg"]
    j = client.post("/ext/posting", json={"url": "https://ganna.example/recruit/9", "text": text, "fields": fields,
                                          "pid": "new"}, headers=H).json()
    assert j["ok"] and j["pid"]
