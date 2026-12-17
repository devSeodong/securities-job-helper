"""경험 연결 후보의 검토. 사실 추출·문단 처리 판정과 독립적이다."""


def propose(conn, item_id: int, experience_id: int, reason: str) -> None:
    row = conn.execute("SELECT source,exp_id FROM resume_items WHERE id=?", (item_id,)).fetchone()
    if not row or row["source"] == "hidden" or row["exp_id"] is not None:
        return
    conn.execute("INSERT OR IGNORE INTO ledger_links(item_id,experience_id,reason) VALUES (?,?,?)",
                 (item_id, experience_id, reason))


def allowed(conn, item_id: int, experience_id: int) -> bool:
    row = conn.execute("SELECT status FROM ledger_links WHERE item_id=? AND experience_id=?",
                       (item_id, experience_id)).fetchone()
    return row is None or row[0] == "accepted"


def pending(conn) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT l.*,r.section,e.title FROM ledger_links l JOIN resume_items r ON r.id=l.item_id "
        "JOIN experiences e ON e.id=l.experience_id WHERE l.status='pending' AND r.source!='hidden' "
        "AND r.exp_id IS NULL AND e.status!='removed' ORDER BY l.item_id,l.experience_id")]


def transfer(conn, kind: str, keep: int, drop: int) -> None:
    column = {"item": "item_id", "experience": "experience_id"}[kind]
    for r in conn.execute(f"SELECT * FROM ledger_links WHERE {column}=?", (drop,)).fetchall():
        item_id = keep if kind == "item" else r["item_id"]
        exp_id = keep if kind == "experience" else r["experience_id"]
        conn.execute("INSERT INTO ledger_links(item_id,experience_id,status,reason) VALUES (?,?,?,?) "
                     "ON CONFLICT(item_id,experience_id) DO UPDATE SET status=CASE "
                     "WHEN ledger_links.status='rejected' OR excluded.status='rejected' THEN 'rejected' "
                     "WHEN ledger_links.status='pending' OR excluded.status='pending' THEN 'pending' ELSE 'accepted' END",
                     (item_id, exp_id, r["status"], r["reason"]))


def resolve(conn, item_id: int, experience_id: int, *, accept: bool) -> None:
    from app.services.ledger.items import link_exp
    row = conn.execute("SELECT 1 FROM ledger_links l JOIN resume_items r ON r.id=l.item_id "
                       "WHERE l.item_id=? AND l.experience_id=? AND l.status='pending' "
                       "AND r.source!='hidden' AND r.exp_id IS NULL", (item_id, experience_id)).fetchone()
    if not row:
        raise KeyError((item_id, experience_id))
    conn.execute("UPDATE ledger_links SET status=?,updated_at=datetime('now') WHERE item_id=? AND experience_id=?",
                 ("accepted" if accept else "rejected", item_id, experience_id))
    if accept:
        link_exp(conn, item_id, experience_id)
        conn.execute("UPDATE ledger_links SET status='rejected' WHERE item_id=? AND experience_id!=? AND status='pending'",
                     (item_id, experience_id))
    conn.commit()
