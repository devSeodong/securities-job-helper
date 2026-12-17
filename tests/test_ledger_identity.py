"""동명이력 보존과 지원서 작성의 경계."""
import json

import pytest

from app.services.ledger import items, audit
from app.services.profile import resume
from app.routes.ext import EXT_ID

HEADERS = {"X-SJH": "1", "Origin": f"chrome-extension://{EXT_ID}"}


@pytest.mark.parametrize("section,first,second", [
    ("인턴경력", dict(회사명="A증권", 시작일="2023-01", 부서="영업"),
     dict(회사명="A증권", 시작일="2025-01", 담당업무="리서치")),
    ("공인외국어시험", dict(시험명="TOEIC", 응시일="2025.01.01", 점수="800"),
     dict(시험명="TOEIC", 응시일="2025.02.01", 점수="900")),
    ("직장경력", dict(회사명="A증권", 부서="영업"), dict(회사명="A증권", 직무="분석")),
])
def test_distinct_occurrences_survive_all_layers(db, section, first, second):
    assert items.add(db, section, first) != items.add(db, section, second)
    assert items.dedupe(db) == 0
    rows = resume.rows_of(resume.items(db), section)
    assert len(rows) == 2
    for source in (first, second):
        assert any(source.items() <= row.items() for row in rows)


def test_filling_does_not_change_source(db, client):
    for data in [dict(회사명="A증권", 시작일="2023-01", 부서="영업"),
                 dict(회사명="A증권", 시작일="2025-01", 담당업무="리서치")]:
        resume.save_item(db, None, "인턴경력", data)

    def snapshot():
        return [json.loads(r[0]) for r in db.execute("SELECT data_json FROM resume_items ORDER BY id")]

    before = snapshot()
    body = dict(label="부서", key="r.인턴경력.1.부서", value="기획", pid=1)
    assert client.post("/ext/typed", json=body, headers=HEADERS).status_code == 200
    assert client.post("/ext/filled", json={"pid": 1}, headers=HEADERS).status_code == 200
    assert snapshot() == before


def test_same_title_different_period(db):
    ids = [db.execute("INSERT INTO experiences(title,period,status) VALUES ('A증권 인턴',?,'ok')",
                      (month,)).lastrowid for month in ("2025-01", "2025-07")]
    assert not audit.merge(db, *ids)


def test_question_wording_preserves_row_and_essay_boundary(db):
    from app.services.apply import web
    for name, work in [("가증권", "재무 분석"), ("나증권", "시장 조사")]:
        resume.save_item(db, None, "직장경력", {"회사명": name, "담당업무": work})
    fields = web.fields_from([
        {"sjh": str(i), "section": "경력사항", "label": text, "tag": "textarea", "maxlength": 500}
        for i, text in enumerate(["담당 업무를 작성해 주세요.", "주요 수행업무를 기재해주십시오",
                                  "담당 업무를 개선한 경험과 그 결과를 작성해 주세요."])
    ])
    assert [f.kind for f in fields] == ["text", "text", "essay"]
    rows = web.plan(db, 1, fields, use_ai=False)
    assert [r["value"] for r in rows[:2]] == ["재무 분석", "시장 조사"]
    assert not rows[2]["value"]


def test_conflicting_update_does_not_append_work_to_wrong_job(db):
    original = items.add(db, "인턴경력", dict(회사명="가증권", 시작일="2025.1.11"))
    updated = items.fill(db, original, dict(회사명="가증권", 시작일="2025.11.1", 담당업무="자료 조사"))
    assert original != updated
    assert not resume.items(db)["인턴경력"][0]["담당업무"]


def test_agreeing_identity_still_combines_complementary_facts(db):
    original = items.add(db, "인턴경력", dict(회사명="가증권", 시작일="2025.1.11"))
    assert items.add(db, "인턴경력", dict(회사명="가증권", 시작일="2025-01-11", 부서="영업")) == original
    assert resume.items(db)["인턴경력"][0]["부서"] == "영업"


def test_reordered_rows_cannot_redirect_an_edit(client):
    db = client.app.state.db
    resume.save_item(db, None, "직장경력", dict(회사명="가증권", 입사일="2022-03"))
    key = "r.직장경력.1.부서"
    target = resume.edit_target(resume.items(db), key)
    second = resume.save_item(db, None, "직장경력", dict(회사명="나증권", 입사일="2025-03"))
    db.execute("UPDATE resume_items SET star=1 WHERE id=?", (second,))
    db.commit()
    body = dict(label="부서", key=key, target=target, value="기획", confirmed=True)
    assert client.post("/ext/typed", json=body, headers=HEADERS).status_code == 409
    assert not any(row["부서"] for row in resume.items(db)["직장경력"])


@pytest.mark.parametrize("a,b,same", [
    ("2024-11", "2024-11-30", True),                      # 적힌 자세함만 다르다
    ("2022-09-01 ~ 2024-11-30", "2022-09 ~ 2024-12", True),  # 자료마다 끝 달이 다르게 적혀도 겹친다
    ("2025.1.11", "2025.11.1", False),                    # 1월 11일과 11월 1일
    ("2025-01", "2025-07", False),
    ("2025-08 ~ 약 6개월", "2026", True),                 # 끝을 모르면 열어 둔다
    ("SSAFY 입과 후 약 6개월", "2023-01", True),          # 날짜가 없으면 모름
])
def test_same_time_compares_at_common_precision(a, b, same):
    from app.services.profile.identity import same_time
    assert same_time(a, b) is same


def test_row_dates_written_at_different_precision_are_one_record(db):
    original = items.add(db, "직장경력", dict(회사명="가증권", 입사일="2022-09-01", 퇴사일="2024-11-30"))
    assert items.add(db, "직장경력", dict(회사명="가증권", 입사일="2022-09", 퇴사일="2024-11", 부서="IT")) == original


def _card(db, title, period, section=None, data=None):
    exp = db.execute("INSERT INTO experiences(title, period, status) VALUES (?, ?, 'ok')", (title, period)).lastrowid
    if section:
        db.execute("INSERT INTO resume_items(section, pos, data_json, source, exp_id, main) VALUES (?, 0, ?, 'ai', ?, 1)",
                   (section, json.dumps(data, ensure_ascii=False), exp))
    else:
        items.place_orphans(db)
    return exp


def test_audit_merges_same_job_written_with_other_titles_and_precision(db):
    """자료마다 제목·날짜 자세함이 다른 같은 일: AI 점검이 같다고 하면 합쳐지고, 추가 경험 줄은 남는 카드 줄에 흡수된다."""
    keep = _card(db, "가증권 상담 시스템 개발·운영", "2022-09-01 ~ 2024-11-30", "직장경력",
                 dict(회사명="가증권", 입사일="2022-09-01", 퇴사일="2024-11-30"))
    drop = _card(db, "(주)가증권 Full Stack Developer 재직", "2022-09 ~ 2024-12")
    assert audit.merge(db, keep, drop)
    rows = db.execute("SELECT section, main FROM resume_items WHERE exp_id = ?", (keep,)).fetchall()
    assert [(r["section"], r["main"]) for r in rows] == [("직장경력", 1)]
    assert not db.execute("SELECT 1 FROM experiences WHERE id = ?", (drop,)).fetchone()


def test_audit_keeps_cards_whose_names_share_nothing(db):
    a = _card(db, "투자동아리 기업분석", "2023-03 ~ 2023-12")
    b = _card(db, "카페 아르바이트 재고 관리", "2023-03 ~ 2023-12")
    assert not audit.merge(db, a, b)


def test_twin_titles_merge_across_precision_but_not_across_time(db):
    from app.services.ledger.update import LedgerSummary, _merge_twins
    a = _card(db, "가나 아카데미 자바 과정", "2022-02-14 ~ 2022-07-11")
    _card(db, "가나 아카데미 자바 과정", "2022-02 ~ 2022-07")
    later = _card(db, "가나 아카데미 자바 과정", "2024-02 ~ 2024-07")   # 다른 때 다시 들은 과정
    _merge_twins(db, LedgerSummary())
    assert {r[0] for r in db.execute("SELECT id FROM experiences")} == {a, later}


def test_extra_row_is_absorbed_once_the_card_has_a_real_row(db):
    exp = _card(db, "가증권 인턴", "2023-01 ~ 2023-06")
    row = items.add(db, "인턴경력", dict(회사명="가증권", 시작일="2023-01"))
    items.link_exp(db, row, exp)
    assert items.settle_extra(db) == 1
    rows = db.execute("SELECT id, section, main FROM resume_items WHERE exp_id = ?", (exp,)).fetchall()
    assert [(r["id"], r["section"], r["main"]) for r in rows] == [(row, "인턴경력", 1)]



def test_new_merge_rules_rerun_audit_from_cached_answers(db, monkeypatch):
    """합치기 규칙만 바뀌면 점검을 다시 돌리되 같은 프롬프트의 AI 답은 캐시에서 쓴다(AI 호출 없음)."""
    from tests.fake_llm import FakeLLM
    a = _card(db, "가나 아카데미 자바 과정", "2022-02-14 ~ 2022-07-11")
    b = _card(db, "가나 아카데미 자바 풀스택 과정", "2022-02 ~ 2022-07")
    llm = FakeLLM()
    llm._audit = lambda p: {"rows": [], "same": [[f"E{a}", f"E{b}"]]}
    monkeypatch.setattr(audit, "merge", lambda *x: False)        # 예전 규칙: 날짜 글자가 달라 거절
    audit.run(db, llm, force=True)
    assert not audit.needed(db)
    monkeypatch.undo()
    monkeypatch.setattr(audit, "MERGE_RULES", "next")
    assert audit.needed(db)
    n = len(llm.prompts)
    assert audit.run(db, llm)["merged"] == 1
    assert len(llm.prompts) == n
