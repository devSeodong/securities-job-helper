"""F-12·F-13 15인 모의 심사. 가짜 AI 만 쓴다."""

import json
import re
import threading

import pytest

from app.services.llm.providers import LLMError, Reply
from app.services.postings import essays, store
from app.services.review import panel
from tests.test_postings import CardLLM

ANSWER = "보고서를 맡았습니다. 열심히 했습니다."


class PanelLLM:
    """심사위원 번호에 따라 다른 지적을 내는 가짜. 프롬프트 종류는 지시문으로 가른다."""

    def __init__(self, name, fail_seats=()):
        self.name, self.model = name, f"{name}-fake"
        self.prompts, self.fail_seats = [], set(fail_seats)
        self.lock = threading.Lock()

    def available(self):
        return True, None

    def run(self, prompt):
        with self.lock:
            self.prompts.append(prompt)
        seat = int(re.search(r"심사위원 (\d+)번이고", prompt).group(1)) if "심사위원 " in prompt and "번이고" in prompt else 0
        if "혼자 읽고" in prompt:
            if seat in self.fail_seats:
                raise LLMError("사용 한도에 닿았어요.")
            if seat % 5 == 0:
                out = {"issues": []}
            elif seat % 2:
                out = {"issues": [{"title": "구체성 부족", "quote": "열심히 했습니다", "severity": "high",
                                   "reason": "무엇을 했는지 없어요", "need_info": "보고서를 몇 명이 봤나요?" if seat == 1 else None},
                                  {"title": "바꿔 옮김", "quote": "AI가 지어낸 구절", "severity": "low", "reason": "인용이 틀림"}]}
            else:
                out = {"issues": [{"title": "역할 불분명", "quote": "보고서를 맡았습니다.", "severity": "mid",
                                   "reason": "무슨 역할인지 몰라요", "need_info": None}]}
        elif "다시 봐" in prompt:
            ids = [int(x) for x in re.findall(r"^#(\d+) ", prompt, re.M)]
            out = {"answers": []}
            for i in ids:
                line = next(ln for ln in prompt.splitlines() if ln.startswith(f"#{i} "))
                if "보고서를 맡았습니다" in line:
                    out["answers"].append({"issue": i, "stance": "rebut", "quote": "역할: 밸류에이션 담당", "text": "카드에 역할이 있어요."})
                elif "열심히" in line:
                    out["answers"].append({"issue": i, "stance": "agree", "quote": "", "text": "맞아요."})
                else:
                    out["answers"].append({"issue": i, "stance": "rebut", "quote": "카드에 없는 근거", "text": "아니에요."})
        elif "고친 문장을 제안" in prompt:
            ids = [int(x) for x in re.findall(r"^#(\d+) ", prompt, re.M)]
            out = {"fixes": [{"issue": i, "fix": "비교기업 12곳의 PER 을 정리했습니다.", "need_info": None} for i in ids],
                   "interview": ["왜 PER 을 골랐나요?", "12곳은 어떻게 골랐나요?"]}
        else:
            raise AssertionError(prompt[:200])
        return Reply(text=json.dumps(out, ensure_ascii=False), input_tokens=100, output_tokens=40)


def _setup(db):
    pid, _ = store.add_posting(db, text="가나증권 IB 신입 채용 " * 10, provider=CardLLM())
    db.execute("INSERT INTO experiences(id, title, card_text) VALUES (1, '투자동아리 기업분석', '역할: 밸류에이션 담당 / 결과: 보고서')")
    db.commit()
    qid = db.execute("SELECT id FROM essay_questions WHERE posting_id = ? AND no = 2", (pid,)).fetchone()[0]
    essays.save(db, pid, qid, ANSWER, [1])
    return pid, qid


@pytest.fixture
def two():
    return {"claude": PanelLLM("claude"), "gemini": PanelLLM("gemini")}


def test_panel_four_rounds(db, two):
    pid, qid = _setup(db)
    r = panel.start(db, pid, qid, two)
    assert r["new"]
    panel.run(db, r["id"], two, workers=4)
    v = panel.view(db, r["id"])
    assert v["status"] == "done"
    assert [s["model"] for s in v["seats"]].count("claude") == 8 and len(v["seats"]) == 15

    # 15석이 같은 앞부분을 받고, 역할 지시만 다르다
    solos = [p for llm in two.values() for p in llm.prompts if "혼자 읽고" in p]
    assert len(solos) == 15 and len({p.split("\n---\n")[0] for p in solos}) == 1

    # 같은 구절끼리 묶고, 답에 없는 인용(바꿔 옮김)은 구절 없이 지적만 남는다
    by_title = {i["title"]: i for i in v["issues"]}
    assert set(by_title) == {"구체성 부족", "역할 불분명", "바꿔 옮김"}
    assert by_title["구체성 부족"]["quote"] == "열심히 했습니다" and len(by_title["구체성 부족"]["raised_by"]) == 6
    assert by_title["바꿔 옮김"]["quote"] is None

    # 근거 구절을 단 반박 → 풀림, 동의만 → 남김, 카드에 없는 근거로 반박 → 일부
    assert by_title["역할 불분명"]["status"] == "resolved"
    assert by_title["구체성 부족"]["status"] == "kept"
    assert by_title["바꿔 옮김"]["status"] == "partly"
    # 반박은 지적한 사람과 다른 모델이 맡는다(두 모델이 연결돼 있으면)
    # (짝수 자리는 모두 Gemini 라서 「역할 불분명」은 Claude 둘이 반박한다)
    assert [rb["model"] for rb in by_title["역할 불분명"]["rebuts"]] == ["claude", "claude"]

    # 남은 지적만 고친 문장, 사실이 더 필요하면 질문
    kept = by_title["구체성 부족"]
    assert kept["suggestion_after"].startswith("비교기업") and kept["question_id"]
    assert db.execute("SELECT text FROM questions WHERE id = ?", (kept["question_id"],)).fetchone()[0] == "보고서를 몇 명이 봤나요?"
    assert by_title["역할 불분명"]["suggestion_after"] is None
    assert v["result"]["interview"][0] == "왜 PER 을 골랐나요?" and v["result"]["clean"] == 3

    # 이벤트는 네 단계 순서로 빠짐없이 쌓인다(실시간 화면은 이걸 다시 튼다)
    evs = panel.events(db, r["id"])
    assert [e["seq"] for e in evs] == list(range(1, len(evs) + 1))
    assert [e["round"] for e in evs] == sorted(e["round"] for e in evs)
    assert {e["kind"] for e in evs} >= {"system", "raise", "rebut", "counter", "verdict"}
    assert panel.events(db, r["id"], after=len(evs) - 1)[0]["text"].startswith("심사를 마쳤어요")


def test_panel_reuses_and_survives_failures(db):
    pid, qid = _setup(db)
    llms = {"claude": PanelLLM("claude", fail_seats={2, 4})}
    r = panel.start(db, pid, qid, llms)
    panel.run(db, r["id"], llms)
    v = panel.view(db, r["id"])
    assert v["status"] == "done" and v["result"]["answered"] == 13
    assert sum("답을 받지 못했어요" in e["text"] for e in panel.events(db, r["id"])) == 2
    n = len(llms["claude"].prompts)
    # 같은 답·같은 자리면 지난 심사를 돌려준다
    assert panel.start(db, pid, qid, llms) == {"id": r["id"], "new": False}
    # 글이 바뀌면 새 심사
    essays.save(db, pid, qid, ANSWER + " 끝까지 했습니다.", [1])
    r2 = panel.start(db, pid, qid, llms)
    assert r2["new"] and r2["id"] != r["id"]
    # 멈춘 심사는 다시 누르면 새로 돌린다
    db.execute("UPDATE reviews SET status = 'failed' WHERE id = ?", (r2["id"],))
    llms["claude"].fail_seats = set()
    r3 = panel.start(db, pid, qid, llms)
    panel.run(db, r3["id"], llms)
    assert panel.status(db, r3["id"]) == "done"
    # 같은 입력을 다시 돌려도 AI 답은 캐시에서 쓴다
    db.execute("UPDATE reviews SET status = 'failed' WHERE id = ?", (r3["id"],))
    before = len(llms["claude"].prompts)
    r4 = panel.start(db, pid, qid, llms)
    panel.run(db, r4["id"], llms)
    assert len(llms["claude"].prompts) == before and panel.view(db, r4["id"])["result"]["calls"] == 0


def test_panel_all_fail_and_no_ai(db):
    pid, qid = _setup(db)
    with pytest.raises(ValueError):
        panel.start(db, pid, qid, {})
    llms = {"gemini": PanelLLM("gemini", fail_seats=set(range(1, 16)))}
    r = panel.start(db, pid, qid, llms)
    with pytest.raises(LLMError):
        panel.run(db, r["id"], llms)
    assert panel.status(db, r["id"]) == "failed"
    # 실패한 심사는 다시 누르면 새로 시작한다
    assert panel.start(db, pid, qid, llms)["new"]


def test_pause_resume(db, two):
    pid, qid = _setup(db)
    r = panel.start(db, pid, qid, two)
    panel.set_paused(db, r["id"], True)
    assert panel.status(db, r["id"]) == "paused"
    panel.set_paused(db, r["id"], False)
    assert panel.status(db, r["id"]) == "running"


def test_panel_pages(client, two):
    db = client.app.state.db
    pid, qid = _setup(db)
    client.app.state.llm_providers = two
    pv = client.post(f"/postings/{pid}/essays/{qid}/panel", follow_redirects=False)     # F-19 보내기 전 미리 보기
    assert pv.status_code == 200 and "많아야 31번" in pv.text and "이대로 심사 시작" in pv.text and not two["claude"].prompts
    assert '<pre class="box preview-text">' in pv.text      # 긴 글은 상자 안에서만 스크롤(버튼을 덮지 않게)
    res = client.post(f"/postings/{pid}/essays/{qid}/panel", data={"confirm": "1"}, follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"].endswith("/live")
    rid = int(res.headers["location"].split("/")[2])
    t = panel._ACTIVE.get(rid)
    if t:
        t.join(timeout=20)
    assert panel.status(db, rid) == "done"

    live = client.get(f"/reviews/{rid}/live")
    assert live.status_code == 200 and "심사위원" in live.text
    body = client.get(f"/reviews/{rid}/events").text
    assert body.count("event: review") == len(panel.events(db, rid)) and body.rstrip().endswith('{"status": "done"}')
    assert client.get(f"/reviews/{rid}/events?after=3").text.count("event: review") == len(panel.events(db, rid)) - 3

    page = client.get(f"/reviews/{rid}")
    assert page.status_code == 200 and "고칠 부분이 <em class=\"is-red\">2개</em> 남았어요" in page.text and "반박으로 풀림" in page.text
    assert "이 문장으로 바꾸기" in page.text
    editor = client.get(f"/postings/{pid}/essays/{qid}")
    assert "모의 심사" in editor.text and f"/reviews/{rid}" in editor.text

    iid = next(i["id"] for i in panel.view(db, rid)["left"] if i["quote"])
    res = client.post(f"/reviews/{rid}/issues/{iid}/apply", follow_redirects=False)
    assert res.status_code == 303
    cur = db.execute("SELECT text FROM essay_answers WHERE essay_question_id = ? ORDER BY version DESC LIMIT 1", (qid,)).fetchone()[0]
    assert "비교기업 12곳" in cur
    assert "고칠 부분이 <em class=\"is-red\">1개</em>" in client.get(f"/reviews/{rid}").text
    # 남은 지적: 고친 문장을 손봐서 넣거나, 지금 문장 그대로 두기
    left = panel.view(db, rid)["left"][0]
    page = client.get(f"/reviews/{rid}?issue={left['id']}").text
    assert "그대로 둘래요" in page
    if left["suggestion_before"] and left["suggestion_before"] in cur:
        assert "그대로 둘래요" in page and 'name="text"' in page
        client.post(f"/reviews/{rid}/issues/{left['id']}/apply", data={"text": "제가 **직접** 고친 문장입니다."})
        cur2 = db.execute("SELECT text FROM essay_answers WHERE essay_question_id = ? ORDER BY version DESC LIMIT 1", (qid,)).fetchone()[0]
        assert "제가 직접 고친 문장입니다." in cur2 and left["suggestion_after"] not in cur2
    else:
        client.post(f"/reviews/{rid}/issues/{left['id']}/dismiss")
    assert "고칠 부분이 <em class=\"is-red\">0개</em>" in client.get(f"/reviews/{rid}").text or not panel.view(db, rid)["left"]

    # 로그인된 AI 가 없으면 편집기로 돌아가 안내한다
    client.app.state.llm_providers = {}
    res = client.post(f"/postings/{pid}/essays/{qid}/panel", follow_redirects=False)
    assert res.headers["location"] == f"/postings/{pid}/essays/{qid}"


def test_send_question_and_dismiss(client, two):
    db = client.app.state.db
    pid, qid = _setup(db)
    r = panel.start(db, pid, qid, two)
    panel.run(db, r["id"], two)
    partly = next(i for i in panel.view(db, r["id"])["left"] if i["status"] == "partly")
    assert partly["question_id"] is None            # 일부 풀린 지적은 바로 보내지 않는다
    db.execute("UPDATE review_issues SET need_info = '몇 곳을 비교했나요?', suggestion_after = NULL WHERE id = ?", (partly["id"],))
    db.commit()
    page = client.get(f"/reviews/{r['id']}").text                  # 결과 화면에서 바로 알려 주고 고친다
    assert "몇 곳을 비교했나요?" in page and f'action="/reviews/{r["id"]}/issues/{partly["id"]}/answer"' in page
    assert "/questions?q=" not in page
    client.post(f"/reviews/{r['id']}/issues/{partly['id']}/question")     # 「답변할 질문」으로 보내기(예전 버튼)도 그대로 된다
    qid2 = db.execute("SELECT question_id FROM review_issues WHERE id = ?", (partly["id"],)).fetchone()[0]
    assert db.execute("SELECT text FROM questions WHERE id = ?", (qid2,)).fetchone()[0] == "몇 곳을 비교했나요?"
    client.post(f"/reviews/{r['id']}/issues/{partly['id']}/dismiss")
    v = panel.view(db, r["id"])
    assert partly["id"] not in [i["id"] for i in v["left"]] and v["skipped"][0]["id"] == partly["id"]


class StreamLLM(PanelLLM):
    """글자가 나오는 대로 알려 주는 가짜. 중간에 실시간 버퍼(LIVE)를 찍어 둔다."""

    def __init__(self, name):
        super().__init__(name)
        self.seen = []

    def run_stream(self, prompt, on_text):
        reply = self.run(prompt)
        for k in range(10, len(reply.text), 25):
            on_text(reply.text[:k])
        self.seen.append({k: dict(v) for k, v in panel.LIVE.items()})
        return reply


def test_streaming_fills_live_buffer(db):
    pid, qid = _setup(db)
    llms = {"claude": StreamLLM("claude")}
    r = panel.start(db, pid, qid, llms)
    panel.run(db, r["id"], llms, workers=1)
    shots = [s[r["id"]] for s in llms["claude"].seen if r["id"] in s]
    assert any("[구체성 부족]" in t for s in shots for t in s.values())       # 덜 쓴 JSON 에서 읽을 글만
    assert not any("{" in t or '"issues"' in t for s in shots for t in s.values())
    assert r["id"] not in panel.LIVE                                          # 끝나면 비운다
    assert panel.status(db, r["id"]) == "done"


def test_readable_partial_json():
    assert panel.readable('{"issues": [{"title": "구체성", "reason": "숫자가 \\"없') == '[구체성] 숫자가 "없'
    assert panel.readable('{"answers": [{"issue": 1, "stance": "rebut", "quote": "x", "text": "카드에') == "카드에"


def test_preview_warns_blanks(db, two):
    from app.services.postings import essays
    pid, qid = _setup(db)
    essays.save(db, pid, qid, "증권사 지원 동기는 ［빈 자리 1］ 입니다. 숫자는 ［빈 자리 2］.", [1])
    assert panel.preview(db, pid, qid, two)["blanks"] == 2


def test_fix_can_be_edited_or_kept(client, two):
    db = client.app.state.db
    pid, qid = _setup(db)
    r = panel.start(db, pid, qid, two)
    panel.run(db, r["id"], two)
    rid = r["id"]
    i = next(x for x in panel.view(db, rid)["left"] if x["suggestion_after"])
    page = client.get(f"/reviews/{rid}?issue={i['id']}").text
    assert "그대로 둘래요" in page and 'name="text"' in page
    client.post(f"/reviews/{rid}/issues/{i['id']}/apply", data={"text": "제가 **직접** 고친 문장입니다."})
    cur = db.execute("SELECT text FROM essay_answers WHERE essay_question_id = ? ORDER BY version DESC LIMIT 1", (qid,)).fetchone()[0]
    assert "제가 직접 고친 문장입니다." in cur and i["suggestion_after"] not in cur      # 손본 대로, 마크다운은 빼고
    rest = panel.view(db, rid)["left"]
    if rest:
        client.post(f"/reviews/{rid}/issues/{rest[0]['id']}/dismiss")                    # 그대로 두기
        assert rest[0]["id"] not in [x["id"] for x in panel.view(db, rid)["left"]]
        assert db.execute("SELECT text FROM essay_answers WHERE essay_question_id = ? ORDER BY version DESC LIMIT 1", (qid,)).fetchone()[0] == cur


def test_answer_then_fix_or_unknown(client, two):
    """고친 문장이 없는 지적: 「알려 주고 고치기」는 답을 장부(질문)에 넣고 그 사실로 고친 문장을 받는다.
    「몰라요」는 질문을 닫고 지적을 그대로 둔다. 반박이 엇갈린 지적은 「고친 문장 받기」."""
    client.app.state.llm_providers = two
    db = client.app.state.db
    pid, qid = _setup(db)
    r = panel.start(db, pid, qid, two)
    panel.run(db, r["id"], two)
    rid = r["id"]
    left = panel.view(db, rid)["left"]
    a, b = left[0], left[1]
    db.execute("UPDATE review_issues SET suggestion_after = NULL, need_info = '보고서를 몇 명이 봤나요?' WHERE id IN (?, ?)", (a["id"], b["id"]))
    db.commit()
    page = client.get(f"/reviews/{rid}").text
    assert "이걸 알려 주시면 고쳐 드려요" in page and "알려 주고 고치기" in page and "몰라요" in page

    n = {m: len(p.prompts) for m, p in two.items()}
    client.post(f"/reviews/{rid}/issues/{a['id']}/answer", data={"text": "교수님과 동아리원 20명"})
    i = db.execute("SELECT * FROM review_issues WHERE id = ?", (a["id"],)).fetchone()
    assert i["suggestion_after"] and i["question_id"]
    q = db.execute("SELECT status, answer FROM questions WHERE id = ?", (i["question_id"],)).fetchone()
    assert q["status"] == "answered" and "20명" in q["answer"]          # 답은 장부 쪽 질문에도 남는다
    sent = [x for m, p in two.items() for x in p.prompts[n[m]:]]
    assert len(sent) == 1 and "교수님과 동아리원 20명" in sent[0]        # AI 1번, 알려 준 사실을 근거로
    assert "이 문장으로 바꾸기" in client.get(f"/reviews/{rid}").text

    client.post(f"/reviews/{rid}/issues/{b['id']}/unknown")
    assert b["id"] not in [x["id"] for x in panel.view(db, rid)["left"]]
    qb = db.execute("SELECT question_id FROM review_issues WHERE id = ?", (b["id"],)).fetchone()[0]
    if qb:
        assert db.execute("SELECT status FROM questions WHERE id = ?", (qb,)).fetchone()[0] == "unknown"

    rest = panel.view(db, rid)["left"]
    c = next((x for x in rest if x["id"] != a["id"]), None)
    if c:
        db.execute("UPDATE review_issues SET suggestion_after = NULL, need_info = NULL WHERE id = ?", (c["id"],))
        db.commit()
        assert "고친 문장 받기" in client.get(f"/reviews/{rid}").text
        client.post(f"/reviews/{rid}/issues/{c['id']}/refix")
        assert db.execute("SELECT suggestion_after FROM review_issues WHERE id = ?", (c["id"],)).fetchone()[0]


def test_editor_left_count_follows_fixes(client, two):
    # 자소서 화면의 「고칠 곳 N곳」은 결과 화면에서 고치거나 넘어간 만큼 줄어든다
    db = client.app.state.db
    pid, qid = _setup(db)
    r = panel.start(db, pid, qid, two)
    panel.run(db, r["id"], two)
    left = panel.view(db, r["id"])["left"]
    assert panel.latest_for(db, qid)["left"] == len(left) > 0
    for i in left:
        client.post(f"/reviews/{r['id']}/issues/{i['id']}/dismiss")
    assert panel.latest_for(db, qid)["left"] == 0
    page = client.get(f"/postings/{pid}/essays/{qid}").text
    assert "개를 모두 정리했어요" in page and 'class="rcard__pane" id="panel"' in page   # 남은 곳이 없으면 주황 표시 없음
    d = panel.latest_for(db, qid)
    assert d["kept"] == len(left) and d["total"] == d["rebutted"] + d["applied"] + d["kept"] + d["left"]


def test_editor_one_review_card_with_tabs(client, two):
    # 두 검토는 오른쪽 검토 카드 하나의 탭. 심사 전에도 「모의 심사 받기」 자리가 있고, 마지막으로 받은 검토 탭이 열린다
    db = client.app.state.db
    pid, qid = _setup(db)
    page = client.get(f"/postings/{pid}/essays/{qid}").text
    card = page[page.index('id="review-card"'):]
    assert 'data-rtab="quick"' in card and 'data-rtab="panel"' in card
    assert "빠른 검토 받기" in card and "모의 심사 받기" in card and card.index('id="panel"') < card.index("쓸 경험")
    assert 'aria-label="검토"' not in page                            # 답 칸 아래 검토 버튼 묶음은 없앰
    r = panel.start(db, pid, qid, two)
    panel.run(db, r["id"], two)
    page = client.get(f"/postings/{pid}/essays/{qid}").text
    assert "남은 곳 고치러 가기" in page and 'rcard__pane is-left' in page and "답안 작성" in page
    assert 'data-rpane="panel">' in page                              # 15인 탭이 열려 있음(hidden 없음)
    assert "곳 남음" in page and 'id="flow"' in page

def test_panel_size_choice(client, two):
    """심사위원 수를 2~15명 중 고르면 그만큼만 앉고, 고른 수는 다음에도 남는다."""
    db = client.app.state.db
    pid, qid = _setup(db)
    client.app.state.llm_providers = two
    editor = client.get(f"/postings/{pid}/essays/{qid}").text
    assert 'name="size"' in editor and '<option value="15" selected>' in editor and "모의 심사 받기" in editor
    pv = client.post(f"/postings/{pid}/essays/{qid}/panel", data={"size": "5"}, follow_redirects=False)
    assert "많아야 11번" in pv.text and 'name="size" value="5"' in pv.text
    res = client.post(f"/postings/{pid}/essays/{qid}/panel", data={"confirm": "1", "size": "5"}, follow_redirects=False)
    rid = int(res.headers["location"].split("/")[2])
    t = panel._ACTIVE.get(rid)
    if t:
        t.join(timeout=20)
    v = panel.view(db, rid)
    assert v["status"] == "done" and len(v["seats"]) == 5
    assert len({s["role"] for s in v["seats"]}) == 5
    solos = [p for llm in two.values() for p in llm.prompts if "혼자 읽고" in p]
    assert len(solos) == 5
    assert panel.size_of(db) == 5                                     # 다음 심사도 5명으로
