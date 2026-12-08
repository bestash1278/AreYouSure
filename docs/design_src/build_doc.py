"""Markdown 부분집합을 기존 문서(04 기록서)의 스타일로 .docx 변환한다.

사용법: python build_doc.py <template.docx> <source.md> <out.docx>
source.md 첫 줄: @meta 번호|버전·일자|제목|부제
지원: # / ## / ### 제목, 표(| a | b |, 첫 행 머리글), @widths 비율, - 목록,
      ``` 코드 블록, **굵게**, `코드`, 일반 문단.
"""
import copy
import re
import sys

import docx
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

HEAD_FILL = "23475D"
ROW_FILLS = ["F0F5F7", "FFFFFF"]
TEXT_DARK = "26343C"
CONTENT_WIDTH_DXA = 9865  # 기존 문서 표 너비(3005+5216+1644)


def clear_body(document):
    body = document.element.body
    for child in list(body):
        if child.tag != qn("w:sectPr"):
            body.remove(child)


def set_footer(document, text):
    for section in document.sections:
        for p in section.footer.paragraphs:
            for r in p.runs:
                if r.text.strip():
                    r.text = text


def add_inline(paragraph, text, size=None, color=None, bold_all=False):
    tokens = re.split(r"(\*\*[^*]+\*\*|`[^`]+`)", text)
    for tok in tokens:
        if not tok:
            continue
        if tok.startswith("**") and tok.endswith("**"):
            run = paragraph.add_run(tok[2:-2])
            run.bold = True
        elif tok.startswith("`") and tok.endswith("`"):
            run = paragraph.add_run(tok[1:-1])
            run.font.name = "Consolas"
            run._element.rPr.rFonts.set(qn("w:eastAsia"), "NanumGothic")
        else:
            run = paragraph.add_run(tok)
            if bold_all:
                run.bold = True
        if size:
            run.font.size = Pt(size)
        if color:
            run.font.color.rgb = RGBColor.from_string(color)


def shade(cell, fill):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), fill)
    tcPr.append(shd)


def cell_spacing(p):
    pPr = p._p.get_or_add_pPr()
    sp = OxmlElement("w:spacing")
    sp.set(qn("w:before"), "60")
    sp.set(qn("w:after"), "60")
    sp.set(qn("w:line"), "269")
    sp.set(qn("w:lineRule"), "auto")
    pPr.append(sp)


def set_borders(table):
    tblPr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), "4")
        el.set(qn("w:color"), "C9D6DD")
        borders.append(el)
    tblPr.append(borders)


def add_table(document, rows, widths):
    ncol = len(rows[0])
    if not widths or len(widths) != ncol:
        widths = [1] * ncol
    total = sum(widths)
    dxa = [int(CONTENT_WIDTH_DXA * w / total) for w in widths]
    table = document.add_table(rows=len(rows), cols=ncol)
    table.alignment = 1
    table.autofit = False
    set_borders(table)
    grid = table._tbl.tblGrid
    for gi, gc in enumerate(grid.findall(qn("w:gridCol"))):
        gc.set(qn("w:w"), str(dxa[gi]))
    layout = OxmlElement("w:tblLayout")
    layout.set(qn("w:type"), "fixed")
    table._tbl.tblPr.append(layout)
    for ri, row in enumerate(rows):
        tr = table.rows[ri]
        if ri == 0:
            trPr = tr._tr.get_or_add_trPr()
            for tag in ("w:cantSplit", "w:tblHeader"):
                trPr.append(OxmlElement(tag))
        for ci in range(ncol):
            cell = tr.cells[ci]
            cell.width = docx.shared.Twips(dxa[ci])
            text = row[ci] if ci < len(row) else ""
            p = cell.paragraphs[0]
            cell_spacing(p)
            parts = text.split("<br>")
            for pi, part in enumerate(parts):
                if pi > 0:
                    p = cell.add_paragraph()
                    cell_spacing(p)
                if ri == 0:
                    add_inline(p, part.strip(), size=9, color="FFFFFF", bold_all=True)
                else:
                    add_inline(p, part.strip(), size=9, color=TEXT_DARK)
            shade(cell, HEAD_FILL if ri == 0 else ROW_FILLS[(ri - 1) % 2])
    document.add_paragraph()


def add_code(document, lines):
    for line in lines:
        p = document.add_paragraph()
        pf = p.paragraph_format
        pf.space_before = Pt(0)
        pf.space_after = Pt(0)
        pf.line_spacing = 1.0
        run = p.add_run(line if line else " ")
        run.font.name = "Consolas"
        rpr = run._element.get_or_add_rPr()
        rpr.rFonts.set(qn("w:eastAsia"), "NanumGothic")
        rpr.rFonts.set(qn("w:hAnsi"), "Consolas")
        run.font.size = Pt(8)
        run.font.color.rgb = RGBColor.from_string(TEXT_DARK)
        pPr = p._p.get_or_add_pPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:fill"), "F4F6F8")
        pPr.append(shd)
    document.add_paragraph()


def render(document, lines):
    i = 0
    widths = None
    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if not s:
            i += 1
            continue
        if s.startswith("@widths"):
            widths = [float(x) for x in s.split()[1:]]
            i += 1
            continue
        if s.startswith("```"):
            j = i + 1
            block = []
            while j < len(lines) and not lines[j].strip().startswith("```"):
                block.append(lines[j])
                j += 1
            add_code(document, block)
            i = j + 1
            continue
        if s.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                row = lines[i].strip()
                if not re.fullmatch(r"\|[\s:\-|]+\|", row):
                    cells = [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", row)[1:-1]]
                    rows.append(cells)
                i += 1
            add_table(document, rows, widths)
            widths = None
            continue
        m = re.match(r"(#{1,3}) (.*)", s)
        if m:
            document.add_paragraph(m.group(2), style=f"Heading {len(m.group(1))}")
            i += 1
            continue
        if s.startswith("- "):
            p = document.add_paragraph(style="List Bullet")
            add_inline(p, s[2:])
            i += 1
            continue
        p = document.add_paragraph()
        add_inline(p, s)
        i += 1


def build(template, src, out):
    document = docx.Document(template)
    clear_body(document)
    lines = open(src, encoding="utf-8").read().splitlines()
    meta = lines[0]
    assert meta.startswith("@meta "), "첫 줄은 @meta 여야 한다"
    num, ver, title, subtitle = [s.strip() for s in meta[6:].split("|")]
    set_footer(document, f"{num}  |  {ver}  |  ")
    document.add_paragraph(title, style="Title")
    p = document.add_paragraph()
    add_inline(p, subtitle.split("//")[0].strip(), size=10, color="547284")
    if "//" in subtitle:
        document.add_paragraph(subtitle.split("//")[1].strip())

    render(document, lines[1:])
    document.save(out)


if __name__ == "__main__":
    build(*sys.argv[1:4])


def append_history(src_docx, md, out, old_ver, new_ver, old_sub, new_sub):
    """기존 기록서를 보존한 채 뒤에 새 기록을 덧붙이고 버전 표기만 갱신한다."""
    document = docx.Document(src_docx)
    for p in document.paragraphs[:3]:
        for r in p.runs:
            if old_sub in r.text:
                r.text = r.text.replace(old_sub, new_sub)
            if old_ver in r.text:
                r.text = r.text.replace(old_ver, new_ver)
    for section in document.sections:
        for p in section.footer.paragraphs:
            for r in p.runs:
                if old_ver in r.text:
                    r.text = r.text.replace(old_ver, new_ver)
    lines = open(md, encoding="utf-8").read().splitlines()
    render(document, lines[1:])
    document.save(out)
