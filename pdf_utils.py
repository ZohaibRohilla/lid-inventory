"""
PDF generation utilities using reportlab as alternative to weasyprint.
This provides simple HTML-to-PDF conversion functionality.
"""

from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm, inch
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from io import BytesIO
from html.parser import HTMLParser
import re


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
