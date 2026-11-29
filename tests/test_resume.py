"""이력서 항목: 경험 카드 → 묶음별 칸(AI 1번), 동생이 고친 줄 유지, 지원서 칸과 짝 맞추기, 검색 창으로 고르는 칸."""

import json

from app.services.apply import web
from app.services.llm.providers import Reply
from app.services.profile import resume
from tests.fixtures import FAKE_PHONE
from tests.test_apply import CONTENT, _open, page  # noqa: F401  (브라우저 fixture)


class ResumeLLM:
    name = "claude"
    model = "fake"

    def __init__(self):
        self.prompts = []

    def available(self):
        return True, None

    def run(self, prompt):
        self.prompts.append(prompt)
        if "이력서 칸에 넣을 수 있게" in prompt:
            return Reply(text=json.dumps({
                "career": [{"card": 1, "company": "가나데이터", "department": "분석팀", "position": "인턴", "kind": "인턴",
                            "start": "2024-01", "end": "2024-06", "task": "고객 데이터 정리"}],
                "award": [{"card": "E2", "name": "투자 아이디어 공모전 우수상", "org": "다라증권", "date": "2023-11"}],
                "project": [], "lang_skill": [{"card": 3, "language": "영어", "speaking": "중", "writing": "중", "reading": "상"}],
                "software": [], "course": [], "activity": [], "oversea": []}))
        return Reply(text=json.dumps({"map": {}}))


def _cards(db):
    db.executemany("INSERT INTO experiences(id, title, period, role, action, category, status) VALUES (?, ?, ?, ?, ?, ?, 'ok')", [
        (1, "가나데이터 분석팀 인턴", "2024.01 ~ 2024.06", "인턴", "고객 데이터를 엑셀로 정리했어요", "경력·인턴"),
        (2, "투자 공모전 우수상", "2023.11", "팀장", "리포트를 썼어요", "공모전·수상"),
        (3, "영어 회화 스터디", "2023", "", "주 2회 영어로 토론", "자격·어학·교육")])
    db.commit()


def test_key_for_reads_recruit_names_and_labels():
    k = resume.key_for
    assert k("career[1].leavingDate", "", "") == "r.career.2.end"
    assert k("career[0].careerCriteriaCodeSn", "고용형태", "") == "r.career.1.kind"
    assert k("project[0].clientName", "", "") == "r.project.1.client"
    assert k("languageSkill[0].speakingLevelCodeSn", "", "") == "r.lang_skill.1.speaking"
    assert k("license[0].registNumber", "", "") == "r.license.1.no"
    assert k("education[0].time", "", "") == "r.course.1.hours"
    assert k("graduateSchool[0].degreeTypeCode", "", "") == "r.education.3.degree"
    assert k("college[0].collegeMajor[0].majorName", "", "") == "r.education.2.major"
    assert k("", "상훈명", "수상 경력") == "r.award.1.name"
    assert k("", "근무기간", "경력사항", 1) == "r.career.1.start" and k("", "근무기간", "경력사항", 2) == "r.career.1.end"
    assert k("", "회사명", "경력사항", 2) == "r.career.2.company"
    assert k("", "성명", "인적사항") is None


def test_build_from_cards_keeps_user_edits(db):
    _cards(db)
    db.execute("INSERT INTO profile_fields(key, value) VALUES ('phone', ?)", (FAKE_PHONE,))
    db.commit()
    assert resume.stale(db)
    llm = ResumeLLM()
    msg = resume.build(db, llm)
    assert "3개" in msg and not resume.stale(db)
    assert FAKE_PHONE not in llm.prompts[0] and "가나데이터 분석팀 인턴" in llm.prompts[0]
    it = resume.items(db)
    assert it["career"][0]["company"] == "가나데이터" and it["career"][0]["_exp"] == 1
    assert it["award"][0]["_exp"] == 2 and it["lang_skill"][0]["reading"] == "상"
    # 동생이 고친 줄은 다시 정리해도 남고, 지운 줄은 살아나지 않는다
    resume.save_item(db, it["career"][0]["_id"], "career", it["career"][0] | {"department": "데이터팀"})
    resume.delete_item(db, it["award"][0]["_id"])
    db.execute("UPDATE experiences SET action = '고객 데이터를 정리하고 보고서를 썼어요' WHERE id = 1")
    db.commit()
    assert resume.stale(db)
    resume.build(db, llm)
    it = resume.items(db)
    live = [x for x in it["career"] if x["_source"] != "hidden"]
    assert len(live) == 1 and live[0]["department"] == "데이터팀" and live[0]["_source"] == "user"
    assert all(x["_source"] == "hidden" for x in it["award"])


def test_auto_sections_from_profile(db):
    db.executemany("INSERT INTO profile_fields(key, value) VALUES (?, ?)", [
        ("high_school", "가나고등학교"), ("hs_admission", "2015-03"), ("hs_graduation", "2018-02"),
        ("school", "다라대학교"), ("major", "경제학"), ("admission", "2018-03"), ("gpa", "3.9/4.5"),
        ("cert", json.dumps({"name": "투자자산운용사", "date": "2024-05"}, ensure_ascii=False))])
    db.commit()
    resume.refresh_auto(db)
    it = resume.items(db)
    assert [e["level"] for e in it["education"]] == ["고등학교", "대학교"]
    assert it["education"][1]["gpa"] == "3.9" and it["education"][1]["gpa_max"] == "4.5"
    assert it["license"][0]["name"] == "투자자산운용사"
    assert resume.value(it, "r.education.1.start") == "2015-03"
    assert resume.value(it, "r.license.1.date") == "2024-05"


def test_web_plan_uses_resume_items(db):
    _cards(db)
    db.execute("INSERT INTO postings(id, company, title) VALUES (5, '자차증권', '리테일')")
    db.commit()
    resume.build(db, ResumeLLM())
    raw = [{"sjh": "a", "label": "회사명", "type": "text", "name": "career[0].company", "section": "경력사항"},
           {"sjh": "b", "label": "입사일", "fmt": "YM", "type": "text", "name": "career[0].entranceDate", "section": "경력사항"},
           {"sjh": "c", "label": "퇴사일", "fmt": "YMD", "type": "text", "name": "career[0].leavingDate", "section": "경력사항"},
           {"sjh": "d", "label": "재직여부", "type": "radio", "name": "career[0].working", "options": ["재직중", "퇴사"], "section": "경력사항"},
           {"sjh": "e", "label": "회사명", "type": "text", "name": "career[1].company", "section": "경력사항"},
           {"sjh": "f", "label": "상훈명", "type": "text", "name": "", "section": "수상 경력"},
           {"sjh": "g", "label": "회화", "tag": "select", "type": "select", "name": "languageSkill[0].speakingLevelCodeSn",
            "options": ["선택", "상", "중", "하"], "section": "외국어"},
           {"sjh": "h", "label": "자격증명", "type": "text", "name": "license[0].name", "section": "자격증", "search": "자격증검색"}]
    rows = {r["f"]["sjh"]: r for r in web.plan(db, 5, web.fields_from(raw), use_ai=False)}
    assert rows["a"]["value"] == "가나데이터" and rows["a"]["key_label"] == "경력 1 회사명"
    assert rows["b"]["value"] == "2024.01" and rows["c"]["value"] == "2024.06.01"
    assert rows["d"]["value"] == "퇴사"
    assert rows["e"]["status"] == "ask" and "경력 2 회사명" in rows["e"]["why"]
    assert rows["f"]["value"] == "투자 아이디어 공모전 우수상"
    assert rows["g"]["value"] == "중"
    assert rows["h"]["status"] == "ask" and rows["h"]["f"]["search"] == "자격증검색"


def test_resume_page_and_edit(client):
    db = client.app.state.db
    r = client.get("/resume")
    assert r.status_code == 200 and "이력서 항목" in r.text and "공인외국어시험" in r.text
    r = client.post("/resume/award/save", data={"name": "교내 경제 논술 대상", "org": "가나대학교", "date": "2022-10"},
                    follow_redirects=True)
    assert "교내 경제 논술 대상" in r.text
    item = resume.items(db)["award"][0]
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
