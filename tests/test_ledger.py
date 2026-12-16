"""F-05 경험 장부: 모든 문단 분류, 파일 간 병합, 증분 갱신, 누락 재전송, 충돌, 가림."""

import json

from app.services.ingest.pipeline import read_folder, set_chunk_excluded
from app.services.ledger.update import (
    MAX_TRIES,
    experience_detail,
    ledger_view,
    pending_paragraphs,
    resolve_conflict,
    update_ledger,
)
from app.services.llm.client import extract_json
from tests.fake_llm import FakeLLM
from tests.fixtures import FAKE_EMAIL, FAKE_NAME, FAKE_PHONE, make_form_docx


def write(folder, name, text):
    (folder / name).write_text(text, encoding="utf-8")


def setup_folder(tmp_path):
    folder = tmp_path / "취업"
    folder.mkdir()
    write(folder, "메모1.txt", "투자동아리에서 2차전지 기업분석을 맡았어요.\n\n"
                               f"연락처 {FAKE_PHONE}, 메일 {FAKE_EMAIL}\n\n"
                               "카페 아르바이트에서 발주표를 엑셀로 바꿨어요.")
    return folder


def test_every_paragraph_gets_a_verdict(db, tmp_path):
    read_folder(db, setup_folder(tmp_path))
    s = update_ledger(db, FakeLLM())
    assert s.error is None and s.new_experiences == 2
    view = ledger_view(db)
    # 파일을 덩어리로 보내서 연락처 줄도 같은 덩어리의 근거가 된다(빠지는 문단 없음)
    assert view["evidence"] == 3 and view["none"] == 0 and view["pending"] == 0 and view["unclassified"] == 0
    titles = [e["title"] for e in view["experiences"]]
    assert titles == ["투자동아리 기업분석", "카페 아르바이트 재고 관리"]


def test_private_info_never_sent(db, tmp_path):
    folder = setup_folder(tmp_path)
    make_form_docx(folder / f"{FAKE_NAME}_지원서.docx")
    read_folder(db, folder)
    llm = FakeLLM()
    update_ledger(db, llm)
    sent = "\n".join(llm.prompts)
    for secret in (FAKE_PHONE, FAKE_EMAIL, FAKE_NAME):
        assert secret not in sent  # 파일 이름의 이름까지 가린다


def test_same_experience_across_files_is_merged(db, tmp_path):
    folder = setup_folder(tmp_path)
    read_folder(db, folder)
    llm = FakeLLM()
    update_ledger(db, llm)
    first_calls = len(llm.prompts)

    # 새 파일: 같은 동아리 이야기 → 새 경험이 아니라 기존 E 에 근거로 붙는다
    write(folder, "자소서.txt", "동아리 발표에서 1위를 했습니다.")
    read_folder(db, folder)
    s = update_ledger(db, llm)
    assert s.new_experiences == 0 and s.evidence == 1
    assert len(llm.prompts) == first_calls + 1          # 새 문단만, 한 번 읽기
    assert "동아리 발표에서 1위" in llm.prompts[-1]
    assert "카페 아르바이트에서" not in llm.prompts[-1]  # 이미 판정한 문단은 다시 안 보냄
    club = ledger_view(db)["experiences"][0]
    assert club["sources"] == 3          # 메모1 덩어리의 동아리 문단·연락처 줄 + 자소서
    files = {s["file"] for s in experience_detail(db, club["id"])["sources"]}
    assert files == {"메모1.txt", "자소서.txt"}


def test_omitted_block_is_resent_then_flagged(db, tmp_path):
    """답에서 빠진 덩어리(제목 하나 아래 문단들)는 다시 보내고, 두 번 빠지면 「분류 못 함」."""
    folder = tmp_path / "f"
    folder.mkdir()
    write(folder, "메모.md", "# 동아리\n\n투자동아리에서 2차전지 기업분석을 맡았어요.\n\n# 알바\n\n카페 아르바이트에서 발주표를 엑셀로 바꿨어요.")
    read_folder(db, folder)
    llm = FakeLLM(drop={"아르바이트"})
    s = update_ledger(db, llm)
    assert s.unclassified == 2 and s.new_experiences == 1          # 「# 알바」 제목 + 그 문단
    assert sum("카페 아르바이트에서" in p for p in llm.prompts) == MAX_TRIES
    assert sum("투자동아리에서" in p for p in llm.prompts) == 1      # 답한 덩어리는 다시 안 보냄
    view = ledger_view(db)
    assert view["unclassified"] == 2 and view["pending"] == 0


def test_user_excluded_paragraph_not_sent_but_boilerplate_is(db, tmp_path):
    folder = tmp_path / "f"
    folder.mkdir()
    write(folder, "a.txt", "※ 개인정보 수집 및 이용에 동의합니다. 동아리 회비도 관리했어요.\n\n서포터즈 기획을 했어요.")
    read_folder(db, folder)
    rows = db.execute("SELECT id, excluded, text_clean FROM chunks ORDER BY para_idx").fetchall()
    assert rows[0]["excluded"] == "boilerplate"
    set_chunk_excluded(db, rows[1]["id"], True)
    llm = FakeLLM()
    update_ledger(db, llm)
    assert "(안내문으로 분류됨)" in llm.prompts[0] and "동아리 회비" in llm.prompts[0]  # 숨은 경험도 다시 본다
    assert "서포터즈 기획을" not in llm.prompts[0]


def test_cache_means_no_second_call(db, tmp_path):
    read_folder(db, setup_folder(tmp_path))
    llm = FakeLLM()
    update_ledger(db, llm)
    db.execute("DELETE FROM para_verdicts")
    db.execute("DELETE FROM experience_sources")
    db.execute("DELETE FROM experiences")
    db.execute("DELETE FROM resume_items")
    db.execute("DELETE FROM item_sources")
    db.commit()
    update_ledger(db, llm)
    assert len(llm.prompts) == 1                       # 두 번째는 캐시
    assert db.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 1


def test_new_fact_is_added_and_single_value_conflict_is_asked(db, tmp_path):
    folder = setup_folder(tmp_path)
    read_folder(db, folder)
    update_ledger(db, FakeLLM())
    write(folder, "이력서.txt", "동아리 활동: 회장")
    read_folder(db, folder)
    llm = FakeLLM(extra={"투자동아리 기업분석": {"add": {"role": "회장", "period": "2025.03~2025.12"}}})
    s = update_ledger(db, llm)
    assert s.conflicts == 0
    club = ledger_view(db)["experiences"][0]
    assert club["role"] == "밸류에이션 담당\n회장"   # 다른 자료의 새 사실은 덧붙임
    assert club["period"] == "2025.03~2025.12"      # 빈 칸은 채움

    write(folder, "메모3.txt", "동아리 기간 2025.03~2026.02")
    read_folder(db, folder)
    llm = FakeLLM(extra={"투자동아리 기업분석": {"add": {"period": "2025.03~2026.02"}}})
    assert update_ledger(db, llm).conflicts == 1    # 하나뿐인 값은 묻는다
    conflict = ledger_view(db)["conflicts"][0]
    assert (conflict["old_value"], conflict["new_value"]) == ("2025.03~2025.12", "2025.03~2026.02")
    resolve_conflict(db, conflict["id"], use_new=True)
    assert ledger_view(db)["experiences"][0]["period"] == "2025.03~2026.02"
    assert ledger_view(db)["conflicts"] == []


def test_old_append_conflicts_are_merged(db, tmp_path):
    from app.services.ledger.update import merge_append_conflicts
    folder = setup_folder(tmp_path)
    read_folder(db, folder)
    update_ledger(db, FakeLLM())
    exp_id = ledger_view(db)["experiences"][0]["id"]
    db.execute("INSERT INTO experience_conflicts(experience_id, field, old_value, new_value) VALUES (?, 'role', 'x', '회계 담당')",
               (exp_id,))
    assert merge_append_conflicts(db) == 1
    assert ledger_view(db)["experiences"][0]["role"].endswith("\n회계 담당")
    assert ledger_view(db)["conflicts"] == []


def test_removed_file_keeps_experience_as_orphan(db, tmp_path):
    folder = setup_folder(tmp_path)
    read_folder(db, folder)
    update_ledger(db, FakeLLM())
    (folder / "메모1.txt").unlink()
    read_folder(db, folder)
    update_ledger(db, FakeLLM())
    assert {e["status"] for e in ledger_view(db)["experiences"]} == {"orphan"}


def test_no_provider_reports_reason(db, tmp_path, monkeypatch):
    import shutil

    from app.services.ledger import update
    from app.services.llm import client
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(update, "pick_provider", client.real_pick_provider)   # 고르는 규칙만: CLI 가 없다고 알리는지
    read_folder(db, setup_folder(tmp_path))
    s = update_ledger(db)
    assert "설치되지 않았어요" in s.error
    assert pending_paragraphs(db)  # 아무것도 판정되지 않고 남아 있음


def test_extract_json_variants():
    assert extract_json('앞말 {"a": 1} 뒷말') == {"a": 1}
    assert extract_json('```json\n{"a": [1, 2]}\n```') == {"a": [1, 2]}
    assert json.dumps(extract_json("[1]")) == "[1]"


def test_missing_request_disappears_when_filled(db, tmp_path):
    folder = setup_folder(tmp_path)
    read_folder(db, folder)
    update_ledger(db, FakeLLM())
    cafe = ledger_view(db)["experiences"][1]
    assert cafe["missing"] == ["기간을 알려 주세요"]
    write(folder, "알바.txt", "아르바이트 기간은 2024.07~2024.12")
    read_folder(db, folder)
    update_ledger(db, FakeLLM(extra={"카페 아르바이트 재고 관리": {"add": {"period": "2024.07~2024.12"}}}))
    cafe = ledger_view(db)["experiences"][1]
    assert cafe["period"] == "2024.07~2024.12" and cafe["missing"] == []


def test_materials_page_shows_experiences(client, tmp_path, monkeypatch):
    from app.services.ledger import update as ledger_update

    folder = setup_folder(tmp_path)
    client.post("/materials/folder", data={"folder": str(folder)})
    monkeypatch.setattr(ledger_update, "pick_provider", lambda conn, purpose: FakeLLM())
    r = client.post("/experiences/refresh")
    assert "경험 2개" in r.text and "투자동아리 기업분석" in r.text and "결과를 숫자로 알려 주세요" in r.text
    eid = client.app.state.db.execute("SELECT id FROM experiences ORDER BY id").fetchone()[0]
    r = client.get(f"/experiences/{eid}")
    assert "어느 자료에서 나왔나요" in r.text and "메모1.txt" in r.text


def test_watcher_runs_ledger_after_quiet(db, paths, tmp_path):
    import time

    from app.db.settings import set_setting
    from app.services.ingest.watch import FolderWatcher

    folder = setup_folder(tmp_path)
    set_setting(db, "materials.folder", str(folder))
    db.commit()
    llm = FakeLLM()
    w = FolderWatcher(paths.db_path, interval=0.05, quiet=0.1, ledger_quiet=0.3, ledger_provider=llm)
    w.start()
    try:
        end = time.monotonic() + 8
        while time.monotonic() < end and not db.execute("SELECT COUNT(*) FROM experiences").fetchone()[0]:
            time.sleep(0.05)
        assert db.execute("SELECT COUNT(*) FROM experiences").fetchone()[0] == 2
        time.sleep(0.5)
        ledger_calls = [x for x in llm.prompts if x.startswith("너는 취업 준비생이 모아 둔 자료를")]
        assert len(ledger_calls) == 1                                 # 한 번 읽기. 분류·자격을 따로 부르지 않는다
        assert len(llm.prompts) <= 4                                  # + 다 읽은 뒤 점검(이력 아님 다시 보기·빠진 줄)·한눈에 요약 한 번씩
        cats = {r[0] for r in db.execute("SELECT category FROM experiences")}
        assert cats == {"동아리·대외활동", "아르바이트"}                 # 분류는 장부 줄의 묶음에서
        secs = {r[0] for r in db.execute("SELECT section FROM resume_items WHERE exp_id IS NOT NULL")}
        assert secs == {"동아리", "아르바이트"}
    finally:
        w.stop()


def test_paraphrase_is_not_appended_twice():
    from app.services.ledger.update import _append
    old = "업무관리 영역 10개 화면을 개발함. 요구사항 정의서 항목 단위로 기능을 구현하고 GS 인증 시험에 대응함."
    new = "업무관리 영역 10개 화면 개발. 요구사항 정의서 항목 단위 기능 구현, GS 인증 시험 대응."
    assert _append(old, new) == old
    assert _append(old, "후배 두 명에게 코드 리뷰를 해 줌") == old + "\n후배 두 명에게 코드 리뷰를 해 줌"


def test_boilerplate_warning_clears_once_ai_has_read_it(db, tmp_path):
    from app.services.ingest.pipeline import file_detail, warning_files
    folder = tmp_path / "f"
    folder.mkdir()
    write(folder, "a.txt", "※ 개인정보 수집 및 이용에 동의합니다. 동아리 회비 30만 원을 관리했습니다.\n\n서포터즈 기획을 했어요.")
    read_folder(db, folder)
    assert warning_files(db) and warning_files(db)[0]["count"] == 1   # AI 가 보기 전엔 알려 준다
    update_ledger(db, FakeLLM())
    assert warning_files(db) == []                                     # 장부가 다시 읽었으면 묻지 않는다
    fid = db.execute("SELECT id FROM source_files").fetchone()[0]
    d = file_detail(db, fid)
    assert d["warnings"] == [] and all(c["verdict"] for c in d["chunks"])


def test_ledger_writes_info_rows_into_resume_table(db, tmp_path):
    """장부는 경험만이 아니라 학력·자격 같은 이력도 표준표 줄로 바로 정리한다. 같은 줄은 다른 파일에서도 하나로."""
    from app.services.profile import credentials, resume
    folder = setup_folder(tmp_path)
    write(folder, "이력.txt", "가나고등학교 인문계 졸업\n\n투자자산운용사 취득(금융투자협회)")
    read_folder(db, folder)
    s = update_ledger(db, FakeLLM())
    assert s.error is None
    rows = resume.items(db)
    hs = [r for r in rows["고등학교"] if r["_source"] != "hidden"]
    assert len(hs) == 1 and hs[0]["학교명"] == "가나고등학교" and hs[0]["계열"] == "인문계"
    assert credentials.all_items(db)["certs"][0]["name"] == "투자자산운용사"   # 자격 AI 없이 장부 줄에서
    v = db.execute("SELECT verdict, experience_id, item_id FROM para_verdicts v JOIN chunks c ON c.text_hash = v.text_hash "
                   "WHERE c.text_clean LIKE '%가나고등학교%'").fetchone()
    assert v["verdict"] == "evidence" and v["experience_id"] is None and v["item_id"] == hs[0]["_id"]
    assert db.execute("SELECT COUNT(*) FROM item_sources WHERE item_id = ?", (hs[0]["_id"],)).fetchone()[0] == 1

    write(folder, "메모2.txt", "가나고등학교 3년 개근")   # 같은 학교 → 같은 줄(R)에 근거로 붙는다
    read_folder(db, folder)
    update_ledger(db, FakeLLM())
    assert len([r for r in resume.items(db)["고등학교"] if r["_source"] != "hidden"]) == 1
    assert db.execute("SELECT COUNT(*) FROM item_sources WHERE item_id = ?", (hs[0]["_id"],)).fetchone()[0] == 2
    p = resume.paragraphs(db)
    assert p["evidence"] == 3 and p["profile"] == 3 and p["other"] == 0 and p["pending"] == 0


def test_every_story_card_has_a_resume_row(db, tmp_path):
    """장부가 묶음을 안 준 경험 카드도 「추가 경험」 줄로 들어간다(누락 0)."""
    from app.services.profile import resume
    read_folder(db, setup_folder(tmp_path))
    update_ledger(db, FakeLLM())
    db.execute("INSERT INTO experiences(title, status) VALUES ('혼자 만든 계산기', 'ok')")
    from app.services.ledger.items import place_orphans
    assert place_orphans(db) == 1
    assert resume.coverage(db)["missing"] == []
    assert resume.items(db)["추가 경험"][0]["경험명"] == "혼자 만든 계산기"


def test_same_skill_rows_are_merged_into_one(db):
    """같은 묶음에 같은 「…명」 줄(자바가 여러 번)은 하나로 합치고, 예전 정리가 카드마다 나눠 넣은 줄도 지운다."""
    import json as _json

    from app.services.ledger import items as li
    from app.services.profile import resume
    for d in ({"언어명": "자바", "숙련도": "중"}, {"언어명": "자바 ", "사용기간": "2년"}, {"언어명": "JAVA"}, {"언어명": "파이썬"}):
        db.execute("INSERT INTO resume_items(section, data_json, source) VALUES ('프로그래밍 언어', ?, 'ai')",
                   (_json.dumps(d, ensure_ascii=False),))
    eid = db.execute("INSERT INTO experiences(title, status) VALUES ('주식 앱 프로젝트', 'ok')").lastrowid
    db.execute("INSERT INTO resume_items(section, data_json, source, exp_id, main) VALUES ('개인 프로젝트', '{}', 'ai', ?, 1)", (eid,))
    db.execute("INSERT INTO resume_items(section, data_json, source, exp_id) VALUES ('프로그래밍 언어', '{\"언어명\": \"자바\"}', 'ai', ?)",
               (eid,))
    assert li.dedupe(db) == 2                          # 경험에 묶인 같은 줄도 하나로(그 경험에 묶임)
    langs = [r["언어명"] for r in resume.items(db)["프로그래밍 언어"]]
    assert langs == ["자바", "JAVA", "파이썬"]
    java = next(r for r in resume.items(db)["프로그래밍 언어"] if r["언어명"] == "자바")
    assert java["숙련도"] == "중" and java["사용기간"] == "2년" and java["_exp"] == eid
    li.reset(db)                                       # 다시 읽을 땐 경험의 대표 줄만 남긴다
    assert [r[0] for r in db.execute("SELECT section FROM resume_items WHERE exp_id = ?", (eid,))] == ["개인 프로젝트"]


def test_two_ledger_runs_do_not_send_same_paragraphs(db, paths, tmp_path):
    """폴더 감시와 버튼이 동시에 장부를 돌려도 같은 문단을 두 번 보내지 않는다."""
    import threading

    from app.db import connect
    read_folder(db, setup_folder(tmp_path))
    llm = FakeLLM()
    other = connect(paths.db_path)
    t = threading.Thread(target=update_ledger, args=(other, llm))
    t.start()
    update_ledger(db, llm)
    t.join()
    other.close()
    assert sum("카페 아르바이트에서" in p for p in llm.prompts if p.startswith("너는 취업 준비생이 모아 둔")) == 1


# ---------------------------------------------------------------- 장부 점검: 누락 0

def _folder(tmp_path, files: dict):
    folder = tmp_path / "자료"
    folder.mkdir()
    for name, text in files.items():
        write(folder, name, text)
    return folder


def _rows(db, section):
    return [json.loads(r[0]) for r in db.execute("SELECT data_json FROM resume_items WHERE section = ? AND source != 'hidden'",
                                                 (section,))]


def test_award_goes_to_its_own_row_when_ledger_writes_rows(db, tmp_path):
    read_folder(db, _folder(tmp_path, {"활동.txt": "핀테크 해커톤에서 백엔드를 맡아 최우수상을 받았어요."}))
    update_ledger(db, FakeLLM())
    # 한 경험, 두 얼굴: 해커톤 참가(대표 줄)와 수상 줄이 같은 경험에 묶인다
    assert {r[0] for r in db.execute("SELECT section FROM resume_items WHERE exp_id IS NOT NULL")} == {"해커톤 참가", "수상"}
    assert [r[0] for r in db.execute("SELECT section FROM resume_items WHERE main = 1")] == ["해커톤 참가"]
    assert db.execute("SELECT COUNT(DISTINCT exp_id) FROM resume_items WHERE exp_id IS NOT NULL").fetchone()[0] == 1
    award = _rows(db, "수상")
    assert len(award) == 1 and award[0]["수상등급"] == "최우수상"
    # 근거 문단도 이어 둔다(어느 자료에서 왔는지)
    assert db.execute("SELECT COUNT(*) FROM item_sources s JOIN resume_items i ON i.id = s.item_id "
                      "WHERE i.section = '수상'").fetchone()[0] == 1


def test_audit_fills_rows_the_ledger_missed_for_any_kind(db, tmp_path):
    """장부 AI 가 다른 묶음 줄을 빠뜨려도 점검이 채운다: 수상·교육 모두. 같은 입력이면 다시 안 부른다."""
    from app.services.ledger import audit
    read_folder(db, _folder(tmp_path, {
        "a.txt": "핀테크 해커톤에서 백엔드를 맡아 최우수상을 받았어요.",
        "b.txt": "금융 데이터 부트캠프에서 파이썬으로 주가를 분석했어요.",
        "c.txt": "투자동아리에서 2차전지 기업분석을 맡았어요."}))
    llm = FakeLLM(rows=False)
    update_ledger(db, llm)
    assert _rows(db, "수상") == [] and _rows(db, "교육이수") == []
    assert audit.needed(db) and audit.calls(db) == 1
    out = audit.run(db, llm)
    assert out["rows"] == 2
    assert [r["수상등급"] for r in _rows(db, "수상")] == ["최우수상"]
    assert [r["과정명"] for r in _rows(db, "교육이수")] == ["금융 데이터 부트캠프"]
    assert not audit.needed(db)
    n = len(llm.prompts)
    audit.run(db, llm)
    assert len(llm.prompts) == n


def test_audit_merges_same_experience_split_over_files(db, tmp_path):
    from app.services.ledger import audit
    read_folder(db, _folder(tmp_path, {"a.txt": "핀테크 해커톤에서 백엔드를 맡아 최우수상을 받았어요."}))
    update_ledger(db, FakeLLM())
    keep = db.execute("SELECT id FROM experiences").fetchone()[0]
    drop = db.execute("INSERT INTO experiences(title, period, action, missing_json) VALUES "
                      "('핀테크 해커톤 참가', '2025.07', 'API 서버 개발', '[\"결과를 숫자로 알려 주세요\"]')").lastrowid
    db.execute("INSERT INTO resume_items(section, pos, data_json, source, exp_id, main) VALUES ('해커톤 참가', 9, '{}', 'ai', ?, 1)",
               (drop,))
    db.execute("INSERT INTO resume_items(section, pos, data_json, source, exp_id) VALUES ('수상', 9, ?, 'user', ?)",
               (json.dumps({"상훈명": "내가 적은 상"}, ensure_ascii=False), drop))
    db.commit()
    out = audit.run(db, FakeLLM(same=[("핀테크 해커톤", "핀테크 해커톤 참가")]), force=True)
    assert out["merged"] == 1
    assert db.execute("SELECT COUNT(*) FROM experiences").fetchone()[0] == 1
    e = db.execute("SELECT period, action FROM experiences WHERE id = ?", (keep,)).fetchone()
    assert e["period"] == "2025.07" and "API 서버 개발" in e["action"]
    # 대표 줄은 하나로 합치고(해커톤 참가), 같은 경험의 다른 줄(수상)은 그대로 묶여 있다
    assert db.execute("SELECT COUNT(*) FROM resume_items WHERE exp_id = ? AND main = 1", (keep,)).fetchone()[0] == 1
    assert {r[0] for r in db.execute("SELECT section FROM resume_items WHERE exp_id = ? AND source = 'ai'", (keep,))} \
        == {"해커톤 참가", "수상"}
    assert db.execute("SELECT exp_id FROM resume_items WHERE source = 'user'").fetchone()[0] == keep   # 고친 줄은 남는다
    assert db.execute("SELECT COUNT(*) FROM resume_items WHERE exp_id = ?", (drop,)).fetchone()[0] == 0


def test_audit_does_not_merge_different_experiences(db, tmp_path):
    from app.services.ledger import audit
    read_folder(db, _folder(tmp_path, {"a.txt": "투자동아리에서 2차전지 기업분석을 맡았어요.\n\n카페 아르바이트에서 발주표를 엑셀로 바꿨어요."}))
    update_ledger(db, FakeLLM())
    audit.run(db, FakeLLM(same=[("투자동아리 기업분석", "카페 아르바이트 재고 관리")]), force=True)   # AI 가 잘못 말해도
    assert db.execute("SELECT COUNT(*) FROM experiences").fetchone()[0] == 2


def test_recheck_brings_back_history_judged_not_history(db, tmp_path):
    """장부 AI 가 경험 문단을 「이력 아님」으로 잘못 두어도 다시 보기가 찾아 장부에 넣는다. 진짜 안내문은 그대로."""
    from app.services.ledger import audit
    read_folder(db, _folder(tmp_path, {"a.txt": "금융 데이터 부트캠프에서 파이썬으로 주가를 분석했어요.\n\n"
                                                 "본 회사는 1990년에 세워졌습니다."}))
    llm = FakeLLM(hide=["부트캠프"])
    update_ledger(db, llm)
    assert db.execute("SELECT COUNT(*) FROM experiences").fetchone()[0] == 0
    out = audit.finish(db, llm)
    assert out["back"] == 1
    assert [r[0] for r in db.execute("SELECT title FROM experiences")] == ["금융 데이터 부트캠프"]
    assert _rows(db, "교육이수")                                   # 점검까지 이어서
    assert audit.recheck_calls(db) == 0                            # 한 번 본 문단은 다시 안 묻는다


def test_build_runs_audit_and_reports(db, tmp_path):
    from app.services.profile import resume
    read_folder(db, _folder(tmp_path, {"a.txt": "핀테크 해커톤에서 백엔드를 맡아 최우수상을 받았어요."}))
    msg = resume.build(db, FakeLLM(rows=False))
    assert "점검에서 빠진 줄 1개" in msg and _rows(db, "수상")
    assert not resume.stale(db)


def test_audit_finds_same_cards_across_call_chunks(db, tmp_path, monkeypatch):
    from app.services.ledger import audit
    monkeypatch.setattr(audit, "CARDS_PER_CALL", 1)
    db.execute("INSERT INTO experiences(title, action) VALUES ('핀테크 해커톤', 'A')")
    db.execute("INSERT INTO experiences(title, action) VALUES ('핀테크 해커톤 본선', 'B')")
    db.commit()
    llm = FakeLLM()
    llm._audit = lambda p: {"rows": [], "same": [["E1", "E2"]]} if p.count("\nE1 [") else {"rows": [], "same": []}
    assert audit.run(db, llm, force=True)["merged"] == 1
    assert db.execute("SELECT COUNT(*) FROM experiences").fetchone()[0] == 1


def test_finish_copies_source_description_into_award_and_course_rows(db, tmp_path):
    """장부 AI·점검이 수상·교육 줄을 칸만 만들어도, 마무리에서 그 줄의 근거 문단을 보내 설명 칸(내용·교육내용)에 원문을 옮긴다.
    한 번 물은 줄은 다시 안 묻는다."""
    from app.services.ledger import audit
    read_folder(db, _folder(tmp_path, {
        "a.txt": "핀테크 해커톤에서 백엔드를 맡아 최우수상을 받았어요.",
        "b.txt": "금융 데이터 부트캠프에서 파이썬으로 주가를 분석했어요."}))
    llm = FakeLLM(rows=False)
    update_ledger(db, llm)
    out = audit.finish(db, llm)
    assert out["rows"] == 2 and out["described"] >= 2
    assert "백엔드를 맡아" in json.dumps(_rows(db, "수상")[0], ensure_ascii=False)
    assert "파이썬으로 주가" in _rows(db, "교육이수")[0]["교육내용"]
    assert audit.describe_calls(db) == 0
    n = len(llm.prompts)
    audit.finish(db, llm)
    assert len(llm.prompts) == n


def test_one_experience_keeps_all_its_resume_rows_and_screens_show_both(client, tmp_path):
    """한 경험, 두 얼굴: 이력서 정리가 만든 해커톤 참가·수상 줄이 경험 정리에서 같은 경험에 묶이고,
    경험 상세는 「이력서에 들어간 곳」을, 이력서 항목은 「경험 보기」와 한쪽에만 있는 것 수를 보여 준다."""
    from app.services.ledger import items as li
    db = client.app.state.db
    read_folder(db, _folder(tmp_path, {"활동.txt": "핀테크 해커톤에서 백엔드를 맡아 최우수상을 받았어요."}))
    update_ledger(db, FakeLLM())
    eid = db.execute("SELECT id FROM experiences").fetchone()[0]
    assert {r[0] for r in db.execute("SELECT section FROM resume_items WHERE exp_id = ?", (eid,))} == {"해커톤 참가", "수상"}
    assert li.one_sided(db)["count"] == 0
    r = client.get(f"/experiences/{eid}")
    assert "이력서에 들어간 곳" in r.text and "수상" in r.text and "대표" in r.text
    r = client.get("/resume")
    assert "경험 보기" in r.text and "한쪽에만 있는 것" in r.text and "빠짐없이 이어짐" in r.text


def test_rows_sharing_source_paragraphs_get_linked_and_one_sided_counts(db):
    """AI 가 안 묶었어도 근거 문단이 겹치는 경험이 분명하면 묶고, 묶을 경험이 없는 이야기 줄·줄 없는 상은 한쪽에만 있는 것으로 센다."""
    from app.services.ledger import items as li
    e1 = db.execute("INSERT INTO experiences(title, result, status) VALUES ('가나 공모전', '장려상 수상', 'ok')").lastrowid
    db.execute("INSERT INTO experience_sources(experience_id, text_hash) VALUES (?, 'h1')", (e1,))
    li.add(db, "공모전 참가", {"공모전명": "가나 공모전"}, e1)
    award = li.add(db, "수상", {"상훈명": "가나 공모전 장려상"})
    li.link(db, award, "h1")
    lonely = li.add(db, "동아리", {"동아리명": "다라 동아리"})
    li.add(db, "자격증", {"자격증명": "가나자격"})          # 이야기가 될 줄이 아니라 안 센다
    sided = li.one_sided(db)
    assert sided["count"] == 3 and sided["exps"][0]["need"] == ["수상"]   # 안 묶인 수상 줄·동아리 줄 + 수상 줄 없는 경험
    assert li.relink(db) == 1
    assert db.execute("SELECT exp_id, main FROM resume_items WHERE id = ?", (award,)).fetchone()[:] == (e1, 0)
    sided = li.one_sided(db)
    assert sided["count"] == 1 and [r["id"] for r in sided["rows"]] == [lonely]


def test_slow_answer_shrinks_batch_and_keeps_going(db, tmp_path, monkeypatch):
    """답이 기다리는 시간 안에 안 오면(한 번에 너무 많이 보냄) 양을 줄여 남은 문단부터 다시 보낸다. 장부 AI 는 오래 기다린다."""
    from app.services.ledger import update
    from app.services.llm.providers import LLMTimeout

    class Slow(FakeLLM):
        timeout = None
        waits: list = []

        def run(self, prompt):
            self.waits.append(self.timeout)
            if prompt.count("\n[b") > 1 or "\n\n" in prompt.split("\n[b1]", 1)[-1].split("\n", 1)[-1]:   # 문단 둘 이상이면 늦는다
                self.prompts.append(prompt)
                raise LLMTimeout("AI 답이 12분 넘게 오지 않았어요.")
            return super().run(prompt)

    monkeypatch.setattr(update, "MIN_BATCH", 1)
    monkeypatch.setattr(update, "MIN_BLOCK", 1)
    read_folder(db, setup_folder(tmp_path))
    llm = Slow()
    s = update_ledger(db, llm)
    assert s.error is None and s.new_experiences == 2 and s.shrunk
    assert set(llm.waits) == {update.CALL_TIMEOUT}
    assert ledger_view(db)["pending"] == 0


def test_slow_answer_at_smallest_batch_stops_without_blaming_connection(client, tmp_path, monkeypatch):
    from app.services.ledger import update
    from app.services.llm.providers import LLMTimeout

    class Stuck(FakeLLM):
        def run(self, prompt):
            raise LLMTimeout("AI 답이 12분 넘게 오지 않았어요.")

    client.post("/materials/folder", data={"folder": str(setup_folder(tmp_path))})
    s = update_ledger(client.app.state.db, Stuck())
    assert "12분" in s.error and not s.no_ai
    w = client.app.state.watcher
    w.ledger_error, w.ledger_no_ai = s.error, s.no_ai
    page = client.get("/materials").text
    assert "중간에 멈췄어요" in page and "AI 연결이 필요해요" not in page


def test_parallel_twins_merge_by_project_name(db):
    """동시에 보낸 묶음이 같은 프로젝트를 따로 만든 경험은 첫 낱말(프로젝트 이름)로 합친다. 같은 회사의 여러 일은 그대로."""
    from app.services.ledger.update import LedgerSummary, _merge_twins
    for t, p in (("가나땃쥐 AI 게임", "2026-04 ~ 2026-05"), ("가나땃쥐 프로젝트 우수상 (2등)", "2026-05"),
                 ("다라구청 통계 고도화", "2026-07 ~ 2026-10"), ("다라구청 개인정보 파기", "2026-10 ~"),
                 ("다라구청 제안서 작성", "2026-10"), ("마바 앱", "2020-01"), ("마바 서비스", "2024-03")):
        db.execute("INSERT INTO experiences(title, period, status) VALUES (?, ?, 'ok')", (t, p))
    _merge_twins(db, LedgerSummary())
    left = {r[0] for r in db.execute("SELECT title FROM experiences")}
    assert "가나땃쥐 프로젝트 우수상 (2등)" not in left and "가나땃쥐 AI 게임" in left
    assert {"다라구청 통계 고도화", "다라구청 개인정보 파기", "다라구청 제안서 작성"} <= left   # 셋이면 안 합침
    assert {"마바 앱", "마바 서비스"} <= left                                                  # 기간이 안 겹치면 안 합침
