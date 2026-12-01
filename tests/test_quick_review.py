"""F-11 빠른 검토. 가짜 AI 만 쓴다."""

import json

import pytest

from app.services.llm.providers import LLMError, Reply
from app.services.postings import essays, store
from app.services.review import quick
from tests.test_postings import CardLLM


class ReviewLLM:
    name, model = "fake", "fake-1"

    def __init__(self, fail=False):
        self.prompts, self.fail = [], fail

    def available(self):
        return True, None

    def run(self, prompt):
        if self.fail:
            raise LLMError("Claude에 로그인이 필요해요.")
        self.prompts.append(prompt)
        out = {"summary": "성과가 숫자로 드러나지 않아요.", "scores": {"fit": 4, "specific": 2, "job": "3", "structure": 9, "fact": None},
               "issues": [{"quote": "열심히 했습니다.", "kind": "specific", "severity": "high", "problem": "무엇을 했는지 없음",
                           "fix": "비교기업을 매출 구성 기준으로 다시 골랐습니다.", "need_info": None},
                          {"quote": "AI가 바꿔 옮긴 문장", "kind": "fact", "severity": "low", "problem": "인용 없음", "fix": "x"},
                          {"quote": "", "kind": "?", "problem": "성과 숫자가 필요", "fix": None, "need_info": "보고서를 몇 명이 봤나요?"}],
               "interview": ["왜 그 비교기업을 골랐나요?"]}
        return Reply(text=json.dumps(out, ensure_ascii=False), input_tokens=100, output_tokens=50)


@pytest.fixture
def answered(db):
    pid, _ = store.add_posting(db, text="가나증권 IB 신입 채용 " * 10, provider=CardLLM())
    db.execute("INSERT INTO experiences(id, title, card_text) VALUES (1, '투자동아리 기업분석', ?)", ("역할: 밸류에이션 " * 300,))
    db.commit()
    qid = db.execute("SELECT id FROM essay_questions WHERE posting_id = ? AND no = 2", (pid,)).fetchone()[0]
    essays.save(db, pid, qid, "보고서를 맡았습니다. 열심히 했습니다.", [1])
    return pid, qid


def test_review_issues_scores_and_gap(db, answered):
    pid, qid = answered
    llm = ReviewLLM()
    r = quick.run(db, pid, qid, llm)
    assert r["new"]
    assert len(llm.prompts[0]) <= quick.MAX_PROMPT_CHARS + 200     # 긴 카드는 잘라서 보낸다
    rv = quick.latest(db, qid)
    assert dict(rv["scores"]) == {"문항 적합": 4, "구체성": 2, "직무 연결": 3, "구성": 5}
    first = rv["issues"][0]
    assert first["suggestion_before"] == "열심히 했습니다." and first["suggestion_after"].startswith("비교기업")
    assert rv["issues"][-1]["suggestion_before"] is None          # 답에 없는 인용은 버림
    gap = [i for i in rv["issues"] if i["question_id"]]
    assert len(gap) == 1 and db.execute("SELECT text FROM questions WHERE id = ?", (gap[0]["question_id"],)).fetchone()[0] == "보고서를 몇 명이 봤나요?"
    # 같은 글이면 다시 부르지 않는다
    assert quick.run(db, pid, qid, llm) == {"id": r["id"], "new": False} and len(llm.prompts) == 1

    ver = quick.apply_fix(db, pid, qid, first["id"])
    assert ver == 2 and "비교기업을 매출 구성 기준으로" in essays.versions(db, qid)[0]["text"]
    rv = quick.latest(db, qid)
    assert rv["stale"] and rv["issues"][0]["status"] == "resolved"
    with pytest.raises(ValueError):
        quick.apply_fix(db, pid, qid, first["id"])


def test_review_needs_answer_and_records_failure(db):
    pid, _ = store.add_posting(db, text="가나증권 IB 신입 채용 " * 10, provider=CardLLM())
    qid = db.execute("SELECT id FROM essay_questions WHERE posting_id = ? AND no = 1", (pid,)).fetchone()[0]
    with pytest.raises(ValueError):
        quick.run(db, pid, qid, ReviewLLM())
    essays.save(db, pid, qid, "답", [])
    with pytest.raises(LLMError):
        quick.run(db, pid, qid, ReviewLLM(fail=True))
    assert db.execute("SELECT status FROM reviews").fetchone()[0] == "failed"


def test_review_page(client, monkeypatch):
    monkeypatch.setattr(store, "pick_provider", lambda conn, purpose: CardLLM())
    monkeypatch.setattr(quick, "pick_provider", lambda conn, purpose: ReviewLLM())
    r = client.post("/postings", data={"url": "", "text": "가나증권 IB 신입 채용 " * 10})
    pid = r.url.path.rsplit("/", 1)[1]
    qid = client.app.state.db.execute("SELECT id FROM essay_questions WHERE posting_id = ? AND no = 1", (pid,)).fetchone()[0]
    client.post(f"/postings/{pid}/essays/{qid}/save", data={"text": "열심히 했습니다."})
    r = client.post(f"/postings/{pid}/essays/{qid}/review", data={"text": ""})
    card = r.text[r.text.index('id="review-card"'):]
    assert "빠른 검토를 마쳤어요" in r.text and "고칠 곳 3개 보기" in card and "이렇게 고치기" not in card   # 화면엔 총평·점수만
    r = client.get(f"/postings/{pid}/essays/{qid}/review")                                       # 상세 화면
    assert "고칠 곳이 3개 있어요" in r.text and "이렇게 고치기" in r.text and "꼬리 질문" in r.text
    iid = client.app.state.db.execute("SELECT id FROM review_issues WHERE suggestion_after IS NOT NULL").fetchone()[0]
    r = client.post(f"/postings/{pid}/essays/{qid}/issues/{iid}/apply", data={"text": ""})
    assert r.url.path.endswith("/review") and "2번째 버전으로 저장했어요" in r.text and "그 뒤로 글이 바뀌었어요" in r.text


def test_review_question_answered_in_place(client, monkeypatch):
    # 검토에서 나온 질문은 상세 화면을 떠나지 않고 그 지적 밑에서 바로 답한다
    monkeypatch.setattr(store, "pick_provider", lambda conn, purpose: CardLLM())
    monkeypatch.setattr(quick, "pick_provider", lambda conn, purpose: ReviewLLM())
    r = client.post("/postings", data={"url": "", "text": "가나증권 IB 신입 채용 " * 10})
    pid = r.url.path.rsplit("/", 1)[1]
    qid = client.app.state.db.execute("SELECT id FROM essay_questions WHERE posting_id = ? AND no = 1", (pid,)).fetchone()[0]
    client.post(f"/postings/{pid}/essays/{qid}/save", data={"text": "열심히 했습니다."})
    client.post(f"/postings/{pid}/essays/{qid}/review", data={"text": ""})
    ask = client.app.state.db.execute("SELECT question_id FROM review_issues WHERE question_id IS NOT NULL").fetchone()[0]
    back = f"/postings/{pid}/essays/{qid}/review"
    page = client.get(back).text
    iid = client.app.state.db.execute("SELECT id FROM review_issues WHERE question_id = ?", (ask,)).fetchone()[0]
    assert "보고서를 몇 명이 봤나요?" in page and f'action="/postings/{pid}/essays/{qid}/issues/{iid}/answer"' in page
    assert "/questions?q=" not in page and f'formaction="/questions/{ask}/skip"' in page     # 몰라요
    r = client.post(f"/postings/{pid}/essays/{qid}/issues/{iid}/answer", data={"text": "30명이 봤어요"}, follow_redirects=False)
    assert r.headers["location"] == f"{back}#issue-{iid}"
    assert client.app.state.db.execute("SELECT status FROM questions WHERE id = ?", (ask,)).fetchone()[0] == "answered"
    assert "알려 준 내용: 30명이 봤어요" in client.get(back).text
