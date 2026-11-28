"""F-02 읽기 누락 0: 표가 든 문단, 줄바꿈 뒤 글, 표 안 표, 글상자, 머리말·꼬리말, 그룹 도형."""

import re
from pathlib import Path

import pytest

from app.services.ingest import extract as ex
from app.services.ingest.extract import Block, ExtractError, extract, fill_missing
from tests.fixtures import HIDDEN_WORDS, make_group_pptx, make_tricky_docx, make_tricky_hwpx

ASSETS = Path(__file__).parent / "assets"


def _joined(blocks) -> str:
    return re.sub(r"\s+", "", "\n".join(b.text for b in blocks))


def test_hwpx_keeps_text_around_tables_and_after_line_breaks(tmp_path):
    blocks = extract(make_tricky_hwpx(tmp_path / "a.hwpx"), "hwpx")
    text = _joined(blocks)
    for word in HIDDEN_WORDS["hwpx"]:
        assert word in text, word
    texts = [b.text for b in blocks]
    assert "[증권분석학회]\n[학회장] 반도체 리포트 작성" in texts
    assert "봉사시간 120시간은 표 아래 같은 문단에 적었어요." in texts
    # 표 안 표는 바깥 칸 글에 들어가고, 따로 한 번 더 나오지 않는다
    assert [b.text for b in blocks if b.is_table] == ["모의투자대회 | 공모전수상"]


def test_docx_reads_header_footer_textbox_nested_table_comment(tmp_path):
    blocks = extract(make_tricky_docx(tmp_path / "a.docx"), "docx")
    text = _joined(blocks)
    for word in HIDDEN_WORDS["docx"]:
        assert word in text, word
    texts = [b.text for b in blocks]
    assert "[머리말] 머리말경험 동아리 회장" in texts
    assert "[꼬리말] 꼬리말경험 봉사활동" in texts
    assert "[메모] 메모경험 발표 맡음" in texts
    assert "바깥칸 인턴십 | 안쪽표 공모전수상" in texts
    # 글상자는 한 번만 (호환용 Fallback 사본은 건너뛴다)
    assert sum("글상자경험" in t for t in texts) == 1


def test_pptx_reads_text_inside_group_shapes(tmp_path):
    texts = [b.text for b in extract(make_group_pptx(tmp_path / "a.pptx"), "etc")]
    assert "그룹도형경험 리서치 발표" in texts and "모의투자 수익률 12%" in texts


def test_hwp_binary_file_reads_table_cells():
    # kordoc 으로 가짜 내용을 HWP 5 로 저장한 파일
    texts = [b.text for b in extract(ASSETS / "kordoc_made.hwp", "hwp")]
    for want in ("증권분석학회에서 반도체 업종 리포트를 세 편 썼습니다.", "모의투자대회", "총무"):
        assert want in texts


def test_fill_missing_adds_only_unseen_text():
    blocks = [Block(page=None, text="모의투자대회 | 팀장")]
    fill_missing(blocks, ["모의투자대회", "  ", "[그림]", "회계 스터디 총무",
                          ("모의투자대회 | 팀장", ["모의투자대회", "팀장"]),
                          ("공모전 | 수상", ["공모전", "수상"])])
    assert [b.text for b in blocks] == ["모의투자대회 | 팀장", "회계 스터디 총무", "공모전 | 수상"]
    assert blocks[-1].is_table


def test_hwp_falls_back_to_syhwp_when_own_reader_fails(tmp_path, monkeypatch):
    # 배포용 문서처럼 우리 판독기가 본문을 못 찾아도 syhwp 가 읽은 글은 남긴다
    def fail(path):
        raise ExtractError("HWP 안에서 글자를 찾지 못했어요.")

    monkeypatch.setattr(ex, "_extract_hwp_records", fail)
    monkeypatch.setattr(ex, "syhwp_texts", lambda path: ["배포용 문서 속 경험", ("칸1 | 칸2", ["칸1", "칸2"])])
    texts = [b.text for b in ex.extract_hwp(tmp_path / "x.hwp")]
    assert texts == ["배포용 문서 속 경험", "칸1 | 칸2"]


def test_hwp_still_errors_when_nobody_can_read(tmp_path, monkeypatch):
    def fail(path):
        raise ExtractError("HWP 파일 형식이 아니에요.")

    monkeypatch.setattr(ex, "_extract_hwp_records", fail)
    monkeypatch.setattr(ex, "syhwp_texts", lambda path: None)
    with pytest.raises(ExtractError):
        ex.extract_hwp(tmp_path / "x.hwp")


def test_syhwp_adds_equation_script(tmp_path):
    section = """<?xml version="1.0" encoding="UTF-8"?>
<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">
  <hp:p><hp:run><hp:t>수익률 계산</hp:t></hp:run><hp:run><hp:equation><hp:script>r = {P_1 - P_0} over P_0</hp:script></hp:equation></hp:run></hp:p>
</hs:sec>"""
    import zipfile

    path = tmp_path / "eq.hwpx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/section0.xml", section)
    assert "P_1-P_0" in _joined(extract(path, "hwpx"))
