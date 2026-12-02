"""F-14 양식 채우기. 가짜 양식·가짜 개인정보만 쓴다."""

import json
import zipfile

import docx
import pytest

from app.services.forms import doc, mapping, store
from app.services.forms.doc import FormError
from app.services.llm.providers import Reply
from app.services.postings import essays
from tests.fixtures import FAKE_EMAIL, FAKE_NAME, FAKE_PHONE
from tests.test_panel_review import _setup

ESSAY_Q = "1. 숫자로 성과를 낸 경험을 적어 주세요. (20자 이내)"


def make_docx_form(path):
    d = docx.Document()
    d.add_paragraph("입사지원서")
    t = d.add_table(rows=3, cols=4)
    for (r, c), v in {(0, 0): "성 명*", (0, 2): "생년월일", (1, 0): "휴대폰", (1, 2): "E-mail", (2, 0): "희망 근무지"}.items():
        t.cell(r, c).text = v
    t2 = d.add_table(rows=3, cols=3)
    for c, v in enumerate(["자격증명", "발급기관", "취득일"]):
        t2.cell(0, c).text = v
    t3 = d.add_table(rows=2, cols=3)
    for c, v in enumerate(["외국어 시험명", "점수", "취득일"]):
        t3.cell(0, c).text = v
    t4 = d.add_table(rows=2, cols=1)
    t4.cell(0, 0).text = ESSAY_Q
    d.save(path)
    return path


HWPX = """<?xml version="1.0" encoding="UTF-8"?>
<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">
  <hp:p><hp:run><hp:tbl><hp:tr>
    <hp:tc><hp:subList><hp:p><hp:run charPrIDRef="3"><hp:t>성명</hp:t></hp:run></hp:p></hp:subList></hp:tc>
    <hp:tc><hp:subList><hp:p paraPrIDRef="2"><hp:run charPrIDRef="5"/><hp:linesegarray><hp:lineseg/></hp:linesegarray></hp:p></hp:subList></hp:tc>
  </hp:tr><hp:tr>
    <hp:tc><hp:subList><hp:p><hp:run><hp:t>이메일</hp:t></hp:run></hp:p></hp:subList></hp:tc>
    <hp:tc><hp:subList><hp:p><hp:run><hp:t></hp:t></hp:run></hp:p></hp:subList></hp:tc>
  </hp:tr></hp:tbl></hp:run></hp:p>
</hs:sec>
"""


def make_hwpx_form(path):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/section0.xml", HWPX)
    return path


class MapLLM:
    name, model = "fake", "fake-1"

    def __init__(self):
        self.prompts = []

    def available(self):
        return True, None

    def run(self, prompt):
        self.prompts.append(prompt)
        n = next(int(ln.split(":")[0]) for ln in prompt.splitlines() if ln.endswith(": 희망 근무지"))
        return Reply(text=json.dumps({"map": {str(n): "address", "99": "name"}}))


@pytest.fixture
def seeded(db):
    pid, qid = _setup(db)
    db.execute("UPDATE essay_questions SET text = ? WHERE id = ?", (ESSAY_Q[3:], qid))
    rows = [("name", FAKE_NAME), ("phone", "01012345678"), ("email", FAKE_EMAIL), ("birth", "1999-01-01"),
            ("address", "서울 어딘가"),
            ("cert", json.dumps({"name": "투자자산운용사", "issuer": "금융투자협회", "date": "2024.05.01"}, ensure_ascii=False)),
            ("lang", json.dumps({"test": "TOEIC", "score": "905", "date": "2024.01.20"}))]
    db.executemany("INSERT INTO profile_fields(key, value) VALUES (?, ?)", rows)
    db.commit()
    essays.save(db, pid, qid, "비교기업을 다시 골라 PER 편차를 줄였습니다.", [1])   # 20자 넘음
    return pid, qid


def test_read_and_write_docx(tmp_path):
    p = make_docx_form(tmp_path / "f.docx")
    fs = doc.read_fields(p)
    labels = [f.label for f in fs]
    assert labels[:5] == ["성 명", "생년월일", "휴대폰", "E-mail", "희망 근무지"] and fs[0].required
    assert "자격증명 2" in labels and "점수 1" in labels
    essay = fs[-1]
    assert essay.kind == "essay" and essay.limit == 20
    out = tmp_path / "out.docx"
    doc.write_copy(p, {fs[0].id: "홍길동", essay.id: "첫 줄\n둘째 줄"}, out)
    d = docx.Document(out)
    assert d.tables[0].cell(0, 1).text == "홍길동"
    assert [x.text for x in d.tables[3].cell(1, 0).paragraphs] == ["첫 줄", "둘째 줄"]
    assert docx.Document(p).tables[0].cell(0, 1).text == ""      # 원본은 그대로


def test_hwpx_write_keeps_styles(tmp_path):
    p = make_hwpx_form(tmp_path / "f.hwpx")
    fs = doc.read_fields(p)
    assert [f.label for f in fs] == ["성명", "이메일"]
    out = tmp_path / "out.hwpx"
    doc.write_copy(p, {fs[0].id: "홍길동", fs[1].id: FAKE_EMAIL}, out)
    with zipfile.ZipFile(out) as z:
        assert z.infolist()[0].filename == "mimetype" and z.infolist()[0].compress_type == zipfile.ZIP_STORED
        xml = z.read("Contents/section0.xml").decode()
    assert 'charPrIDRef="5"><hp:t>홍길동</hp:t>' in xml and "linesegarray" not in xml.split("홍길동")[0][-200:]
    assert doc.cell_texts(out)[fs[1].id] == FAKE_EMAIL


def test_hwp_and_junk_rejected(tmp_path):
    assert doc.detect_format(tmp_path / "a.hwp") == "hwp"      # 올릴 때 HWPX 로 바꾼다(test_hwp_forms)
    with pytest.raises(FormError, match="HWPX"):
        doc.read_fields(tmp_path / "a.hwp")
    bad = tmp_path / "bad.docx"
    bad.write_bytes(b"not a zip")
    with pytest.raises(FormError):
        doc.read_fields(bad)


def test_map_fill_and_checks(db, seeded, paths, tmp_path):
    pid, qid = seeded
    llm = MapLLM()
    data = make_docx_form(tmp_path / "양식.docx").read_bytes()
    fid = store.add_form(db, paths.data_dir, pid, "양식.docx", data, llm)
    assert store.add_form(db, paths.data_dir, pid, "양식.docx", data, llm) == fid      # 같은 파일은 한 번
    # AI 에는 칸 이름표만 간다(값은 안 감). 규칙으로 맞춘 칸도 안 간다
    assert len(llm.prompts) == 1
    sent = llm.prompts[0]
    assert "희망 근무지" in sent and FAKE_NAME not in sent and "01012345678" not in sent and "1: 휴대폰" not in sent and "\n2: " not in sent

    v = store.view(db, fid)
    by = {r["label"]: r for r in v["rows"]}
    assert by["성 명"]["value"] == FAKE_NAME and by["휴대폰"]["value"] == FAKE_PHONE
    assert by["희망 근무지"]["key"] == "address"
    assert by["자격증명 1"]["value"] == "투자자산운용사" and by["발급기관 1"]["value"] == "금융투자협회"
    assert by["외국어 시험명 1"]["value"] == "TOEIC" and by["점수 1"]["value"] == "905"
    assert by["자격증명 2"]["state"] == "none" and "1개" in by["자격증명 2"]["note"]   # 장부에 자격증이 1개뿐이면 비워 둔다
    essay = next(r for r in v["rows"] if r["kind"] == "essay")
    assert essay["key"] == f"essay.{qid}" and essay["state"] == "over"
    assert {g["name"] for g in v["groups"]} >= {"기본 정보·학력", "자격·어학", "자소서 2번"}

    store.set_field(db, fid, by["자격증명 2"]["id"], key="", manual="SQLD")
    r = store.fill(db, paths.outputs_dir, fid)
    assert r["path"].exists() and r["path"].parent.name == "지원서"
    assert r["check"]["over"] and not r["check"]["cut"] and "자격증명 2" not in r["check"]["empty"]
    d = docx.Document(r["path"])
    assert d.tables[1].cell(2, 0).text == "SQLD" and d.tables[0].cell(1, 1).text == FAKE_PHONE


def test_form_pages(client, tmp_path):
    db = client.app.state.db
    pid, qid = _setup(db)
    db.execute("INSERT INTO profile_fields(key, value) VALUES ('name', ?)", (FAKE_NAME,))
    db.commit()
    client.app.state.llm_provider = MapLLM()
    res = client.post(f"/postings/{pid}/forms", files={"file": ("양식.hwpx", make_hwpx_form(tmp_path / "f.hwpx").read_bytes())},
                      follow_redirects=False)
    assert res.status_code == 303
    fid = int(res.headers["location"].rsplit("/", 1)[1])
    page = client.get(f"/forms/{fid}").text
    assert "지원서를 채우고 있어요" in page and "내 자료에 없는 칸이라 멈췄어요" in page and "직접 입력" in page
    assert "양식.hwpx" in client.get(f"/postings/{pid}").text
    fields = store.view(db, fid)["rows"]
    client.post(f"/forms/{fid}/fields", data={"field_id": fields[1]["id"], "key": "", "value": FAKE_EMAIL})
    client.post(f"/forms/{fid}/fill")
    assert "지원서 칸을 다 채웠어요" in client.get(f"/forms/{fid}").text
    dl = client.get(f"/forms/{fid}/download")
    assert dl.status_code == 200 and dl.content[:2] == b"PK"
    res = client.post(f"/postings/{pid}/forms", files={"file": ("a.hwp", b"x")}, follow_redirects=False)
    assert res.headers["location"].endswith("#forms")


def _png(w=30, h=40):
    import struct
    import zlib

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    raw = b"".join(b"\x00" + b"\xff\xff\xff" * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def make_photo_form(path):
    d = docx.Document()
    t = d.add_table(rows=2, cols=3)
    for (r, c), v in {(0, 0): "사진\n(3x4)", (0, 1): "성명", (1, 1): "서명", (1, 0): ""}.items():
        t.cell(r, c).text = v
    t2 = d.add_table(rows=2, cols=3)
    for c, v in enumerate(["자격증명", "취득번호", "취득일"]):
        t2.cell(0, c).text = v
    d.add_paragraph("위 내용은 사실과 다름없음을 확인합니다.")
    t3 = d.add_table(rows=1, cols=1)
    t3.cell(0, 0).text = "지원자 (인)"
    d.save(path)
    return path


def test_photo_sign_cert_no(db, seeded, paths, tmp_path):
    pid, _ = seeded
    db.execute("UPDATE profile_fields SET value = ? WHERE key = 'cert'",
               (json.dumps({"name": "투자자산운용사", "no": "24-123456", "date": "2024.05.01"}, ensure_ascii=False),))
    db.commit()
    fs = doc.read_fields(make_photo_form(tmp_path / "p.docx"))
    kinds = {f.label: f.kind for f in fs}
    assert kinds["증명사진"] == "photo" and kinds["서명"] == "sign"
    fid = store.add_form(db, paths.data_dir, pid, "p.docx", (tmp_path / "p.docx").read_bytes(), MapLLM())
    v = store.view(db, fid)
    by = {r["label"]: r for r in v["rows"]}
    assert by["증명사진"]["state"] == "stop" and "설정에서" in by["증명사진"]["note"]
    assert by["취득번호 1"]["value"] == "24-123456"

    store.save_image(db, paths.data_dir, "photo", "me.png", _png())
    store.save_image(db, paths.data_dir, "sign", "s.png", _png(60, 20))
    with pytest.raises(FormError):
        store.save_image(db, paths.data_dir, "photo", "me.gif", b"x")
    v = store.view(db, fid)
    assert all(r["state"] == "filled" for r in v["rows"] if r["kind"] in ("photo", "sign"))
    assert any(g["name"] == "사진·서명" for g in v["groups"])
    r = store.fill(db, paths.outputs_dir, fid)
    with zipfile.ZipFile(r["path"]) as z:
        media = [n for n in z.namelist() if n.startswith("word/media/")]
    assert len(media) >= 2
    d = docx.Document(r["path"])
    assert "사진" not in d.tables[0].cell(0, 0).text
    assert "증명사진" not in r["check"]["empty"]


def test_image_settings_routes(client):
    assert client.post("/settings/images/photo", files={"file": ("a.png", _png())}, follow_redirects=False).status_code == 303
    assert client.get("/settings/images/photo").content[:4] == b"\x89PNG"
    assert "증명사진·서명" in client.get("/settings").text
    client.post("/settings/images/photo/delete")
    assert client.get("/settings/images/photo").status_code == 404


def test_high_school_section_maps_to_high_school_values(db):
    """「고등학교」 묶음 아래의 학교명·입학일·졸업일은 대학교가 아니라 고등학교 값으로."""
    fs = [doc.FormField(id="a", label="학교명", header="고등학교", kind="text"), doc.FormField(id="b", label="입학일", header="고등학교", kind="text"),
          doc.FormField(id="c", label="졸업일", header="고등학교", kind="text"), doc.FormField(id="d", label="입학일", header="대학교", kind="text"),
          doc.FormField(id="e", label="입학일", header="대학원 > 재학기간", kind="text")]
    m = mapping.rule_map(db, 0, fs)
    assert m == {"a": "high_school", "b": "hs_admission", "c": "hs_graduation", "d": "admission"}


def _grid_form(path):
    """표 앞 제목·격자 학력 표·한 칸 기간·왼쪽 합친 제목·표 안 제목 줄이 섞인 흔한 양식."""
    d = docx.Document()
    d.add_paragraph("입 사 지 원 서")

    def table(rows):
        t = d.add_table(rows=len(rows), cols=max(len(r) for r in rows))
        for i, r in enumerate(rows):
            for j, v in enumerate(r):
                t.cell(i, j).text = v
        d.add_paragraph("")
        return t
    d.add_paragraph("2. 학력사항")
    table([["구분", "학교명", "전공", "입학년월", "졸업년월", "학점"], ["고등학교", "", "", "", "", ""],
           ["대학교", "", "", "", "", ""], ["대학원", "", "", "", "", ""]])
    d.add_paragraph("3. 경력사항")
    table([["회사명", "근무기간", "직위", "담당업무"], ["", "", "", ""], ["", "", "", ""]])
    d.add_paragraph("8. 대외활동")
    table([["활동명", "기관", "기간"], ["", "", ""]])
    # 왼쪽 첫 칸이 세로로 합쳐진 제목(「병역」), 그 안에 가로 칸
    t = table([["병역", "군별", "", "계급", ""], ["", "복무기간", "", "면제사유", ""]])
    t.cell(0, 0).merge(t.cell(1, 0))
    # 표 안 한 칸짜리 제목 줄
    t2 = d.add_table(rows=2, cols=1)
    t2.cell(0, 0).text = "교육이수"
    inner = t2.cell(1, 0).add_table(rows=1, cols=1)
    t3 = d.add_table(rows=3, cols=3)
    for c, v in enumerate(["교육명", "교육기관", "기간"]):
        t3.cell(1, c).text = v
    t3.cell(0, 0).merge(t3.cell(0, 2)).text = "교육이수"
    d.save(path)
    return path


def test_grid_form_reads_ledger_rows(db, tmp_path, paths):
    pid, _ = _setup(db)

    def R(sec, data):
        db.execute("INSERT INTO resume_items(section, data_json, source) VALUES (?, ?, 'ai')", (sec, json.dumps(data, ensure_ascii=False)))
    R("고등학교", {"학교명": "가나고등학교", "입학일": "2015-03", "졸업일": "2018-02"})
    R("대학교", {"학교명": "다라대학교", "전공": "경영학과", "평점": "3.8", "만점": "4.5", "입학일": "2018-03", "졸업일": "2024-02"})
    R("직장경력", {"회사명": "가나테크", "입사일": "2024-03", "퇴사일": "2025-02", "직급": "사원", "담당업무": "백엔드 개발"})
    R("대외활동", {"활동명": "금융 동아리", "주최기관": "다라대학교", "시작일": "2021-03", "종료일": "2022-02"})
    R("교육이수", {"과정명": "빅데이터 분석", "교육기관": "가나아카데미", "시작일": "2022-09", "종료일": "2023-02"})
    R("병역사항", {"병역구분": "군필", "군별": "육군", "계급": "병장", "복무 시작일": "2019-01", "복무 종료일": "2020-08"})
    db.commit()
    data = _grid_form(tmp_path / "양식.docx").read_bytes()

    class NoAI(MapLLM):
        def run(self, prompt):
            from app.services.llm.providers import LLMError
            raise LLMError("x")
    fid = store.add_form(db, paths.data_dir, pid, "양식.docx", data, NoAI())
    v = store.view(db, fid)
    by = {r["label"]: r for r in v["rows"]}
    assert by["고등학교 학교명"]["value"] == "가나고등학교" and by["대학교 학교명"]["value"] == "다라대학교"
    assert by["대학교 전공"]["value"] == "경영학과" and by["대학교 학점"]["value"] == "3.8 / 4.5"
    assert not by["고등학교 전공"]["value"] and not by["고등학교 학점"]["value"]       # 대학교 값이 고등학교 칸에 안 간다
    assert by["대학원 학교명"]["state"] == "none"                                         # 장부에 없는 줄은 묻지 않는다
    assert by["회사명 1"]["value"] == "가나테크" and by["근무기간 1"]["value"] == "2024-03 ~ 2025-02"
    assert by["회사명 2"]["state"] == "none"
    act = {r["label"]: r for r in v["rows"] if "대외활동" in r["section"]}
    assert act["기관 1"]["value"] == "다라대학교" and act["기간 1"]["value"] == "2021-03 ~ 2022-02"   # 자격증 발급기관이 아니라 대외활동 기관
    assert by["군별"]["value"] == "육군" and by["복무기간"]["value"] == "2019-01 ~ 2020-08"
    edu = {r["label"]: r for r in v["rows"] if "교육이수" in r["section"]}
    assert edu["교육명 1"]["value"] == "빅데이터 분석" and edu["기간 1"]["value"] == "2022-09 ~ 2023-02"
    assert [g["name"] for g in v["groups"]][:2] == ["학력사항", "경력사항"]
