"""자격증·어학: 따로 AI 를 부르지 않고 중심 장부 줄을 읽는다. 가짜 자료만 쓴다."""

import json

from app.services.ledger import items as ledger_items
from app.services.profile import credentials


def _ledger_rows(db):
    ledger_items.add(db, "자격증", {"자격증명": "정보처리기사", "발급기관": "한국산업인력공단", "취득일": "2024-09"})
    ledger_items.add(db, "자격증", {"자격증명": "정보처리기사"})          # 같은 줄은 하나로
    ledger_items.add(db, "공인외국어시험", {"시험명": "OPIc", "등급": "IH"})
    db.commit()


def test_view_reads_ledger_rows(db):
    from app.services.profile.store import profile_view
    assert profile_view(db)["cred_pending"]
    _ledger_rows(db)
    v = profile_view(db)
    assert not [f for f in v["fields"] if f["key"] in ("cert", "lang")]
    assert v["creds"]["certs"] == [{"name": "정보처리기사", "issuer": "한국산업인력공단", "date": "2024.09", "mine": False}]
    assert v["creds"]["langs"] == [{"test": "OPIc", "score": "IH", "date": "", "mine": False}]


def test_question_skipped_when_known_and_answer_saved(db):
    from app.services.profile import resume
    from app.services.questions import experience as q
    _ledger_rows(db)
    db.execute("INSERT INTO experiences(title, missing_json) VALUES ('자격증·어학 취득', ?)",
               (json.dumps(["OPIc 등급을 알려 주세요", "TOEIC 점수를 알려 주세요"], ensure_ascii=False),))
    db.commit()
    q.sync(db)
    texts = [r[0] for r in db.execute("SELECT text FROM questions WHERE status = 'open'")]
    assert texts == ["TOEIC 점수를 알려 주세요"]                 # OPIc 는 장부에 있어서 안 묻는다
    row = db.execute("SELECT extra, missing_json FROM experiences").fetchone()
    assert "OPIc IH" in row[0] and "OPIc" not in row[1]
    qid = db.execute("SELECT id FROM questions WHERE status = 'open'").fetchone()[0]
    q.answer(db, qid, "850점이에요")
    resume.refresh_auto(db)                                       # 답한 점수는 장부 줄로도 들어간다
    langs = credentials.all_items(db)["langs"]
    assert {"test": "TOEIC", "score": "850", "date": ""} in [{k: x[k] for k in ("test", "score", "date")} for x in langs]


def test_materials_has_no_separate_ai_button(client):
    assert "AI로 자격·어학 정리" not in client.get("/materials").text
