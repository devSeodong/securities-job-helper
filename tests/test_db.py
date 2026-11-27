from app.db import connect, list_migrations, migrate

EXPECTED_TABLES = {
    "source_files", "chunks", "profile_fields", "experiences", "experience_evidence",
    "questions", "postings", "posting_sources", "requirement_cards", "essay_questions",
    "essay_answers", "reviews", "review_events", "review_issues", "forms", "fill_runs",
    "llm_calls", "llm_cache", "settings",
}


def test_migration_creates_all_tables(db):
    names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert EXPECTED_TABLES <= names
    assert "experiences_fts" in names


def test_wal_and_foreign_keys(db):
    assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_migrate_is_idempotent(db, paths):
    latest = list_migrations()[-1][0]
    assert db.execute("PRAGMA user_version").fetchone()[0] == latest
    assert migrate(db, paths) == latest


def test_data_survives_reopen(paths):
    conn = connect(paths.db_path)
    migrate(conn, paths)
    conn.execute("INSERT INTO settings(key, value_json) VALUES ('folder', '\"D:/취업\"')")
    conn.commit()
    conn.close()

    conn = connect(paths.db_path)
    migrate(conn, paths)
    assert conn.execute("SELECT value_json FROM settings WHERE key='folder'").fetchone()[0] == '"D:/취업"'
    conn.close()
