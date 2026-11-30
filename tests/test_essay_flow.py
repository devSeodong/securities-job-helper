"""자소서 화면 맨 위 단계 막대와 「지금 할 일」(essays.flow, AI 호출 없음)."""
from app.services.postings.essays import flow


def v(current=None, review=None, panel=None, gaps=None, draft=None, n=100):
    return {"posting": {"id": 1}, "q": {"id": 2}, "current": current, "review": review, "panel": panel,
            "gap_status": gaps or {"open": 0, "total": 0, "answered_since": 0}, "last_draft": draft,
            "counts": {"with_spaces": n}}


def now(d):
    return [s["name"] for s in d["steps"] if s["state"] == "now"][0]


CUR = {"version": 3, "source": "user"}


def test_flow_steps_in_order():
    d = flow(v())
    assert now(d) == "쓰기" and d["label"] == "AI 초안 쓰기" and d["action"].endswith("/draft")
    d = flow(v(CUR, gaps={"open": 2, "total": 2, "answered_since": 0}))
    assert d["label"] == "질문 2개 답하기" and d["how"] == "link" and d["action"] == "#gaps"
    d = flow(v({"version": 3, "source": "ai"}, gaps={"open": 0, "total": 2, "answered_since": 2}))
    assert d["label"] == "AI 초안 다시 쓰기"
    d = flow(v(CUR, n=900), 800)
    assert now(d) == "빠른 검토" and d["label"] == "글자 수 맞추기" and "100자" in d["say"]
    d = flow(v(CUR), 800)
    assert now(d) == "빠른 검토" and d["action"].endswith("/review") and d["tab"] == "quick"
    rv = {"id": 5, "version": 3}
    d = flow(v(CUR, rv), 800)
    assert now(d) == "15인 심사" and d["label"] == "15인 심사 받기" and d["tab"] == "quick"   # 방금 받은 빠른 검토를 보여 줌
    pv = {"id": 9, "version": 3, "status": "running"}
    assert flow(v(CUR, rv, pv))["label"] == "진행 보기"
    pv = {"id": 9, "version": 3, "status": "done", "left": 4}
    d = flow(v(CUR, rv, pv))
    assert d["label"] == "남은 곳 4곳 고치기" and d["action"] == "/reviews/9" and d["tab"] == "panel"
    d = flow(v({"version": 5, "source": "user"}, rv, dict(pv, left=0)))
    assert now(d) == "마무리" and d["action"] == "/postings/1/preview"
    assert [s["state"] for s in d["steps"]] == ["done", "done", "done", "now"]


def test_flow_review_once_is_enough_until_redraft():
    # 고친 문장을 넣어 버전이 올라도 다시 검토하라고 붙잡지 않는다. AI 초안을 새로 쓰면 다시 검토할 차례
    rv = {"id": 5, "version": 3}
    assert now(flow(v({"version": 4, "source": "user"}, rv))) == "15인 심사"
    assert now(flow(v({"version": 6, "source": "ai"}, rv, draft={"version": 6}))) == "빠른 검토"
    # 15인 심사를 먼저 받았으면 빠른 검토는 건너뛴 것으로 본다
    pv = {"id": 9, "version": 3, "status": "done", "left": 0}
    assert now(flow(v(CUR, None, pv))) == "마무리"


def test_flow_open_question_does_not_rewind_steps():
    # 검토에서 나온 질문이 남아도 막대는 온 데까지 그대로, 할 일만 질문 답하기
    pv = {"id": 9, "version": 3, "status": "done", "left": 2}
    d = flow(v(CUR, {"id": 5, "version": 3}, pv, gaps={"open": 1, "total": 1, "answered_since": 0}))
    assert now(d) == "15인 심사" and d["label"] == "질문 1개 답하기"
