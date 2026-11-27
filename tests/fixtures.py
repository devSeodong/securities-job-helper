"""테스트용 가짜 지원 자료. 실제 개인정보는 쓰지 않는다."""

from __future__ import annotations

import zipfile
from pathlib import Path

FAKE_PHONE = "010-1234-5678"
FAKE_EMAIL = "tester@example.com"
FAKE_ADDRESS = "서울특별시 중구 세종대로 110, A동 1203호"
FAKE_RRN = "990101-1234567"

ESSAY = (
    "[장점] 흩어진 장부를 하나로 맞추는 일을 잘합니다. "
    "동아리 회비 장부 세 개를 엑셀 하나로 합쳐 월말 대조 시간을 줄였습니다."
)


def make_docx(path: Path) -> Path:
    import docx

    d = docx.Document()
    d.add_paragraph("입 사 지 원 서")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text = "휴대폰"
    t.cell(0, 1).text = FAKE_PHONE
    t.cell(1, 0).text = "E-mail"
    t.cell(1, 1).text = FAKE_EMAIL
    d.add_paragraph(f"현 주 소 {FAKE_ADDRESS}")
    d.add_paragraph("생년월일 1999년 01월 01일")
    d.add_paragraph(ESSAY)
    d.add_paragraph("개인정보 수집·이용에 대한 동의 ( V ) 동의함")
    d.save(path)
    return path


HWPX_SECTION = """<?xml version="1.0" encoding="UTF-8"?>
<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">
  <hp:p><hp:run><hp:t>자기소개서</hp:t></hp:run></hp:p>
  <hp:p><hp:run><hp:tbl><hp:tr>
    <hp:tc><hp:subList><hp:p><hp:run><hp:t>연락처</hp:t></hp:run></hp:p></hp:subList></hp:tc>
    <hp:tc><hp:subList><hp:p><hp:run><hp:t>{phone}</hp:t></hp:run></hp:p></hp:subList></hp:tc>
  </hp:tr></hp:tbl></hp:run></hp:p>
  <hp:p><hp:run><hp:t>{essay}</hp:t></hp:run></hp:p>
</hs:sec>
"""


def make_hwpx(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/section0.xml", HWPX_SECTION.format(phone=FAKE_PHONE, essay=ESSAY))
    return path


def make_pdf(path: Path, lines: list[str] | None = None) -> Path:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen import canvas

    pdfmetrics.registerFont(UnicodeCIDFont("HYSMyeongJo-Medium"))
    c = canvas.Canvas(str(path), pagesize=A4)
    c.setFont("HYSMyeongJo-Medium", 11)
    y = 800
    for line in lines or [f"휴대폰 {FAKE_PHONE}", f"주민번호 {FAKE_RRN}", "", ESSAY]:
        c.drawString(50, y, line)
        y -= 18
    c.save()
    return path


def make_blank_pdf(path: Path) -> Path:
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(str(path))
    c.rect(50, 50, 100, 100)  # 글자 없는 쪽 = 스캔본처럼 보임
    c.save()
    return path


FAKE_NAME = "홍길동"
FAKE_NAME_EN = "HONG GILDONG"

# 실제 지원서 PDF 에서 뽑힌 문단 모양을 흉내 낸 가짜 값
FORM_PARAS = [
    f"지원부문 테스트증권 IB 인턴 성 명 [한글] {FAKE_NAME} [한자] 洪吉同 [영문] {FAKE_NAME_EN} "
    f"생년월일 1999년 01월 01일 현 주 소 {FAKE_ADDRESS} 전화번호 휴 대 폰 {FAKE_PHONE} E-mail {FAKE_EMAIL}",
    "구분 입학년월 (편입년월) 졸업년월 학교 및 전공 소재지 본/분 주/야 평균 학점 "
    "고교 2015년 03월 2018년 02월 가나고등학교 서울 주간 "
    "대학교 2018년 03월 2025년 02월(졸업예정) 다라대학교 경영대학 경영학과 서울 본교 주간 3.95 / 4.5",
    "자격증명 발급기관 취득일 취득번호 투자자산운용사 금융투자협회 2024.05.01 24-000111 "
    "전산회계 1급 한국세무사회 2023.04.25 210000000 SQLD (SQL 개발자) 한국데이터산업진흥원 합격 발표 대기 -",
    "외국어명 회화 독해 작문 영어 상/중/하 시험종류 점수 취득일 취득번호 TOEIC 905점 2024.01.20 000-111",
    "병역사항 군필여부 군별 계급 병과 필 / 미필 / 면제 공군 병장 정보통신 입대년월 제대년월 제대구분 면제사유 "
    "2019년 03월 2020년 12월 만기 / 의가사",
    "취미 등산 특기 엑셀 자동화",
]


def make_form_docx(path: Path, overrides: dict[str, str] | None = None) -> Path:
    import docx

    d = docx.Document()
    for p in FORM_PARAS:
        for old, new in (overrides or {}).items():
            p = p.replace(old, new)
        d.add_paragraph(p)
    d.add_paragraph(ESSAY + f" 저 {FAKE_NAME}는 끝까지 맞춥니다.")
    d.save(path)
    return path
