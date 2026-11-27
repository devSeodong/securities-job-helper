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
