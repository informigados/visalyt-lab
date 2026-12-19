from io import BytesIO
from pathlib import Path
from threading import Event
from xml.sax.saxutils import escape

from .media import Cancelled
from .report_model import Figure, Report, Table, timestamp
from .theme import ASSETS

LOGO = ASSETS / "visalyt-logo-light.png"
INK = "#15243A"
TEAL = "#087F72"
MUTED = "#4D6078"
LINE = "#D8E2EC"
PALE = "#F4F7FA"
MARGIN = 54


def check(cancel: Event):
    if cancel.is_set():
        raise Cancelled


def font_directory():
    import reportlab

    return Path(reportlab.__file__).with_name("fonts")


def motion_chart(figure: Figure) -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    fonts = font_directory()
    regular = ImageFont.truetype(str(fonts / "Vera.ttf"), 20)
    bold = ImageFont.truetype(str(fonts / "VeraBd.ttf"), 23)
    image = Image.new("RGB", (figure.width, figure.height), PALE)
    draw = ImageDraw.Draw(image)
    left, top, right, bottom = 106, 82, figure.width - 56, figure.height - 67
    draw.text((28, 22), "Apparent movement / px per frame", font=bold, fill=INK)
    start, end = figure.chart_samples[0][0], figure.chart_samples[-1][0]
    peak = max((value for _, value in figure.chart_samples if value is not None), default=0) or 1.0
    for fraction in (0, 0.25, 0.5, 0.75, 1):
        y = bottom - fraction * (bottom - top)
        draw.line((left, y, right, y), fill=LINE, width=2)
        draw.text((left - 12, y), f"{peak * fraction:.3g}", font=regular, fill=MUTED, anchor="rm")
    for fraction in (0, 0.25, 0.5, 0.75, 1):
        x = left + fraction * (right - left)
        draw.line((x, top, x, bottom), fill=LINE, width=2)
        draw.text((x, bottom + 17), timestamp(round(start + fraction * (end - start))),
                  font=regular, fill=MUTED, anchor="mt")
    previous = None
    available = 0
    for micros, value in figure.chart_samples:
        x = left + (micros - start) * (right - left) / max(1, end - start)
        if value is None:
            previous = None
            continue
        available += 1
        y = bottom - value * (bottom - top) / peak
        if previous is not None:
            draw.line((previous, (x, y)), fill=TEAL, width=4)
        draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill=TEAL)
        previous = (x, y)
    if not available:
        draw.text(((left + right) / 2, (top + bottom) / 2), "No measured pairs in this run",
                  font=bold, fill=MUTED, anchor="mm")
    output = BytesIO()
    image.save(output, "PNG")
    return output.getvalue()


def figure_data(figure: Figure):
    if figure.image:
        return figure.image
    if figure.chart_samples:
        return motion_chart(figure)
    raise ValueError("A selected evidence image is missing from the report snapshot.")


def figure_size(figure: Figure, width: float, height: float = 283) -> tuple[float, float]:
    scale = min(width / figure.width, height / figure.height)
    return figure.width * scale, figure.height * scale


def render_pdf(report: Report, cancel: Event) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Image, KeepTogether, LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

    for name, filename in (("VisalytBody", "Vera.ttf"), ("VisalytBold", "VeraBd.ttf")):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(font_directory() / filename)))
    output = BytesIO()
    document = SimpleDocTemplate(output, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN,
                                 topMargin=100, bottomMargin=59, title=report.title, author="Visalyt Lab")
    width = document.width - 12
    theme = {
        "title": ParagraphStyle("Title", fontName="VisalytBold", fontSize=23, leading=29,
                                 spaceAfter=11, textColor=colors.HexColor(INK), keepWithNext=True),
        "section": ParagraphStyle("Heading", fontName="VisalytBold", fontSize=14, leading=19,
                                   spaceBefore=13, spaceAfter=5, textColor=colors.HexColor(TEAL), keepWithNext=True),
        "body": ParagraphStyle("Body", fontName="VisalytBody", fontSize=10, leading=15,
                                spaceAfter=7, textColor=colors.HexColor(INK)),
        "cell": ParagraphStyle("Cell", fontName="VisalytBody", fontSize=8.6, leading=12,
                                textColor=colors.HexColor(INK), splitLongWords=True),
        "header": ParagraphStyle("Header", fontName="VisalytBold", fontSize=8.6, leading=12,
                                  textColor=colors.white),
        "caption": ParagraphStyle("Caption", fontName="VisalytBody", fontSize=9, leading=12,
                                  alignment=TA_CENTER, textColor=colors.HexColor(MUTED)),
    }

    def paragraph(text, role):
        return Paragraph(escape(text).replace("\r\n", "\n").replace("\n", "<br/>"), theme[role])

    def decorate(canvas, doc):
        check(cancel)
        canvas.drawImage(str(LOGO), MARGIN, A4[1] - 71, width=128, height=29, preserveAspectRatio=True,
                         anchor="sw", mask="auto")
        canvas.setStrokeColor(colors.HexColor(LINE))
        canvas.line(MARGIN, A4[1] - 83, A4[0] - MARGIN, A4[1] - 83)
        canvas.line(MARGIN, 44, A4[0] - MARGIN, 44)
        canvas.setFillColor(colors.HexColor(MUTED))
        canvas.setFont("VisalytBody", 8)
        canvas.drawString(MARGIN, 29, f"Visual analysis report / Revision {report.revision}")
        canvas.drawRightString(A4[0] - MARGIN, 29, str(doc.page))

    story = [paragraph(report.title, "title")]
    for section in report.sections:
        check(cancel)
        heading = paragraph(section.heading, "section")
        first_is_figure = bool(section.blocks and isinstance(section.blocks[0], Figure))
        if not first_is_figure:
            story.append(heading)
        for index, block in enumerate(section.blocks):
            check(cancel)
            if isinstance(block, str):
                story.append(paragraph(block, "body"))
            elif isinstance(block, Table):
                data = [[paragraph(item, "header") for item in block.columns]]
                for row in block.rows:
                    check(cancel)
                    data.append([paragraph(item, "cell") for item in row])
                table = LongTable(data, colWidths=[width * item for item in block.weights], repeatRows=1, hAlign="LEFT")
                table.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(INK)),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor(PALE)]),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                    ("TOPPADDING", (0, 0), (-1, -1), 5), ("LINEBELOW", (0, -1), (-1, -1), 0.4, colors.HexColor(LINE)),
                ]))
                story.extend((table, Spacer(1, 6)))
            else:
                w, h = figure_size(block, width)
                image = Image(BytesIO(figure_data(block)), width=w, height=h, hAlign="CENTER")
                group = [image, Spacer(1, 4), paragraph(block.caption, "caption")]
                story.append(KeepTogether([heading, *group] if index == 0 and first_is_figure else group))
    document.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return output.getvalue()


def render_docx(report: Report, cancel: Event) -> bytes:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Inches, Mm, Pt, RGBColor

    document = Document()
    section = document.sections[0]
    section.page_width, section.page_height = Mm(210), Mm(297)
    section.top_margin, section.bottom_margin = Pt(85), Pt(61)
    section.left_margin = section.right_margin = Pt(MARGIN)
    section.header_distance, section.footer_distance = Pt(38), Pt(28)
    width = section.page_width.pt - 2 * MARGIN
    document.core_properties.title = report.title
    document.core_properties.author = "Visalyt Lab"
    document.core_properties.subject = "Visual analysis report"
    document.core_properties.comments = ""

    for name, size, color in [
        ("Normal", 10, INK), ("Title", 23, INK), ("Heading 1", 14, TEAL), ("Caption", 9, MUTED),
        ("Footer", 8, MUTED), ("Header", 8, MUTED),
    ]:
        style = document.styles[name]
        style.font.name = "Segoe UI"
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor.from_string(color[1:])
        style.paragraph_format.space_after = Pt(6)
        style.paragraph_format.line_spacing = 1.12
    document.styles["Title"].paragraph_format.keep_with_next = True
    document.styles["Title"].font.bold = True
    document.styles["Heading 1"].font.bold = True
    document.styles["Heading 1"].paragraph_format.space_before = Pt(12)
    for node in document.styles["Title"].element.xpath("./w:pPr/w:pBdr/w:bottom"):
        node.set(qn("w:val"), "nil")
    header = section.header.paragraphs[0]
    header.add_run().add_picture(str(LOGO), width=Pt(125))
    footer = section.footer.paragraphs[0]
    footer.add_run(f"Visual analysis report / Revision {report.revision}")
    tab = OxmlElement("w:ptab")
    for key, value in (("alignment", "right"), ("relativeTo", "margin"), ("leader", "none")):
        tab.set(qn("w:" + key), value)
    footer.add_run()._r.append(tab)
    page = OxmlElement("w:fldSimple")
    page.set(qn("w:instr"), "PAGE")
    footer._p.append(page)
    document.add_paragraph(report.title, "Title")

    def make_table(block):
        table = document.add_table(rows=1, cols=len(block.columns))
        table.style = "Table Grid"
        table.autofit = False
        for column, weight in zip(table.columns, block.weights):
            column.width = Pt(width * weight)
        table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
        for index, values in enumerate((block.columns, *block.rows)):
            check(cancel)
            row = table.rows[0] if index == 0 else table.add_row()
            row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
            for cell, value, weight in zip(row.cells, values, block.weights):
                cell.width = Pt(width * weight)
                paragraph = cell.paragraphs[0]
                paragraph.paragraph_format.space_before = Pt(3)
                paragraph.paragraph_format.space_after = Pt(3)
                paragraph.paragraph_format.keep_with_next = index == 0
                run = paragraph.add_run(value)
                run.font.size = Pt(9)
                if index == 0:
                    run.font.bold = True
                    run.font.color.rgb = RGBColor(255, 255, 255)
                if index == 0 or index % 2 == 0:
                    fill = OxmlElement("w:shd")
                    fill.set(qn("w:fill"), (INK if index == 0 else PALE)[1:])
                    cell._tc.get_or_add_tcPr().append(fill)

    for section_content in report.sections:
        check(cancel)
        document.add_heading(section_content.heading, level=1)
        for block in section_content.blocks:
            check(cancel)
            if isinstance(block, str):
                document.add_paragraph(block)
            elif isinstance(block, Table):
                make_table(block)
            else:
                w, h = figure_size(block, width)
                paragraph = document.add_paragraph()
                paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                paragraph.paragraph_format.keep_with_next = True
                picture = paragraph.add_run().add_picture(BytesIO(figure_data(block)), width=Pt(w), height=Pt(h))
                picture._inline.docPr.set("descr", block.caption)
                caption = document.add_paragraph(block.caption, "Caption")
                caption.alignment = WD_ALIGN_PARAGRAPH.CENTER
    output = BytesIO()
    check(cancel)
    document.save(output)
    return output.getvalue()


def render_report(report: Report, kind: str, cancel: Event) -> bytes:
    if kind == "pdf":
        return render_pdf(report, cancel)
    if kind == "docx":
        return render_docx(report, cancel)
    raise ValueError("Choose PDF or DOCX for the document.")
