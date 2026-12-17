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
