"""여러 채용 사이트 모양의 연습 지원서(tests/sites/*.html)를 처음부터 끝까지 돌린다: 화면 읽기 → 앱이 칸 짝·값 정하기 →
「차례대로 하기」로 넣기 → 화면 다시 읽어 이어 넣기. 칸마다 data-expect(그림자 안 칸은 그 웹 컴포넌트의 data-want)에 적힌 값이 들어가야 하고(빈 값이면 건드리지 않아야 함),
비밀번호·동의·제출은 절대 건드리지 않는다. 새 사이트 모양을 만나면 이 폴더에 html 하나를 더하면 된다(값은 모두 가짜).

data-expect 의 {name}·{email_id} 같은 자리는 아래 PERSON 값으로 바꾼다. AI 는 부르지 않는다(이름표 규칙만으로 되는지 본다)."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services.ledger import items as ledger_items
from tests.fixtures import FAKE_EMAIL, FAKE_NAME, FAKE_PHONE
from tests.test_apply import CONTENT, DLG, H, page  # noqa: F401  (page 는 fixture)

SITES = sorted((Path(__file__).parent / "sites").glob("*.html"))
PERSON = {"name": FAKE_NAME, "email": FAKE_EMAIL, "email_id": FAKE_EMAIL.split("@")[0],
          "email_domain": FAKE_EMAIL.split("@")[1], "phone": FAKE_PHONE}


def seed(db) -> None:
    """모든 연습 지원서가 쓰는 같은 가짜 장부. 같은 것을 다른 묶음에 나눠 적은 줄(수상·공모전 수상, 자격증·국가기술자격)도 일부러 둔다."""
    db.execute("INSERT INTO postings(id, company, title) VALUES (1, '가나증권', 'IB 인턴')")
    db.executemany("INSERT INTO profile_fields(key, value) VALUES (?, ?)",
                   [("name", FAKE_NAME), ("phone", FAKE_PHONE), ("email", FAKE_EMAIL), ("birth", "1999.01.05")])
    add = lambda sec, d: ledger_items.add(db, sec, d)
    add("고등학교", {"학교명": "가나고등학교", "입학일": "2015-03", "졸업일": "2018-02"})
    add("대학교", {"학교명": "가나대학교", "전공": "경영학과", "입학일": "2018-03", "졸업일": "2024-02", "평점": "3.95", "만점": "4.5"})
    add("자격증", {"자격증명": "투자자산운용사", "발급기관": "금융투자협회", "취득일": "2024-05"})
    add("국가기술자격", {"자격명": "정보처리기사", "발급기관": "한국산업인력공단", "취득일": "2023-06"})
    add("국가공인민간자격", {"자격명": "SQL개발자 (SQLD)", "발급기관": "한국데이터산업진흥원"})
    add("자격증", {"자격증명": "SQLD", "취득일": "2022-12"})
    add("공인외국어시험", {"언어": "영어", "시험명": "TOEIC", "점수": "905", "응시일": "2024-03"})
    add("인턴경력", {"회사명": "다라증권", "부서": "리서치센터", "시작일": "2023-07", "종료일": "2023-08", "담당업무": "산업 자료 정리"})
    add("수상", {"상훈명": "가나 투자 공모전 대상", "수상일": "2023-11"})
    add("공모전 수상", {"공모전명": "가나 투자 공모전 대상", "주최기관": "가나경제신문", "기여내용": "기업 가치 평가 모형"})
    add("공모전 수상", {"공모전명": "다라 데이터 해커톤 우수상", "주최기관": "다라재단", "수상일": "2022-08"})
    # 이름표를 못 찾아 화면 제목을 받은 칸에 예전에 적은 값: 이런 이름표로 기억한 값은 어느 칸에도 넣지 않아야 한다
    from app.db.settings import set_setting
    from app.services.apply import web
    set_setting(db, web.ANSWERS, {web.norm_label("지원서 작성"): "WRONG"})
    db.commit()


def _scan(page) -> tuple[list[dict], dict]:
    """모든 프레임에 content.js 를 붙여 읽는다(패널이 하는 것처럼). 칸 → 프레임."""
    fields, where = [], {}
    for i, fr in enumerate(page.frames):
        if not fr.evaluate("() => !!window.__sjh"):
            fr.add_script_tag(path=str(CONTENT))
        for f in fr.evaluate("(b) => window.__sjh.scan(b)", f"f{i}"):
            fields.append(f)
            where[f["sjh"]] = fr
    return fields, where


def _outline(page) -> list[dict]:
    return [o for fr in page.frames if (o := fr.evaluate("() => window.__sjh ? window.__sjh.outline() : null"))]


def _lines(client, fr, r: dict) -> int:
    """패널 fill_lines 와 같은 차례: 줄 적기 덩어리에서 장부 줄마다 구분 고르기 → 덩어리만 다시 읽기 → 앱이 값 → 채우기 → 저장 단추."""
    box = fr.evaluate("([g, b, x]) => window.__sjh.lineBox(g, b, x)", [r["sjh"], r["line_btn"], r.get("line_gated", True)])
    assert box, "줄 적기 덩어리를 못 찾았어요"
    n = lambda x: "".join(ch for ch in (x or "") if ch not in " -.()·,/").lower()
    done = 0
    for e in r["lines"]:
        if fr.evaluate("([b, e]) => window.__sjh.listed(b, e)", [box, e]):
            continue
        if r.get("line_gated", True):
            g = fr.evaluate("([b, w]) => window.__sjh.gate(b, w)", [box, e["words"]])
            if isinstance(g, dict) and g.get("many"):
                pick = client.post("/ext/gatepick", json={"pid": 1, "line": e, "options": g["many"]}, headers=H).json()["pick"]
                g = fr.evaluate("([b, w]) => window.__sjh.gate(b, w)", [box, [pick]]) if pick else "many"
            assert g == "ok", (e, g, fr.evaluate("() => [document.querySelector('.ant-dropdown')?.className, document.body.innerText.slice(0, 400)]"))
        fs = fr.evaluate("(b) => window.__sjh.scan('f', b)", box)
        gate = next((f["sjh"] for f in fs if f.get("gate")), "")
        j = client.post("/ext/line", json={"pid": 1, "fields": fs, "line": e, "gate": gate}, headers=H).json()
        ready = [x for x in j["rows"] if x["status"] == "ready" and x["sjh"] != gate]
        if not ready:
            break
        res = fr.evaluate("(items) => window.__sjh.fillSteps(items, false, {})",
                          [{"sjh": x["sjh"], "value": x["value"], "hint": x.get("hint")} for x in ready])
        if any(res.get(x["sjh"]) != "ok" for x in ready):
            break
        if fr.evaluate("([b, x]) => window.__sjh.pressRow(b, x)", [r["line_btn"], box]) != "ok":
            break
        done += 1
    return done


def _run(client, page, site: Path) -> list[dict]:
    page.add_init_script(DLG)
    page.goto(site.as_uri())
    seen: dict[tuple, dict] = {}   # 칸마다 앱이 정한 것(이미 적힌 뒤의 「filled」 말고)
    for turn in range(4):   # 패널처럼: 읽기 → (줄 더하기) → 넣기 → 다시 읽어 새로 켜진 칸 넣기
        fields, where = _scan(page)
        j = client.post("/ext/plan", json={"pid": 1, "url": "https://apply.example.test/form", "fields": fields,
                                           "outline": _outline(page)}, headers=H).json()
        assert j["ok"], j
        rows = j["rows"]
        for r in rows:   # 칸 표시(sjh)는 읽을 때마다 새로 붙어서 이름표·묶음·순번으로 센다
            k = (r["label"], r.get("section"), sum(1 for x in rows[: rows.index(r)] if x["label"] == r["label"]))
            if r["status"] != "filled" or k not in seen:
                seen[k] = r
        if j.get("more") and turn == 0:   # 패널도 처음 읽을 때 한 번만 줄을 더 만든다
            for m in j["more"]:
                if m.get("btn"):
                    where[m["sjh"]].evaluate("([b, n]) => window.__sjh.rowBtn(b, n)", [m["btn"], m["add"]])
                else:
                    where[m["sjh"]].evaluate("([s, n, p]) => window.__sjh.addRows(s, n, p)", [m["sjh"], m["add"], m["prefix"]])
            continue
        lines = [r for r in rows if r["status"] == "ready" and r.get("lines") and r.get("line_btn")]
        ready = [r for r in rows if r["status"] == "ready" and r not in lines]
        if not ready and not lines:
            break
        done = 0
        for fr in {id(where[r["sjh"]]): where[r["sjh"]] for r in ready}.values():
            items = [{"sjh": r["sjh"], "value": r["value"], "hint": r.get("hint")} for r in ready if where[r["sjh"]] is fr]
            res = fr.evaluate("(items) => window.__sjh.fillSteps(items, true, {})", items)
            done += sum(v == "ok" for v in res.values())
        for r in lines:   # 패널처럼 다른 칸을 다 넣은 뒤에
            done += _lines(client, where[r["sjh"]], r)
        if not done:
            break
    return list(seen.values())


def _expected(page) -> list[tuple[str, str, str]]:
    """(칸 이름, 기대 값, 지금 값). 체크 칸은 "true"/"false"."""
    out = []
    for fr in page.frames:
        out += fr.evaluate("""() => [...document.querySelectorAll('[data-expect]')].map((e) => [
            e.id || e.name || e.getAttribute('aria-label') || e.outerHTML.slice(0, 60), e.dataset.expect,
            e.type === 'checkbox' || e.type === 'radio' ? String(e.checked) : 'value' in e ? (e.value || '') : (e.dataset.value || '')]).concat(
            [...document.querySelectorAll('[data-want]')].filter((h) => h.shadowRoot).map((h) => [
            h.getAttribute('label') || h.tagName, h.dataset.want, (h.shadowRoot.querySelector('input,select,textarea') || {}).value || '']))""")
    return [(n, want.format(**PERSON), got) for n, want, got in out]


class FakeMapLLM:
    """가짜 화면 지도 AI. 개요 글을 읽고 「성명」 칸, 「자격증/수상」 줄 적기 덩어리(구분 펼침 목록 + 「입력사항 저장」),
    제출·임시 저장 단추만 짚는다. 나머지는 모른다고(지도에 없음) 해서 규칙이 맡는지 본다."""
    name, model = "fake", "fake-map"

    def __init__(self):
        self.prompts: list[str] = []

    def available(self):
        return True, None

    # 덩어리 이름표 → (장부 묶음, 구분 칸을 짚을지). 진짜 AI 처럼 구분 칸을 안 짚는 덩어리도 있다(앱이 알아서 찾아야 함)
    GROUPS = {"자격증/수상": (["자격증", "수상"], True), "학력": (["고등학교", "대학교"], False), "인턴 경력": (["인턴경력"], False)}

    def run(self, prompt: str):
        import json
        import re
        from app.services.llm.providers import Reply
        self.prompts.append(prompt)
        if "보기:" in prompt:   # 구분 보기 고르기: 값은 안 오고 보기만 온다
            opts = prompt.split("보기:", 1)[1].splitlines()[0].split(" | ")
            pick = next((o.strip() for o in opts if "4년" in o), None)
            return Reply(text=json.dumps({"pick": pick}, ensure_ascii=False), input_tokens=10, output_tokens=5)
        out = {"fields": {}, "groups": [], "never": []}
        if "화면 개요:" in prompt:
            stack: list[tuple[int, str]] = []
            groups: list[dict] = []
            for ln in prompt.split("화면 개요:", 1)[1].splitlines():
                ind = len(ln) - len(ln.lstrip())
                t = ln.strip()
                g = groups[-1] if groups and ind > groups[-1]["ind"] else None
                if m := re.match(r"\[(G\d+)\]", t):
                    while stack and stack[-1][0] >= ind:
                        stack.pop()
                    stack.append((ind, m[1]))
                    continue
                if m := re.match(r"(F\d+) · ", t):
                    if "「성명」" in t:
                        out["fields"][m[1]] = "name"
                    elif "수료생" in t:   # 회사만 묻는 질문: 진짜 AI 처럼 「내 자료에 없음」(null)
                        out["fields"][m[1]] = None
                    if g and g["gated"] and "펼침목록" in t and "gate" not in g:
                        g["gate"] = m[1]
                if m := re.match(r"(B\d+) 단추 「(.*?)」", t):
                    if re.search(r"제출|임시", m[2]):
                        out["never"].append(m[1])
                    elif g and "저장" in m[2]:
                        g.setdefault("button", m[1])
                if t.startswith("글: ") and t[3:] in self.GROUPS and stack:
                    box_ind, box = next(((i, b) for i, b in reversed(stack) if i < ind), stack[-1])
                    ledger, gated = self.GROUPS[t[3:]]
                    groups.append({"box": box, "ind": box_ind, "ledger": ledger, "gated": gated})
            for g in groups:
                if g.get("button"):
                    out["groups"].append({"box": g["box"], "ledger": g["ledger"], "repeat": "entry_save", "button": g["button"],
                                          "gate": g.get("gate"), "gate_words": {s: s for s in g["ledger"]}})
        return Reply(text=json.dumps(out, ensure_ascii=False), input_tokens=len(prompt) // 2, output_tokens=20)


@pytest.fixture(params=["rules", "map"])
def mode(request, monkeypatch):
    """AI 없이 규칙만(rules) / 가짜 화면 지도 AI 와 함께(map). 연습 지원서는 둘 다에서 맞아야 한다."""
    if request.param == "map":
        from app.services.apply import formmap
        fake = FakeMapLLM()
        monkeypatch.setattr(formmap, "pick_provider", lambda conn, purpose: fake)
        return fake
    return None


@pytest.mark.parametrize("site", SITES, ids=lambda p: p.stem)
def test_practice_application_forms(client, page, site, mode):
    seed(client.app.state.db)
    rows = _run(client, page, site)
    wrong = [(n, want, got) for n, want, got in _expected(page) if want != got]
    plan = [(r["label"], r.get("section"), r["status"], r["key"], r["value"]) for r in rows]
    assert not wrong, f"{site.name}: 틀린 칸 {wrong}\n앱 계획 {plan}"
    for fr in page.frames:
        assert not fr.evaluate("() => !!window.__submitted"), "제출·저장·다음 버튼을 눌렀어요"
        assert fr.evaluate("() => [...document.querySelectorAll('input[type=password]')].every((e) => !e.value)")


def test_screen_skeleton_keeps_structure_but_no_values(client, page, tmp_path):
    """「이 화면 구조 보내기」: 칸·이름표·창 구조는 남기고, 칸 값·숨은 값·주소 물음표·스크립트, 글 속 이메일·긴 숫자,
    내 이름 같은 내 값은 뺀다. 그림자 안 칸도 템플릿으로 남는다. 파일은 데이터 폴더 outputs/화면구조 에만."""
    db = client.app.state.db
    db.execute("INSERT INTO profile_fields(key, value) VALUES ('name', ?)", (FAKE_NAME,))
    db.commit()
    html = f"""<!doctype html><html><head><meta charset="utf-8"><script>var token = "abc";</script></head><body>
    <p>{FAKE_NAME}님 환영합니다 · 문의 help@gana.example · 전화 02-1234-5678</p>
    <label for="n">성명</label><input id="n" name="nm" value="{FAKE_NAME}">
    <input type="hidden" name="csrf" value="SECRET123">
    <textarea name="e1">제 지원 동기는</textarea>
    <a href="/apply?id=9988776&token=zz">다음</a><x-f></x-f>
    <script>customElements.define("x-f", class extends HTMLElement {{ connectedCallback() {{
      this.attachShadow({{mode: "open"}}).innerHTML = '<label>학교명</label><input value="가나대학교">'; }} }});</script>
    </body></html>"""
    f = tmp_path / "s.html"
    f.write_text(html, encoding="utf-8")
    page.goto(f.as_uri())
    page.fill("#n", FAKE_NAME)
    page.add_script_tag(path=str(CONTENT))
    sk = page.evaluate("() => window.__sjh.skeleton()")
    out = sk["html"]
    assert "성명" in out and 'name="nm"' in out and 'shadowrootmode="open"' in out and "학교명" in out
    for bad in ("SECRET123", "제 지원 동기는", "help@gana.example", "1234-5678", "token", "9988776", "가나대학교"):
        assert bad not in out, bad
    j = client.post("/ext/skeleton", json={"frames": [sk | {"url": "https://apply.gana.example/form"}]}, headers=H).json()
    assert j["ok"] and j["files"][0].startswith("apply.gana.example_")
    saved = (Path(j["dir"]) / j["files"][0]).read_text(encoding="utf-8")
    assert FAKE_NAME not in saved and "성명" in saved
    assert Path(j["dir"]).parts[-2:] == ("outputs", "화면구조")


ESSAY_PAGE = """<!doctype html><meta charset="utf-8"><h3>자기소개서</h3>
<div class="q"><p>학업·프로젝트에서 AI를 활용하여 문제를 해결한 경험을 기술해 주세요. <span class="req">*</span></p>
  <div class="box"><textarea name="q1"></textarea><div class="cnt"><span>0</span>/800</div></div></div>
<div class="q"><p>지원 동기를 적어 주세요 (최대 500자) *</p><div class="box"><textarea name="q2"></textarea></div></div>
<div class="q"><p>입사 후 포부를 적어 주세요. *</p><div class="box"><textarea name="q3"></textarea><em>0 / 1,000 bytes</em></div></div>
"""


def test_essay_limit_from_counter_and_label(client, page, tmp_path):
    """maxlength 없이 칸 옆 「0/800」으로만 글자 수를 보여 주는 지원서도 글자 수를 가져온다. 이름표 끝 필수 표시(*)는 문항에서 뗀다.
    바이트로 세는 표시는 글자 수가 아니라 비워 둔다. 전에 글자 수 없이 들어온 같은 문항은 글자 수만 채운다."""
    db = client.app.state.db
    seed(db)
    db.execute("INSERT INTO essay_questions(posting_id, no, text, char_limit, source) VALUES "
               "(1, 1, '학업·프로젝트에서 AI를 활용하여 문제를 해결한 경험을 기술해 주세요. *', NULL, 'paste')")
    db.commit()
    f = tmp_path / "essay.html"
    f.write_text(ESSAY_PAGE, encoding="utf-8")
    page.goto(f.as_uri())
    fields, _ = _scan(page)
    assert client.post("/ext/plan", json={"pid": 1, "url": "https://apply.example.test/form", "fields": fields}, headers=H).json()["ok"]
    got = [tuple(r) for r in db.execute("SELECT no, text, char_limit FROM essay_questions WHERE posting_id = 1 ORDER BY no")]
    assert got == [(1, "학업·프로젝트에서 AI를 활용하여 문제를 해결한 경험을 기술해 주세요.", 800),
                   (2, "지원 동기를 적어 주세요", 500),
                   (3, "입사 후 포부를 적어 주세요.", None)]


def test_calendar_fields_pick_by_clicking_and_fall_back(client, page):
    """누르면 달력이 뜨는 읽기 전용 날짜 칸: 장부에 날짜가 있으면 앱이 달력을 열어 연도 → 월 → 일을 누르고(몇십 년 전 생년월일, 월만 고르는 달력),
    장부 값이 없으면 직접 고르게 짚는다. 일이 없는 값(2023-07)은 일 달력에 1일로 지어 넣지 않는다. 글자로 치는 날짜 칸은 그대로 글자로 넣는다."""
    seed(client.app.state.db)
    rows = _run(client, page, Path(__file__).parent / "sites" / "date_picker.html")
    by = {r["label"]: r for r in rows}
    assert by["생년월일"]["status"] == "ready" and by["생년월일"]["value"] == "1999-01-05" and by["생년월일"]["picker"]
    assert by["지원 가능일"]["status"] == "ask" and by["지원 가능일"]["picker"]
    assert not page.evaluate("() => [...document.querySelectorAll('.ant-picker-dropdown')].some((p) => !p.className.includes('hidden'))"), "달력이 열린 채 남았어요"
    # 일이 없는 값으로 일 달력을 만나면 고르지 않고 닫는다
    page.goto((Path(__file__).parent / "sites" / "date_picker.html").as_uri())
    page.add_script_tag(path=str(CONTENT))
    fields = page.evaluate("() => window.__sjh.scan('t')")
    birth = next(f for f in fields if f["label"] == "생년월일")
    res = page.evaluate("(s) => window.__sjh.fillSteps([{sjh: s, value: '1999-01'}], true, {})", birth["sjh"])
    assert res[birth["sjh"]] == "nomatch"
    assert page.evaluate("() => document.querySelector('[data-mode=date] input').value") == ""
    assert not page.evaluate("() => [...document.querySelectorAll('.ant-picker-dropdown')].some((p) => !p.className.includes('hidden'))")


def test_entry_rows_follow_the_form_map(client, page, monkeypatch):
    """화면 지도가 「자격증/수상」을 구분 → 칸 → 「입력사항 저장」 덩어리로 짚으면, 장부 자격증·수상 줄마다 구분을 고르고 칸을 채워
    저장 단추를 눌러 한 줄씩 쌓는다. 이미 쌓인 줄(정보처리기사)은 건너뛰고, 임시 저장·제출은 누르지 않는다. AI 에는 값이 가지 않는다."""
    from app.services.apply import formmap
    from app.services.profile import resume
    fake = FakeMapLLM()
    monkeypatch.setattr(formmap, "pick_provider", lambda conn, purpose: fake)
    db = client.app.state.db
    seed(db)
    rows = _run(client, page, Path(__file__).parent / "sites" / "entry_rows.html")
    gate = next(r for r in rows if r.get("lines"))
    assert "자격증" in gate["why"] and "수상" in gate["why"] and "개" in gate["why"]
    items = resume.items(db)
    certs = [r["자격증명"] for r in resume.rows_of(items, "자격증")]
    awards = [r["상훈명"] for r in resume.rows_of(items, "수상")]
    saved = page.evaluate("() => [...document.querySelectorAll('#saved li')].map((l) => [l.dataset.kind, l.textContent])")
    got_c = [t for k, t in saved if k == "자격증"]
    got_a = [t for k, t in saved if k == "수상"]
    alias = {"SQLD": "SQL 개발자"}   # 화면에 다른 이름으로 이미 쌓인 줄
    assert len(got_c) == len(certs) and all(any(c in t or alias.get(c, "\0") in t for t in got_c) for c in certs), saved
    assert not any("SQLD" in t for t in got_c), "이름만 다른 이미 쌓인 줄(SQL 개발자)을 또 넣었어요"
    assert len(got_a) == len(awards) and all(any(a in t for t in got_a) for a in awards), saved
    assert sum("정보처리기사" in t for t in got_c) == 1, "이미 쌓인 줄을 또 넣었어요"
    assert not page.evaluate("() => !!window.__submitted"), "임시 저장·제출을 눌렀어요"
    sent = "\n".join(fake.prompts)
    for v in ["투자자산운용사", "금융투자협회", "가나 투자 공모전 대상", FAKE_NAME, FAKE_EMAIL, FAKE_PHONE]:
        assert v not in sent, f"AI 에 값 {v} 이 갔어요"


def test_honest_reasons_when_the_app_does_not_know(client):
    """모르는 칸은 「자료에 없어요」가 아니라 「앱이 이 칸이 무엇을 묻는지 못 알아봤어요」, 알아봤는데 값이 비면 「내 이력의 … 비어 있어요」."""
    from app.services.apply import web
    db = client.app.state.db
    seed(db)
    fields = web.fields_from([
        {"sjh": "a", "label": "좋아하는 색깔", "type": "text"},
        {"sjh": "b", "label": "봉사활동명", "type": "text", "section": "봉사활동"},
    ])
    rows = {r["f"]["sjh"]: r for r in web.plan(db, 1, fields, use_ai=False)}
    assert rows["a"]["why"].startswith("앱이 이 칸이 무엇을 묻는지 못 알아봤어요")
    assert "내 자료에 없어요" not in rows["a"]["why"]
    assert rows["b"]["status"] in ("ask", "none")


def test_school_and_ungated_rows_follow_the_form_map(client, page, monkeypatch):
    """진짜 AI 가 학력 덩어리의 구분 칸을 안 짚어도(학교 칸은 구분을 골라야 나옴) 덩어리 안 유일한 펼침 목록을 구분 칸으로 삼아
    고등학교·대학교 줄을 쌓는다. 「대학교(2,3년)·대학교(4년)」처럼 보기가 여럿이면 앱이 그 줄에 맞는 하나를 고른다.
    구분 없이 칸이 다 보이는 인턴 경력 덩어리는 채우고 저장을 줄 수만큼 되풀이한다. 처음 보는 화면은 지도를 기억해 두 번 묻지 않는다."""
    from app.services.apply import formmap
    fake = FakeMapLLM()
    monkeypatch.setattr(formmap, "pick_provider", lambda conn, purpose: fake)
    db = client.app.state.db
    seed(db)
    _run(client, page, Path(__file__).parent / "sites" / "edu_rows.html")
    edu = page.evaluate("() => [...document.querySelectorAll('#edu-saved li')].map((l) => [l.dataset.kind, l.textContent])")
    assert [k for k, _ in edu] == ["고등학교", "대학교(4년)"], edu
    assert "가나고등학교" in edu[0][1] and "가나대학교" in edu[1][1] and "경영학과" in edu[1][1], edu
    intern = page.evaluate("() => [...document.querySelectorAll('#intern-saved li')].map((l) => l.textContent)")
    assert len(intern) == 1 and "다라증권" in intern[0] and "리서치센터" in intern[0], intern
    assert not page.evaluate("() => !!window.__submitted")
    maps = [p for p in fake.prompts if "화면 개요:" in p]
    sent = "\n".join(fake.prompts)
    for v in ["가나고등학교", "가나대학교", "경영학과", "다라증권", "2018-03", FAKE_NAME]:
        assert v not in sent, f"AI 에 값 {v} 이 갔어요"
    assert len(maps) <= 3, f"같은 화면 지도를 {len(maps)}번 물었어요"


def test_plan_answers_at_once_and_maps_in_the_background(client, monkeypatch):
    """처음 보는 화면: /ext/plan 은 AI 를 기다리지 않고 규칙으로 바로 답하고(mapping), 지도가 오면 다음 읽기부터 지도를 쓴다."""
    from app.services import jobs
    from app.services.apply import formmap
    import threading
    gate = threading.Event()

    class Slow(FakeMapLLM):
        def run(self, prompt):
            gate.wait(10)
            return super().run(prompt)
    fake = Slow()
    monkeypatch.setattr(formmap, "pick_provider", lambda conn, purpose: fake)
    monkeypatch.setattr(jobs, "SYNC", False)
    seed(client.app.state.db)
    fields = [{"sjh": "a1", "label": "성명", "type": "text", "tag": "input"},
              {"sjh": "a9", "label": "좋아하는 색깔", "type": "text", "tag": "input"}]   # 규칙이 모르는 칸이 있어야 AI 를 부른다
    outline = [{"url": "https://apply.example.test/form", "boxes": [{"id": "x1", "parent": ""}],
                "items": [{"t": "x", "text": "성명", "box": "x1"}, {"t": "f", "sjh": "a1", "box": "x1"}, {"t": "f", "sjh": "a9", "box": "x1"}]}]
    body = {"pid": 1, "url": "https://apply.example.test/form", "fields": fields, "outline": outline}
    j = client.post("/ext/plan", json=body, headers=H).json()
    assert j["mapping"] is True and j["mapped"] is False
    gate.set()
    for _ in range(100):
        if not any(k.startswith("formmap:") and not v["done"] for k, v in jobs.JOBS.items()):
            break
        threading.Event().wait(0.05)
    j = client.post("/ext/plan", json=body, headers=H).json()
    assert j["mapping"] is False and j["mapped"] is True


def test_same_form_on_another_company_site_reuses_the_map(client, monkeypatch):
    """같은 이력서 솔루션을 쓰는 다른 회사 지원서: 칸·단추·덩어리가 같으면 회사 이름 같은 화면 글이 달라도 지도를 다시 묻지 않는다.
    칸이 하나라도 다르면 새로 묻는다."""
    from app.services.apply import formmap
    fake = FakeMapLLM()
    monkeypatch.setattr(formmap, "pick_provider", lambda conn, purpose: fake)
    seed(client.app.state.db)
    fields = [{"sjh": "a1", "label": "성명", "type": "text", "tag": "input"},
              {"sjh": "a9", "label": "좋아하는 색깔", "type": "text", "tag": "input"}]   # 규칙이 모르는 칸이 있어야 AI 를 부른다

    def plan(url, company, extra=False):
        fs = fields + ([{"sjh": "a2", "label": "취미", "type": "text", "tag": "input"}] if extra else [])
        items = [{"t": "x", "text": f"{company} 2026 신입 채용", "box": "x1"}, {"t": "x", "text": "성명", "box": "x1"}, {"t": "f", "sjh": "a1", "box": "x1"},
                 {"t": "f", "sjh": "a9", "box": "x1"}]
        items += [{"t": "f", "sjh": "a2", "box": "x1"}] if extra else []
        outline = [{"url": url, "boxes": [{"id": "x1", "parent": ""}], "items": items}]
        return client.post("/ext/plan", json={"pid": 1, "url": url, "fields": fs, "outline": outline}, headers=H).json()

    assert plan("https://a-corp.recruiter.example.test/apply", "가나 회사")["mapped"]
    assert plan("https://b-corp.recruiter.example.test/apply", "다라 회사")["mapped"]
    assert len([p for p in fake.prompts if "화면 개요:" in p]) == 1
    assert plan("https://c-corp.recruiter.example.test/apply", "마바 회사", extra=True)["mapped"]
    assert len([p for p in fake.prompts if "화면 개요:" in p]) == 2


def _company_form(company: str, labels: list[str], host: str):
    """같은 이력서 솔루션 꼴: 「기본 정보」 덩어리에 칸들, 회사 이름 글은 화면마다 다르다."""
    fields = [{"sjh": f"s{i}", "label": lab, "type": "text", "tag": "input"} for i, lab in enumerate(labels)]
    items = [{"t": "x", "text": f"{company} 2026 신입 채용", "box": "top"}, {"t": "x", "text": "기본 정보", "box": "basic"}]
    items += [{"t": "f", "sjh": f"s{i}", "box": "basic"} for i in range(len(labels))]
    items += [{"t": "b", "id": "bx1", "text": "제출하기", "box": "top"}]
    url = f"https://{host}/apply"
    outline = [{"url": url, "boxes": [{"id": "top", "parent": ""}, {"id": "basic", "parent": "top"}], "items": items}]
    return {"pid": 1, "url": url, "fields": fields, "outline": outline}


BASE = ["성명", "영문 성명", "생년월일", "휴대폰", "이메일", "주소", "상세 주소", "병역", "보훈 대상", "장애 여부"]


def test_similar_form_reuses_the_map_and_asks_only_new_fields(client, monkeypatch):
    """같은 솔루션 다른 회사: 칸 하나 이름이 바뀌고 하나가 더 있으면 옛 지도를 옮기고 그 두 칸이 든 덩어리만 작게 묻는다.
    칸이 똑같으면 묻지 않고(버튼도 기다리지 않음), 아주 다르면 처음부터 다 묻는다."""
    from app.services.apply import formmap
    fake = FakeMapLLM()
    monkeypatch.setattr(formmap, "pick_provider", lambda conn, purpose: fake)
    seed(client.app.state.db)
    maps = lambda: [p.split("화면 개요:", 1)[1] for p in fake.prompts if "화면 개요:" in p]

    j = client.post("/ext/plan", json=_company_form("가나", BASE, "a.recruiter.example.test"), headers=H).json()
    assert j["mapped"] and len(maps()) == 1

    j = client.post("/ext/plan", json=_company_form("다라", BASE, "b.recruiter.example.test"), headers=H).json()
    assert j["mapped"] and not j["mapping"] and len(maps()) == 1, "칸이 같은데 또 물었어요"

    near = BASE[:7] + ["병역 사항"] + BASE[8:] + ["취미"]   # 이름 바뀐 칸 하나 + 새 칸 하나
    j = client.post("/ext/plan", json=_company_form("마바", near, "c.recruiter.example.test"), headers=H).json()
    assert j["mapped"] and len(maps()) == 2
    small = maps()[-1]
    assert "「병역 사항」" in small and "「취미」" in small
    assert "「성명」" not in small and "「휴대폰」" not in small, "옛 지도에 있던 칸까지 다시 보냈어요"
    row = next(r for r in j["rows"] if r["label"] == "성명")
    assert row["status"] == "ready"

    far = ["좋아하는 책", "존경하는 인물", "인생 좌우명", "특기", "취미", "봉사 시간", "희망 연봉", "입사 가능일", "추천인", "지원 경로"]
    j = client.post("/ext/plan", json=_company_form("사아", far, "d.other.example.test"), headers=H).json()
    assert len(maps()) == 3 and all(f"「{x}」" in maps()[-1] for x in far)


def _form(fields: list[dict]):
    items = [{"t": "x", "text": "지원서", "box": "top"}] + [{"t": "f", "sjh": f["sjh"], "box": "top"} for f in fields]
    url = "https://careers.example.test/apply"
    return {"pid": 1, "url": url, "fields": fields, "outline": [{"url": url, "boxes": [{"id": "top", "parent": ""}], "items": items}]}


def test_company_only_question_says_so_honestly(client, monkeypatch):
    """AI 지도가 보고 「내 자료에 없음」이라 한 칸(사내 아카데미 수료 여부)은 「못 알아봤어요」가 아니라 「이 회사만 묻는 질문」."""
    from app.services.apply import formmap
    fake = FakeMapLLM()
    monkeypatch.setattr(formmap, "pick_provider", lambda conn, purpose: fake)
    seed(client.app.state.db)
    fields = [{"sjh": "a1", "label": "성명", "type": "text", "tag": "input"},
              {"sjh": "a2", "label": "가나 Academy 우수 수료생 여부", "type": "radio", "tag": "input", "options": ["예", "아니오"]}]
    j = client.post("/ext/plan", json=_form(fields), headers=H).json()
    row = next(r for r in j["rows"] if "수료생" in r["label"])
    assert j["mapped"] and row["why"].startswith("이 회사만 묻는 질문이라 내 자료에 없어요. 골라 주면"), row["why"]


def test_no_ai_wait_when_only_consents_are_left(client, monkeypatch):
    """처음 보는 화면이라도 이미 다 적혔고 남은 게 동의 체크뿐이면 AI 를 부르지 않고 기다리게 하지 않는다."""
    from app.services.apply import formmap
    fake = FakeMapLLM()
    monkeypatch.setattr(formmap, "pick_provider", lambda conn, purpose: fake)
    seed(client.app.state.db)
    fields = [{"sjh": "a1", "label": "성명", "type": "text", "tag": "input", "value": "가짜"},
              {"sjh": "a2", "label": "지원경로", "type": "text", "tag": "input", "value": "공식 채용 홈페이지"},
              {"sjh": "a3", "label": "개인정보 수집 및 이용에 동의합니다.", "type": "checkbox", "tag": "input"}]
    j = client.post("/ext/plan", json=_form(fields), headers=H).json()
    assert not j["mapping"] and not fake.prompts


def test_stale_marks_do_not_hide_fields_from_the_map(page):
    """사이트가 같은 요소를 다른 모양으로 다시 그려, 앞서 읽을 때 칸 표시를 붙인 요소가 이제 칸들을 감싸는 덩어리가 되어도
    다시 읽으면 화면 개요에 칸이 다 들어간다(옛 표시 안의 칸이 빠져 지도에 칸 10개만 갔던 우리FIS 마지막 화면)."""
    page.goto((Path(__file__).parent / "sites" / "entry_rows.html").as_uri())
    page.add_script_tag(path=str(CONTENT))
    first = page.evaluate("() => window.__sjh.scan('f').length")
    page.evaluate("() => document.getElementById('lines').setAttribute('data-sjh', 'fold_s9')")   # 옛 표시가 덩어리에 남음
    fs = page.evaluate("() => window.__sjh.scan('f')")
    o = page.evaluate("() => window.__sjh.outline()")
    got = {i["sjh"] for i in o["items"] if i["t"] == "f"}
    assert len(fs) == first and {f["sjh"] for f in fs} <= got, (len(fs), len(got))
    assert not page.evaluate("() => document.getElementById('lines').hasAttribute('data-sjh')")
