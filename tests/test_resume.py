"""이력서 항목 = 중심 장부의 줄: 장부 AI 가 문단을 표준표 줄로, 동생이 고친 줄 유지, 지원서 칸과 짝 맞추기, 검색 창으로 고르는 칸."""

import json

from app.services.apply import web
from app.services.llm.providers import Reply
from app.services.profile import resume
from tests.fixtures import FAKE_PHONE
from tests.test_apply import CONTENT, _open, page  # noqa: F401  (브라우저 fixture)


class LedgerLLM:
    """중심 장부 AI 흉내: 문단 낱말 → 표준표 줄(v3 모양)."""
    name = "claude"
    model = "fake"
    RULES = [
        ("가나고등학교", {"section": "고등학교", "fields": {"학교명": "가나고등학교", "계열": "인문계", "소재지": "서울"}}),
        ("다라대학교", {"section": "대학교", "fields": {"학교명": "다라대학교", "계열": "상경계열", "주야구분": "주간",
                                                  "휴대전화": "x"}}),
        ("육군", {"section": "병역사항", "fields": {"병역구분": "군필", "군별": "육군", "계급": "병장"}}),
    ]

    def __init__(self):
        self.prompts = []

    def available(self):
        return True, None

    def run(self, prompt):
        import re
        self.prompts.append(prompt)
        out = {"paragraphs": [], "new": [], "updates": []}
        paras = re.findall(r"^\[(p\d+)\] \([^)]*\)[^\n]*\n(.*?)(?=\n\n\[p\d+\]|\Z)", prompt, re.M | re.S)
        if "「경험」을 정리" in prompt[:80]:   # 두 번째 읽기(경험 정리): 엑셀 문단은 인턴 경험(E1)
            for ref, text in paras:
                out["paragraphs"].append({"p": ref, "to": "E1" if "엑셀" in text else None})
            return Reply(text=json.dumps(out, ensure_ascii=False))
        job = next((f"R{i}" for i in re.findall(r"^R(\d+) \[직장경력\]", prompt, re.M)), None)
        for ref, text in paras:
            rule = next((r for w, r in self.RULES if w in text), None)
            if rule:
                n = f"N{len(out['new']) + 1}"
                out["new"].append({"ref": n, **rule})
                out["paragraphs"].append({"p": ref, "to": n})
            elif "엑셀" in text and job:
                out["paragraphs"].append({"p": ref, "to": job})
                out["updates"].append({"to": job, "fields": {"회사명": "가나데이터", "부서": "분석팀"}})
            else:
                out["paragraphs"].append({"p": ref, "to": None, "why": "안내문"})
        return Reply(text=json.dumps(out, ensure_ascii=False))


def _cards(db):
    """경험 카드 4개와 장부 줄. 4번은 장부가 묶음을 안 줘서 추가 경험으로."""
    from app.services.ledger import items as li
    db.executemany("INSERT INTO experiences(id, title, period, role, action, category, status) VALUES (?, ?, ?, ?, ?, ?, 'ok')", [
        (1, "가나데이터 분석팀 인턴", "2024.01 ~ 2024.06", "인턴", "고객 데이터를 엑셀로 정리했어요", "경력·인턴"),
        (2, "투자 공모전 우수상", "2023.11", "팀장", "리포트를 썼어요", "공모전·수상"),
        (3, "영어 회화 스터디", "2023", "", "주 2회 영어로 토론", "자격·어학·교육"),
        (4, "마라톤 완주", "2022.10", "", "10km 완주", "기타")])
    li.add(db, "직장경력", {"회사명": "가나데이터", "부서": "분석팀", "직급": "인턴", "고용형태": "인턴", "입사일": "2024-01",
                        "퇴사일": "2024-06", "담당업무": "고객 데이터 정리"}, 1)
    li.add(db, "공모전 수상", {"공모전명": "투자 아이디어 공모전", "주최기관": "다라증권", "수상일": "2023-11", "등급": "우수상"}, 2)
    li.add(db, "수상", {"상훈명": "투자 아이디어 공모전 우수상", "수여기관": "다라증권"}, 2)
    li.add(db, "외국어활용능력", {"언어": "영어", "회화수준": "중", "독해수준": "상"}, 3)
    li.place_orphans(db)
    db.commit()


def test_catalog_has_every_group():
    from app.services.profile import resume_catalog as cat
    assert len(cat.GROUPS) == 20 and len(cat.SECTIONS) > 250
    for name in ("고등학교 출결", "검정고시", "연봉정보", "서포터즈", "기자단", "워킹홀리데이", "국가기술자격",
                 "AI 활용능력", "학술논문", "오픈소스 기여", "KPI 실적", "코딩테스트", "갈등해결경험", "보훈사항",
                 "희망연봉", "추천인", "병적증명서", "추가 경험"):
        assert name in cat.SECTIONS
    assert cat.col_for("직장경력", "근무처") == "회사명" and cat.col_for("수상", "수상명") == "상훈명"
    assert cat.col_for("교육이수", "이수시간") == "교육시간"


def test_key_for_reads_recruit_names_and_labels():
    k = resume.key_for
    assert k("career[1].leavingDate", "", "") == "r.직장경력.2.퇴사일"
    assert k("career[0].careerCriteriaCodeSn", "고용형태", "") == "r.직장경력.1.고용형태"
    assert k("project[0].clientName", "", "") == "r.프로젝트.1.발주처"
    assert k("languageSkill[0].speakingLevelCodeSn", "", "") == "r.외국어활용능력.1.회화수준"
    assert k("license[0].registNumber", "", "") == "r.자격증.1.등록번호"
    assert k("education[0].time", "", "") == "r.교육이수.1.교육시간"
    assert k("graduateSchool[0].degreeTypeCode", "", "") == "r.대학원.1.학위"
    assert k("college[0].collegeMajor[0].majorName", "", "") == "r.대학교.1.전공"
    assert k("", "상훈명", "수상 경력") == "r.수상.1.상훈명"
    assert k("", "근무기간", "경력사항", 1) == "r.직장경력.1.입사일" and k("", "근무기간", "경력사항", 2) == "r.직장경력.1.퇴사일"
    assert k("", "회사명", "경력사항", 2) == "r.직장경력.2.회사명"
    assert k("", "봉사시간", "봉사활동 > 봉사") == "r.봉사활동.1.봉사시간"
    assert k("", "기수", "대외활동 > 서포터즈") == "r.서포터즈.1.기수"
    assert k("", "결석일수", "고등학교 출결") == "r.고등학교 출결.1.결석일수"
    assert k("", "성명", "인적사항") is None


def test_every_card_is_in_the_table_and_user_edits_survive_rebuild(db):
    _cards(db)
    db.execute("INSERT INTO profile_fields(key, value) VALUES ('phone', ?)", (FAKE_PHONE,))
    db.commit()
    assert resume.stale(db)
    resume.build(db, LedgerLLM())
    assert not resume.stale(db)
    it = resume.items(db)
    assert it["직장경력"][0]["회사명"] == "가나데이터" and it["직장경력"][0]["_exp"] == 1
    assert it["공모전 수상"][0]["_exp"] == 2 and it["외국어활용능력"][0]["독해수준"] == "상"
    extra = it["추가 경험"]
    assert [e["경험명"] for e in extra] == ["마라톤 완주"] and extra[0]["시작일"] == "2022-10"
    cov = resume.coverage(db)
    assert cov["cards"] == 4 and cov["inside"] == 4 and not cov["missing"]
    # 동생이 고친 줄은 처음부터 다시 읽어도 남고, 지운 줄은 살아나지 않는다
    resume.save_item(db, it["직장경력"][0]["_id"], "직장경력", it["직장경력"][0] | {"부서": "데이터팀"})
    resume.delete_item(db, it["공모전 수상"][0]["_id"])
    resume.rebuild(db, LedgerLLM())
    it = resume.items(db)
    live = [x for x in it["직장경력"] if x["_source"] != "hidden"]
    assert len(live) == 1 and live[0]["부서"] == "데이터팀" and live[0]["_source"] == "user"
    assert all(x["_source"] == "hidden" for x in it["공모전 수상"])


def test_auto_sections_from_profile(db):
    db.executemany("INSERT INTO profile_fields(key, value) VALUES (?, ?)", [
        ("high_school", "가나고등학교"), ("hs_admission", "2015-03"), ("hs_graduation", "2018-02"),
        ("school", "다라대학교"), ("major", "경제학"), ("admission", "2018-03"), ("gpa", "3.9/4.5"), ("hobby", "등산"),
        ("cert", json.dumps({"name": "투자자산운용사", "date": "2024-05"}, ensure_ascii=False))])
    db.commit()
    resume.refresh_auto(db)
    it = resume.items(db)
    assert it["고등학교"][0]["학교명"] == "가나고등학교" and it["대학교"][0]["평점"] == "3.9"
    assert it["대학교"][0]["만점"] == "4.5" and it["취미"][0]["취미명"] == "등산"
    assert it["자격증"][0]["자격증명"] == "투자자산운용사"
    assert resume.value(it, "r.고등학교.1.입학일") == "2015-03"
    assert resume.value(it, "r.자격증.1.취득일") == "2024-05"


def test_web_plan_uses_resume_items(db):
    _cards(db)
    db.execute("INSERT INTO postings(id, company, title) VALUES (5, '자차증권', '리테일')")
    db.commit()
    raw = [{"sjh": "a", "label": "회사명", "type": "text", "name": "career[0].company", "section": "경력사항"},
           {"sjh": "b", "label": "입사일", "fmt": "YM", "type": "text", "name": "career[0].entranceDate", "section": "경력사항"},
           {"sjh": "c", "label": "퇴사일", "fmt": "YMD", "type": "text", "name": "career[0].leavingDate", "section": "경력사항"},
           {"sjh": "d", "label": "재직여부", "type": "radio", "name": "career[0].working", "options": ["재직중", "퇴사"], "section": "경력사항"},
           {"sjh": "e", "label": "회사명", "type": "text", "name": "career[1].company", "section": "경력사항"},
           {"sjh": "f", "label": "상훈명", "type": "text", "name": "", "section": "수상 경력"},
           {"sjh": "g", "label": "회화", "tag": "select", "type": "select", "name": "languageSkill[0].speakingLevelCodeSn",
            "options": ["선택", "상", "중", "하"], "section": "외국어"},
           {"sjh": "h", "label": "자격증명", "type": "text", "name": "license[0].name", "section": "자격증", "search": "자격증검색"},
           {"sjh": "i", "label": "근무처", "type": "text", "name": "", "section": "경력 사항"},
           {"sjh": "j", "label": "근무처", "type": "text", "name": "", "section": "경력 사항"},
           {"sjh": "k", "label": "학교명", "type": "text", "name": "graduateSchool[0].name", "section": "학력 > 대학원"},
           {"sjh": "l", "label": "희망연봉", "type": "text", "name": "", "section": "희망근무조건"}]
    rows = {r["f"]["sjh"]: r for r in web.plan(db, 5, web.fields_from(raw), use_ai=False)}
    assert rows["a"]["value"] == "가나데이터" and rows["a"]["key_label"] == "직장경력 1 회사명"
    assert rows["b"]["value"] == "2024.01" and rows["c"]["value"] == "2024.06.01"
    assert rows["d"]["value"] == "퇴사"
    assert rows["e"]["status"] == "none" and "직장경력은 1개" in rows["e"]["why"]   # 장부에 없는 두 번째 경력은 묻지 않는다
    assert rows["f"]["value"] == "투자 아이디어 공모전 우수상"
    assert rows["g"]["value"] == "중"
    assert rows["h"]["status"] == "none" and rows["h"]["f"]["search"] == "자격증검색"
    assert rows["k"]["status"] == "none" and "대학원" in rows["k"]["why"]           # 대학원 이력이 없으면 건너뜀
    assert rows["l"]["status"] == "ask"                                            # 직접 적는 묶음은 묻는다
    assert rows["i"]["value"] == "가나데이터" and rows["j"]["key"] == "r.직장경력.2.회사명"


def test_resume_page_and_edit(client):
    db = client.app.state.db
    r = client.get("/resume")
    assert r.status_code == 200 and "이력서 항목" in r.text and "고등학교 출결" in r.text and "추가 경험" in r.text
    r = client.post("/resume/save", data={"_section": "수상", "상훈명": "교내 경제 논술 대상", "수여기관": "가나대학교",
                                         "수상일": "2022-10"}, follow_redirects=True)
    assert "교내 경제 논술 대상" in r.text
    item = resume.items(db)["수상"][0]
    assert item["_source"] == "user"
    r = client.post(f"/resume/item/{item['_id']}/delete", follow_redirects=True)
    assert "교내 경제 논술 대상" not in r.text


POPUP = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<h3>자격증</h3>
<div class="row"><label for="lic">자격증명</label><input id="lic" name="license[0].name" readonly><button type="button" id="open">자격증검색</button></div>
<div class="modal" id="m" style="display:none"><input id="q" type="text"><button type="button" id="go">검색</button><ul id="list"></ul></div>
<script>
const DB = ["투자자산운용사", "증권투자권유자문인력", "투자자산운용사(구 증권투자상담사)"];
document.getElementById("open").onclick = () => { document.getElementById("m").style.display = "block"; };
document.getElementById("go").onclick = () => setTimeout(() => {
  const q = document.getElementById("q").value, ul = document.getElementById("list");
  ul.innerHTML = "";
  for (const n of DB.filter(x => x.includes(q))) {
    const li = document.createElement("li");
    li.innerHTML = "<span>" + n + "</span> <a href='#'>선택</a>";
    li.querySelector("a").onclick = (e) => { e.preventDefault(); document.getElementById("lic").value = n; document.getElementById("m").style.display = "none"; };
    ul.append(li);
  }
}, 300);
</script></body></html>"""


def test_search_popup_is_opened_and_picked(page, tmp_path):  # noqa: F811
    fields = _open(page, tmp_path, POPUP)
    lic = next(f for f in fields if f["name"] == "license[0].name")
    assert lic["search"] == "자격증검색"
    # 「투자자산운용사」는 똑같은 이름이 하나라 고른다(이름에 더 붙은 결과는 겹쳐도 똑같은 게 먼저)
    assert page.evaluate("([s]) => window.__sjh.pick(s, '투자자산운용사')", [lic["sjh"]]) == "ok"
    assert page.evaluate("() => document.getElementById('lic').value") == "투자자산운용사"
    page.evaluate("() => { document.getElementById('lic').value = ''; }")
    # 「투자」는 결과가 여럿이고 똑같은 게 없어 고르지 않는다
    assert page.evaluate("([s]) => window.__sjh.pick(s, '투자')", [lic["sjh"]]) == "many"
    assert page.evaluate("() => document.getElementById('lic').value") == ""


def test_build_does_not_hold_write_lock_while_ai_runs(db, paths):
    """AI 를 기다리는 동안 다른 연결(이력서 화면)이 쓸 수 있어야 한다(「database is locked」)."""
    import sqlite3
    _cards(db)
    _source_paras(db, ["가나고등학교 인문계 졸업"])
    seen = []

    class LockCheck(LedgerLLM):
        def run(self, prompt):
            other = sqlite3.connect(paths.db_path, timeout=0)
            try:
                other.execute("DELETE FROM resume_items WHERE section = '취미'")
                other.commit()
                seen.append("ok")
            except sqlite3.OperationalError as e:
                seen.append(str(e))
            finally:
                other.close()
            return super().run(prompt)

    resume.build(db, provider=LockCheck())
    assert seen and set(seen) == {"ok"}


def _source_paras(db, texts):
    db.execute("INSERT INTO source_files(id, path, sha256, size, mtime, kind, status) VALUES (9, 'C:/자료/이력서.docx', 'x', 1, 0, 'docx', 'read')")
    db.executemany("INSERT INTO chunks(file_id, para_idx, text_clean, text_hash) VALUES (9, ?, ?, ?)",
                   [(i, t, f"h{i}") for i, t in enumerate(texts)])
    db.commit()


def test_build_fills_school_details_from_source_paragraphs(db):
    """계열·소재지 같은 칸은 이력서 원문에 있다 → 장부 AI 가 문단을 읽고 표준표 줄로 바로 쓰고, 같은 학교 줄에 합친다."""
    _cards(db)
    db.executemany("INSERT INTO profile_fields(key, value) VALUES (?, ?)", [("high_school", "가나고등학교"), ("school", "다라대학교")])
    _source_paras(db, ["가나고등학교 인문계 졸업 (서울)", "다라대학교 경영학과 상경계열 주간", "육군 병장 만기 전역",
                       "고객 데이터를 엑셀로 정리했어요", "지원서 작성 안내"])
    llm = LedgerLLM()
    resume.build(db, llm)
    # 이력서 정리·경험 정리 한 번씩(문단을 묶음으로 한 번에). 메뉴마다 AI 를 따로 안 부른다
    assert len([x for x in llm.prompts if x.startswith("너는 취업 준비생의 자료를 읽고")]) == 2
    p = llm.prompts[0]
    assert "상경계열 주간" in p and "지원서 작성 안내" in p and "엑셀로 정리" in p
    assert "- 연락처:" not in p and "- 주소:" not in p               # 연락처 칸은 묻지도 않는다
    assert resume.paragraphs(db) == {"total": 5, "evidence": 1, "profile": 3, "other": 1, "pending": 0}
    it = resume.items(db)
    assert len(it["고등학교"]) == 1 and it["고등학교"][0]["계열"] == "인문계" and it["고등학교"][0]["_source"] == "auto"
    assert it["대학교"][0]["계열"] == "상경계열" and it["대학교"][0]["주야구분"] == "주간"
    assert it["병역사항"][0]["계급"] == "병장"
    # 새 문단이 생기면 장부를 새로 정리하라고 띄운다
    db.execute("INSERT INTO chunks(file_id, para_idx, text_clean, text_hash) VALUES (9, 9, '라마고등학교 자연계', 'h9')")
    db.commit()
    assert resume.stale(db)


def test_typed_values_go_into_resume_table(client):
    """지원서에서 직접 적은 값은 이력서 항목 그 칸에 들어가고, 다음 지원서에선 앱이 채운다."""
    from app.routes.ext import ORIGIN
    db = client.app.state.db
    db.execute("INSERT INTO postings(id, company, title) VALUES (5, '자차증권', '리테일')")
    db.commit()
    h = {"X-SJH": "1", "Origin": ORIGIN}
    post = lambda **b: client.post("/ext/typed", json={"pid": 5, **b}, headers=h).json()   # noqa: E731
    assert post(label="회사명", name="career[0].companyName", section="경력사항", value="마바데이터")["key"] == "r.직장경력.1.회사명"
    assert post(label="입사년월", name="career[0].joinDate", section="경력사항", value="2023.02")["key"] == "r.직장경력.1.입사일"
    assert post(label="생년월일", key="birth", value="2000.01.02")["key"] == "r.기본정보.1.생년월일"
    assert post(label="고등학교 계열", section="학력사항 > 고등학교", value="인문계")["key"] == "r.고등학교.1.계열"
    assert post(label="좋아하는 색", section="기타", value="파랑")["key"] is None          # 맞는 칸이 없으면 이름표로만
    assert post(label="계좌번호", value="123")["kept"] is False                          # 민감한 칸은 안 남긴다
    it = resume.items(db)
    assert it["직장경력"][0]["회사명"] == "마바데이터" and it["직장경력"][0]["입사일"] == "2023.02"
    assert it["직장경력"][0]["_source"] == "user" and it["기본정보"][0]["생년월일"] == "2000.01.02"
    # 다음 지원서: 기본 정보에 없던 생년월일도 이력서 항목에서 채운다
    rows = {r["f"]["sjh"]: r for r in web.plan(db, 5, web.fields_from([
        {"sjh": "a", "label": "생년월일", "type": "text"}, {"sjh": "b", "label": "회사명", "type": "text", "name": "career[0].company"}]),
        use_ai=False)}
    assert rows["a"]["value"] == "2000.01.02" and rows["b"]["value"] == "마바데이터"
    r = client.get("/resume")
    assert "마바데이터" in r.text and "좋아하는색" in r.text and "칸을 못 찾은 값" in r.text


def test_old_answers_are_moved_into_table(db):
    from app.db.settings import set_setting
    set_setting(db, web.ANSWERS, {"생년월일": "2000.01.02", "영문성명": "HONG GILDONG", "좋아하는색": "파랑"})
    db.commit()
    left = resume.adopt_answers(db)
    it = resume.items(db)
    assert it["기본정보"][0]["생년월일"] == "2000.01.02" and it["기본정보"][0]["영문성명"] == "HONG GILDONG"
    assert left == [("좋아하는색", "파랑")]


def test_edit_in_table_goes_to_experience_card(db):
    """이력서 항목에서 경험 카드 줄을 고치면 그 카드 「보충」에도 들어가 경험 장부와 맞는다."""
    _cards(db)
    row = resume.items(db)["직장경력"][0]
    resume.save_item(db, row["_id"], "직장경력", row | {"부서": "데이터팀", "직급": "인턴"})
    e = db.execute("SELECT extra, card_text FROM experiences WHERE id = 1").fetchone()
    assert "부서: 데이터팀" in e["extra"] and "직급" not in e["extra"] and "데이터팀" in e["card_text"]


class _PlaceLLM:
    """이름표 → 표준표 자리. 값은 프롬프트에 없어야 한다."""
    name, model = "claude", "fake"

    def __init__(self, answer):
        self.answer, self.prompts = answer, []

    def available(self):
        return True, None

    def run(self, prompt):
        from app.services.llm.client import Reply
        self.prompts.append(prompt)
        return Reply(text=json.dumps(self.answer, ensure_ascii=False))


def test_new_form_fields_become_resume_columns(db, paths):
    """지원서에서 처음 본 칸: 같은 뜻 칸이 있으면 그 칸의 다른 이름으로, 없으면 그 묶음에 새 칸을 만든다.
    동의·이 공고만의 질문은 안 만들고, 새 칸은 다시 켜도 남는다. AI 에는 이름표·제목만 간다."""
    from app.db import open_db
    from app.services.profile import custom, resume
    from app.services.profile import resume_catalog as cat
    same = _PlaceLLM({"skip": False, "section": "대학교", "col": "졸업일", "new": ""})
    assert custom.place(db, "최종학력 졸업년월", "학력", provider=same) == ("대학교", "졸업일")
    assert cat.col_for("대학교", "최종학력 졸업년월") == "졸업일"
    assert "졸업일" in resume.cols("대학교") and resume.cols("대학교").count("졸업일") == 1
    new = _PlaceLLM({"skip": False, "section": "교육이수", "col": "", "new": "교육 형태"})
    assert custom.place(db, "교육방식(온/오프)", "교육사항", provider=new) == ("교육이수", "교육 형태")
    assert "교육 형태" in resume.cols("교육이수")
    assert resume.learn(db, "r.교육이수.1.교육 형태", "줌수업")
    db.commit()
    assert resume.items(db)["교육이수"][0]["교육 형태"] == "줌수업"
    skip = _PlaceLLM({"skip": True})
    assert custom.place(db, "지원 경로", "기타", provider=skip) is None
    assert all("줌수업" not in p for p in same.prompts + new.prompts)
    db.commit()
    again = open_db(paths)   # 다시 켜도 새 칸·다른 이름이 남는다
    assert "교육 형태" in resume.cols("교육이수") and cat.col_for("대학교", "최종학력 졸업년월") == "졸업일"
    again.close()


def test_new_column_without_ai_only_under_known_heading(db, monkeypatch):
    """AI 가 없으면 묶음 제목이 표준표 묶음과 맞을 때만 이름표 그대로 새 칸을 만든다."""
    from app.services.llm import client as llm
    from app.services.profile import custom, resume

    def boom(*a, **k):
        raise llm.LLMError("없음")
    monkeypatch.setattr(llm, "complete_json", boom)
    assert custom.place(db, "수료 형태", "교육이수") == ("교육이수", "수료 형태")
    assert "수료 형태" in resume.cols("교육이수")
    assert custom.place(db, "좋아하는 색", "") is None


def test_org_columns_stand_in_for_each_other(db):
    """주최·주관·수여기관 중 하나만 적혀 있으면 빈 기관 칸은 그 값으로 채운다(같은 줄 안에서만, 교육기관 같은 다른 뜻 칸은 안 씀)."""
    from app.services.ledger import items as ledger_items
    from app.services.profile import resume
    ledger_items.add(db, "수상", {"상훈명": "청년 SW 아카데미 우수상", "주관기관": "가나전자", "수상일": "2026-05"})
    ledger_items.add(db, "수상", {"상훈명": "교내 경진대회 대상", "수여기관": "다라대학교", "주관기관": "마바학과"})
    ledger_items.add(db, "공인외국어시험", {"시험명": "OPIc", "시행기관": "사아평가원"})
    ledger_items.add(db, "교육이수", {"과정명": "데이터 과정", "교육기관": "자차아카데미"})
    db.commit()
    items = resume.items(db)
    names = [r["상훈명"] for r in resume.rows_of(items, "수상")]
    n = names.index("청년 SW 아카데미 우수상") + 1
    assert resume.value(items, f"r.수상.{n}.수여기관") == "가나전자"
    assert resume.value(items, f"r.수상.{n}.주최기관") == "가나전자"
    m = names.index("교내 경진대회 대상") + 1
    assert resume.value(items, f"r.수상.{m}.주최기관") == "마바학과"   # 주최는 주관 먼저
    assert resume.value(items, f"r.수상.{m}.수여기관") == "다라대학교"   # 적힌 값은 그대로
    assert resume.value(items, "r.공인외국어시험.1.발급기관") in (None, "사아평가원")
    assert resume.value(items, "r.교육이수.1.주관기관") is None


def test_typed_values_go_to_the_row_the_form_showed(db):
    """지원서 n번째 컴퓨터활용 줄에 적은 수준은 그 줄(가까운 묶음 OA 활용능력의 Excel 줄)의 숙련도로 간다.
    이름 없는 줄을 새로 만들지 않고, 예전에 그렇게 생긴 줄은 지원서 칸에 넣지 않는다."""
    from app.services.ledger import items as ledger_items
    from app.services.profile import resume
    ledger_items.add(db, "OA 활용능력", {"프로그램명": "Excel", "숙련도": "중급"})
    ledger_items.add(db, "프로그래밍 언어", {"언어명": "Java"})
    db.execute("INSERT INTO resume_items(section, pos, data_json, source) VALUES ('컴퓨터활용', 1, '{\"수준\": \"초급\"}', 'user')")
    db.commit()
    items = resume.items(db)
    assert [r["프로그램명"] for r in resume.rows_of(items, "컴퓨터활용")] == ["Excel", "Java"]   # 이름 없는 옛 줄은 빠짐
    n_java = [r["프로그램명"] for r in resume.rows_of(items, "컴퓨터활용")].index("Java") + 1
    assert resume.learn(db, f"r.컴퓨터활용.{n_java}.사용기간", "2년")
    db.commit()
    java = next(r for r in resume.items(db)["프로그래밍 언어"] if r["언어명"] == "Java")
    assert java["사용기간"] == "2년"
    before = db.execute("SELECT COUNT(*) FROM resume_items WHERE section = '컴퓨터활용'").fetchone()[0]
    assert resume.learn(db, "r.컴퓨터활용.3.사용기간", "1년") and resume.learn(db, "r.컴퓨터활용.3.프로그램명", "Figma")
    db.commit()
    after = db.execute("SELECT COUNT(*) FROM resume_items WHERE section = '컴퓨터활용'").fetchone()[0]
    assert after == before   # 이름 없던 옛 줄을 채웠고 새 줄을 또 만들지 않았다
    assert "Figma" in [r["프로그램명"] for r in resume.rows_of(resume.items(db), "컴퓨터활용")]


def test_typed_split_name_and_row_index(client, db):
    """한 줄에 여럿 적은 이름을 나눠 넣은 칸을 고치면 그 조각만 바뀌고, 처음 보는 칸은 칸 name 의 번호 줄에 넣는다."""
    from app.services.ledger import items as ledger_items
    from app.services.profile import resume
    ledger_items.add(db, "데이터베이스", {"DBMS명": "MariaDB / MySQL / Oracle"})
    db.commit()
    rows = resume.rows_of(resume.items(db), "컴퓨터활용")
    n = [r["프로그램명"] for r in rows].index("MySQL") + 1
    assert resume.learn(db, f"r.컴퓨터활용.{n}.프로그램명", "MySQL 8")
    db.commit()
    assert resume.items(db)["데이터베이스"][0]["DBMS명"] == "MariaDB / MySQL 8 / Oracle"
    from app.routes.ext import ORIGIN
    h = {"X-SJH": "1", "Origin": ORIGIN}
    db.execute("INSERT INTO postings(id, company, title) VALUES (9, '자차증권', '리테일')")
    db.commit()
    for i in range(3):
        resume.learn(db, f"r.교육이수.{i + 1}.과정명", f"과정{i}")
    db.commit()
    client.post("/ext/typed", json={"pid": 9, "label": "교육 형태", "name": "education[2].eduType", "section": "교육이수",
                                    "value": "줌수업", "nth": 1}, headers=h)
    got = {r["과정명"]: r.get("교육 형태") for r in resume.rows_of(resume.items(db), "교육이수")}
    assert got["과정2"] == "줌수업" and not got["과정0"]


def test_new_column_names_do_not_pile_up(db):
    """AI 가 같은 뜻 칸을 띄어쓰기만 다르게 지어도(교육형태 · 교육 형태) 새 칸을 또 만들지 않고, 이미 더한 칸은 다음 프롬프트에 보여 준다."""
    from app.services.profile import custom, resume
    a = _PlaceLLM({"skip": False, "section": "교육이수", "col": "", "new": "교육 형태"})
    b = _PlaceLLM({"skip": False, "section": "교육이수", "col": "", "new": "교육형태"})
    assert custom.place(db, "교육방식", "기타", provider=a) == ("교육이수", "교육 형태")
    assert custom.place(db, "수업 방법", "기타", provider=b) == ("교육이수", "교육 형태")
    assert [c for c in resume.cols("교육이수") if "형태" in c] == ["교육 형태"]
    assert "교육이수: 교육 형태" in b.prompts[0]


def test_rows_without_card_link_borrow_story_and_contest_as_issuer(db):
    """장부 점검이 카드에서 만든 수상·교육 줄(경험 카드와 안 이어짐)도 근거 문단이 겹치거나 제목 낱말이 둘 이상 겹치는 카드 하나가 있으면
    그 카드 이야기로 설명 칸을 채운다. 대회가 주는 상은 대회명을 수여기관으로."""
    from app.services.ledger import items as ledger_items
    from app.services.profile import resume
    db.execute("INSERT INTO experiences(id, title, action, result) VALUES (81, '가나미디어 해커톤 최우수상', '뉴스 파이프라인 설계', '최우수상')")
    db.execute("INSERT INTO experiences(id, title, action) VALUES (82, '다라 아카데미 자바 웹개발 양성 과정', '스프링 게시판 구현')")
    db.execute("INSERT INTO experiences(id, title, action) VALUES (83, '다른 해커톤 참가', '발표')")
    db.execute("INSERT INTO experiences(id, title, action) VALUES (84, '단편영화 주연 (마바 영화제 신인상)', '주연 연기')")
    ledger_items.add(db, "수상", {"상훈명": "News AI 해커톤", "주최기관": "가나미디어"})
    ledger_items.add(db, "교육이수", {"과정명": "자바 웹개발 양성 과정", "교육기관": "다라 아카데미"})
    ledger_items.add(db, "수상", {"상훈명": "신인상", "대회명": "마바 영화제"})
    rid = ledger_items.add(db, "수상", {"상훈명": "사아 공모전 장려상"})
    db.execute("INSERT INTO experiences(id, title, action) VALUES (85, '공모전 준비', '기획서 작성')")
    db.execute("INSERT INTO experience_sources(experience_id, text_hash) VALUES (85, 'h1')")
    db.execute("INSERT INTO item_sources(item_id, text_hash) VALUES (?, 'h1')", (rid,))
    db.commit()
    items = resume.items(db)
    rows = {r["상훈명"]: r for r in resume.rows_of(items, "수상")}
    names = list(rows)
    v = lambda name, col: resume.value(items, f"r.수상.{names.index(name) + 1}.{col}")   # noqa: E731
    assert "뉴스 파이프라인" in v("News AI 해커톤", "내용")
    assert "주연 연기" in v("신인상", "내용") and v("신인상", "수여기관") == "마바 영화제"
    assert "기획서" in v("사아 공모전 장려상", "내용")   # 근거 문단이 겹침
    assert "스프링" in resume.value(items, "r.교육이수.1.교육내용")


def test_split_fields_do_not_overwrite_whole_value(db):
    """전화번호를 세 칸(010 / 1234 / 5678)으로 받는 지원서에서 한 칸씩 적어도 장부의 전체 번호를 조각으로 덮지 않는다.
    나뉜 이메일·날짜 조각도. 전체 번호를 새로 적으면 바뀌고, 이름을 줄여 고친 건 그대로 받는다."""
    from app.services.ledger import items as ledger_items
    from app.services.profile import resume
    ledger_items.add(db, "연락처", {"휴대전화": "010-0000-1234", "이메일": "tester@example.com"})
    ledger_items.add(db, "자격증", {"자격증명": "정보처리기사 필기", "취득일": "2024-06-14"})
    db.commit()
    for piece in ("010", "0000", "1234"):
        assert not resume.learn(db, "r.연락처.1.휴대전화", piece)
    assert not resume.learn(db, "r.연락처.1.이메일", "tester")
    assert not resume.learn(db, "r.자격증.1.취득일", "2024")
    items = resume.items(db)
    assert resume.value(items, "r.연락처.1.휴대전화") == "010-0000-1234"
    assert resume.value(items, "r.연락처.1.이메일") == "tester@example.com"
    assert resume.learn(db, "r.연락처.1.휴대전화", "010-9999-1234")
    assert resume.learn(db, "r.자격증.1.자격증명", "정보처리기사")
    items = resume.items(db)
    assert resume.value(items, "r.연락처.1.휴대전화") == "010-9999-1234"
    assert not resume.learn(db, "r.연락처.2.비상연락처", "5678")   # 빈 칸이어도 조각은 번호로 두지 않는다


def _put(db, sec, data, source="ai", exp=None):
    return db.execute("INSERT INTO resume_items(section, data_json, source, exp_id) VALUES (?, ?, ?, ?)",
                      (sec, json.dumps(data, ensure_ascii=False), source, exp)).lastrowid


def test_application_reads_every_kind_of_the_same_thing_and_merges_twins(db):
    """지원서 「자격증」 칸은 국가기술·국가공인민간 … 자격 줄을 모두 읽고, 같은 자격을 다른 묶음·다른 이름으로 적은 줄은
    한 줄로 합쳐 빈 칸을 서로 채운다(하나만 고르지 않음). 「경력」 칸은 인턴 줄도 읽는다."""
    _put(db, "자격증", {"자격증명": "SQLD", "취득일": "2023-06"})
    _put(db, "국가공인민간자격", {"자격명": "SQL개발자 (SQLD)", "발급기관": "한국데이터산업진흥원", "등록번호": "SQLD-1"})
    _put(db, "국가기술자격", {"자격명": "정보처리기사", "발급기관": "한국산업인력공단", "취득일": "2024-09"})
    _put(db, "인턴경력", {"회사명": "가나증권", "시작일": "2024-01", "종료일": "2024-02", "담당업무": "리서치 보조"})
    db.commit()
    rows = resume.rows_of(resume.items(db), "자격증")
    assert [r["자격증명"] for r in rows] == ["정보처리기사", "SQLD"]           # 최근 것부터, SQLD 는 한 줄
    sqld = rows[1]
    assert sqld["발급기관"] == "한국데이터산업진흥원" and sqld["등록번호"] == "SQLD-1" and sqld["취득일"] == "2023-06"
    assert len(sqld["_members"]) == 2
    assert resume.value(resume.items(db), "r.직장경력.1.회사명") == "가나증권"
    assert resume.value(resume.items(db), "r.직장경력.1.입사일") == "2024-01"
    # 지원서가 「인턴 경력」을 따로 물으면 「경력」 칸엔 인턴을 넣지 않는다
    it = resume.items(db)
    it.asked = resume.asked_of(["r.직장경력.1.회사명", "r.인턴경력.1.회사명"])
    assert resume.rows_of(it, "직장경력") == []
    assert resume.rows_of(it, "인턴경력")[0]["회사명"] == "가나증권"


def test_backfill_fills_empty_cells_of_every_merged_row(db):
    """지원서를 채운 뒤: 한 줄로 합쳐 넣은 장부 줄들의 빈 칸을 서로 채운다. 숨긴 줄·적힌 칸은 그대로."""
    a = _put(db, "자격증", {"자격증명": "SQLD", "취득일": "2023-06"})
    b = _put(db, "국가공인민간자격", {"자격명": "SQL개발자 (SQLD)", "발급기관": "한국데이터산업진흥원", "취득일": "2023-07"})
    h = _put(db, "민간자격", {"자격명": "SQLD"}, source="hidden")
    db.commit()
    n = resume.backfill(db)
    db.commit()
    get = lambda i: json.loads(db.execute("SELECT data_json FROM resume_items WHERE id = ?", (i,)).fetchone()[0])
    assert get(a)["발급기관"] == "한국데이터산업진흥원" and get(a)["취득일"] == "2023-06"   # 적힌 칸은 안 바꿈
    assert get(b)["취득일"] == "2023-07" and get(b)["자격명"] == "SQL개발자 (SQLD)"
    assert get(h) == {"자격명": "SQLD"}
    assert n == 1
    assert resume.backfill(db) == 0                                                          # 두 번째는 할 게 없음


def test_value_typed_on_a_merged_row_goes_into_every_member(db):
    """지원서 n번째(합친) 줄에 직접 적은 값은 새 줄을 만들지 않고 그 줄을 이룬 장부 줄 모두의 빈 칸에 들어간다."""
    a = _put(db, "수상", {"상훈명": "가나 해커톤 대상", "수상일": "2024-05"})
    b = _put(db, "해커톤 수상", {"대회명": "가나 해커톤 대상", "주최기관": "가나재단"})
    db.commit()
    before = db.execute("SELECT COUNT(*) FROM resume_items").fetchone()[0]
    assert resume.learn(db, "r.수상.1.수상등급", "대상")
    db.commit()
    assert db.execute("SELECT COUNT(*) FROM resume_items").fetchone()[0] == before
    get = lambda i: json.loads(db.execute("SELECT data_json FROM resume_items WHERE id = ?", (i,)).fetchone()[0])
    assert get(a)["수상등급"] == "대상" and get(b)["등급"] == "대상"


def test_merge_gathers_everything_and_keeps_the_merged_row_hidden(db):
    """줄 합치기: 하나를 고르지 않는다. 빈 칸은 채우고 설명은 이어 붙이고, 맞는 칸 없는 값은 설명 칸에 남긴다.
    합쳐진 줄은 숨겨서 다시 정리해도 살아나지 않고, 경험·⭐ 은 남는 줄이 이어받는다."""
    exp = db.execute("INSERT INTO experiences(title) VALUES ('가나 해커톤')").lastrowid
    a = _put(db, "수상", {"상훈명": "가나 해커톤 대상", "수상일": "2024-05", "내용": "데이터 분석 맡음"})
    b = _put(db, "해커톤 수상", {"대회명": "가나 해커톤 대상", "주최기관": "가나재단", "기여내용": "모델 설계"}, exp=exp)
    db.execute("UPDATE resume_items SET star = 1 WHERE id = ?", (b,))
    db.commit()
    assert resume.merge_items(db, a, [b]) == 1
    r = db.execute("SELECT data_json, source, exp_id, star FROM resume_items WHERE id = ?", (a,)).fetchone()
    d = json.loads(r["data_json"])
    assert d["수여기관"] == "가나재단" and d["수상일"] == "2024-05"
    assert "데이터 분석 맡음" in d["내용"] and "모델 설계" in d["내용"]
    assert r["source"] == "user" and r["exp_id"] == exp and r["star"] == 1
    assert db.execute("SELECT source FROM resume_items WHERE id = ?", (b,)).fetchone()[0] == "hidden"
    assert [x["상훈명"] for x in resume.rows_of(resume.items(db), "수상")] == ["가나 해커톤 대상"]


def test_merge_refuses_rows_of_different_kinds(db):
    a = _put(db, "수상", {"상훈명": "가나 대상"})
    b = _put(db, "인턴경력", {"회사명": "가나증권"})
    db.commit()
    assert resume.merge_items(db, a, [b]) == 0
    assert db.execute("SELECT source FROM resume_items WHERE id = ?", (b,)).fetchone()[0] == "ai"


def test_same_thing_candidates_and_not_same_is_remembered(db):
    """같은 것일 수 있는 줄: 다른 이름이 같음, 같은 기관 + 기간 겹침. 「다른 거예요」 한 짝은 다시 안 묻는다. 다른 종류끼리는 묻지 않는다."""
    _put(db, "자격증", {"자격증명": "SQLD", "취득일": "2023-06"})
    _put(db, "국가공인민간자격", {"자격명": "데이터 개발자 (SQLD)", "발급기관": "한국데이터산업진흥원"})
    c = _put(db, "인턴경력", {"회사명": "가나증권", "시작일": "2024-01", "종료일": "2024-02", "담당업무": "리서치"})
    d = _put(db, "아르바이트", {"근무처": "가나증권", "시작일": "2024-02", "종료일": "2024-03"})
    _put(db, "봉사활동", {"활동명": "가나증권 봉사", "기관명": "가나증권", "시작일": "2024-01", "종료일": "2024-02"})
    db.commit()
    got = resume.candidates(db)
    pairs = [{x["a"]["sec"], x["b"]["sec"]} for x in got]
    assert {"자격증", "국가공인민간자격"} in pairs
    assert {"인턴경력", "아르바이트"} in pairs
    assert not any("봉사활동" in p and "인턴경력" in p for p in pairs)
    resume.not_same(db, c, d)
    assert {"인턴경력", "아르바이트"} not in [{x["a"]["sec"], x["b"]["sec"]} for x in resume.candidates(db)]


def test_resume_page_offers_merge(client):
    db = client.app.state.db
    a = _put(db, "자격증", {"자격증명": "SQLD"})
    b = _put(db, "국가공인민간자격", {"자격명": "SQL개발자 (SQLD)", "발급기관": "한국데이터산업진흥원"})
    db.commit()
    html = client.get("/resume").text
    assert "같은 것일 수 있는 줄" in html and "이 줄로 합치기" in html
    r = client.post("/resume/merge", data={"keep": a, "other": b}, follow_redirects=False)
    assert r.status_code == 303
    assert json.loads(db.execute("SELECT data_json FROM resume_items WHERE id = ?", (a,)).fetchone()[0])["발급기관"] == "한국데이터산업진흥원"


def test_twins_buttons_keep_the_list_open(client):
    """「같은 것일 수 있는 줄」에서 합치기·다른 거예요를 눌러도 목록이 열린 채로 돌아와 다음 쌍을 이어서 고른다."""
    db = client.app.state.db
    a = _put(db, "자격증", {"자격증명": "SQLD"})
    b = _put(db, "국가공인민간자격", {"자격명": "SQL개발자 (SQLD)", "발급기관": "한국데이터산업진흥원"})
    c = _put(db, "자격증", {"자격증명": "ADsP"})
    d = _put(db, "국가공인민간자격", {"자격명": "데이터분석 준전문가 (ADsP)"})
    db.commit()
    assert 'id="twins" open' in client.get("/resume?open=twins").text
    assert 'id="twins" open' not in client.get("/resume").text
    r = client.post("/resume/not-same", data={"a": c, "b": d}, follow_redirects=False)
    assert r.headers["location"] == "/resume?open=twins#twins"
    r = client.post("/resume/merge", data={"from": "twins", "keep": a, "other": b}, follow_redirects=False)
    assert r.headers["location"] == "/resume?open=twins#twins"
