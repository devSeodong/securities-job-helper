"""합격 수기를 자소서에 참고: 수기 문항 정리(AI 1번, 한 번만) → AI 없이 문항 맞추기 → 초안·검토엔 구성만 → 베낀 문장은 짚기."""

import json

from app.services import storyref
from app.services.llm.providers import Reply
from app.services.postings import draft
from tests.test_draft import DraftLLM, posting  # noqa: F401  (fixture)

STORY = ("가나증권 IB 최종 합격 수기입니다.\n\n1. 숫자로 성과를 낸 경험을 적어 주세요 (800자)\n"
         "저는 학회 재무 담당으로 예산 집행 방식을 바꿔 운영비를 이십 퍼센트 줄였습니다 그 과정에서 영수증을 모두 다시 맞췄습니다.\n\n"
         "면접은 PT 면접이었고 분위기는 좋았습니다.")
PARSED = {"company": "가나증권", "job": "IB", "year": "2026 하반기",
          "items": [{"q": "숫자로 성과를 낸 경험을 적어 주세요", "limit": 800, "kind": "도전·성취",
                     "shape": "결론 먼저 + 경험 하나를 문제·행동·결과로", "points": ["숫자 성과", "꼼꼼함"],
                     "exp": "학회 재무 담당으로 운영비를 줄인 일"},
                    {"q": "면접 질문: 왜 IB인가", "kind": "이상한 종류", "shape": "", "points": []}],
          "tips": ["두괄식으로 쓰라고 했어요"]}


class StoryLLM(DraftLLM):
    def run(self, prompt):
        if "「합격 수기」 글 하나를 정리" in prompt:
            self.prompts.append(prompt)
            return Reply(text=json.dumps(PARSED, ensure_ascii=False), input_tokens=100, output_tokens=50)
        if "합격 수기에서 본 비슷한 문항" in prompt and "\n쓸 경험:\n" in prompt:     # 수기 문장을 그대로 옮긴 나쁜 초안
            self.prompts.append(prompt)
            out = {"sentences": [{"text": "저는 학회 재무 담당으로 예산 집행 방식을 바꿔 운영비를 줄였습니다.", "src": ["E1.role"]},
                                 {"text": "밸류에이션 보고서를 맡았습니다.", "src": ["E1.role"]}], "gaps": []}
            return Reply(text=json.dumps(out, ensure_ascii=False), input_tokens=100, output_tokens=50)
        return super().run(prompt)


def _story(db, company="가나증권", body=STORY):
    sid = db.execute("INSERT INTO success_stories(url, title, company, body) VALUES (?, '합격 수기', ?, ?)",
                     (f"https://cafe.example/{company}/{len(body)}", company, body)).lastrowid
    db.commit()
    return sid


def test_kind_of_questions():
    assert storyref.kind_of("가나증권에 지원한 동기를 적어 주세요") == "지원 동기"
    assert storyref.kind_of("입사 후 이루고 싶은 목표") == "입사 후 포부"
    assert storyref.kind_of("팀으로 협업한 경험") == "협업"
    assert storyref.kind_of("가장 큰 실패와 극복") == "실패·극복"
    assert storyref.kind_of("좋아하는 음식") == "기타"


def test_parse_once_and_again_only_when_body_changes(db):
    sid = _story(db)
    llm = StoryLLM()
    got = storyref.parse(db, sid, llm)
    assert [i["kind"] for i in got["items"]] == ["도전·성취", "기타"]        # 모르는 종류는 문항 글로 정함
    storyref.parse(db, sid, llm)
    assert len(llm.prompts) == 1 and storyref.unparsed(db) == []
    db.execute("UPDATE success_stories SET body = body || '\n더한 글' WHERE id = ?", (sid,))
    db.commit()
    assert storyref.unparsed(db) == [sid]


def test_matches_turn_on_only_for_same_company(db, posting):  # noqa: F811
    pid, q2 = posting
    llm = StoryLLM()
    other = _story(db, "다라은행", STORY + " ")
    storyref.parse(db, other, llm)
    q = db.execute("SELECT * FROM essay_questions WHERE id = ?", (q2,)).fetchone()
    assert storyref.matches(db, "가나증권", q["text"]) and not storyref.wanted(db, q, "가나증권")   # 다른 회사 수기만
    storyref.parse(db, _story(db), llm)
    assert storyref.matches(db, "가나증권", q["text"])[0]["same_co"] and storyref.wanted(db, q, "가나증권")
    db.execute("UPDATE essay_questions SET use_stories = 0 WHERE id = ?", (q2,))
    assert not storyref.wanted(db, db.execute("SELECT * FROM essay_questions WHERE id = ?", (q2,)).fetchone(), "가나증권")


def test_draft_uses_shape_not_facts_and_flags_copied_sentence(db, posting):  # noqa: F811
    from app.services.review import quick
    pid, q2 = posting
    _story(db)                                       # 아직 정리 안 한 같은 회사 수기: 초안이 먼저 정리한다
    llm = StoryLLM()
    out = draft.write_draft(db, pid, q2, llm)
    assert any("「합격 수기」 글 하나를 정리" in p for p in llm.prompts)
    p = llm.prompts[-1]
    assert "합격 수기에서 본 비슷한 문항" in p and "결론 먼저" in p and "사실 근거(src)로 쓰지 말고" in p
    assert "영수증을 모두 다시 맞췄습니다" not in p           # 수기 글은 보내지 않는다
    assert out["flagged"] >= 1
    ans = db.execute("SELECT * FROM essay_answers WHERE essay_question_id = ? ORDER BY version DESC", (q2,)).fetchone()
    sents = json.loads(ans["notes_json"])["sentences"]
    assert "합격 수기와 비슷함" in sents[0]["flags"] and "합격 수기와 비슷함" not in sents[1]["flags"]
    assert "합격 수기에서 본 비슷한 문항" in quick.build_prompt(db, pid, q2, ans)
    db.execute("UPDATE essay_questions SET use_stories = 0 WHERE id = ?", (q2,))
    db.commit()
    assert "합격 수기" not in quick.build_prompt(db, pid, q2, ans)


def test_editor_card_toggle_and_story_page(client):
    from tests.test_panel_review import _setup
    db = client.app.state.db
    pid, qid = _setup(db)
    company = db.execute("SELECT company FROM postings WHERE id = ?", (pid,)).fetchone()[0]
    sid = _story(db, company)
    page = client.get(f"/postings/{pid}/essays/{qid}").text
    assert "합격 수기 참고" in page and "문항 정리하기 · AI 1번" in page
    assert "문항·구성 정리하기" in client.get(f"/stories/{sid}").text
    storyref.parse(db, sid, StoryLLM())
    q = db.execute("SELECT text FROM essay_questions WHERE id = ?", (qid,)).fetchone()[0]
    db.execute("UPDATE success_stories SET parsed_json = ? WHERE id = ?",
               (json.dumps(dict(PARSED, items=[dict(PARSED["items"][0], q=q)]), ensure_ascii=False), sid))
    db.commit()
    page = client.get(f"/postings/{pid}/essays/{qid}").text
    assert "결론 먼저" in page and 'form="storiesf"' in page
    client.post(f"/postings/{pid}/essays/{qid}/stories", data={"on": ""})
    assert db.execute("SELECT use_stories FROM essay_questions WHERE id = ?", (qid,)).fetchone()[0] == 0
    story = client.get(f"/stories/{sid}").text
    assert "결론 먼저" in story and "두괄식으로 쓰라고 했어요" in story
