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


# 읽기 누락이 잘 생기는 모양을 모은 가짜 문서 (공개 HWPX 샘플에서 실제로 놓쳤던 모양을 흉내 냄)
HIDDEN_WORDS = {
    "hwpx": ["증권분석학회", "학회장", "모의투자대회", "공모전수상", "봉사시간", "인턴십소감"],
    "docx": ["증권분석학회", "머리말경험", "꼬리말경험", "공모전수상", "글상자경험", "메모경험", "콘텐츠컨트롤경험"],
    "pptx": ["그룹도형경험", "모의투자"],
}

TRICKY_HWPX_SECTION = """<?xml version="1.0" encoding="UTF-8"?>
<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">
  <hp:p><hp:run><hp:t>[증권분석학회]<hp:lineBreak/>[학회장] 반도체 리포트 작성</hp:t></hp:run></hp:p>
  <hp:p><hp:run><hp:tbl><hp:tr>
    <hp:tc><hp:subList><hp:p><hp:run><hp:t>모의투자대회</hp:t></hp:run></hp:p></hp:subList></hp:tc>
    <hp:tc><hp:subList><hp:p><hp:run><hp:tbl><hp:tr>
      <hp:tc><hp:subList><hp:p><hp:run><hp:t>공모전수상</hp:t></hp:run></hp:p></hp:subList></hp:tc>
    </hp:tr></hp:tbl></hp:run></hp:p></hp:subList></hp:tc>
  </hp:tr></hp:tbl><hp:t>봉사시간 120시간은 표 아래 같은 문단에 적었어요.</hp:t></hp:run></hp:p>
  <hp:p><hp:run><hp:t>인턴십소감<hp:tab/>배운 점</hp:t></hp:run></hp:p>
</hs:sec>
"""


def make_tricky_hwpx(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/section0.xml", TRICKY_HWPX_SECTION)
    return path


_TEXTBOX_RUN = (
    '<w:r xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
    'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
    'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
    '<mc:AlternateContent><mc:Choice Requires="wps"><w:drawing><wp:inline><wp:extent cx="100" cy="100"/>'
    '<wp:docPr id="1" name="box"/><a:graphic><a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
    '<wps:wsp><wps:txbx><w:txbxContent><w:p><w:r><w:t>글상자경험 투자대회 본선</w:t></w:r></w:p></w:txbxContent></wps:txbx>'
    '<wps:bodyPr/></wps:wsp></a:graphicData></a:graphic></wp:inline></w:drawing></mc:Choice>'
    '<mc:Fallback><w:pict><w:txbxContent><w:p><w:r><w:t>글상자경험 투자대회 본선</w:t></w:r></w:p></w:txbxContent></w:pict></mc:Fallback>'
    '</mc:AlternateContent></w:r>'
)

_SDT_BLOCK = (
    '<w:sdt xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:sdtContent>'
    '<w:p><w:r><w:t>콘텐츠컨트롤경험 자격증 취득</w:t></w:r></w:p></w:sdtContent></w:sdt>'
)


def make_tricky_docx(path: Path) -> Path:
    import docx
    from docx.oxml import parse_xml

    d = docx.Document()
    d.sections[0].header.paragraphs[0].text = "머리말경험 동아리 회장"
    d.sections[0].footer.paragraphs[0].text = "꼬리말경험 봉사활동"
    p = d.add_paragraph("증권분석학회 리서치 팀원")
    d.add_comment(p.runs[0], text="메모경험 발표 맡음", author="나")
    t = d.add_table(rows=1, cols=2)
    t.cell(0, 0).text = "바깥칸 인턴십"
    t.cell(0, 1).add_table(rows=1, cols=1).cell(0, 0).text = "안쪽표 공모전수상"
    box = d.add_paragraph("글상자 앞")
    box._p.append(parse_xml(_TEXTBOX_RUN))
    d.element.body.insert(len(d.element.body) - 1, parse_xml(_SDT_BLOCK))
    d.save(path)
    return path


def make_group_pptx(path: Path) -> Path:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    group = slide.shapes.add_group_shape()
    group.shapes.add_textbox(Inches(1), Inches(1), Inches(3), Inches(1)).text_frame.text = "그룹도형경험 리서치 발표"
    slide.shapes.add_textbox(Inches(1), Inches(3), Inches(3), Inches(1)).text_frame.text = "모의투자 수익률 12%"
    prs.save(path)
    return path
