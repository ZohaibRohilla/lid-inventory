"""
PDF generation utilities using reportlab as alternative to weasyprint.
This provides simple HTML-to-PDF conversion functionality.
"""

from reportlab.lib.pagesizes import A4, landscape
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm, inch
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from io import BytesIO
from html.parser import HTMLParser
import re


def equipment_requests_to_pdf(requests, q=None, month=None, year=None, generated_at=None):
    """Create a readable PDF for grouped equipment release requests."""
    pdf_buffer = BytesIO()
    doc = SimpleDocTemplate(
        pdf_buffer,
        pagesize=landscape(A4),
        topMargin=1.2 * cm,
        bottomMargin=1.2 * cm,
        leftMargin=1.2 * cm,
        rightMargin=1.2 * cm,
    )
    width = doc.width

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ReportTitle",
        parent=styles["Heading1"],
        fontSize=20,
        leading=24,
        textColor=colors.HexColor("#111827"),
        alignment=TA_LEFT,
        spaceAfter=2,
    )
    subtitle_style = ParagraphStyle(
        "ReportSubtitle",
        parent=styles["Normal"],
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#4b5563"),
    )
    small_style = ParagraphStyle(
        "Small",
        parent=styles["Normal"],
        fontSize=8,
        leading=10,
        textColor=colors.HexColor("#374151"),
    )
    cell_style = ParagraphStyle(
        "Cell",
        parent=styles["Normal"],
        fontSize=8.5,
        leading=10.5,
        textColor=colors.HexColor("#111827"),
    )
    muted_style = ParagraphStyle(
        "MutedCell",
        parent=cell_style,
        textColor=colors.HexColor("#6b7280"),
    )
    header_style = ParagraphStyle(
        "TableHeader",
        parent=cell_style,
        fontName="Helvetica-Bold",
        textColor=colors.white,
    )
    ref_style = ParagraphStyle(
        "Reference",
        parent=cell_style,
        fontName="Helvetica-Bold",
        fontSize=10,
        leading=12,
        textColor=colors.HexColor("#111827"),
    )
    right_style = ParagraphStyle(
        "RightCell",
        parent=cell_style,
        alignment=TA_RIGHT,
    )

    def p(value, style=cell_style):
        text = "-" if value is None or str(value).strip() == "" else str(value)
        return Paragraph(_escape_pdf_text(text), style)

    def generated_label():
        if generated_at is None:
            return ""
        if hasattr(generated_at, "strftime"):
            return generated_at.strftime("%B %d, %Y %I:%M %p")
        return str(generated_at)

    filters = []
    if q:
        filters.append(f"Search: {q}")
    if month:
        filters.append(f"Month: {month}")
    if year:
        filters.append(f"Year: {year}")
    filter_text = " | ".join(filters) if filters else "No filters applied"

    story = []
    header = Table(
        [[
            Paragraph("University of Santo Tomas - Legazpi", title_style),
            Paragraph("Equipment Release Forms", ParagraphStyle(
                "ReportLabel",
                parent=styles["Normal"],
                fontSize=13,
                leading=16,
                fontName="Helvetica-Bold",
                alignment=TA_RIGHT,
                textColor=colors.HexColor("#111827"),
            )),
        ], [
            Paragraph("Laboratory and Instrumentation Department", subtitle_style),
            Paragraph(f"Generated: {generated_label()}", ParagraphStyle(
                "Generated",
                parent=subtitle_style,
                alignment=TA_RIGHT,
            )),
        ]],
        colWidths=[width * 0.62, width * 0.38],
    )
    header.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 1), (-1, 1), 1.2, colors.HexColor("#f6c223")),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 10),
    ]))
    story.append(header)
    story.append(Spacer(1, 8))

    summary = Table(
        [[
            Paragraph("<b>Approved requests</b>", small_style),
            Paragraph(str(len(requests)), ParagraphStyle(
                "SummaryNumber",
                parent=small_style,
                fontName="Helvetica-Bold",
                alignment=TA_RIGHT,
            )),
            Paragraph("<b>Filters</b>", small_style),
            Paragraph(_escape_pdf_text(filter_text), small_style),
        ]],
        colWidths=[3.4 * cm, 1.4 * cm, 2.0 * cm, width - 6.8 * cm],
    )
    summary.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fffbeb")),
        ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#fde68a")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("LEFTPADDING", (0, 0), (-1, -1), 9),
        ("RIGHTPADDING", (0, 0), (-1, -1), 9),
    ]))
    story.append(summary)
    story.append(Spacer(1, 12))

    if not requests:
        empty = Table([[Paragraph("No approved equipment requests match your filters.", cell_style)]], colWidths=[width])
        empty.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f9fafb")),
            ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#e5e7eb")),
            ("TOPPADDING", (0, 0), (-1, -1), 14),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 14),
        ]))
        story.append(empty)
    else:
        for req in requests:
            story.extend(_equipment_request_card(req, width, p, ref_style, small_style, header_style, cell_style, muted_style, right_style))
            story.append(Spacer(1, 10))

    footer = Paragraph(
        "This PDF lists only approved requests. Pending and declined requests are excluded.",
        ParagraphStyle(
            "Footer",
            parent=styles["Normal"],
            fontSize=8,
            leading=10,
            textColor=colors.HexColor("#6b7280"),
            alignment=TA_CENTER,
        ),
    )
    story.append(Spacer(1, 6))
    story.append(footer)

    doc.build(story)
    pdf_content = pdf_buffer.getvalue()
    pdf_buffer.close()
    return pdf_content


def inventory_items_to_pdf(items, generated_at=None, low_threshold=3):
    """Create a styled inventory stock report PDF."""
    pdf_buffer = BytesIO()
    doc = SimpleDocTemplate(
        pdf_buffer,
        pagesize=A4,
        topMargin=1.4 * cm,
        bottomMargin=1.4 * cm,
        leftMargin=1.4 * cm,
        rightMargin=1.4 * cm,
    )
    width = doc.width

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "InventoryTitle",
        parent=styles["Heading1"],
        fontSize=20,
        leading=24,
        textColor=colors.HexColor("#111827"),
        alignment=TA_LEFT,
        spaceAfter=2,
    )
    subtitle_style = ParagraphStyle(
        "InventorySubtitle",
        parent=styles["Normal"],
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#4b5563"),
    )
    small_style = ParagraphStyle(
        "InventorySmall",
        parent=styles["Normal"],
        fontSize=8,
        leading=10,
        textColor=colors.HexColor("#374151"),
    )
    cell_style = ParagraphStyle(
        "InventoryCell",
        parent=styles["Normal"],
        fontSize=8.5,
        leading=10.5,
        textColor=colors.HexColor("#111827"),
    )
    muted_style = ParagraphStyle(
        "InventoryMuted",
        parent=cell_style,
        textColor=colors.HexColor("#6b7280"),
    )
    header_style = ParagraphStyle(
        "InventoryHeader",
        parent=cell_style,
        fontName="Helvetica-Bold",
        textColor=colors.white,
    )
    right_style = ParagraphStyle(
        "InventoryRight",
        parent=cell_style,
        alignment=TA_RIGHT,
        fontName="Helvetica-Bold",
    )

    def p(value, style=cell_style):
        text = "-" if value is None or str(value).strip() == "" else str(value)
        return Paragraph(_escape_pdf_text(text), style)

    def stock_status(item):
        stock = _coerce_int(getattr(item, "stock", 0))
        if stock <= 0:
            return "Out of Stock"
        if stock <= low_threshold:
            return "Low Stock"
        return "Available"

    generated_label = generated_at.strftime("%B %d, %Y %I:%M %p") if hasattr(generated_at, "strftime") else str(generated_at or "")
    total_items = len(items)
    total_stock = sum(_coerce_int(getattr(item, "stock", 0)) for item in items)
    low_count = sum(1 for item in items if 0 < _coerce_int(getattr(item, "stock", 0)) <= low_threshold)
    out_count = sum(1 for item in items if _coerce_int(getattr(item, "stock", 0)) <= 0)

    story = []
    header = Table(
        [[
            Paragraph("University of Santo Tomas - Legazpi", title_style),
            Paragraph("Equipment Inventory Report", ParagraphStyle(
                "InventoryLabel",
                parent=styles["Normal"],
                fontSize=13,
                leading=16,
                fontName="Helvetica-Bold",
                alignment=TA_RIGHT,
                textColor=colors.HexColor("#111827"),
            )),
        ], [
            Paragraph("Laboratory and Instrumentation Department", subtitle_style),
            Paragraph(f"Generated: {generated_label}", ParagraphStyle(
                "InventoryGenerated",
                parent=subtitle_style,
                alignment=TA_RIGHT,
            )),
        ]],
        colWidths=[width * 0.58, width * 0.42],
    )
    header.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 1), (-1, 1), 1.2, colors.HexColor("#f6c223")),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 10),
    ]))
    story.append(header)
    story.append(Spacer(1, 10))

    summary = Table(
        [[
            Paragraph("<b>Total Items</b>", small_style), p(total_items, right_style),
            Paragraph("<b>Total Stock</b>", small_style), p(total_stock, right_style),
            Paragraph("<b>Low Stock</b>", small_style), p(low_count, right_style),
            Paragraph("<b>Out</b>", small_style), p(out_count, right_style),
        ]],
        colWidths=[2.5 * cm, 1.1 * cm, 2.5 * cm, 1.1 * cm, 2.4 * cm, 1.1 * cm, 1.7 * cm, 1.1 * cm],
    )
    summary.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fffbeb")),
        ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#fde68a")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(summary)
    story.append(Spacer(1, 12))

    rows = [[
        Paragraph("Item", header_style),
        Paragraph("Stock", header_style),
        Paragraph("Status", header_style),
        Paragraph("Description", header_style),
        Paragraph("Maintenance", header_style),
    ]]
    for item in items:
        maintenance_parts = [
            getattr(item, "maintenance_status", None),
            getattr(item, "maintenance_notes", None),
        ]
        maintenance = " - ".join(part for part in maintenance_parts if part)
        rows.append([
            p(getattr(item, "name", None), cell_style),
            p(getattr(item, "stock", None), right_style),
            p(stock_status(item), cell_style),
            p(getattr(item, "description", None), muted_style),
            p(maintenance, muted_style),
        ])

    if len(rows) == 1:
        rows.append([p("No inventory items yet.", cell_style), "", "", "", ""])

    table = Table(rows, colWidths=[width * 0.26, width * 0.10, width * 0.16, width * 0.25, width * 0.23], repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#111827")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f9fafb")]),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#e5e7eb")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("ALIGN", (1, 1), (1, -1), "RIGHT"),
    ]))
    story.append(table)
    story.append(Spacer(1, 12))
    story.append(Paragraph(
        "Stock status: Available is above the low-stock threshold, Low Stock is 1 through threshold, and Out of Stock is zero.",
        ParagraphStyle(
            "InventoryFooter",
            parent=styles["Normal"],
            fontSize=8,
            leading=10,
            textColor=colors.HexColor("#6b7280"),
            alignment=TA_CENTER,
        ),
    ))

    doc.build(story)
    pdf_content = pdf_buffer.getvalue()
    pdf_buffer.close()
    return pdf_content


def _equipment_request_card(req, width, p, ref_style, small_style, header_style, cell_style, muted_style, right_style):
    item_count = req.get("item_count") or len(req.get("items", []))
    total_qty = req.get("total_qty") or 0
    meta_rows = [
        [
            Paragraph(_escape_pdf_text(req.get("request_ref") or "-"), ref_style),
            p(f"{item_count} item{'s' if item_count != 1 else ''} / {total_qty} total qty", small_style),
            p(req.get("status", "approved").title(), small_style),
        ],
        [
            p(f"Program: {req.get('program') or '-'}", small_style),
            p(f"Course: {req.get('course') or '-'}", small_style),
            p(f"Instructor: {req.get('instructor') or '-'}", small_style),
        ],
        [
            p(f"Date needed: {req.get('date_needed') or '-'}", small_style),
            p(f"Time needed: {req.get('time_needed') or '-'}", small_style),
            p("", small_style),
        ],
    ]
    meta = Table(meta_rows, colWidths=[width * 0.34, width * 0.28, width * 0.38])
    meta.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3f4f6")),
        ("BOX", (0, 0), (-1, -1), 0.7, colors.HexColor("#d1d5db")),
        ("INNERGRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#e5e7eb")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]))

    item_rows = [[
        Paragraph("Equipment", header_style),
        Paragraph("Specification", header_style),
        Paragraph("Qty", header_style),
    ]]
    for item in req.get("items", []):
        item_rows.append([
            p(getattr(item, "equipment", None), cell_style),
            p(getattr(item, "specs", None), muted_style),
            p(getattr(item, "qty", None), right_style),
        ])

    items = Table(item_rows, colWidths=[width * 0.42, width * 0.45, width * 0.13], repeatRows=1)
    items.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#111827")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f9fafb")]),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#e5e7eb")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("ALIGN", (2, 1), (2, -1), "RIGHT"),
    ]))

    return [meta, items]


def _escape_pdf_text(value):
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _coerce_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def html_string_to_pdf(html_string, base_url=None):
    """
    Convert HTML string to PDF using reportlab.
    This is a simplified converter that handles basic HTML elements.
    
    Args:
        html_string: HTML content as string
        base_url: Base URL for relative links (not currently used)
    
    Returns:
        bytes: PDF file content
    """
    
    # Create PDF buffer
    pdf_buffer = BytesIO()
    
    # Create document
    doc = SimpleDocTemplate(pdf_buffer, pagesize=A4, 
                           topMargin=2*cm, bottomMargin=2*cm,
                           leftMargin=2*cm, rightMargin=2*cm)
    
    # Get styles
    styles = getSampleStyleSheet()
    story = []
    
    # Parse HTML and extract content
    # For now, we'll do a simple extraction of text and table data
    parser = SimpleHTMLParser()
    parser.feed(html_string)
    
    # Add header if present
    if parser.title:
        style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=24,
            textColor=colors.HexColor('#111827'),
            alignment=TA_CENTER,
            spaceAfter=20
        )
        story.append(Paragraph(parser.title, style))
    
    # Add subtitle text if present
    for subtitle in parser.subtitles:
        style = ParagraphStyle(
            'Subtitle',
            parent=styles['Normal'],
            fontSize=11,
            textColor=colors.HexColor('#6b7280'),
            alignment=TA_CENTER,
            spaceAfter=5
        )
        story.append(Paragraph(subtitle, style))
    
    if parser.subtitles:
        story.append(Spacer(1, 20))
    
    # Add tables
    for table_data in parser.tables:
        if table_data:
            # Create table
            t = Table(table_data, colWidths=[2*cm, 2*cm, 6*cm, 2*cm])
            
            # Apply table style
            t.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0a0a0a')),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
                ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 11),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
                ('BACKGROUND', (0, 1), (-1, -1), colors.beige),
                ('GRID', (0, 0), (-1, -1), 1, colors.HexColor('#e5e7eb')),
                ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f9fafb')]),
                ('FONTSIZE', (0, 1), (-1, -1), 10),
                ('TOPPADDING', (0, 1), (-1, -1), 10),
                ('BOTTOMPADDING', (0, 1), (-1, -1), 10),
            ]))
            
            story.append(t)
            story.append(Spacer(1, 20))
    
    # Add footer
    if parser.footer:
        style = ParagraphStyle(
            'Footer',
            parent=styles['Normal'],
            fontSize=10,
            textColor=colors.HexColor('#6b7280'),
            alignment=TA_CENTER,
            spaceAfter=0
        )
        story.append(Spacer(1, 20))
        story.append(Paragraph(parser.footer, style))
    
    # Build PDF
    doc.build(story)
    
    # Get PDF content
    pdf_content = pdf_buffer.getvalue()
    pdf_buffer.close()
    
    return pdf_content


class SimpleHTMLParser(HTMLParser):
    """Simple HTML parser to extract content for PDF generation."""
    
    def __init__(self):
        super().__init__()
        self.title = None
        self.subtitles = []
        self.tables = []
        self.current_table = None
        self.current_row = None
        self.current_cell = []
        self.in_table = False
        self.in_thead = False
        self.in_tbody = False
        self.in_tr = False
        self.in_td = False
        self.in_th = False
        self.footer = None
        self.in_footer = False
        self.in_header = False
    
    def handle_starttag(self, tag, attrs):
        if tag == 'h1':
            pass  # Will capture in data
        elif tag == 'p':
            pass
        elif tag == 'table':
            self.in_table = True
            self.current_table = []
        elif tag == 'thead':
            self.in_thead = True
        elif tag == 'tbody':
            self.in_tbody = True
        elif tag == 'tr':
            self.in_tr = True
            self.current_row = []
        elif tag in ('td', 'th'):
            self.in_td = True if tag == 'td' else False
            self.in_th = True if tag == 'th' else False
            self.current_cell = []
        elif tag == 'div':
            for attr, value in attrs:
                if attr == 'class':
                    if 'header' in value:
                        self.in_header = True
                    elif 'footer' in value:
                        self.in_footer = True
        elif tag == 'span':
            # Handle badges and spans
            pass
    
    def handle_endtag(self, tag):
        if tag == 'h1' and self.in_header:
            pass
        elif tag == 'p' and self.in_header:
            pass
        elif tag == 'table':
            self.in_table = False
            if self.current_table:
                self.tables.append(self.current_table)
            self.current_table = None
        elif tag == 'thead':
            self.in_thead = False
        elif tag == 'tbody':
            self.in_tbody = False
        elif tag == 'tr':
            self.in_tr = False
            if self.current_row is not None and self.current_table is not None:
                self.current_table.append(self.current_row)
            self.current_row = None
        elif tag in ('td', 'th'):
            if self.in_tr and self.current_row is not None:
                cell_text = ''.join(self.current_cell).strip()
                # Remove HTML tags from cell content
                cell_text = re.sub(r'<[^>]+>', '', cell_text)
                self.current_row.append(cell_text)
            self.in_td = False
            self.in_th = False
            self.current_cell = []
        elif tag == 'div':
            self.in_header = False
            self.in_footer = False
    
    def handle_data(self, data):
        text = data.strip()
        if text:
            if self.in_th or self.in_td:
                self.current_cell.append(text)
            elif self.in_header and not self.title:
                self.title = text
            elif self.in_header and self.title:
                self.subtitles.append(text)
            elif self.in_footer:
                if self.footer:
                    self.footer += " " + text
                else:
                    self.footer = text
