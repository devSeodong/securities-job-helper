"""F-14 DOCX·HWPX 양식의 표를 읽고, 빈 칸에 글을 넣은 복사본을 만든다.

두 형식 모두 zip 안의 XML 이라 같은 방식으로 다룬다.
- DOCX: word/document.xml 의 w:tbl / w:tr / w:tc
- HWPX: Contents/section*.xml 의 hp:tbl / hp:tr / hp:tc

칸 찾기(사이트·회사별 맞춤 없이):
- 가로: 「이름표 칸 → 빈 칸」 이면 그 빈 칸이 입력칸 (성명 | ____ )
- 세로: 이름표만 있는 줄 다음에 빈 줄이 이어지면 열마다 입력칸 (자격증명 | 발급기관 | 취득일 / 빈 줄 ×3)
- 자소서: 질문처럼 보이는 칸 다음 줄이 비어 있으면 그 칸이 답 칸 (글자 수 제한도 읽는다)
원본은 건드리지 않고, 쓴 결과는 항상 새 파일이다.
"""

from __future__ import annotations

import copy
import re
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path

from lxml import etree

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
HP = "http://www.hancom.co.kr/hwpml/2011/paragraph"
SECTION_RE = re.compile(r"Contents/section(\d+)\.xml$")
LIMIT_RE = re.compile(r"(\d[\d,]*)\s*자")
QUESTION_RE = re.compile(r"(\?|？|하시오|하십시오|주십시오|주세요|기술|서술|작성|쓰시오|이내)")
MAX_LABEL = 25
PHOTO_RE = re.compile(r"^[\(\[]?\s*(증명\s*)?사\s*진\s*(부착|첨부|붙이는\s*곳)?\s*[\)\]]?(\s*\(?\s*\d\s*[x×*]\s*\d.*)?$")
SIGN_RE = re.compile(r"\(\s*(인|서명|signature)\s*\)|^서\s*명$|^날\s*인$", re.I)


DOC_TITLE_RE = re.compile(r"지\s*원\s*서|이\s*력\s*서|입\s*사\s*원\s*서|신\s*청\s*서")   # 문서 제목은 표 제목으로 안 씀


class FormError(Exception):
    """화면에 그대로 보여 줄 해요체 문장."""


@dataclass
class FormField:
    id: str            # 파트:표:줄:칸
    label: str         # 화면에 보일 이름표 (반복 줄은 「자격증명 2」)
    kind: str          # text | essay | photo(증명사진 자리) | sign(서명·(인) 자리)
    required: bool = False
    limit: int | None = None
    header: str = ""   # 세로 표의 머리글 줄 전체(자격증 표인지 어학 표인지 가를 때 씀)
    row_no: int = 0    # 세로 표에서 몇 번째 빈 줄인지(1부터)
    section: str = ""  # 표 앞 제목(「2. 학력사항」)과 줄 이름표(「고등학교」)를 「 > 」로 이은 것. 이력서 묶음을 가를 때 씀

    def to_dict(self) -> dict:
        return asdict(self)


def detect_format(path: Path) -> str:
    ext = path.suffix.lower().lstrip(".")
    if ext in ("docx", "hwpx"):
        return ext
    if ext == "hwp":
        return "hwp"   # 올릴 때 HWPX 로 바꿔서 다룬다(forms/hwp.py)
    raise FormError("DOCX나 HWPX 양식 파일을 올려 주세요.")


class _Doc:
    """zip 안의 XML 파트들과 표 칸 다루기."""

    def __init__(self, path: Path):
        self.path = path
        self.fmt = detect_format(path)
        if self.fmt == "hwp":
            raise FormError("HWP 양식은 HWPX 로 바꾼 뒤에 읽어요. 한글에서 HWPX 로 저장해서 올려 주세요.")
        try:
            self.zf = zipfile.ZipFile(path)
        except zipfile.BadZipFile as e:
            raise FormError("양식 파일이 손상됐어요. 다시 저장해서 올려 주세요.") from e
        if self.fmt == "docx":
            names = ["word/document.xml"] if "word/document.xml" in self.zf.namelist() else []
            self.ns = W
        else:
            found = [(SECTION_RE.match(n), n) for n in self.zf.namelist()]
            names = [n for _, n in sorted((int(m.group(1)), n) for m, n in found if m)]
            self.ns = HP
        if not names:
            raise FormError("양식 안에 본문이 없어요.")
        self.parts = {n: etree.fromstring(self.zf.read(n)) for n in names}

    def q(self, tag: str) -> str:
        return f"{{{self.ns}}}{tag}"

    def tables(self):
        for part, root in self.parts.items():
            for ti, tbl in enumerate(root.iter(self.q("tbl"))):
                rows = []
                for tr in tbl.findall(self.q("tr")):
                    rows.append([tc for tc in tr.findall(self.q("tc"))])
                yield part, ti, rows

    def headings(self) -> dict[tuple[str, int], str]:
        """표마다 바로 앞의 짧은 글 줄(표 밖 문단) = 그 표의 제목(「2. 학력사항」)."""
        out = {}
        p_tag, tbl_tag, t_tag = self.q("p"), self.q("tbl"), self.q("t")
        for part, root in self.parts.items():
            last, ti = "", 0
            for el in root.iter(p_tag, tbl_tag):
                if el.tag == tbl_tag:
                    if not any(a.tag == tbl_tag for a in el.iterancestors()):
                        out[(part, ti)] = last
                        last = ""          # 제목은 바로 뒤 표 하나에만
                    else:
                        out[(part, ti)] = ""   # 표 안 표는 바깥 표 제목을 따로 안 씀
                    ti += 1
                    continue
                if any(a.tag == tbl_tag for a in el.iterancestors()):
                    continue
                # HWPX 는 표가 문단 안에 들어 있어 그 문단의 글에서 표 글은 뺀다
                txt = "".join(t.text or "" for t in el.iter(t_tag) if _outside(t, el, tbl_tag))
                txt = re.sub(r"\s+", " ", txt).strip()
                if txt and len(txt) <= 30 and not DOC_TITLE_RE.search(txt):
                    last = txt
        return out

    def text(self, tc) -> str:
        if self.fmt == "docx":
            return "".join(t.text or "" for t in tc.iter(self.q("t"))).strip()
        return "".join(t.text or "" for t in tc.iter(self.q("t"))).strip()

    def merged_away(self, tc) -> bool:
        """위 칸과 합쳐져 보이지 않는 칸(DOCX vMerge 이어짐)."""
        if self.fmt != "docx":
            return False
        vm = tc.find(f"{self.q('tcPr')}/{self.q('vMerge')}")
        return vm is not None and vm.get(self.q("val")) in (None, "continue")

    def cell(self, fid: str):
        part, ti, ri, ci = fid.rsplit(":", 3)
        for p, t, rows in self.tables():
            if p == part and t == int(ti):
                return rows[int(ri)][int(ci)]
        raise KeyError(fid)

    def set_text(self, tc, value: str) -> None:
        lines = value.split("\n") or [""]
        if self.fmt == "docx":
            paras = tc.findall(self.q("p"))
            first = paras[0] if paras else etree.SubElement(tc, self.q("p"))
            container = tc
        else:
            sub = tc.find(self.q("subList"))
            if sub is None:
                sub = etree.SubElement(tc, self.q("subList"))
            paras = sub.findall(self.q("p"))
            first = paras[0] if paras else etree.SubElement(sub, self.q("p"))
            container = sub
        for p in paras[1:]:
            container.remove(p)
        template = copy.deepcopy(first)
        self._fill_para(first, lines[0])
        anchor = first
        for ln in lines[1:]:
            p = copy.deepcopy(template)
            self._fill_para(p, ln)
            anchor.addnext(p)
            anchor = p

    def _fill_para(self, p, text: str) -> None:
        runs = p.findall(self.q("run" if self.fmt == "hwpx" else "r"))
        if self.fmt == "hwpx":
            for seg in p.findall(self.q("linesegarray")):
                p.remove(seg)                # 줄 배치 캐시는 지워야 한글이 다시 계산한다
            run = runs[0] if runs else etree.SubElement(p, self.q("run"), {"charPrIDRef": "0"})
        else:
            run = runs[0] if runs else etree.SubElement(p, self.q("r"))
        for r in runs[1:]:
            p.remove(r)
        for t in run.findall(self.q("t")):
            run.remove(t)
        t = etree.SubElement(run, self.q("t"))
        t.text = text
        if self.fmt == "docx":
            t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")

    def save(self, out: Path) -> None:
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(out.suffix + ".tmp")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for info in self.zf.infolist():
                if info.filename in self.parts:
                    data = etree.tostring(self.parts[info.filename], xml_declaration=True, encoding="UTF-8", standalone=True)
                else:
                    data = self.zf.read(info.filename)
                # HWPX 의 mimetype 은 압축하지 않고 맨 앞에 둔다
                z.writestr(info, data, compress_type=zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED)
        tmp.replace(out)


def _outside(t, el, tbl_tag) -> bool:
    """글 조각 t 가 문단 el 안의 표에 든 글이 아니면 True."""
    for a in t.iterancestors():
        if a is el:
            return True
        if a.tag == tbl_tag:
            return False
    return True


def _clean_label(s: str) -> tuple[str, bool]:
    required = "*" in s or "필수" in s
    s = re.sub(r"[\*※]|\(필수\)", "", s)
    s = re.sub(r"\s+", " ", s).strip(" :：")
    return s, required


def _is_label(s: str) -> bool:
    return bool(s) and len(s) <= MAX_LABEL and not QUESTION_RE.search(s)


def _is_question(s: str) -> bool:
    return len(s) >= 12 and bool(QUESTION_RE.search(s) or LIMIT_RE.search(s))


def _join(*parts: str) -> str:
    return " > ".join(p for p in parts if p)


def read_fields(path: Path) -> list[FormField]:
    d = _Doc(path)
    fields: list[FormField] = []
    taken: set[str] = set()
    heads = d.headings()

    def add(f: FormField):
        if f.id not in taken:
            taken.add(f.id)
            fields.append(f)

    for part, ti, rows in d.tables():
        texts = [[d.text(tc) for tc in row] for row in rows]
        hidden = [[d.merged_away(tc) for tc in row] for row in rows]
        title = heads.get((part, ti), "")      # 표 앞 제목
        inner = ""                               # 표 안 제목 줄(「학력사항」 한 칸짜리 줄)
        side = ""                                # 왼쪽 세로로 합친 칸의 제목(「학 력」 | 구분 | 학교명 …)
        for ri, row in enumerate(texts):
            # 표 안 제목 줄: 글이 한 칸뿐인 짧은 줄이고 다음 줄에 글이 있으면 그 아래 칸들의 제목
            filled = [x for x in row if x]
            if (len(row) == 1 and len(filled) == 1 and _is_label(filled[0])
                    and ri + 1 < len(texts) and any(texts[ri + 1])):
                inner = _clean_label(filled[0])[0]
                continue
            # 왼쪽 첫 칸이 여러 줄에 걸쳐 합쳐진 제목이면 그 칸은 빼고 본다
            off = 0
            if len(row) >= 3 and ri + 1 < len(rows) and len(rows[ri + 1]) == len(row) and hidden[ri + 1][0] and row[0] and _is_label(row[0]):
                side = _clean_label(row[0])[0]
            if hidden[ri][0] and side:
                off = 1
            elif row and row[0] == side and side:
                off = 1
            else:
                side = ""
            section = _join(title, inner, side)
            cells = row[off:]
            hid = hidden[ri][off:]
            nxt_cells = texts[ri + 1][off:] if ri + 1 < len(texts) else None

            def fid(r, c):
                return f"{part}:{ti}:{r}:{c + off}"

            # 사진·서명: 「사진」 칸 자체가 붙일 자리, 「(인)」「(서명)」이 든 칸은 그 뒤에 서명 이미지
            for ci, x in enumerate(cells):
                if PHOTO_RE.match(x.replace("\n", " ")):
                    nxt = cells[ci + 1] if ci + 1 < len(cells) else None
                    target = ci + 1 if nxt == "" and not hid[ci + 1] else ci
                    add(FormField(fid(ri, target), "증명사진", "photo"))
                elif SIGN_RE.search(x):
                    nxt = cells[ci + 1] if ci + 1 < len(cells) else None
                    target = ci + 1 if nxt == "" and not hid[ci + 1] and not re.search(r"\(", x) else ci
                    add(FormField(fid(ri, target), "서명", "sign"))
            # 자소서: 질문 칸 + 다음 줄 빈 칸
            if any(_is_question(x) for x in cells) and nxt_cells is not None:
                qtext = next(x for x in cells if _is_question(x))
                ci = next((c for c, x in enumerate(nxt_cells) if not x and not hidden[ri + 1][c + off]), None)
                if ci is not None and all(not x for x in nxt_cells):
                    m = LIMIT_RE.search(qtext)
                    label, req = _clean_label(qtext)
                    add(FormField(fid(ri + 1, ci), label, "essay", req,
                                  int(m.group(1).replace(",", "")) if m else None, section=section))
                    continue
            is_head = len(cells) >= 2 and all(_is_label(x) for x in cells)
            # 세로: 이름표만 있는 줄 + 아래 빈 줄들
            if is_head and nxt_cells is not None and all(not x for x in nxt_cells):
                header = " ".join(cells)
                k, rj = 0, ri + 1
                while rj < len(texts) and all(not x for x in texts[rj][off:]) and len(texts[rj]) == len(row):
                    k += 1
                    for ci, h in enumerate(cells):
                        label, req = _clean_label(h)
                        add(FormField(fid(rj, ci), f"{label} {k}", "text", req, header=header, row_no=k, section=section))
                    rj += 1
                continue
            # 격자: 이름표 줄 + 아래 줄마다 「고등학교 | 빈 칸 …」 (학력 표). 칸 이름표는 머리글, 줄 이름표는 제목에
            if is_head and len(cells) >= 3 and nxt_cells is not None and nxt_cells[0] and all(not x for x in nxt_cells[1:]):
                header = " ".join(cells)
                rj = ri + 1
                while (rj < len(texts) and len(texts[rj]) == len(row) and texts[rj][off]
                       and _is_label(texts[rj][off]) and all(not x for x in texts[rj][off + 1:])):
                    rlabel = _clean_label(texts[rj][off])[0]
                    for ci in range(1, len(cells)):
                        if hidden[rj][ci + off]:
                            continue
                        label, req = _clean_label(cells[ci])
                        add(FormField(fid(rj, ci), f"{rlabel} {label}", "text", req, header=header,
                                      section=_join(section, rlabel)))
                    rj += 1
                continue
            # 가로: 이름표 → 빈 칸
            for ci in range(len(cells) - 1):
                if (_is_label(cells[ci]) and not cells[ci + 1] and not hid[ci + 1]
                        and not PHOTO_RE.match(cells[ci]) and not SIGN_RE.search(cells[ci])):
                    label, req = _clean_label(cells[ci])
                    m = LIMIT_RE.search(cells[ci])
                    add(FormField(fid(ri, ci + 1), label, "text", req, int(m.group(1).replace(",", "")) if m else None,
                                  section=section))
    return fields


def write_copy(path: Path, values: dict[str, str], out: Path, images: dict[str, tuple[Path, str]] | None = None) -> int:
    """values = {칸 id: 글}, images = {칸 id: (이미지 파일, photo|sign)}. 원본은 그대로 두고 out 에 쓴다. 넣은 칸 수."""
    d = _Doc(path)
    n = 0
    for fid, v in values.items():
        try:
            tc = d.cell(fid)
        except (KeyError, IndexError, ValueError):
            continue
        d.set_text(tc, v)
        n += 1
    if images and d.fmt == "docx":
        for fid, (_img, kind) in images.items():   # 사진 칸의 「사진」 글자는 지우고 그 자리에 넣는다
            if kind == "photo":
                try:
                    d.set_text(d.cell(fid), "")
                except (KeyError, IndexError, ValueError):
                    pass
    d.save(out)
    if images and d.fmt == "docx":
        n += _docx_images(out, images)
    return n


def images_supported(fmt: str) -> bool:
    return fmt == "docx"   # HWPX 는 그림 넣기(BinData·manifest)를 아직 못 한다


def _docx_images(out: Path, images: dict[str, tuple[Path, str]]) -> int:
    """python-docx 로 다시 열어 칸에 그림을 넣는다(관계·미디어 파트를 python-docx 가 만든다)."""
    import docx
    from docx.oxml.ns import qn
    from docx.shared import Cm
    from docx.table import Table, _Cell

    document = docx.Document(out)
    tables = list(document.element.body.iter(qn("w:tbl")))
    n = 0
    for fid, (img, kind) in images.items():
        part, ti, ri, ci = fid.rsplit(":", 3)
        try:
            tbl = tables[int(ti)]
            tc = tbl.findall(qn("w:tr"))[int(ri)].findall(qn("w:tc"))[int(ci)]
        except (IndexError, ValueError):
            continue
        cell = _Cell(tc, Table(tbl, document._body))
        para = cell.paragraphs[-1] if kind == "sign" else cell.paragraphs[0]
        size = {"height": Cm(4.0)} if kind == "photo" else {"height": Cm(1.0)}
        para.add_run(" " if kind == "sign" and para.text else "").add_picture(str(img), **size)
        n += 1
    document.save(out)
    return n


def cell_texts(path: Path) -> dict[str, str]:
    """검사용: 모든 표 칸의 글."""
    d = _Doc(path)
    out = {}
    for part, ti, rows in d.tables():
        for ri, row in enumerate(rows):
            for ci, tc in enumerate(row):
                out[f"{part}:{ti}:{ri}:{ci}"] = "\n".join(
                    "".join(t.text or "" for t in p.iter(d.q("t")))
                    for p in tc.iter(d.q("p"))).strip()
    return out
