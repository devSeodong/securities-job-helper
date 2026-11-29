"""T-04 보충 질문: 빈 칸 → 질문 → 답이 카드에 채워짐."""

import json

from app.services.questions import experience as eq
from tests.fixtures import FAKE_PHONE


def add_exp(db, title="투자동아리 기업분석", missing=("결과를 숫자로 알려 주세요", "맡은 역할을 알려 주세요"), **fields):
    cols = ["title", "missing_json", *fields]
    cur = db.execute(f"INSERT INTO experiences({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                     (title, json.dumps(list(missing), ensure_ascii=False), *fields.values()))
    db.commit()
    return cur.lastrowid


def test_classify():
    assert eq.classify("결과를 숫자로 알려 주세요") == ("metrics", "result")
    assert eq.classify("어떤 결과가 있었는지 알려 주세요") == ("result", "result")
    assert eq.classify("맡은 역할을 알려 주세요") == ("role", "did")
    assert eq.classify("활동 기간을 알려 주세요") == ("period", "did")
    assert eq.classify("그 방법을 고른 이유를 알려 주세요") == ("extra", "why")
    assert eq.classify("증빙 자료가 있으면 붙여 주세요") == ("extra", "evidence")


def test_sync_makes_one_question_per_missing_and_is_idempotent(db):
    add_exp(db)
    assert eq.sync(db) == 2
    assert eq.sync(db) == 0
    v = eq.view(db)
    assert v["remaining"] == 2 and v["current"]["step"] == "did"  # 한 일(역할)부터
    assert "역할" in v["current"]["text"]


def test_answer_fills_card_and_masks_private_info(db):
    exp_id = add_exp(db)
    eq.sync(db)
    q = eq.view(db)["current"]
    eq.answer(db, q["id"], f"발표 팀장이었어요. 연락은 {FAKE_PHONE}")
    row = db.execute("SELECT * FROM experiences WHERE id = ?", (exp_id,)).fetchone()
    assert row["role"].startswith("발표 팀장") and FAKE_PHONE not in row["role"] and "[휴대폰]" in row["role"]
    assert "맡은 역할을 알려 주세요" not in json.loads(row["missing_json"])
    assert "발표 팀장" in row["card_text"]
    assert eq.view(db)["remaining"] == 1


def test_answer_appends_when_field_already_filled(db):
    exp_id = add_exp(db, missing=("결과를 숫자로 알려 주세요",), metrics="발표 1위")
    eq.sync(db)
    q = eq.view(db)["current"]
    eq.answer(db, q["id"], "참가 12팀")
    assert db.execute("SELECT metrics FROM experiences WHERE id = ?", (exp_id,)).fetchone()[0] == "발표 1위\n참가 12팀"


def test_unknown_closes_for_good_and_later_comes_back_last(db):
    exp_id = add_exp(db)
    eq.sync(db)
    first = eq.view(db)["current"]
    eq.mark(db, first["id"], "later")
    second = eq.view(db)["current"]
    assert second["id"] != first["id"]
    eq.mark(db, second["id"], "unknown")
    assert second["missing"] not in json.loads(
        db.execute("SELECT missing_json FROM experiences WHERE id = ?", (exp_id,)).fetchone()[0])
    eq.sync(db)  # 다시 맞춰도 「모르겠어요」 질문은 되살아나지 않는다
    v = eq.view(db)
    assert v["current"]["id"] == first["id"] and v["remaining"] == 1 and v["done"] == 1


def test_question_closes_when_ledger_fills_the_field(db):
    exp_id = add_exp(db, missing=("맡은 역할을 알려 주세요",))
    eq.sync(db)
    db.execute("UPDATE experiences SET missing_json = '[]', role = '팀장' WHERE id = ?", (exp_id,))
    db.commit()
    v = eq.view(db)
    assert v["current"] is None and v["done"] == 1


def test_extra_answer_goes_into_card_text(db):
    exp_id = add_exp(db, missing=("그 방법을 고른 이유를 알려 주세요",))
    eq.sync(db)
    eq.answer(db, eq.view(db)["current"]["id"], "엑셀이 제일 빨랐어요")
    row = db.execute("SELECT extra, card_text FROM experiences WHERE id = ?", (exp_id,)).fetchone()
    assert row["extra"] == "이유: 엑셀이 제일 빨랐어요" and "보충: 이유: 엑셀이 제일 빨랐어요" in row["card_text"]


def test_questions_page_flow(client):
    db = client.app.state.db
    r = client.get("/questions")
    assert "아직 답할 질문이 없어요" in r.text
    add_exp(db)
    qid = eq.view(db)["current"]["id"]
    r = client.get(f"/questions?q={qid}")                       # 질문 하나씩 보기도 남아 있다
    assert "질문이 2개 남았어요" in r.text and "질문 1 / 2" in r.text and "투자동아리 기업분석" in r.text
    r = client.post(f"/questions/{qid}/answer", data={"text": "  "})
    assert "답을 적어 주세요" in r.text
    r = client.post(f"/questions/{qid}/answer", data={"text": "팀장"})
    assert "경험 카드에 채웠어요" in r.text and "채울 칸이 1개" in r.text
    qid = eq.view(db)["current"]["id"]
    r = client.post(f"/questions/{qid}/skip", data={"how": "unknown"})
    assert "모두 끝냈어요" in r.text


def test_board_groups_by_experience(client):
    db = client.app.state.db
    a = add_exp(db, "카페 아르바이트", ("결과를 숫자로 알려 주세요",), category="아르바이트")
    b = add_exp(db, "증권사 인턴", ("맡은 역할을 알려 주세요", "결과를 숫자로 알려 주세요", "그 방법을 고른 이유를 알려 주세요"),
                category="경력·인턴")
    v = eq.board(db)
    assert [c["id"] for c in v["cards"]] == [b, a]              # 경력·인턴 먼저
    assert v["cards"][0]["chips"] == ["역할", "이유", "숫자"] and v["open"] == 4
    r = client.get("/questions")
    assert "경험 2개에 채울 칸이 4개 있어요" in r.text and f'href="/questions/exp/{b}"' in r.text
    assert "맡은 역할을 알려 주세요" not in r.text                 # 질문 글은 눌러야 보인다


def test_card_form_saves_some_and_moves_on(client):
    db = client.app.state.db
    b = add_exp(db, "증권사 인턴", ("맡은 역할을 알려 주세요", "결과를 숫자로 알려 주세요", "그 방법을 고른 이유를 알려 주세요"),
                category="경력·인턴", metrics="보고서 3건")
    a = add_exp(db, "카페 아르바이트", ("결과를 숫자로 알려 주세요",), category="아르바이트")
    r = client.get(f"/questions/exp/{b}")
    assert "이 경험에 채울 칸이 3개 있어요" in r.text and "보고서 3건" in r.text and "경험 1 / 2" in r.text
    ids = {q["missing"]: q["id"] for q in eq.card_form(db, b)["qs"]}
    r = client.post(f"/questions/exp/{b}", data={"a_" + str(ids["맡은 역할을 알려 주세요"]): "리서치 보조",
                                                 "u_" + str(ids["그 방법을 고른 이유를 알려 주세요"]): "on", "go": "next"})
    assert "1칸 채웠어요, 1칸은 비워 둘게요" in r.text and "카페 아르바이트" in r.text   # 다음 경험으로
    row = db.execute("SELECT role, missing_json FROM experiences WHERE id = ?", (b,)).fetchone()
    assert row["role"] == "리서치 보조" and json.loads(row["missing_json"]) == ["결과를 숫자로 알려 주세요"]
    r = client.post(f"/questions/exp/{b}", data={"go": "stay"})
    assert "적은 칸이 없어요" in r.text
    r = client.post(f"/questions/exp/{a}/skip", follow_redirects=True)
    assert "1개는 비워 둘게요" in r.text and "증권사 인턴" in r.text
    assert eq.board(db)["open"] == 1


def test_cert_date_question_filled_from_credentials(db):
    from app.db.settings import set_setting
    set_setting(db, "profile.credentials", {"hash": "x", "version": "v", "langs": [],
                                            "certs": [{"name": "정보처리기사", "issuer": "", "date": "2024-09"}]})
    exp_id = add_exp(db, "자격증", ("각 자격증 취득 시기를 알려 주세요",))
    eq.sync(db)
    assert eq.board(db)["open"] == 0
    assert "자격증: 정보처리기사(2024-09)" in db.execute("SELECT extra FROM experiences WHERE id = ?", (exp_id,)).fetchone()[0]


def test_materials_page_links_to_questions(client, tmp_path):
    from app.db.settings import set_setting
    from app.services.ingest.pipeline import read_folder
    db = client.app.state.db
    folder = tmp_path / "취업"
    folder.mkdir()
    read_folder(db, folder)
    set_setting(db, "materials.folder", str(folder))
    add_exp(db)
    assert "채울 칸</span><b>2" in client.get("/materials").text
    assert "질문 2개에 답하러 가기" in client.get("/experiences").text




def test_reason_particle():
    assert "내 역할이 비어" in eq.reason_for("동아리", "role", "did")
    assert "그렇게 한 이유가 비어" in eq.reason_for("동아리", "extra", "why")


def test_no_question_when_other_material_already_filled_the_field(db):
    """처음 자료엔 없던 「한 일」을 다른 자료가 채웠으면 「어떤 활동을 했는지」는 다시 묻지 않는다."""
    exp_id = add_exp(db, "공연학회", ("어떤 활동을 했는지 알려 주세요",), action="학과 최초 크라우드펀딩 도입, 공연장과 MOU 체결")
    eq.sync(db)
    assert eq.board(db)["open"] == 0
    assert json.loads(db.execute("SELECT missing_json FROM experiences WHERE id = ?", (exp_id,)).fetchone()[0]) == []
