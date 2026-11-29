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
