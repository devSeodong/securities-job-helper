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
        return Reply(text=json.dumps({"text": self.out}, ensure_ascii=False), input_tokens=1, output_tokens=1)


def _limit(db, qid, n):
    db.execute("UPDATE essay_questions SET char_limit = ? WHERE id = ?", (n, qid))
    db.commit()


def test_fit_shortens_into_new_version(db):
    pid, qid = _setup(db)
    _limit(db, qid, 60)
    long = "[숫자로 남긴 보고서]\n비교기업 12곳을 분석해 밸류에이션 보고서를 정말 열심히 열심히 맡아 썼습니다.\n\n그 결과 대표 자료가 되었습니다."
    essays.save(db, pid, qid, long, [1])
    llm = FitLLM("[숫자로 남긴 보고서]\n비교기업 12곳을 분석해 **보고서**를 썼습니다.\n\n대표 자료가 됐습니다.")
    r = fit.fit(db, pid, qid, llm)
    assert r["new"] and r["before"] == len(long) and r["after"] <= 60
    assert "60자" in llm.prompts[0] and "［빈 자리 N］" in llm.prompts[0]
    cur = db.execute("SELECT text FROM essay_answers WHERE essay_question_id = ? ORDER BY version DESC", (qid,)).fetchone()[0]
    assert cur.startswith("[숫자로 남긴 보고서]\n") and "**" not in cur and "\n\n" in cur      # 소제목·문단은 그대로, 기호는 뺌


def test_fit_skips_when_within_limit_and_page_button(client):
    db = client.app.state.db
    pid, qid = _setup(db)
    _limit(db, qid, 2000)
    assert fit.fit(db, pid, qid, FitLLM("x"))["new"] is False                           # 제한 안이면 AI 를 안 부른다
    assert "글자 수 맞추기" not in client.get(f"/postings/{pid}/essays/{qid}").text
    _limit(db, qid, 10)
    assert "글자 수 맞추기" in client.get(f"/postings/{pid}/essays/{qid}").text


def test_result_page_shows_length_after_fix(client, two):
    from app.services.review import panel
    db = client.app.state.db
    pid, qid = _setup(db)
    _limit(db, qid, 50)
    r = panel.start(db, pid, qid, two)
    panel.run(db, r["id"], two)
    i = next(x for x in panel.view(db, r["id"])["left"] if x["suggestion_after"])
    page = client.get(f"/reviews/{r['id']}?issue={i['id']}").text
    assert 'id="fix-len"' in page and 'data-limit="50"' in page
