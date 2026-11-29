from app.config import Paths
from app.db import open_db
from app.services.ingest.pipeline import exclude_ocr_copies

DOC = ("고객 상담 시스템 개선 프로젝트에서 조회 화면을 다시 만들고 응답 시간을 줄였어요. "
       "통계 화면 여섯 개를 새로 만들고 검색 조건을 정리했어요. 회의록을 남기고 일정을 관리했어요.")


def _file(conn, path, method, text, ocr):
    fid = conn.execute("INSERT INTO source_files(path, kind, sha256, size, mtime, status, extract_method) "
                       "VALUES (?, ?, ?, 1, 0, 'read', ?)",
                       (path, "image" if ocr else "pdf", path, method)).lastrowid
    conn.execute("INSERT INTO source_texts(file_id, text) VALUES (?, ?)", (fid, text))
    conn.execute("INSERT INTO chunks(file_id, para_idx, text_clean, ocr) VALUES (?, 0, ?, ?)", (fid, text, int(ocr)))
    return fid


def test_photo_of_other_file_is_not_sent(tmp_path):
    conn = open_db(Paths(tmp_path).ensure())
    _file(conn, "경력기술서.pdf", "text", DOC, False)
    pic = _file(conn, "미리보기.png", "ocr", DOC.replace("조회", "초회").replace("통계", "퉁계") + " Jwa Sping", True)
    other = _file(conn, "동아리.png", "ocr", "봉사 동아리에서 회계를 맡아 장부를 정리하고 행사 예산을 짰어요. 후배들에게 인수인계 문서를 남겼어요.", True)
    assert exclude_ocr_copies(conn) == 1
    assert conn.execute("SELECT excluded FROM chunks WHERE file_id = ?", (pic,)).fetchone()[0] == "copy"
    assert conn.execute("SELECT excluded FROM chunks WHERE file_id = ?", (other,)).fetchone()[0] is None


def test_user_included_paragraph_stays(tmp_path):
    conn = open_db(Paths(tmp_path).ensure())
    _file(conn, "경력기술서.pdf", "text", DOC, False)
    pic = _file(conn, "미리보기.png", "ocr", DOC, True)
    conn.execute("UPDATE chunks SET user_included = 1 WHERE file_id = ?", (pic,))
    assert exclude_ocr_copies(conn) == 0
