"""F-10 글자 수 맞추기: 넘친 답을 AI 1번으로 줄여 새 버전. 가짜 AI 만 쓴다."""

import json

from app.services.llm.providers import Reply
from app.services.postings import essays, fit
from tests.test_panel_review import _setup, two  # noqa: F401


class FitLLM:
    name, model = "fake", "fake-1"

    def __init__(self, out):
        self.out, self.prompts = out, []

    def available(self):
        return True, None

    def run(self, prompt):
        self.prompts.append(prompt)
        return Reply(text=json.dumps({"edits": self.out}, ensure_ascii=False), input_tokens=1, output_tokens=1)


def _limit(db, qid, n):
    db.execute("UPDATE essay_questions SET char_limit = ? WHERE id = ?", (n, qid))
    db.commit()


def test_fit_shortens_into_new_version(db):
    pid, qid = _setup(db)
    _limit(db, qid, 60)
    long = "[숫자로 남긴 보고서]\n비교기업 12곳을 분석해 밸류에이션 보고서를 정말 열심히 열심히 맡아 썼습니다.\n\n그 결과 대표 자료가 되었습니다."
    essays.save(db, pid, qid, long, [1])
    llm = FitLLM([{"no": 2, "to": "비교기업 12곳을 분석해 **보고서**를 썼습니다."}, {"no": 3, "to": "대표 자료가 됐습니다."}])
    r = fit.fit(db, pid, qid, llm)
    assert r["new"] and r["before"] == len(long) and r["after"] <= 60 and len(llm.prompts) == 1
    assert "60자" in llm.prompts[0] and "［빈 자리 N］" in llm.prompts[0]
    assert "[2] 비교기업" in llm.prompts[0] and "답 전체를 다시 쓰지 말고" in llm.prompts[0]     # 줄일 문장만 번호로 받는다
    cur = db.execute("SELECT text FROM essay_answers WHERE essay_question_id = ? ORDER BY version DESC", (qid,)).fetchone()[0]
    assert cur.startswith("[숫자로 남긴 보고서]\n") and "**" not in cur and "\n\n" in cur      # 소제목·문단은 그대로, 기호는 뺌


def test_fit_skips_when_within_limit_and_page_button(client):
    db = client.app.state.db
    pid, qid = _setup(db)
    _limit(db, qid, 2000)
    assert fit.fit(db, pid, qid, FitLLM([]))["new"] is False                           # 제한 안이면 AI 를 안 부른다
    assert 'id="fit-slot" hidden' in client.get(f"/postings/{pid}/essays/{qid}").text   # 넘기 전엔 숨김
    _limit(db, qid, 10)
    page = client.get(f"/postings/{pid}/essays/{qid}").text
    assert "글자 수 맞추기" in page and 'id="fit-slot" hidden' not in page


def test_result_page_shows_length_after_fix(client, two):
    from app.services.review import panel
    db = client.app.state.db
    pid, qid = _setup(db)
    _limit(db, qid, 50)
    r = panel.start(db, pid, qid, two)
    panel.run(db, r["id"], two)
    i = next(x for x in panel.view(db, r["id"])["left"] if x["suggestion_after"])
    page = client.get(f"/reviews/{r['id']}?issue={i['id']}").text
    assert 'class="muted small fix-len"' in page and 'data-limit="50"' in page


def test_fit_button_follows_typing_and_saves_typed_text(client):
    # 버튼은 처음부터 자리에 있다가(숨김) 적는 동안 넘으면 뜬다. 누르면 적은 글을 먼저 저장한다.
    db = client.app.state.db
    pid, qid = _setup(db)
    _limit(db, qid, 60)
    essays.save(db, pid, qid, "짧은 글", [])
    page = client.get(f"/postings/{pid}/essays/{qid}").text
    assert 'id="fit-slot" hidden' in page and 'id="fit-over"' in page
    typed = "저장 안 하고 마구 적은 긴 글이에요. " * 5
    client.post(f"/postings/{pid}/essays/{qid}/fit", data={"text": typed})
    texts = [r[0] for r in db.execute("SELECT text FROM essay_answers WHERE essay_question_id = ?", (qid,))]
    assert typed.strip() in texts                                     # 적은 글이 먼저 버전으로 남고, 그걸 줄인다


def test_rules_sit_above_answer(client):
    from app.services.postings import rules
    db = client.app.state.db
    pid, qid = _setup(db)
    page = client.get(f"/postings/{pid}/essays/{qid}").text
    assert 'class="rulebar' in page and "아직 없어요" in page            # 규칙이 없어도 자리는 보여요
    client.post(f"/postings/{pid}/rules", data={"rules": "가운뎃점(·) 쓰지 않기 / 문단마다 개행하기"})
    essays.save(db, pid, qid, "A·B", [])
    page = client.get(f"/postings/{pid}/essays/{qid}").text
    bar = page[page.index('class="rulebar'):page.index('id="text"')]               # 답 칸 바로 위
    assert "문단마다 개행하기" in bar and 'class="is-bad"' in bar and "1군데 있어요" in bar
    assert bar.startswith("class=\"rulebar is-warn\">") and " open" not in bar[:40]   # 평소엔 한 줄로 접힘
    assert "「가운뎃점(·) 쓰지 않기」 어김" in bar and "<b>2</b>" in bar               # 접힌 줄엔 개수와 어긴 규칙만
    client.post(f"/postings/{pid}/rules", data={"rules": "\n".join(f"가짜 규칙 {i}" for i in range(30))})
    bar = client.get(f"/postings/{pid}/essays/{qid}").text
    bar = bar[bar.index('class="rulebar'):bar.index('id="text"')]
    assert "<b>30</b>" in bar and "외 29개" in bar                                    # 규칙이 많아도 한 줄


def test_answer_card_shows_version_and_last_draft(client):
    from app.services import clock
    db = client.app.state.db
    pid, qid = _setup(db)
    essays.save(db, pid, qid, "AI가 쓴 초안", [], source="ai", notes={"title": ""})
    essays.save(db, pid, qid, "내가 고친 글", [])
    page = client.get(f"/postings/{pid}/essays/{qid}").text
    meta = page[page.index('class="ans-meta"'):page.index('id="counter"')]
    assert "번째 버전</b>" in meta and "오늘" in meta and "AI 초안 오늘" in meta and "저장" in meta
    assert clock.when("2026-11-30 07:35:00", clock.datetime(2026, 11, 30, 18)).endswith(":35")


def test_fit_second_round_when_still_over(db):
    # 한 번에 덜 줄었으면 한 번 더(많아야 2번), 줄일 문장이 없으면 알린다
    import pytest
    from app.services.llm.providers import LLMError
    pid, qid = _setup(db)
    _limit(db, qid, 25)
    essays.save(db, pid, qid, "첫째 문장은 꽤 길게 늘어놓은 문장입니다. 둘째 문장도 길게 늘어놓았습니다. 셋째도 그렇습니다.", [1])

    class Two(FitLLM):
        def run(self, prompt):
            self.prompts.append(prompt)
            edits = [{"no": 1, "to": ""}] if len(self.prompts) == 1 else [{"no": 1, "to": "둘째는 짧게."}]
            return Reply(text=json.dumps({"edits": edits}, ensure_ascii=False), input_tokens=1, output_tokens=1)
    llm = Two([])
    r = fit.fit(db, pid, qid, llm)
    assert len(llm.prompts) == 2 and r["after"] <= 25
    _limit(db, qid, 5)
    with pytest.raises(LLMError):
        fit.fit(db, pid, qid, FitLLM([{"no": 99, "to": "x"}]))
