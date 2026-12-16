"""PDF 표에서 칸 이름·값이 띄어쓰기 없이 붙어 나올 때. 가짜 값만 쓴다."""

from app.services.profile.extract import extract_fields
from app.services.refine.mask import mask_text


def _vals(text):
    return {f.key: f.value for f in extract_fields([(0, text)])}


def test_email_phone_glued():
    v = _vals("이메일test1234@example.com010-1234-567806161")
    assert v["email"] == "test1234@example.com" and v["phone"] == "01012345678"
    v = _vals("Korea010-1234-5678test1234@example.com")
    assert v["email"] == "test1234@example.com"
    v = _vals("E-mailtest1234@example.co.kr")
    assert v["email"] == "test1234@example.co.kr"
    masked, _ = mask_text("연락처010-1234-5678이메일test1234@example.com")
    assert masked == "연락처[휴대폰]이메일[이메일]"


def test_school_labels_glued():
    assert _vals("학교명학교소재지가나여자대학교서울특별시미디어학과")["school"] == "가나여자대학교"
    v = _vals("졸업가나여자대학교졸업미디어학과")
    assert v["school"] == "가나여자대학교" and v["major"] == "미디어학과"
    assert _vals("가나대학교 경영학과")["major"] == "경영학과"


def test_rebuild_on_version(db):
    from app.db.settings import get_setting
    from app.services.profile import store
    db.execute("INSERT INTO source_files(id, path, sha256, size, mtime, kind) VALUES (1, '/x/a.pdf', 'h', 1, 0, 'pdf')")
    db.execute("INSERT INTO source_texts(file_id, text) VALUES (1, ?)", ("이메일test1234@example.com010-1234-5678",))
    db.execute("INSERT INTO chunks(file_id, para_idx, text_clean, tokens, text_hash) VALUES (1, 0, 'x', 1, 'h')")
    db.execute("INSERT INTO profile_fields(key, value, source_chunk_id) VALUES ('email', '이메일test1234@example.com010', 1)")
    db.commit()
    assert store.rebuild_if_stale(db)
    vals = [r[0] for r in db.execute("SELECT value FROM profile_fields WHERE key = 'email'")]
    assert vals == ["test1234@example.com"] and get_setting(db, "profile.version")
    assert not store.rebuild_if_stale(db)


def test_label_after_name_label_is_not_a_name():
    from app.services.profile.extract import extract_fields
    keys = {f.key: f.value for f in extract_fields([(0, "성명 생년월일 연락처"), (1, "구성명령이나 옵션을 고른다")])}
    assert "name" not in keys


def test_email_glued_to_url_and_full_scale_gpa():
    from app.services.profile.extract import extract_fields
    got = {f.key: f.value for f in extract_fields([(0, "hong.test@example.comhttps://github.com/hong 학점 4.5/4.5")])}
    assert got["email"] == "hong.test@example.com"
    assert "gpa" not in got


def test_word_before_university_is_not_school():
    from app.services.profile.extract import extract_fields
    for t in ("졸업대학교 2020", "6개월대학교 과정"):
        assert "school" not in {f.key for f in extract_fields([(0, t)])}


def test_glued_school_merges_with_clean_one(tmp_path):
    from app.config import Paths
    from app.db import open_db
    from app.services.profile.extract import Field
    from app.services.profile.store import refresh_statuses, save_fields
    conn = open_db(Paths(tmp_path).ensure())
    conn.execute("INSERT INTO source_files(path, kind, sha256, size, mtime) VALUES ('a.pdf','pdf','x',1,0)")
    fid = conn.execute("SELECT id FROM source_files").fetchone()[0]
    for i in range(2):
        conn.execute("INSERT INTO chunks(file_id, para_idx, text_clean) VALUES (?,?,?)", (fid, i, "t"))
    ids = [r[0] for r in conn.execute("SELECT id FROM chunks ORDER BY para_idx")]
    save_fields(conn, [Field("school", "가나다대학교", 0), Field("school", "교가나다대학교", 1)], dict(enumerate(ids)))
    refresh_statuses(conn)
    rows = conn.execute("SELECT DISTINCT value, status FROM profile_fields WHERE key='school'").fetchall()
    assert [tuple(r) for r in rows] == [("가나다대학교", "ok")]
    # 「가나 여자대학교」를 띄어 읽어 생긴 「여자대학교」는 이름 조각이라 긴 쪽으로 합친다
    conn.execute("DELETE FROM profile_fields")
    save_fields(conn, [Field("school", "여자대학교", 0), Field("school", "가나여자대학교", 1)], dict(enumerate(ids)))
    refresh_statuses(conn)
    rows = conn.execute("SELECT DISTINCT value, status FROM profile_fields WHERE key='school'").fetchall()
    assert [tuple(r) for r in rows] == [("가나여자대학교", "ok")]


def test_word_glued_before_email_merges(tmp_path):
    from app.config import Paths
    from app.db import open_db
    from app.services.profile.extract import Field
    from app.services.profile.store import refresh_statuses, save_fields
    conn = open_db(Paths(tmp_path).ensure())
    conn.execute("INSERT INTO source_files(path, kind, sha256, size, mtime) VALUES ('a.pdf','pdf','x',1,0)")
    fid = conn.execute("SELECT id FROM source_files").fetchone()[0]
    for i in range(2):
        conn.execute("INSERT INTO chunks(file_id, para_idx, text_clean) VALUES (?,?,?)", (fid, i, "t"))
    ids = [r[0] for r in conn.execute("SELECT id FROM chunks ORDER BY para_idx")]
    save_fields(conn, [Field("email", "hong@example.com", 0), Field("email", "Portfoliohong@example.com", 1)],
                dict(enumerate(ids)))
    refresh_statuses(conn)
    assert [r[0] for r in conn.execute("SELECT DISTINCT value FROM profile_fields WHERE key='email'")] == ["hong@example.com"]


def test_edit_and_unconfirm_profile_value(client, tmp_path):
    from app.services.ingest.pipeline import read_folder
    from app.services.profile import store
    db = client.app.state.db
    folder = tmp_path / "f"
    folder.mkdir()
    (folder / "이력서.txt").write_text("출신 고교 가나고등학교 졸업", encoding="utf-8")
    read_folder(db, folder)
    assert {x["key"]: x for x in store.profile_view(db)["fields"]}["high_school"]["display"] == "가나고등학교"
    db.execute("INSERT INTO profile_fields(key, value, status, confirmed_value) VALUES ('gpa', '3.1/4.5', 'confirmed', '3.1/4.5')")
    db.commit()
    client.post("/profile/high_school/edit", data={"value": "다라고등학교"})
    f = {x["key"]: x for x in store.profile_view(db)["fields"]}
    assert f["high_school"]["display"] == "다라고등학교" and f["high_school"]["confirmed"]
    client.post("/profile/high_school/unconfirm")
    f = {x["key"]: x for x in store.profile_view(db)["fields"]}
    assert f["high_school"]["display"] == "가나고등학교" and not f["high_school"]["confirmed"]
    client.post("/profile/gpa/unconfirm")   # 자료에 근거가 없는 확정값은 사라진다
    assert "gpa" not in {x["key"] for x in store.profile_view(db)["fields"]}
    client.post("/profile/military/edit", data={"value": "x"})
    assert not db.execute("SELECT 1 FROM profile_fields WHERE key = 'military'").fetchone()


def test_school_dates_from_table_not_from_activity():
    v = _vals("1. 2019.05.01 ~ 2020.04.30 가나여자대학교 공연학회 학회장")
    assert "admission" not in v and "graduation" not in v
    v = _vals("| 고등학교 | 다라 고등학교인문 계열 | 2015년 03월 입학2018년 02월 졸업 | | / "
              "| 대학교 | 가나여자대학교예체능 계열 | 2018년 03월 입학2022년 02월 졸업 | 미디어학과 |")
    assert v["admission"] == "2018-03" and v["graduation"] == "2022-02"
