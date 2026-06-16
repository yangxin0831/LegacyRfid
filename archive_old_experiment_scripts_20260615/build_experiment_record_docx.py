from __future__ import annotations

import re
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Inches, Pt, RGBColor


ROOT = Path(r"E:\2026spring\EMG\code\LegacyRfid")
MD_PATH = ROOT / "实验记录_20260615.md"
OUT_PATH = ROOT / "实验记录_20260615.docx"


def set_run_font(run, name="Calibri", size=None, bold=None, color=None):
    run.font.name = name
    run._element.rPr.rFonts.set(qn("w:ascii"), name)
    run._element.rPr.rFonts.set(qn("w:hAnsi"), name)
    run._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if color is not None:
        run.font.color.rgb = RGBColor.from_string(color)


def set_cell_shading(cell, fill: str):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), fill)
    tc_pr.append(shd)


def set_cell_margins(table, top=80, start=120, bottom=80, end=120):
    tbl_pr = table._tbl.tblPr
    mar = tbl_pr.first_child_found_in("w:tblCellMar")
    if mar is None:
        mar = OxmlElement("w:tblCellMar")
        tbl_pr.append(mar)
    for m, v in [("top", top), ("start", start), ("bottom", bottom), ("end", end)]:
        node = mar.find(qn(f"w:{m}"))
        if node is None:
            node = OxmlElement(f"w:{m}")
            mar.append(node)
        node.set(qn("w:w"), str(v))
        node.set(qn("w:type"), "dxa")


def set_table_width(table, dxa=9360, indent=120):
    tbl = table._tbl
    tbl_pr = tbl.tblPr
    tbl_w = tbl_pr.find(qn("w:tblW"))
    if tbl_w is None:
        tbl_w = OxmlElement("w:tblW")
        tbl_pr.append(tbl_w)
    tbl_w.set(qn("w:w"), str(dxa))
    tbl_w.set(qn("w:type"), "dxa")
    tbl_ind = tbl_pr.find(qn("w:tblInd"))
    if tbl_ind is None:
        tbl_ind = OxmlElement("w:tblInd")
        tbl_pr.append(tbl_ind)
    tbl_ind.set(qn("w:w"), str(indent))
    tbl_ind.set(qn("w:type"), "dxa")


def setup_document(doc: Document):
    section = doc.sections[0]
    section.page_width = Inches(8.5)
    section.page_height = Inches(11)
    section.top_margin = Inches(1)
    section.bottom_margin = Inches(1)
    section.left_margin = Inches(1)
    section.right_margin = Inches(1)
    section.header_distance = Inches(0.492)
    section.footer_distance = Inches(0.492)

    styles = doc.styles
    normal = styles["Normal"]
    normal.font.name = "Calibri"
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    normal.font.size = Pt(11)
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.10

    for style_name, size, color, before, after in [
        ("Heading 1", 16, "2E74B5", 16, 8),
        ("Heading 2", 13, "2E74B5", 12, 6),
        ("Heading 3", 12, "1F4D78", 8, 4),
    ]:
        st = styles[style_name]
        st.font.name = "Calibri"
        st._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
        st.font.size = Pt(size)
        st.font.color.rgb = RGBColor.from_string(color)
        st.font.bold = True
        st.paragraph_format.space_before = Pt(before)
        st.paragraph_format.space_after = Pt(after)
        st.paragraph_format.keep_with_next = True

    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    r = footer.add_run("2026-06-15 RFID 实验记录")
    set_run_font(r, size=9, color="666666")


def add_title_block(doc: Document):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(4)
    r = p.add_run("2026-06-15 RFID 人体运动伪迹实验记录")
    set_run_font(r, size=20, bold=True, color="0B2545")

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(14)
    r = p.add_run("美版 Reader | 双标签 BD88 / B588 | 静止、运动、隔离贴附与清理环境复测")
    set_run_font(r, size=10.5, color="555555")

    table = doc.add_table(rows=1, cols=4)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.style = "Table Grid"
    set_table_width(table)
    set_cell_margins(table)
    labels = [("日期", "2026-06-15"), ("地点/工程", r"E:\2026spring\EMG\code\LegacyRfid")]
    cells = table.rows[0].cells
    for i, (k, v) in enumerate(labels):
        cells[i * 2].text = k
        cells[i * 2 + 1].text = v
        set_cell_shading(cells[i * 2], "F2F4F7")
    format_table(table)


def format_table(table):
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_table_width(table)
    set_cell_margins(table)
    for r_idx, row in enumerate(table.rows):
        for cell in row.cells:
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            for p in cell.paragraphs:
                p.paragraph_format.space_after = Pt(0)
                p.paragraph_format.line_spacing = 1.0
                for run in p.runs:
                    set_run_font(run, size=9.5)
        if r_idx == 0:
            for cell in row.cells:
                set_cell_shading(cell, "F2F4F7")
                for p in cell.paragraphs:
                    for run in p.runs:
                        set_run_font(run, size=9.5, bold=True, color="0B2545")


def add_markdown_table(doc: Document, rows: list[str]):
    parsed = []
    for line in rows:
        parts = [p.strip() for p in line.strip().strip("|").split("|")]
        parsed.append(parts)
    if len(parsed) < 2:
        return
    header = parsed[0]
    body = parsed[2:]
    table = doc.add_table(rows=1, cols=len(header))
    for i, value in enumerate(header):
        table.rows[0].cells[i].text = value
    for row in body:
        cells = table.add_row().cells
        for i, value in enumerate(row[: len(header)]):
            cells[i].text = value
    format_table(table)


def extract_backtick_path(line: str) -> Path | None:
    m = re.search(r"`([^`]+\.(?:png|tsv|docx|xlsx))`", line, flags=re.IGNORECASE)
    if not m:
        return None
    return Path(m.group(1))


def add_code_path(doc: Document, path_text: str, bullet=False):
    p = doc.add_paragraph(style="List Bullet" if bullet else None)
    p.paragraph_format.space_after = Pt(4)
    r = p.add_run(path_text)
    set_run_font(r, name="Consolas", size=8.5, color="333333")


def add_image(doc: Document, image_path: Path):
    if not image_path.exists():
        add_code_path(doc, f"[图片未找到] {image_path}")
        return
    caption = doc.add_paragraph()
    caption.alignment = WD_ALIGN_PARAGRAPH.CENTER
    caption.paragraph_format.space_before = Pt(4)
    caption.paragraph_format.space_after = Pt(4)
    r = caption.add_run(f"图：{image_path.name}")
    set_run_font(r, size=9, color="555555")
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.keep_with_next = False
    run = p.add_run()
    run.add_picture(str(image_path), width=Inches(6.3))


def add_paragraph_from_markdown(doc: Document, line: str):
    text = line.strip()
    if not text:
        return
    if text.startswith("- "):
        path = extract_backtick_path(text)
        if path and path.suffix.lower() == ".png":
            add_image(doc, path)
        elif path:
            add_code_path(doc, str(path), bullet=True)
        else:
            p = doc.add_paragraph(style="List Bullet")
            r = p.add_run(text[2:])
            set_run_font(r, size=10.5)
        return
    path = extract_backtick_path(text)
    if path and path.suffix.lower() == ".png":
        add_image(doc, path)
        return
    if path:
        add_code_path(doc, str(path))
        return

    text = text.replace("`", "")
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(6)
    r = p.add_run(text)
    set_run_font(r, size=10.5)


def build():
    text = MD_PATH.read_text(encoding="utf-8")
    doc = Document()
    setup_document(doc)
    add_title_block(doc)

    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if stripped.startswith("# "):
            i += 1
            continue
        if stripped.startswith("## "):
            doc.add_paragraph(stripped[3:].strip(), style="Heading 1")
            i += 1
            continue
        if stripped.startswith("### "):
            doc.add_paragraph(stripped[4:].strip(), style="Heading 2")
            i += 1
            continue
        if stripped.startswith("|") and i + 1 < len(lines) and lines[i + 1].strip().startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(lines[i])
                i += 1
            add_markdown_table(doc, rows)
            continue

        add_paragraph_from_markdown(doc, line)
        i += 1

    doc.save(OUT_PATH)
    print(OUT_PATH)


if __name__ == "__main__":
    build()
