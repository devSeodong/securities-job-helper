import json

from app.services.ingest.pipeline import read_folder
from app.services.profile.extract import display_value, extract_fields
from app.services.profile.store import confirm, profile_view
from tests.fixtures import FAKE_NAME, FAKE_NAME_EN, FAKE_PHONE, FORM_PARAS, make_form_docx


def fields_by_key():
    out = {}
    for f in extract_fields(list(enumerate(FORM_PARAS))):
        out.setdefault(f.key, []).append(f.value)
    return out


def test_basic_fields():
    f = fields_by_key()
    assert f["name"] == [FAKE_NAME]
    assert f["name_hanja"] == ["洪吉同"]
    assert f["name_en"] == [FAKE_NAME_EN]
    assert f["birth"] == ["1999-01-01"]
    assert f["phone"] == ["01012345678"]
    assert f["email"] == ["tester@example.com"]
    assert f["address"] == ["서울특별시 중구 세종대로 110, A동 1203호"]


def test_education():
    f = fields_by_key()
    assert f["high_school"] == ["가나고등학교"]
    assert f["school"] == ["다라대학교"]
    assert f["major"] == ["경영학과"]
    assert f["admission"] == ["2018-03"]
    assert f["graduation"] == ["2025-02"]
    assert f["grad_status"] == ["졸업예정"]
    assert f["gpa"] == ["3.95/4.5"]


def test_certs_and_lang():
    f = fields_by_key()
    certs = [json.loads(v) for v in f["cert"]]
    assert [c["name"] for c in certs] == ["투자자산운용사", "전산회계 1급", "SQLD (SQL 개발자)"]
    assert certs[0] == {"name": "투자자산운용사", "issuer": "금융투자협회", "date": "2024-05-01", "no": "24-000111"}
    assert certs[2]["date"] == "합격 발표 대기"
    assert [json.loads(v) for v in f["lang"]] == [{"test": "TOEIC", "score": "905점", "date": "2024-01-20"}]


def test_military_and_hobby():
    f = fields_by_key()
    mil = json.loads(f["military"][0])
    assert mil == {"branch": "공군", "rank": "병장", "specialty": "정보통신",
                   "start": "2019-03", "end": "2020-12", "discharge": "만기"}
    assert display_value("military", f["military"][0]) == "공군 병장 정보통신 2019-03 ~ 2020-12 만기"
    assert f["hobby"] == ["등산"]
    assert f["specialty"] == ["엑셀 자동화"]


def test_essay_text_does_not_create_false_fields():
    text = "총기 약 120정을 관리했고 PSR 1.5배를 비교했습니다. 2026년 하반기 진로를 바꿨습니다."
    assert extract_fields([(0, text)]) == []


# 저장 · 충돌 · 이름 가리기 -------------------------------------------------

def test_profile_saved_and_names_masked(db, tmp_path):
    folder = tmp_path / "f"
    folder.mkdir()
    make_form_docx(folder / "a.docx")
    read_folder(db, folder)

    view = profile_view(db)
    shown = {f["key"]: f["display"] for f in view["fields"]}
    assert shown["name"] == FAKE_NAME
    assert shown["phone"] == FAKE_PHONE
    assert view["conflicts"] == []

    text = " ".join(r[0] for r in db.execute("SELECT text_clean FROM chunks"))
    for secret in (FAKE_NAME, FAKE_NAME_EN, "洪吉同"):
        assert secret not in text
    assert "[이름]" in text


def test_name_learned_later_is_masked_in_older_files(db, tmp_path):
    folder = tmp_path / "f"
    folder.mkdir()
    import docx
    d = docx.Document()
    d.add_paragraph(f"자기소개: 저 {FAKE_NAME}는 장부를 맞춥니다.")
    d.save(folder / "essay.docx")
    read_folder(db, folder)
    assert FAKE_NAME in " ".join(r[0] for r in db.execute("SELECT text_clean FROM chunks"))

    make_form_docx(folder / "form.docx")
    read_folder(db, folder)
    assert FAKE_NAME not in " ".join(r[0] for r in db.execute("SELECT text_clean FROM chunks"))


def test_conflict_between_files_and_confirm(db, tmp_path):
    folder = tmp_path / "f"
    folder.mkdir()
    make_form_docx(folder / "old.docx", {"3.95 / 4.5": "3.80 / 4.5"})
    make_form_docx(folder / "new.docx")
    read_folder(db, folder)

    view = profile_view(db)
    gpa = next(c for c in view["conflicts"] if c["key"] == "gpa")
    assert {o["display"] for o in gpa["options"]} == {"3.80/4.5", "3.95/4.5"}
    assert {o["source"] for o in gpa["options"]} == {"old.docx", "new.docx"}

    chosen = next(o for o in gpa["options"] if o["display"] == "3.95/4.5")
    confirm(db, chosen["id"])
    view = profile_view(db)
    assert not any(c["key"] == "gpa" for c in view["conflicts"])
    gpa_field = next(f for f in view["fields"] if f["key"] == "gpa")
    assert gpa_field["display"] == "3.95/4.5" and gpa_field["confirmed"]

    # 다시 읽어도 고른 값은 유지
    read_folder(db, folder)
    assert next(f for f in profile_view(db)["fields"] if f["key"] == "gpa")["display"] == "3.95/4.5"


def test_removed_file_drops_its_fields(db, tmp_path):
    folder = tmp_path / "f"
    folder.mkdir()
    p = make_form_docx(folder / "a.docx")
    read_folder(db, folder)
    p.unlink()
    read_folder(db, folder)
    assert profile_view(db)["fields"] == []


def test_confirm_from_page(client, tmp_path):
    folder = tmp_path / "f"
    folder.mkdir()
    make_form_docx(folder / "old.docx", {"3.95 / 4.5": "3.80 / 4.5"})
    make_form_docx(folder / "new.docx")
    r = client.post("/materials/folder", data={"folder": str(folder)})
    assert "파일마다 달라요" in r.text and "3.80/4.5" in r.text

    db = client.app.state.db
    fid = db.execute("SELECT id FROM profile_fields WHERE key='gpa' AND value='3.95/4.5'").fetchone()[0]
    r = client.post(f"/profile-fields/{fid}/confirm")
    assert r.status_code == 200
    assert "파일마다 달라요" not in r.text
    assert "직접 고름" in r.text


def test_high_school_and_university_periods_from_resume_lines():
    """이력서에 흔한 「2015.03 ~ 2018.02 ○○고등학교 졸업」 줄에서 학교별 기간을 뽑는다."""
    paras = [(0, "학력사항"),
             (1, "2015.03 ~ 2018.02 가나여자고등학교 졸업"),
             (2, "다라대학교 경영학과 2018년 3월 - 2024년 8월 졸업")]
    f = {}
    for x in extract_fields(paras):
        f.setdefault(x.key, []).append(x.value)
    assert f["high_school"] == ["가나여자고등학교"]
    assert f["hs_admission"] == ["2015-03"] and f["hs_graduation"] == ["2018-02"]
    assert f["admission"] == ["2018-03"] and f["graduation"] == ["2024-08"]
