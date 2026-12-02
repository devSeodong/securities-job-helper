"""F-10 AI 초안: 경험 나누기, 근거 있는 문장만, 빈 자리 → 질문 → 답 → 다시 쓰기. 가짜 AI 만 쓴다."""

import json
import re

import pytest

from app.services.llm.providers import Reply
from app.services.postings import draft, essays, store
from app.services.questions import experience as eq
from tests.test_postings import CARD, CardLLM


class DraftLLM:
    """프롬프트 종류를 보고 가짜 답을 준다. 「동생 답」에 숫자가 있으면 빈 자리 없이 쓴다."""
    name, model = "fake", "fake-1"

    def __init__(self):
        self.prompts = []

    def available(self):
        return True, None

    def run(self, prompt):
        self.prompts.append(prompt)
        if "어떤 경험 카드를 쓸지" in prompt:
            e = {t.strip(): i for i, t in re.findall(r"^E(\d+) \| ([^|]+?) \|", prompt, re.M)}
            out = {"assign": [{"no": 1, "exps": [], "why": "지원 동기 문항"},
                              {"no": 2, "exps": [{"id": "E" + e["투자동아리 기업분석"], "why": "보고서 성과를 숫자로 보여 줌"}, "E999"],
                               "why": "숫자 성과가 있는 경험"}]}
        elif "답: 40명" in prompt:
            out = {"sentences": [{"text": "투자동아리에서 밸류에이션 보고서를 맡았습니다.", "src": ["E1.role"]},
                                 {"text": "보고서는 동아리원 40명이 함께 보는 대표 자료가 되었습니다.", "src": ["A1"]}], "gaps": []}
        elif "문항: 숫자로" in prompt:
            out = {"sentences": [{"text": "투자동아리에서 밸류에이션 보고서를 맡았습니다.", "src": ["E1.role"]},
                                 {"text": "보고서는 {{G1}} 대표 자료가 되었습니다.", "src": ["E1.result"]},
                                 {"text": "이 경험으로 열정과 책임감을 배웠습니다.", "src": [], "br": True}],
                   "gaps": [{"slot": "G1", "exp": "E1", "field": "metrics", "ask": "보고서를 몇 명이 봤나요?", "why": "성과를 숫자로"},
                            {"slot": "G2", "exp": None, "field": "why", "ask": "가나증권을 처음 알게 된 계기는?", "why": ""}]}
        else:
            out = {"sentences": [{"text": "지원 동기입니다.", "src": ["P"]}], "gaps": []}
        if "sentences" in out and "\n쓸 경험:\n" in prompt:   # 착한 가짜: 쓸 경험은 모두 근거로 쓴다
            block = prompt.split("\n쓸 경험:\n", 1)[1].split("\n\n", 1)[0]
            for i in re.findall(r"^E(\d+) ", block, re.M):
                if not any(str(x).startswith(f"E{i}.") for t in out["sentences"] for x in t["src"]):
                    out["sentences"].append({"text": f"경험 {i}도 이어 씁니다.", "src": [f"E{i}.title"]})
        return Reply(text=json.dumps(out, ensure_ascii=False), input_tokens=100, output_tokens=50)


@pytest.fixture
def posting(db):
    pid, _ = store.add_posting(db, text="가나증권 IB 신입 채용 " * 10, provider=CardLLM())
    db.execute("INSERT INTO experiences(id, title, role, card_text) VALUES (1, '투자동아리 기업분석', '밸류에이션 담당', '역할: 밸류에이션 담당')")
    db.execute("INSERT INTO experiences(id, title, card_text) VALUES (2, '카페 아르바이트', '재고 관리')")
    db.commit()
    q2 = db.execute("SELECT id FROM essay_questions WHERE posting_id = ? AND no = 2", (pid,)).fetchone()[0]
    return pid, q2


def test_plan_assigns_and_drops_unknown_ids(db, posting):
    pid, q2 = posting
    out = draft.plan(db, pid, DraftLLM())
    assert out[q2]["experience_ids"] == [1] and "숫자" in out[q2]["reason"]
    assert out[q2]["why"] == {"1": "보고서 성과를 숫자로 보여 줌"}                  # 경험마다 짧은 까닭


def test_plan_reason_sits_under_each_experience(client):
    # 고른 까닭은 ? 툴팁에 긴 글로 두지 않고, 쓸 경험 목록의 그 경험 밑에 한 줄로
    db = client.app.state.db
    pid, _ = store.add_posting(db, text="가나증권 IB 신입 채용 " * 10, provider=CardLLM())
    db.execute("INSERT INTO experiences(id, title, role, card_text) VALUES (1, '투자동아리 기업분석', '밸류에이션 담당', '역할: 밸류에이션 담당')")
    db.commit()
    q2 = db.execute("SELECT id FROM essay_questions WHERE posting_id = ? AND no = 2", (pid,)).fetchone()[0]
    draft.plan(db, pid, DraftLLM())
    page = client.get(f"/postings/{pid}/essays/{q2}").text
    assert "AI가 고른 까닭 · 보고서 성과를 숫자로 보여 줌" in page and "고른 까닭: " not in page


def test_draft_gaps_flags_and_questions(db, posting):
    pid, q2 = posting
    llm = DraftLLM()
    r = draft.write_draft(db, pid, q2, llm)
    assert r == {"version": 1, "new": True, "gaps": 2, "flagged": 1, "dropped": [], "missed": [], "feedback": 0}
    v = essays.versions(db, q2)[0]
    assert v["source"] == "ai" and "［빈 자리 1］" in v["text"] and "\n\n이 경험으로" in v["text"]
    assert v["notes"]["sentences"][2]["flags"] == ["근거 없음", "추상적"]
    assert "투자동아리" in llm.prompts[1] and "E1.role (역할): 밸류에이션 담당" in llm.prompts[1]
    assert "카페" not in llm.prompts[1]     # 나눠 받은 경험만 보낸다

    # 답변할 질문(T-04) 맨 앞에 초안 질문이 온다
    view = eq.view(db)
    assert view["current"]["origin"] == "essay" and view["current"]["essay_label"] == "가나증권 2번 문항"
    gq = {q["text"]: q["id"] for q in [view["current"], *view["next"]]}
    eq.answer(db, gq["보고서를 몇 명이 봤나요?"], "40명")
    eq.mark(db, gq["가나증권을 처음 알게 된 계기는?"], "unknown")
    assert db.execute("SELECT metrics FROM experiences WHERE id = 1").fetchone()[0] == "40명"   # 카드에도 저장
    st = draft.gap_status(db, q2)
    assert st == {"open": 0, "total": 2, "answered_since": 2}
    v = essays.editor(db, pid, q2)
    assert len(v["gaps"]) == 2 and v["gaps_done"] == []          # 답한 버전 그대로면 아직 보인다

    r = draft.write_draft(db, pid, q2, llm)
    assert r["version"] == 2 and r["gaps"] == 0
    assert "40명" in essays.versions(db, q2)[0]["text"]
    assert "답: 모름" in llm.prompts[-1]
    assert draft.gap_status(db, q2)["answered_since"] == 0
    v = essays.editor(db, pid, q2)
    assert v["gaps"] == [] and len(v["gaps_done"]) == 2           # 버전이 바뀌면 답한·모름 질문은 접는다
    # 같은 자료면 AI 를 다시 부르지 않는다
    n = len(llm.prompts)
    assert draft.write_draft(db, pid, q2, llm)["new"] is False and len(llm.prompts) == n


def test_draft_pages(client, monkeypatch):
    monkeypatch.setattr(store, "pick_provider", lambda conn, purpose: CardLLM())
    llm = DraftLLM()
    monkeypatch.setattr(draft, "pick_provider", lambda conn, purpose: llm)
    r = client.post("/postings", data={"url": "", "text": "가나증권 IB 신입 채용 " * 10})
    pid = r.url.path.rsplit("/", 1)[1]
    db = client.app.state.db
    db.execute("INSERT INTO experiences(id, title, role, card_text) VALUES (1, '투자동아리 기업분석', '밸류에이션 담당', '역할')")
    db.commit()
    r = client.post(f"/postings/{pid}/plan")
    assert "문항 2개에 쓸 경험을 나눴어요" in r.text
    q2 = db.execute("SELECT id FROM essay_questions WHERE posting_id = ? AND no = 2", (pid,)).fetchone()[0]
    r = client.post(f"/postings/{pid}/essays/{q2}/draft", data={"text": ""})
    assert "빈 자리로 두고 질문을 만들었어요" in r.text and "2개 남았어요" in r.text and "근거가 약한 문장" in r.text
    assert "AI 초안</strong>" in r.text
    assert "가나증권 2번 문항 초안" in client.get("/questions").text      # 답변할 질문 메뉴에도 보인다
    # 빈 자리 질문은 자소서 화면 안에서 답하고, 답한 뒤에도 자소서 화면에 머문다
    here = f"/postings/{pid}/essays/{q2}"
    qids = [g["question_id"] for g in essays.editor(db, int(pid), q2)["gaps"]]
    first = r.text.index("</form>")                                           # form 을 겹치면 브라우저가 화면 배치를 깬다
    assert r.text[r.text.index('class="qlayout"'):first].count("<form") == 0
    assert f'id="gapf-{qids[0]}"' in r.text and f'action="/questions/{qids[0]}/answer"' in r.text and "몰라요" in r.text
    res = client.post(f"/questions/{qids[0]}/answer", data={"text": "40명", "next": here + "#gaps"}, follow_redirects=False)
    assert res.headers["location"] == here + "#gaps"
    res = client.post(f"/questions/{qids[1]}/skip", data={"how": "unknown", "next": here}, follow_redirects=False)
    assert res.headers["location"] == here
    assert [g["status"] for g in essays.editor(db, int(pid), q2)["gaps"]] == ["answered", "unknown"]
    res = client.post(f"/questions/{qids[0]}/answer", data={"text": "x", "next": "//evil.example"}, follow_redirects=False)
    assert not res.headers["location"].startswith("//")


def test_draft_uses_checked_experiences(db, posting):
    # 「쓸 경험」에서 체크한 경험이 있으면 AI가 나눈 경험 대신 그걸로 쓴다
    pid, q2 = posting
    llm = DraftLLM()
    draft.write_draft(db, pid, q2, llm, exp_ids=[2, 999])          # 없는 카드는 뺀다
    assert "카페 아르바이트" in llm.prompts[-1] and "투자동아리" not in llm.prompts[-1]
    assert len(llm.prompts) == 1                                     # 경험 나누기(AI)는 부르지 않는다
    assert essays.versions(db, q2)[0]["experience_ids"] == [2]
    # 아무것도 체크하지 않으면 예전처럼 AI가 나눈 경험
    draft.write_draft(db, pid, q2, llm, exp_ids=[])
    assert "투자동아리" in llm.prompts[-1]


def test_draft_title_from_rule(db, posting):
    # 「소제목 쓰기」 규칙: AI 답의 title 이 본문 첫 줄로, 규칙은 한 줄에 / 로 이어 적어도 나뉜다
    from app.db.settings import set_setting
    from app.services.postings import rules
    pid, q2 = posting
    set_setting(db, rules.GLOBAL_KEY, "가운뎃점 쓰지 않기 / 각 문항에 소제목 작성하기 / 문단마다 개행하기")
    assert rules.get_rules(db, pid) == ["가운뎃점 쓰지 않기", "각 문항에 소제목 작성하기", "문단마다 개행하기"]

    class TitleLLM(DraftLLM):
        def run(self, prompt):
            self.prompts.append(prompt)
            out = {"title": "**[숫자로 남긴 보고서]**", "sentences": [
                {"text": "밸류에이션 보고서를 맡았습니다.", "src": ["E1.role"]},
                {"text": "보고서는 대표 자료가 되었습니다.", "src": ["E1.result"], "br": True}], "gaps": []}
            return Reply(text=json.dumps(out, ensure_ascii=False), input_tokens=1, output_tokens=1)

    llm = TitleLLM()
    draft.write_draft(db, pid, q2, llm, exp_ids=[1])
    assert "- 각 문항에 소제목 작성하기" in llm.prompts[-1] and '"title"' in llm.prompts[-1]
    body = db.execute("SELECT text FROM essay_answers WHERE essay_question_id = ? ORDER BY version DESC", (q2,)).fetchone()[0]
    assert body == "[숫자로 남긴 보고서]\n밸류에이션 보고서를 맡았습니다.\n\n보고서는 대표 자료가 되었습니다."


class OverlapLLM(DraftLLM):
    """경험 나누기에서 같은 경험을 1·2번 문항에 다 주는 가짜(AI 가 겹쳐 답한 경우)."""

    def run(self, prompt):
        if "어떤 경험 카드를 쓸지" in prompt:
            self.prompts.append(prompt)
            nos = [int(n) for n in re.findall(r"^(\d+)\. ", prompt.split("답할 문항:")[1].split("이미 정한 문항(바꾸지 않음):")[0], re.M)]
            out = {"assign": [{"no": n, "exps": [{"id": "E1", "why": "x"}, {"id": "E2", "why": "y"}], "why": ""} for n in nos]}
            return Reply(text=json.dumps(out, ensure_ascii=False), input_tokens=1, output_tokens=1)
        return super().run(prompt)


def test_plan_never_repeats_an_experience_across_questions(db, posting):
    # AI 가 겹쳐 답해도 한 경험은 한 문항에만(앞 번호 먼저)
    pid, q2 = posting
    q1 = db.execute("SELECT id FROM essay_questions WHERE posting_id = ? AND no = 1", (pid,)).fetchone()[0]
    out = draft.plan(db, pid, OverlapLLM())
    assert out[q1]["experience_ids"] == [1, 2] and out[q2]["experience_ids"] == []


def test_written_answer_locks_its_experiences(db, posting):
    # 2번에 이미 E1 으로 답을 썼으면 1번은 E1 을 못 가져가고, AI 에도 「이미 정한 문항」으로 알린다
    pid, q2 = posting
    q1 = db.execute("SELECT id FROM essay_questions WHERE posting_id = ? AND no = 1", (pid,)).fetchone()[0]
    db.execute("DELETE FROM essay_questions WHERE posting_id = ? AND no > 2", (pid,)); db.commit()
    essays.save(db, pid, q2, "투자동아리에서 보고서를 맡았습니다.", [1])
    llm = OverlapLLM()
    out = draft.plan(db, pid, llm)
    assert out[q2]["experience_ids"] == [1] and out[q1]["experience_ids"] == [2]
    assert "투자동아리 기업분석" in llm.prompts[0].split("이미 정한 문항(바꾸지 않음):")[1]


def test_draft_skips_experience_used_in_earlier_question(db, posting):
    # 1번 답에 쓴 경험을 2번에서 체크해도 초안에서는 빼고, 남는 게 없으면 겹치지 않게 다시 나눈 경험으로 쓴다
    pid, q2 = posting
    q1 = db.execute("SELECT id FROM essay_questions WHERE posting_id = ? AND no = 1", (pid,)).fetchone()[0]
    essays.save(db, pid, q1, "투자동아리 이야기로 썼습니다.", [1])
    assert draft.taken(db, pid, q2) == {1: 1}
    r = draft.write_draft(db, pid, q2, DraftLLM(), exp_ids=[1])
    assert r["dropped"] == [{"title": "투자동아리 기업분석", "no": 1}]
    used = json.loads(db.execute("SELECT experience_ids_json FROM essay_answers WHERE essay_question_id = ? "
                                 "ORDER BY version DESC LIMIT 1", (q2,)).fetchone()[0])
    assert 1 not in used
    v = essays.editor(db, pid, q2)
    e1 = next(e for e in v["experiences"] if e["id"] == 1)
    assert e1["used_in"] == 1 and not e1["linked"] and v["experiences"][-1]["id"] == 1   # 「1번에 씀」으로 맨 아래


def test_swot_reaches_draft_and_review_prompts(db, posting):
    """문항마다 회사 분석을 켜면 분석 글 전체가 초안·빠른 검토·심사에 들어간다. 처음엔 지원 동기 같은 문항만 켜짐."""
    from app.services.company import swot
    from app.services.review import panel, quick
    pid, q2 = posting
    q1 = db.execute("SELECT id FROM essay_questions WHERE posting_id = ? AND no = 1", (pid,)).fetchone()[0]
    company = db.execute("SELECT company FROM postings WHERE id = ?", (pid,)).fetchone()[0]
    sid = swot.get_or_create(db, company)
    md = "# 가나증권 SWOT\n\n## 자소서 포인트\n- **IB 확대 전략** — 근거 한 줄 [N1](https://news.example/1)\n- 내가 고친 줄"
    db.execute("UPDATE company_swot SET md = ? WHERE id = ?", (md, sid))
    db.commit()
    row = lambda qid: db.execute("SELECT * FROM essay_questions WHERE id = ?", (qid,)).fetchone()
    assert swot.wanted(row(q1)) and not swot.wanted(row(q2))       # 1번은 지원 동기, 2번은 성과 문항
    llm = DraftLLM()
    draft.write_draft(db, pid, q2, llm)
    assert "회사 분석 (C" not in llm.prompts[-1]
    db.execute("UPDATE essay_questions SET use_swot = 1 WHERE id = ?", (q2,))
    db.commit()
    draft.write_draft(db, pid, q2, llm)
    p = llm.prompts[-1]
    assert "회사 분석 (C" in p and "**IB 확대 전략** — 근거 한 줄 N1" in p and "내가 고친 줄" in p and "https://" not in p.split("회사 분석 (C")[1]
    ans = db.execute("SELECT * FROM essay_answers WHERE essay_question_id = ? ORDER BY version DESC", (q2,)).fetchone()
    assert "IB 확대 전략" in quick.build_prompt(db, pid, q2, ans)
    assert "IB 확대 전략" in panel.shared_prefix(db, ans)


def test_checked_experience_left_out_is_asked_again(db, posting):
    """체크한 경험이 초안에 빠지면 그 경험을 짚어 한 번 더 쓴다. 그래도 빠지면 알린다."""
    pid, q2 = posting

    class Forgets(DraftLLM):
        def run(self, prompt):
            self.prompts.append(prompt)
            used = ["E1.role"] + (["E2.action"] if "E2 이(가) 빠졌어" in prompt else [])
            out = {"sentences": [{"text": f"문장 {i}", "src": [u]} for i, u in enumerate(used)], "gaps": []}
            return Reply(text=json.dumps(out, ensure_ascii=False), input_tokens=10, output_tokens=10)

    llm = Forgets()
    r = draft.write_draft(db, pid, q2, llm, exp_ids=[1, 2])
    assert len(llm.prompts) == 2 and r["missed"] == []
    assert "하나도 빠짐없이" in llm.prompts[0]
    assert "문장 1" in essays.versions(db, q2)[0]["text"]

    class Stubborn(DraftLLM):
        def run(self, prompt):
            self.prompts.append(prompt)
            out = {"sentences": [{"text": "동아리 이야기만", "src": ["E1.role"]}], "gaps": []}
            return Reply(text=json.dumps(out, ensure_ascii=False), input_tokens=10, output_tokens=10)

    db.execute("UPDATE experiences SET action = '재고 관리 표를 만듦' WHERE id = 2")   # 입력이 바뀌어 캐시를 안 씀
    db.commit()
    r = draft.write_draft(db, pid, q2, Stubborn(), exp_ids=[1, 2])
    assert r["missed"] == ["카페 아르바이트"]


def test_redraft_builds_on_current_text(db, posting):
    """글이 있으면 다시 쓰기는 지금 글을 바탕으로(처음엔 지금 글 없이)."""
    pid, q2 = posting
    llm = DraftLLM()
    draft.write_draft(db, pid, q2, llm, exp_ids=[1])
    assert "지금 글 (T" not in llm.prompts[-1]
    essays.save(db, pid, q2, "제가 직접 고친 문장입니다. 스터디 장면도 넣었습니다.", [1])
    draft.write_draft(db, pid, q2, llm, exp_ids=[1])
    p = llm.prompts[-1]
    assert "지금 글 (T, 이 글을 바탕으로 고쳐 써):\n제가 직접 고친 문장입니다. 스터디 장면도 넣었습니다." in p
    assert "새로 쓰지 말고 그 글을 바탕으로" in p


def test_swot_toggle_page(client):
    db = client.app.state.db
    from tests.test_panel_review import _setup
    from app.services.company import swot
    pid, qid = _setup(db)
    page = client.get(f"/postings/{pid}/essays/{qid}").text
    assert "회사 분석 참고" in page and "SWOT 만들기" in page
    sid = swot.get_or_create(db, db.execute("SELECT company FROM postings WHERE id = ?", (pid,)).fetchone()[0])
    db.execute("UPDATE company_swot SET md = '# 분석' WHERE id = ?", (sid,))
    db.commit()
    client.post(f"/postings/{pid}/essays/{qid}/swot", data={"on": "1"})
    assert db.execute("SELECT use_swot FROM essay_questions WHERE id = ?", (qid,)).fetchone()[0] == 1
    assert 'aria-checked="true"' in client.get(f"/postings/{pid}/essays/{qid}").text
    client.post(f"/postings/{pid}/essays/{qid}/swot", data={"on": ""})
    assert db.execute("SELECT use_swot FROM essay_questions WHERE id = ?", (qid,)).fetchone()[0] == 0


def test_feedback_fixes_quoted_phrase_on_redraft(client):
    """답에서 고른 구절에 단 피드백은 다음 다시 쓰기에 들어가고, 반영하면 접힌다."""
    from tests.test_panel_review import _setup
    db = client.app.state.db
    pid, qid = _setup(db)
    page = client.get(f"/postings/{pid}/essays/{qid}").text
    assert 'id="fbpop"' in page and "내 피드백" in page
    client.post(f"/postings/{pid}/essays/{qid}/feedback",
                data={"quote": "보고서를 맡았습니다", "note": "숫자를 앞으로", "text": "제가 고친 글. 보고서를 맡았습니다."})
    assert essays.versions(db, qid)[0]["text"] == "제가 고친 글. 보고서를 맡았습니다."     # 적던 글은 먼저 저장
    page = client.get(f"/postings/{pid}/essays/{qid}").text
    assert "숫자를 앞으로" in page and "피드백 1개" in page
    assert essays.versions(db, qid)[0]["experience_ids"] == [1]                            # 쓸 경험 체크는 그대로
    llm = DraftLLM()
    r = draft.write_draft(db, pid, qid, llm, exp_ids=[1])
    p = llm.prompts[-1]
    assert "지원자 피드백 (꼭 반영):" in p and "「보고서를 맡았습니다」 → 숫자를 앞으로" in p
    assert "지금 글 (T, 이 글을 바탕으로 고쳐 써):\n제가 고친 글." in p
    assert r["feedback"] == 1 and draft.open_feedback(db, qid) == []
    with pytest.raises(ValueError):
        draft.add_feedback(db, qid, "구절", " ")


def test_plan_turns_on_swot_where_needed(db, posting):
    """경험 나누기 때 AI 가 회사 분석이 꼭 필요한 문항을 켠다. 직접 정한 문항은 그대로."""
    pid, q2 = posting
    q1 = db.execute("SELECT id FROM essay_questions WHERE posting_id = ? AND no = 1", (pid,)).fetchone()[0]

    class SwotPlan(DraftLLM):
        def run(self, prompt):
            self.prompts.append(prompt)
            out = {"assign": [{"no": 1, "exps": [], "why": "동기", "swot": True},
                              {"no": 2, "exps": ["E1"], "why": "성과", "swot": True}]}
            return Reply(text=json.dumps(out, ensure_ascii=False), input_tokens=10, output_tokens=10)

    db.execute("UPDATE essay_questions SET use_swot = 0 WHERE id = ?", (q2,))   # 2번은 직접 껐다
    db.commit()
    llm = SwotPlan()
    draft.plan(db, pid, llm)
    assert "swot 에 true/false" in llm.prompts[-1]
    use = dict(db.execute("SELECT id, use_swot FROM essay_questions WHERE posting_id = ?", (pid,)).fetchall())
    assert use[q1] == 1 and use[q2] == 0


def test_unchecked_experience_is_taken_out(db, posting):
    """체크를 푼 경험은 지금 글에서 빼라고 짚고, 그래도 남으면 한 번 더."""
    pid, q2 = posting
    db.execute("UPDATE experiences SET title = 'SSAFY 알고리즘 스터디' WHERE id = 2")
    db.commit()
    essays.save(db, pid, q2, "투자동아리 이야기. SSAFY 알고리즘 스터디를 열었습니다.", [1, 2])

    class Sticky(DraftLLM):
        def run(self, prompt):
            self.prompts.append(prompt)
            keep = "그 문장을 빼고 다시 써" not in prompt
            sents = [{"text": "투자동아리에서 보고서를 맡았습니다.", "src": ["E1.role"]}]
            if keep:
                sents.append({"text": "SSAFY 알고리즘 스터디도 열었습니다.", "src": ["T"]})
            return Reply(text=json.dumps({"sentences": sents, "gaps": []}, ensure_ascii=False), input_tokens=10, output_tokens=10)

    llm = Sticky()
    draft.write_draft(db, pid, q2, llm, exp_ids=[1])
    assert "뺄 경험 (지원자가 체크를 풀었어" in llm.prompts[0] and "- SSAFY 알고리즘 스터디" in llm.prompts[0]
    assert len(llm.prompts) == 2 and "SSAFY" not in essays.versions(db, q2)[0]["text"]


def test_unchecked_then_saved_is_still_taken_out(db, posting):
    """체크를 풀고 「저장」부터 눌러 최신 버전엔 그 경험이 없어도, 앞 버전에 쓰였고 글에 이야기가 남았으면 뺄 경험으로 짚는다.
    앞 버전에만 있고 글에 흔적이 없는 경험은 짚지 않는다."""
    pid, q2 = posting
    db.execute("UPDATE experiences SET title = 'SSAFY 알고리즘 스터디' WHERE id = 2")
    db.execute("INSERT INTO experiences(id, title, card_text) VALUES (3, '카페 아르바이트 재고관리', '역할: 발주')")
    db.commit()
    essays.save(db, pid, q2, "투자동아리 이야기. 카페 재고 이야기.", [1, 2, 3], source="ai", notes={"experience_ids": [1, 2, 3]})
    essays.save(db, pid, q2, "투자동아리 이야기. 알고리즘 스터디를 열어 8명이 되었습니다.", [1])   # 체크를 풀고 저장
    llm = DraftLLM()
    draft.write_draft(db, pid, q2, llm, exp_ids=[1])
    p = llm.prompts[0]
    assert "- SSAFY 알고리즘 스터디" in p and "- 카페 아르바이트" not in p


def test_feedback_popup_grows_and_stays_on_screen():
    """피드백 칸은 적는 만큼 늘고, 창 크기는 스크롤바를 뺀 실제 보이는 곳으로 재서 화면 안에 둔다."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "app/templates/essay.html").read_text(encoding="utf-8")
    assert "document.documentElement.clientWidth" in src and 'note.addEventListener("input", grow)' in src
    assert "window.innerWidth - w" not in src

def test_plan_writes_question_focus_and_modal_shows_it(client):
    """경험 나누기 AI 1번이 문항마다 「이 문항에서 중요한 것」도 같이 적고, 쓸 경험 전체 보기 모달에 보인다."""
    db = client.app.state.db
    pid, _ = store.add_posting(db, text="가나증권 IB 신입 채용 " * 10, provider=CardLLM())
    for i in range(1, 8):
        db.execute("INSERT INTO experiences(id, title, card_text) VALUES (?, ?, '역할: 분석')", (i, f"경험 {i}"))
    db.commit()
    q2 = db.execute("SELECT id FROM essay_questions WHERE posting_id = ? AND no = 2", (pid,)).fetchone()[0]

    class FocusPlan(DraftLLM):
        def run(self, prompt):
            self.prompts.append(prompt)
            out = {"assign": [{"no": 2, "exps": ["E1"], "why": "성과"}],
                   "focus": [{"no": 2, "keys": ["숫자로 성과", "분석 근거", "넷째", "다섯째"], "line": "분석이 바꾼 것을 숫자로"},
                             {"no": "x"}]}
            return Reply(text=json.dumps(out, ensure_ascii=False), input_tokens=10, output_tokens=10)

    llm = FocusPlan()
    draft.plan(db, pid, llm)
    assert "focus: 모든 문항" in llm.prompts[-1]
    f = json.loads(db.execute("SELECT focus_json FROM essay_questions WHERE id = ?", (q2,)).fetchone()[0])
    assert f == {"keys": ["숫자로 성과", "분석 근거", "넷째"], "line": "분석이 바꾼 것을 숫자로"}
    page = client.get(f"/postings/{pid}/essays/{q2}").text
    assert 'id="exp-all"' in page and "경험 7개 전체 보기" in page and "더 보기" not in page.split('id="exp-pick"')[1].split("</dialog>")[0]
    assert '<span class="exp-modal__key">숫자로 성과</span>' in page and "분석이 바꾼 것을 숫자로" in page

def test_feedback_form_does_not_trigger_leave_warning():
    """피드백 달기는 적은 글을 같이 보내 먼저 저장하므로 「사이트에서 나가시겠습니까?」를 띄우지 않는다."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "app/templates/essay.html").read_text(encoding="utf-8")
    assert 'id="fbpop" method="post" data-keeps-typed' in src
    assert '"keepsTyped" in e.target.dataset' in src
