"""F-10 자소서 편집기. 가짜 공고·가짜 경험만 쓴다."""

import json

import pytest

from app.services.postings import essays, store
from tests.test_postings import CARD, CardLLM


@pytest.fixture
def posting(db):
    pid, _ = store.add_posting(db, text="가나증권 IB 신입 채용 " * 10, provider=CardLLM(dict(CARD, keywords=["밸류에이션", "IPO"])))
    qid = db.execute("SELECT id FROM essay_questions WHERE posting_id = ? AND no = 2", (pid,)).fetchone()[0]
    for title, card, tags in [("투자동아리 기업분석", "상장 예정 기업 밸류에이션 보고서 작성, 목표주가 산정", ["밸류에이션"]),
                              ("카페 아르바이트 재고 관리", "발주표 엑셀 정리로 폐기율 감소", ["엑셀"]),
                              ("교내 축제 기획", "부스 운영 일정 조율", ["협업"])]:
        db.execute("INSERT INTO experiences(title, card_text, tags_json) VALUES (?, ?, ?)", (title, card, json.dumps(tags, ensure_ascii=False)))
    db.commit()
    return pid, qid


def test_counts():
    c = essays.counts("가나 다\nab")
    assert c == {"with_spaces": 7, "no_spaces": 5, "bytes": 10}


def test_versions_and_restore(db, posting):
    pid, qid = posting
    assert essays.save(db, pid, qid, "첫 초안", [1]) == (1, True)
    assert essays.save(db, pid, qid, "첫 초안\r\n", [1]) == (1, False)   # 같은 내용이면 버전 안 늘림
    assert essays.save(db, pid, qid, "고친 초안", [1, 2]) == (2, True)
    assert essays.version_of(db, pid, qid, 1) == {"version": 1, "text": "첫 초안", "experience_ids": [1]}   # 불러오기는 저장 안 함
    vs = essays.versions(db, qid)
    assert [v["version"] for v in vs] == [2, 1]
    assert db.execute("SELECT status FROM postings WHERE id = ?", (pid,)).fetchone()[0] == "writing"
    with pytest.raises(KeyError):
        essays.save(db, pid + 99, qid, "x", [])


def test_suggest_matches_question_and_keywords(db, posting):
    pid, qid = posting
    s = essays.suggest(db, "숫자로 성과를 낸 경험과 밸류에이션 역량", ["밸류에이션", "IPO"])
    assert s[0]["title"] == "투자동아리 기업분석"
    assert all(x["title"] != "교내 축제 기획" for x in s)


def test_progress_over_limit(db, posting):
    pid, qid = posting   # 2번 문항 800자 제한
    assert essays.progress(db, qid, 800)["state"] == "empty"
    essays.save(db, pid, qid, "가" * 801, [])
    p = essays.progress(db, qid, 800)
    assert p["state"] == "over" and "1자 넘음" in p["label"]


def test_editor_pages(client, monkeypatch):
    monkeypatch.setattr(store, "pick_provider", lambda conn, purpose: CardLLM())
    r = client.post("/postings", data={"url": "", "text": "가나증권 IB 신입 채용 " * 10})
    pid = r.url.path.rsplit("/", 1)[1]
    db = client.app.state.db
    db.execute("INSERT INTO experiences(title, card_text) VALUES ('투자동아리 기업분석', '밸류에이션 보고서')")
    db.commit()
    qid = db.execute("SELECT id FROM essay_questions WHERE posting_id = ? AND no = 1", (pid,)).fetchone()[0]
    r = client.get(f"/postings/{pid}/essays/{qid}")
    assert "쓰기 시작해요" in r.text and "1,000자" in r.text and "투자동아리 기업분석" in r.text
    r = client.post(f"/postings/{pid}/essays/{qid}/save", data={"text": "지원 동기 초안", "exp": ["1"]})
    assert "1번째 버전으로 저장했어요" in r.text and "checked" in r.text
    client.post(f"/postings/{pid}/essays/{qid}/save", data={"text": "지원 동기 두 번째"})
    old = client.get(f"/postings/{pid}/essays/{qid}/versions/1").json()
    assert old["text"] == "지원 동기 초안" and essays.versions(db, qid)[0]["version"] == 2     # 불러오기만으론 버전이 안 늘어요
    r = client.post(f"/postings/{pid}/essays/{qid}/save", data={"text": old["text"], "exp": ["1"], "restored_from": "1"})
    assert "불러온 1번째 글을 3번째 버전으로 저장했어요" in r.text and "지원 동기 초안</textarea>" in r.text
    r = client.get(f"/postings/{pid}")
    assert "이어 쓰기" in r.text and "3번째 버전" in r.text


def test_preview_summary(db, posting):
    pid, q2 = posting
    q1 = db.execute("SELECT id FROM essay_questions WHERE posting_id = ? AND no = 1", (pid,)).fetchone()[0]
    essays.save(db, pid, q1, "지원 동기 답", [1])
    v = essays.preview(db, pid)
    assert v["written"] == 1 and v["questions"][1]["state"] == "empty" and "(아직 안 씀)" in v["plain"]
    essays.save(db, pid, q2, "가" * 801, [1])
    v = essays.preview(db, pid)
    assert v["over"] == 1 and v["repeated"] == ["투자동아리 기업분석"]
    assert v["plain"].startswith("1. 가나증권에 지원한 동기를 적어 주세요 (1,000자)\n\n지원 동기 답")


def test_preview_page(client, monkeypatch):
    monkeypatch.setattr(store, "pick_provider", lambda conn, purpose: CardLLM())
    r = client.post("/postings", data={"url": "", "text": "가나증권 IB 신입 채용 " * 10})
    pid = r.url.path.rsplit("/", 1)[1]
    assert "전체 미리보기" in r.text
    db = client.app.state.db
    qid = db.execute("SELECT id FROM essay_questions WHERE posting_id = ? AND no = 1", (pid,)).fetchone()[0]
    client.post(f"/postings/{pid}/essays/{qid}/save", data={"text": "첫 줄\n둘째 줄"})
    r = client.get(f"/postings/{pid}/preview")
    assert "문항 2개 중 1개를 썼어요" in r.text and "첫 줄\n둘째 줄" in r.text and "전체 복사" in r.text


def test_diff_words(db, posting):
    pid, qid = posting
    essays.save(db, pid, qid, "보고서를 맡았습니다.\n편차가 컸습니다.", [])
    essays.save(db, pid, qid, "보고서 세 건을 맡았습니다.\n편차가 컸습니다.", [])
    d = essays.diff(db, pid, qid, 1, 2)
    assert ("del", "보고서를") in d["parts"] and ("add", "보고서 세 건을") in d["parts"]
    assert any(k == "same" and "편차가 컸습니다." in t for k, t in d["parts"])
    assert d["all"] == [2, 1]
    with pytest.raises(KeyError):
        essays.diff(db, pid, qid, 1, 9)


def test_diff_fragment(client, monkeypatch):
    monkeypatch.setattr(store, "pick_provider", lambda conn, purpose: CardLLM())
    r = client.post("/postings", data={"url": "", "text": "가나증권 IB 신입 채용 " * 10})
    pid = r.url.path.rsplit("/", 1)[1]
    qid = client.app.state.db.execute("SELECT id FROM essay_questions WHERE posting_id = ? AND no = 1", (pid,)).fetchone()[0]
    client.post(f"/postings/{pid}/essays/{qid}/save", data={"text": "처음 <글>"})
    r = client.post(f"/postings/{pid}/essays/{qid}/save", data={"text": "고친 <글>"})
    assert 'data-diff="1:2"' in r.text
    r = client.get(f"/postings/{pid}/essays/{qid}/diff", params={"a": 1, "b": 2})
    assert "<del>처음</del>" in r.text and "<ins>고친</ins>" in r.text and "&lt;글&gt;" in r.text


def test_editor_folds_long_lists(client):
    # 쓸 경험은 5개만 보이고 나머지는 「전체 보기」 모달(찾기), 버전은 3개만 보이고 더 보기
    from app.services.postings import essays
    from tests.test_panel_review import _setup
    db = client.app.state.db
    pid, qid = _setup(db)
    for i in range(14):
        db.execute("INSERT INTO experiences(title, card_text) VALUES (?, ?)", (f"가짜 경험 {i}", "내용"))
    db.commit()
    for i in range(5):
        essays.save(db, pid, qid, f"버전 {i} 글", [])
    page = client.get(f"/postings/{pid}/essays/{qid}").text
    assert 'id="exp-search"' in page and 'id="exp-all"' in page and "개 전체 보기" in page
    assert page.count('class="is-more" hidden') >= 9
    assert "이전 버전" in page and page.count('ver-row is-more') >= 2


def test_load_old_version_does_not_pile_up_versions(client):
    """다시 불러오기는 답 칸에 넣기만 하고(버전 안 늘림), 저장할 때만 「N번째를 다시 불러옴」 버전이 생긴다."""
    from app.services.postings import essays
    from tests.test_panel_review import _setup
    db = client.app.state.db
    pid, qid = _setup(db)                          # 1번째
    essays.save(db, pid, qid, "두 번째 글", [1])    # 2번째
    page = client.get(f"/postings/{pid}/essays/{qid}").text
    assert 'data-load="1"' in page and "/restore" not in page
    for _ in range(3):
        client.get(f"/postings/{pid}/essays/{qid}/versions/1")
    assert len(essays.versions(db, qid)) == 2
    first = essays.versions(db, qid)[-1]["text"]
    client.post(f"/postings/{pid}/essays/{qid}/save", data={"text": first, "exp": ["1"], "restored_from": "1"})
    v = essays.versions(db, qid)[0]
    assert v["version"] == 3 and v["kind"] == "1번째를 다시 불러옴"
    page = client.get(f"/postings/{pid}/essays/{qid}").text
    assert "1번째 버전을 다시 불러온 글이에요" in page and "1번째를 다시 불러옴" in page and "지금 글" in page
    client.post(f"/postings/{pid}/essays/{qid}/save", data={"text": "두 번째 글 조금 고침", "exp": ["1"], "restored_from": "2"})
    assert essays.versions(db, qid)[0]["kind"] == "2번째를 불러와 고침"
    assert client.get(f"/postings/{pid}/essays/{qid}/versions/99").status_code == 404

def test_mark_question_done_and_see_it_everywhere(client):
    """「이 문항 마무리했어요」: 적던 글은 먼저 저장, 다른 문항 목록·공고 화면·지원 현황에 마무리 수가 보이고 뒤에 고치면 표시."""
    from app.services.postings import essays
    from tests.test_panel_review import _setup
    db = client.app.state.db
    pid, qid = _setup(db)
    total = db.execute("SELECT COUNT(*) FROM essay_questions WHERE posting_id = ?", (pid,)).fetchone()[0]
    page = client.get(f"/postings/{pid}/essays/{qid}").text
    assert "이 문항 마무리했어요" in page and f"마무리 0/{total}" in page and "지금 문항" in page
    r = client.post(f"/postings/{pid}/essays/{qid}/done", data={"on": "1", "text": "적고 저장 안 한 글", "exp": ["1"]},
                    follow_redirects=False)
    assert r.status_code == 303
    g = essays.progress(db, qid, None)
    assert g["done"] and not g["edited"] and g["version"] == 2           # 적던 글이 2번째 버전으로 저장되고 그 버전으로 마무리
    page = client.get(f"/postings/{pid}/essays/{qid}").text
    assert f"마무리 1/{total}" in page and "✓ 마무리" in page and 'aria-checked="true"' in page
    assert "이 문항은 마무리했어요" in page                                # 지금 할 일도 마무리
    essays.save(db, pid, qid, "마무리 뒤 고친 글", [1])
    assert essays.progress(db, qid, None)["edited"]
    assert "마무리 뒤 고침" in client.get(f"/postings/{pid}/essays/{qid}").text
    assert f"마무리 1/{total}" in client.get(f"/postings/{pid}").text
    db.execute("UPDATE postings SET status = 'writing' WHERE id = ?", (pid,)); db.commit()
    assert f"마무리 1/{total}" in client.get("/applications").text
    client.post(f"/postings/{pid}/essays/{qid}/done", data={"on": ""})
    assert not essays.progress(db, qid, None)["done"]


def test_stay_in_place_after_submit_even_with_hash():
    """마무리 체크·피드백 달기처럼 같은 화면으로 #자리를 붙여 돌아와도 보던 자리에 머문다."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "app/static/app.js").read_text(encoding="utf-8")
    assert "if (y && !location.hash)" not in src
    assert 'history.scrollRestoration = "manual"' in src and 'addEventListener("load", () => { stay();' in src
    # AI 작업이 끝나 새로 고칠 때·「화면 새로 고침」·뒤로 가기도 같은 자리(떠날 때 늘 적어 둠)
    assert 'addEventListener("pagehide", keep)' in src and 'nav === "reload"' in src
