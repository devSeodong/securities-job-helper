"""F-07·F-09 공고 추가와 요건 카드, T-02·T-03 화면. 가짜 공고와 가짜 AI 만 쓴다."""

import json
from datetime import date

import httpx
import pytest

from app.services.ingest.ocr import OcrLine
from app.services.llm.providers import LLMError, Reply
from app.services.postings import store
from app.services.postings.card import clean_card, norm_deadline
from app.services.postings.fetch import FetchError, canonical, fetch

BODY = """<html><head><title>가나증권 2027 신입 채용</title><script>var x=1;</script></head><body>
<h1>가나증권 2027년 상반기 신입사원 채용</h1>
<p>모집 부문: IB 사업부 (기업금융)</p>
<ul><li>지원 자격: 4년제 대학 졸업(예정)자</li><li>우대: 투자자산운용사 자격증</li></ul>
<p>접수 기간: 2027-03-02 ~ 2027-03-15 18:00, 회사 채용 홈페이지 접수</p>
<p>자기소개서 1. 가나증권에 지원한 동기를 적어 주세요 (1,000자)</p>
<p>자기소개서 2. 숫자로 성과를 낸 경험을 적어 주세요 (800자)</p>
<p>전형 절차: 서류 - 인적성 - 1차 면접 - 2차 면접 - 최종 합격. 문의는 채용 담당자 메일로 해 주세요.</p>
</body></html>"""

CARD = {
    "company": "가나증권", "title": "2027년 상반기 신입사원 채용", "job_family": "IB",
    "employment_type": "신입", "deadline": "2027-03-15 18:00", "submit_method": "web",
    "duties": ["기업금융"], "qualifications": ["4년제 대학 졸업(예정)자"], "preferred": ["투자자산운용사"],
    "process": ["서류", "인적성", "1차 면접", "2차 면접"], "documents": [],
    "essay_questions": [{"no": 1, "text": "가나증권에 지원한 동기를 적어 주세요", "char_limit": 1000},
                        {"no": 2, "text": "숫자로 성과를 낸 경험을 적어 주세요", "char_limit": "800"}],
    "keywords": ["밸류에이션", "IB"], "summary": "IB 신입 공고",
}


class CardLLM:
    name, model = "fake", "fake-1"

    def __init__(self, card=CARD, fail=False):
        self.card, self.fail, self.prompts = card, fail, []

    def available(self):
        return True, None

    def run(self, prompt):
        if self.fail:
            raise LLMError("연결된 AI가 없어요.")
        self.prompts.append(prompt)
        return Reply(text=json.dumps(self.card, ensure_ascii=False), input_tokens=100, output_tokens=50)


def site(pages: dict[str, tuple[int, bytes, str]]):
    def handler(req: httpx.Request):
        code, body, ctype = pages.get(str(req.url), (404, b"", "text/html"))
        return httpx.Response(code, content=body, headers={"content-type": ctype})
    return httpx.MockTransport(handler)


URL = "https://recruit.example.com/jobs/1"


def test_canonical_drops_fragment_and_slash():
    assert canonical("https://Recruit.Example.com/jobs/1/#apply") == URL


def test_fetch_reads_text_without_scripts():
    f = fetch(URL, transport=site({URL: (200, BODY.encode(), "text/html; charset=utf-8")}))
    assert "IB 사업부" in f.text and "var x" not in f.text
    assert f.title == "가나증권 2027 신입 채용"
    assert not f.ocr_used


def test_fetch_login_page_asks_for_paste():
    with pytest.raises(FetchError, match="붙여"):
        fetch(URL, transport=site({URL: (403, b"", "text/html")}))


class FakeOcr:
    name = "fake-ocr"

    def recognize(self, data):
        return [OcrLine("다라증권 리서치센터 인턴 채용", 0, 0, 100, 10),
                OcrLine("지원 자격: 경제·경영 전공자 우대, 엑셀 가능자 " * 4, 0, 12, 100, 10),
                OcrLine("자기소개서: 관심 있는 산업과 그 이유를 적어 주세요 (700자) " * 3, 0, 40, 100, 10)]


def test_image_only_posting_uses_ocr():
    img = "https://recruit.example.com/img/poster.png"
    html = f'<html><body><img src="/img/poster.png"></body></html>'.encode()
    f = fetch(URL, ocr=FakeOcr(), transport=site({URL: (200, html, "text/html"), img: (200, b"\x89PNG" + b"0" * 20000, "image/png")}))
    assert f.ocr_used and "리서치센터" in f.text


def test_clean_card_normalizes():
    c = clean_card({"deadline": "2027.3.5 9:00 마감", "submit_method": "HWP", "essay_questions": [{"text": " 문항 ", "char_limit": "x"}, {"text": ""}]})
    assert c["deadline"] == "2027-03-05 09:00" and c["submit_method"] == "hwp"
    assert c["essay_questions"] == [{"no": 1, "text": "문항", "char_limit": None}]
    assert norm_deadline("상시") is None


def test_add_by_url_makes_card_and_questions(db):
    llm = CardLLM()
    pid, msg = store.add_posting(db, url=URL + "#top", transport=site({URL: (200, BODY.encode(), "text/html")}), provider=llm)
    assert "요건 카드" in msg
    p = store.detail(db, pid, today=date(2027, 3, 10))
    assert p["company"] == "가나증권" and p["deadline_at"] == "2027-03-15 18:00" and p["dday"] == "D-5"
    assert [q["char_limit"] for q in p["essays"]] == [1000, 800]
    assert p["submit_label"] == "웹 지원"
    # 같은 주소는 다시 읽지도, AI 를 부르지도 않는다
    pid2, msg2 = store.add_posting(db, url=URL, provider=llm)
    assert pid2 == pid and "이미" in msg2 and len(llm.prompts) == 1


def test_same_body_pasted_is_grouped(db):
    llm = CardLLM()
    text = "다라증권 리서치 인턴 채용 공고입니다. " * 5
    pid, _ = store.add_posting(db, text=text, provider=llm)
    pid2, msg = store.add_posting(db, text=text + "  ", provider=llm)
    assert pid == pid2 and "같은 내용" in msg


def test_short_paste_rejected(db):
    with pytest.raises(FetchError, match="짧아요"):
        store.add_posting(db, text="공고")


def test_without_ai_posting_is_kept_and_card_later(db):
    pid, msg = store.add_posting(db, text="마바증권 WM 신입 채용 안내 " * 6, provider=CardLLM(fail=True))
    assert "AI를 연결한 뒤" in msg
    p = store.detail(db, pid)
    assert p["card"] is None and "AI" in p["card_error"]
    assert "요건 카드를 만들었어요" in store.refresh(db, pid, provider=CardLLM())
    assert store.detail(db, pid)["card"]["company"] == "가나증권"


def test_refresh_marks_change_and_keeps_answered_questions(db):
    pages = {URL: (200, BODY.encode(), "text/html")}
    pid, _ = store.add_posting(db, url=URL, transport=site(pages), provider=CardLLM())
    q1 = db.execute("SELECT id FROM essay_questions WHERE posting_id = ? AND no = 1", (pid,)).fetchone()[0]
    db.execute("INSERT INTO essay_answers(essay_question_id, version, text, char_count) VALUES (?, 1, '초안', 2)", (q1,))
    db.commit()
    assert "그대로" in store.refresh(db, pid, transport=site(pages), provider=CardLLM())
    changed = BODY.replace("2027-03-15", "2027-03-20")
    new_card = dict(CARD, deadline="2027-03-20", essay_questions=[{"no": 1, "text": "입사 후 포부를 적어 주세요", "char_limit": 500}])
    msg = store.refresh(db, pid, transport=site({URL: (200, changed.encode(), "text/html")}), provider=CardLLM(new_card))
    assert "바뀌어서" in msg
    p = store.detail(db, pid)
    assert p["changed_at"] and p["deadline_at"] == "2027-03-20"
    texts = {q["text"] for q in p["essays"]}
    assert texts == {"입사 후 포부를 적어 주세요", "가나증권에 지원한 동기를 적어 주세요"}  # 답 쓴 문항은 남김


def test_list_sorted_by_deadline(db):
    for i, dl in enumerate(["2027-03-20", "2027-03-11", None, "2027-03-01"]):
        store.add_posting(db, text=f"공고 {i} " + "본문 내용 " * 20, provider=CardLLM(dict(CARD, deadline=dl, company=f"회사{i}")))
    v = store.list_view(db, today=date(2027, 3, 10))
    assert [p["company"] for p in v["postings"]] == ["회사1", "회사0", "회사2", "회사3"]
    assert v["urgent"] == 1 and v["postings"][-1]["dday"] == "마감"


def test_pages(client, monkeypatch):
    r = client.get("/")
    assert "공고를 추가해 주세요" in r.text
    monkeypatch.setattr(store, "pick_provider", lambda conn, purpose: CardLLM())
    r = client.post("/postings", data={"url": "", "text": "가나증권 IB 신입 채용 " * 10})
    assert r.status_code == 200 and "요건 카드로 정리했어요" in r.text and "1,000자 이내" in r.text
    pid = r.url.path.rsplit("/", 1)[1]
    r = client.post(f"/postings/{pid}/status", data={"status": "writing"})
    assert "쓰는 중" in r.text
    r = client.get("/")
    assert "가나증권" in r.text and "웹 지원" in r.text
    assert f'action="/postings/{pid}/delete"' in r.text and "자소서·검토도 같이 지워져요" in r.text   # 목록에서 바로 지우기
    r = client.post("/postings", data={"url": "", "text": "짧음"})
    assert "짧아요" in r.text
    r = client.post(f"/postings/{pid}/delete")
    assert "공고를 추가해 주세요" in r.text


def test_euc_kr_page_without_header_charset():
    page = ('<html><head><meta charset="euc-kr"><title>사아증권 채용</title></head><body><p>'
            + "사아증권 리스크관리 신입 채용, 지원 자격과 자기소개서 문항 안내입니다. " * 6 + "</p></body></html>").encode("cp949")
    f = fetch(URL, transport=site({URL: (200, page, "text/html")}))
    assert f.title == "사아증권 채용" and "리스크관리" in f.text


def test_parse_pasted_essays():
    qs = store.parse_essays("1. 지원 동기를 적어 주세요. (1,000자 이내)\n2. 숫자로 성과를 낸 경험을\n구체적으로 적어 주세요 (최대 800자)\n3. 입사 후 포부 0/500")
    assert qs == [{"text": "지원 동기를 적어 주세요.", "char_limit": 1000},
                  {"text": "숫자로 성과를 낸 경험을 구체적으로 적어 주세요", "char_limit": 800},
                  {"text": "입사 후 포부", "char_limit": None}]
    assert store.parse_essays("[문항 1] 본인의 강점은? (500자)\n[문항 2] 실패 경험 (700자 이내)")[1] == {"text": "실패 경험", "char_limit": 700}
    assert [q["text"] for q in store.parse_essays("지원 동기 (1000자)\n\n가장 어려웠던 경험")] == ["지원 동기", "가장 어려웠던 경험"]
    assert store.parse_essays("Q1. 관심을 가진 계기는? 최소 300자 ~ 1,500자") == [{"text": "관심을 가진 계기는?", "char_limit": 1500}]


def test_pasted_essays_survive_card_rebuild(db):
    pid, _ = store.add_posting(db, text="가나증권 IB 신입 " * 10, provider=CardLLM(dict(CARD, essay_questions=[])))
    assert store.add_essays(db, pid, "1. 지원 동기를 적어 주세요 (1,000자)\n2. 협업 경험 (700자)") == 2
    assert store.add_essays(db, pid, "1. 지원 동기를 적어 주세요 (1,200자)") == 0
    db.execute("DELETE FROM requirement_cards")
    store.make_card(db, pid, CardLLM(dict(CARD, essay_questions=[{"no": 1, "text": "협업 경험", "char_limit": 700}])))
    es = store.detail(db, pid)["essays"]
    assert [(q["text"], q["char_limit"], q["source"]) for q in es] == [("지원 동기를 적어 주세요", 1200, "paste"), ("협업 경험", 700, "paste")]
    with pytest.raises(ValueError):
        store.add_essays(db, pid, "   ")


def test_paste_essays_page(client, monkeypatch):
    monkeypatch.setattr(store, "pick_provider", lambda conn, purpose: CardLLM(dict(CARD, essay_questions=[])))
    r = client.post("/postings", data={"url": "", "text": "가나증권 IB 신입 채용 " * 10})
    assert "로그인해야 보이는" in r.text
    pid = r.url.path.rsplit("/", 1)[1]
    r = client.post(f"/postings/{pid}/essays", data={"text": "1. 지원 동기 (1,000자)\n2. 성과 경험 (800자)"})
    assert "문항 2개를 더했어요" in r.text and "800자 이내" in r.text and "직접 넣은 문항" in r.text


def test_script_page_is_rendered_before_ocr():
    shell = b'<html><head><title>\xec\xb1\x84\xec\x9a\xa9</title></head><body><div id="root"></div></body></html>'
    full = "<html><body><h1>안랩 보안 컨설팅 신입 채용</h1><p>" + "지원 자격과 우대 사항, 전형 절차 안내입니다. " * 10 + "</p></body></html>"
    seen = []

    def render(url):
        seen.append(url)
        return full

    f = fetch(URL, transport=site({URL: (200, shell, "text/html")}), render=render)
    assert seen == [URL] and "보안 컨설팅" in f.text and not f.ocr_used


ROLES_CARD = {**CARD, "duties": ["공통 교육"], "keywords": ["성실"], "roles": [
    {"name": "IB본부 IPO", "duties": ["상장 실사"], "qualifications": ["재무 지식"], "keywords": ["밸류에이션"]},
    {"name": "리서치센터 RA", "duties": ["산업 자료 정리"], "keywords": ["엑셀"]},
    {"name": "IB본부 IPO", "duties": ["중복"]}]}


def test_pick_role_focuses_card(client, monkeypatch):
    from app.services.postings import card as card_mod
    monkeypatch.setattr(store, "pick_provider", lambda conn, purpose: CardLLM(ROLES_CARD))
    r = client.post("/postings", data={"url": "", "text": "가나증권 2026 신입 공채 IB·리서치 " * 10})
    assert "직무가 2개 있어요" in r.text and "어디에 지원하나요" in r.text
    pid = int(r.url.path.rsplit("/", 1)[1])
    db = client.app.state.db
    assert card_mod.load(db, pid)["duties"] == ["공통 교육"]
    r = client.post(f"/postings/{pid}/role", data={"role": "IB본부 IPO"})
    assert "「IB본부 IPO」로 지원해요" in r.text and "상장 실사" in r.text and "산업 자료 정리" not in r.text
    c = card_mod.load(db, pid)
    assert c["duties"] == ["상장 실사", "공통 교육"] and c["keywords"][0] == "밸류에이션" and c["job_family"] == "IB본부 IPO"
    assert db.execute("SELECT job_family FROM postings WHERE id=?", (pid,)).fetchone()[0] == "IB본부 IPO"
    r = client.post(f"/postings/{pid}/role", data={"role": "없는 직무"})
    assert "찾지 못했어요" in r.text
    client.post(f"/postings/{pid}/role", data={"role": ""})
    assert card_mod.load(db, pid)["duties"] == ["공통 교육"]


def test_single_role_card_has_no_picker():
    from app.services.postings import card as card_mod
    c = card_mod.clean_card({**CARD, "roles": [{"name": "IB"}]})
    assert c["roles"] == []


def test_side_text_plus_image_body_still_uses_ocr():
    """채용 솔루션 화면: 옆에 채용 구분·마감일 글은 있지만 공고 본문은 이미지 → 이미지도 읽어 붙인다."""
    img = "https://recruit.example.com/img/body.png"
    side = "<p>채용 구분 수시 · 채용 형태 일반채용 · 신입/경력 신입 · 마감일 2026.12.06 오후 5:00 · 지원하기 지원서 수정 마이페이지</p>" * 3
    html = f'<html><body>{side}<img src="/img/body.png"><img src="/img/logo.png"></body></html>'.encode()
    f = fetch(URL, ocr=FakeOcr(), transport=site({URL: (200, html, "text/html"),
                                                  img: (200, b"\x89PNG" + b"0" * 20000, "image/png")}))
    assert f.ocr_used and "리서치센터" in f.text and "마감일" in f.text


def test_ocr_cache_write_does_not_hold_db_lock(tmp_path):
    """글자 인식 캐시를 쓴 뒤 바로 닫아서, 다른 연결(뒤에서 도는 작업)이 공고를 고칠 수 있다."""
    import sqlite3
    from app.db import connect, migrate
    from app.services.ingest.ocr import CachedOcr, OcrLine
    path = tmp_path / "t.db"
    a = connect(path)
    migrate(a)

    class Eng:
        name = "fake"

        def recognize(self, data):
            return [OcrLine(text="모집 요강", conf=0.9, x=0, y=0, w=10, h=10)]

    CachedOcr(Eng(), a).recognize(b"x" * 100)
    assert not a.in_transaction
    b = sqlite3.connect(path, timeout=0)
    b.execute("INSERT INTO settings(key, value_json) VALUES ('t', '1')")
    b.commit()


def test_remove_posting_with_reviews_and_gap_questions(db):
    """검토 기록·AI 호출 기록·빈 자리 질문이 있는 공고도 지워진다(예전엔 FOREIGN KEY 오류)."""
    from app.services.postings import store
    db.execute("INSERT INTO postings(id, company, title) VALUES (9, '가나증권', '리테일')")
    db.execute("INSERT INTO essay_questions(id, posting_id, no, text) VALUES (91, 9, 1, '지원 동기')")
    db.execute("INSERT INTO essay_answers(id, essay_question_id, version, text, char_count) VALUES (92, 91, 1, '답', 1)")
    db.execute("INSERT INTO reviews(id, essay_answer_id, mode) VALUES (93, 92, 'panel15')")
    db.execute("INSERT INTO review_events(review_id, seq, round, kind, text) VALUES (93, 1, 1, 'system', '시작')")
    db.execute("INSERT INTO llm_calls(purpose, provider, model, review_id) VALUES ('panel', 'claude', 'x', 93)")
    db.execute("INSERT INTO essay_gaps(id, essay_question_id, ask) VALUES (94, 91, '몇 명이었나요?')")
    db.execute("INSERT INTO questions(id, origin, origin_id, text) VALUES (95, 'essay', 94, '몇 명이었나요?')")
    db.execute("INSERT INTO review_issues(review_id, title, question_id) VALUES (93, '숫자 없음', 95)")
    db.commit()
    store.remove(db, 9)
    assert db.execute("SELECT COUNT(*) FROM postings WHERE id = 9").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM questions WHERE id = 95").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 1          # 사용량 기록은 남김
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
