"""같은 문단의 여러 사실과 불확실한 경험 연결은 별개로 보존한다."""
import json

from app.services.ledger import items


def test_shared_paragraph_is_not_enough_to_choose_one_experience(db):
    from app.services.ledger import links
    mid = items.add(db, "인턴경력", {"회사명": "가상증권", "시작일": "2025-01"})
    items.link(db, mid, "shared")
    ids = []
    for title in ("가상증권 인턴", "가상증권 동아리 탐방"):
        eid = db.execute("INSERT INTO experiences(title) VALUES (?)", (title,)).lastrowid
        db.execute("INSERT INTO experience_sources VALUES (?, 'shared')", (eid,))
        ids.append(eid)
    assert items.relink(db) == 0
    pending = links.pending(db)
    assert {x["experience_id"] for x in pending} == set(ids)
    assert all(x["item_id"] == mid for x in pending)
    links.resolve(db, mid, ids[0], accept=True)
    assert db.execute("SELECT exp_id FROM resume_items WHERE id=?", (mid,)).fetchone()[0] == ids[0]


def test_uncertain_ai_link_is_kept_for_review(db):
    from app.services.ledger import links
    from app.services.ledger.update import _apply, LedgerSummary
    _apply(db, [], {"row_new": [{"ref": "N1", "section": "인턴경력", "fields": {"회사명": "가상증권"}}],
        "exp_new": [{"ref": "X1", "rows": [], "candidates": ["N1"],
                     "story": {"title": "인턴에서 시장 조사"}}]}, [], [], "fake", LedgerSummary())
    row = db.execute("SELECT * FROM resume_items").fetchone()
    assert row["exp_id"] is None
    assert json.loads(row["data_json"])["회사명"] == "가상증권"
    assert len(links.pending(db)) == 1


def test_rejected_link_is_not_silently_recreated(db):
    from app.services.ledger import links
    mid = items.add(db, "인턴경력", {"회사명": "가상증권"})
    eid = db.execute("INSERT INTO experiences(title) VALUES ('가상증권 인턴')").lastrowid
    links.propose(db, mid, eid, "같은 문단")
    links.resolve(db, mid, eid, accept=False)
    links.propose(db, mid, eid, "AI 후보")
    assert not links.pending(db)
    assert not links.allowed(db, mid, eid)
