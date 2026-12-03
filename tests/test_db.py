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


def test_update_copies_go_to_auto_folder_and_only_recent_ones_stay(paths, tmp_path, monkeypatch):
    """앱을 새 버전으로 켤 때 만드는 DB 사본은 backups/자동 에, 최근 몇 개만 남는다(예전엔 끝없이 쌓였음)."""
    from app import db as dbmod
    auto = paths.backups_dir / "자동"
    auto.mkdir(parents=True, exist_ok=True)
    for i in range(6):
        (auto / f"app-v{10 + i}-2026112{i}-120000.db").write_bytes(b"x")
    sql = tmp_path / "002_test.sql"
    sql.write_text("CREATE TABLE t_x(a);", encoding="utf-8")
    monkeypatch.setattr(dbmod, "list_migrations", lambda: [(2, sql)])
    conn = connect(paths.db_path)
    conn.execute("PRAGMA user_version=1")   # 처음 켠 게 아닌 DB 라서 사본을 만든다
    migrate(conn, paths)
    conn.close()
    left = sorted(f.name for f in auto.glob("app-v*.db"))
    assert len(left) == dbmod.MIGRATION_KEEP
    assert any(n.startswith("app-v1-") for n in left)          # 방금 만든 사본은 남고
    assert "app-v10-20261120-120000.db" not in left            # 오래된 건 지움
    assert not list(paths.backups_dir.glob("app-v*.db"))       # 직접 만든 백업 자리엔 안 섞임
