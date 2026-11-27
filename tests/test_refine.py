import pytest

from app.services.refine.clean import estimate_tokens, split_pdf_page
from app.services.refine.mask import mask_text


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("연락처 010-1234-5678", "연락처 [휴대폰]"),
        ("연락처 01012345678", "연락처 [휴대폰]"),
        ("회사 02-123-4567", "회사 [전화번호]"),
        ("메일 a.b+c@mail.example.co.kr 입니다", "메일 [이메일] 입니다"),
        ("주민 990101-2234567", "주민 [주민번호]"),
        ("생년월일 2001년 3월 4일", "생년월일 [생년월일]"),
        ("서울특별시 영등포구 여의대로 108, B동 302호 전화번호", "[주소] 전화번호"),
        ("경기도 성남시 분당구 판교역로 235", "[주소]"),
    ],
)
def test_mask(raw, expected):
    assert mask_text(raw)[0] == expected


def test_mask_keeps_ordinary_numbers():
    text = "총기 약 120정, PSR 1.5배, 2026.11.12 취득, 학점 3.8 / 4.5"
    assert mask_text(text) == (text, False)


def test_pdf_line_join_respects_trailing_space():
    page = "회계 공부를 \n시작했습니다. 구조를 읽\n어내는 재미"
    assert split_pdf_page(page) == ["회계 공부를 시작했습니다. 구조를 읽어내는 재미"]


def test_pdf_split_on_headings_and_vertical_labels():
    # 실제 PDF 처럼 세로 제목 글자 사이에 공백 줄이 끼어 있다
    page = "[장점] 첫 문단\n이어짐\n[단점] 둘째 문단 \n \n학 \n \n력 \n \n사 \n \n항 \n고교 2018년"
    assert split_pdf_page(page) == ["[장점] 첫 문단이어짐", "[단점] 둘째 문단", "학력사항", "고교 2018년"]


def test_estimate_tokens_korean():
    assert 6 <= estimate_tokens("회계를 익히며 방향을 찾았습니다") <= 14
