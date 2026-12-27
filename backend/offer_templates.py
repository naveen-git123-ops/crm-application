"""Editable offer letter templates → PDF → email for the Offer revision log.

Two layouts matched to the sample PDFs:
  * motor    — short techno-commercial letter with line items (KJSA style)
  * chemical — multi-page boiler/water-treatment proposal (Suguna style)
"""
from __future__ import annotations

import io
import json
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from sqlalchemy.orm import Session

LETTERHEAD_DIR = Path(__file__).resolve().parent / 'letterhead'
LETTERHEAD_HEADER = LETTERHEAD_DIR / 'header.jpeg'
LETTERHEAD_FOOTER = LETTERHEAD_DIR / 'footer.jpeg'

PERMISSION = 'leads'

COMPANY = {
    'name': 'RESOLINE TECHBIS',
    'tagline': 'Partnering for Success',
    'address_short': '16/E, Engineers Colony, Kalpana Square, Bhubaneswar, Odisha, 751006',
    'address_long': 'RESOLINE TECHBISS, 1582, BHATAMADHU NAGAR, GANDAMUNDA, BHUBANESWAR, ODISHA - 751030',
    'email': 'info@resoline.in',
    'enquiry_email': 'enquiry@resoline.in',
    'phone': '+91-6370953101',
    'gst': '21AAYFR1629N1ZN',
    'bank_name': 'Punjab & Sind Bank',
    'bank_account': '12471100000134',
    'bank_ifsc': 'PSIB0000358',
    'bank_branch': 'Ashok Nagar, Bhubaneswar',
}

TEMPLATES = [
    {
        'id': 'motor',
        'name': 'Motor / equipment offer',
        'description': '2-page techno-commercial letter with line-items table (equipment, motors, supply).',
    },
    {
        'id': 'chemical',
        'name': 'Chemical / treatment proposal',
        'description': 'Multi-page techno-commercial proposal with dosing table and price schedule.',
    },
]


# ---------------------------------------------------------------- models

class OfferLineItem(BaseModel):
    description: str = ''
    qty: float = 1
    uom: str = 'NOS'
    unit_price: float = 0


class ChemicalProduct(BaseModel):
    product: str = ''
    ppm: str = ''
    freq: str = 'Daily'
    function: str = ''
    qty_per_dose: str = ''
    pack_size: str = ''
    price_per_kg: float = 0
    cost_per_day: float = 0
    cost_per_month: float = 0


class OfferLetterFields(BaseModel):
    template_id: str
    offer_no: str = ''
    offer_date: str = ''
    revision: str = '00'
    client_name: str = ''
    client_address: str = ''
    kind_attn: str = ''
    subject: str = ''
    intro_text: str = ''
    closing_text: str = ''
    # motor
    line_items: List[OfferLineItem] = Field(default_factory=list)
    # chemical
    proposal_title: str = 'TECHNO & COMMERCIAL PROPOSAL FOR BOILER WATER TREATMENT CHEMICAL'
    products: List[ChemicalProduct] = Field(default_factory=list)
    # commercial
    price_basis: str = 'Above mentioned price is Ex-Bhubaneswar.'
    taxes: str = 'GST extra @18%.'
    freight: str = 'Extra as applicable.'
    packing: str = 'Inclusive.'
    payment_terms: str = '100% advance against proforma invoice.'
    delivery: str = '8 to 10 weeks after commercially cleared purchase order.'
    warranty: str = "1 Year from the date of invoice against any manufacturing defects as per the manufacturers' terms & conditions."
    validity: str = 'Validity of this offer is for 10 Days.'
    # signatory
    signatory_name: str = ''
    signatory_phone: str = ''
    signatory_email: str = ''
    contact_persons: str = ''


class OfferLetterDraftRequest(BaseModel):
    revision_id: str
    template_id: Optional[str] = None


class OfferLetterPreviewRequest(BaseModel):
    fields: OfferLetterFields


class OfferLetterSaveRequest(BaseModel):
    revision_id: str
    fields: OfferLetterFields
    to_email: Optional[str] = None
    cc_email: Optional[str] = None
    subject: Optional[str] = None
    message: Optional[str] = None


class OfferLetterSendRequest(BaseModel):
    revision_id: str
    fields: Optional[OfferLetterFields] = None
    to_email: str
    cc_email: Optional[str] = None
    subject: Optional[str] = None
    message: Optional[str] = None
    send_attached: bool = False
    attachment_id: Optional[str] = None


# ---------------------------------------------------------------- helpers

def _esc(value: Any) -> str:
    return (
        str(value or '')
        .replace('&', '&amp;')
        .replace('<', '&lt;')
        .replace('>', '&gt;')
    )


def _money(value: Any) -> str:
    try:
        n = float(value or 0)
    except (TypeError, ValueError):
        n = 0.0
    return f'₹ {n:,.2f}'


def _parse_contacts(raw: Any) -> List[dict]:
    if isinstance(raw, list):
        return [c for c in raw if isinstance(c, dict)]
    if isinstance(raw, str) and raw.strip():
        try:
            data = json.loads(raw)
            if isinstance(data, list):
                return [c for c in data if isinstance(c, dict)]
        except Exception:
            return []
    return []


def _styles():
    base = getSampleStyleSheet()
    styles = {
        'title': ParagraphStyle('OfferTitle', parent=base['Heading1'], fontSize=13, leading=16, alignment=TA_CENTER, textColor=colors.HexColor('#1e3a5f'), spaceAfter=8),
        'h2': ParagraphStyle('OfferH2', parent=base['Heading2'], fontSize=11, leading=14, textColor=colors.HexColor('#1e3a5f'), spaceBefore=8, spaceAfter=4),
        'body': ParagraphStyle('OfferBody', parent=base['Normal'], fontSize=9.5, leading=13, alignment=TA_JUSTIFY, spaceAfter=4),
        'left': ParagraphStyle('OfferLeft', parent=base['Normal'], fontSize=9.5, leading=13, alignment=TA_LEFT, spaceAfter=3),
        'small': ParagraphStyle('OfferSmall', parent=base['Normal'], fontSize=8, leading=10, textColor=colors.HexColor('#475569')),
        'bold': ParagraphStyle('OfferBold', parent=base['Normal'], fontSize=9.5, leading=13, fontName='Helvetica-Bold'),
        'center_small': ParagraphStyle('OfferCenterSmall', parent=base['Normal'], fontSize=8, leading=10, alignment=TA_CENTER, textColor=colors.HexColor('#475569')),
        'meta': ParagraphStyle('OfferMeta', parent=base['Normal'], fontSize=9, leading=12, alignment=TA_RIGHT),
        'cell': ParagraphStyle('OfferCell', parent=base['Normal'], fontSize=8, leading=10),
        'cell_bold': ParagraphStyle('OfferCellBold', parent=base['Normal'], fontSize=8, leading=10, fontName='Helvetica-Bold'),
    }
    return styles


def _image_height(path: Path, width: float, fallback_ratio: float) -> float:
    try:
        from reportlab.lib.utils import ImageReader
        img_w, img_h = ImageReader(str(path)).getSize()
        if img_w:
            return width * (img_h / float(img_w))
    except Exception:
        pass
    return width * fallback_ratio


def _draw_letterhead(canvas, _doc):
    """Official Resoline letterhead: header and footer images on every page."""
    canvas.saveState()
    page_w, page_h = A4
    if LETTERHEAD_HEADER.exists():
        header_h = _image_height(LETTERHEAD_HEADER, page_w, 244 / 1688)
        canvas.drawImage(
            str(LETTERHEAD_HEADER), 0, page_h - header_h,
            width=page_w, height=header_h, preserveAspectRatio=True, mask='auto',
        )
    if LETTERHEAD_FOOTER.exists():
        footer_h = _image_height(LETTERHEAD_FOOTER, page_w, 220 / 1699)
        canvas.drawImage(
            str(LETTERHEAD_FOOTER), 0, 0,
            width=page_w, height=footer_h, preserveAspectRatio=True, mask='auto',
        )
    canvas.restoreState()


def _letterhead_doc(buf) -> SimpleDocTemplate:
    return SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=38 * mm,
        bottomMargin=34 * mm,
    )


def _build_letterhead_pdf(buf, story) -> bytes:
    doc = _letterhead_doc(buf)
    doc.build(story, onFirstPage=_draw_letterhead, onLaterPages=_draw_letterhead)
    return buf.getvalue()


def _commercial_block(fields: OfferLetterFields, styles, include_packing: bool = True):
    rows = [
        ('a) Price Basis:', fields.price_basis),
        ('b) Taxes & Duties:', fields.taxes),
        ('c) Freight & Transit Insurance:', fields.freight),
    ]
    if include_packing:
        rows.append(('d) P&amp;F:', fields.packing))
        rows.append(('e) Payment Terms:', fields.payment_terms))
        rows.append(('f) Delivery:', fields.delivery))
        rows.append(('g) Warranty:', fields.warranty))
        rows.append(('h) Validity:', fields.validity))
    else:
        rows.append(('d) Payment Terms:', fields.payment_terms))
        rows.append(('e) Validity:', fields.validity))

    out = [Paragraph('COMMERCIAL TERMS', styles['h2'])]
    data = [[Paragraph(f'<b>{label}</b>', styles['cell']), Paragraph(_esc(value), styles['cell'])] for label, value in rows]
    table = Table(data, colWidths=[55 * mm, 120 * mm])
    table.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 2),
        ('RIGHTPADDING', (0, 0), (-1, -1), 2),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ]))
    out.append(table)
    return out


def _bank_block(styles):
    data = [
        [Paragraph('<b>Account Name</b>', styles['cell']), Paragraph(_esc(COMPANY['name']), styles['cell'])],
        [Paragraph('<b>Account No.</b>', styles['cell']), Paragraph(_esc(COMPANY['bank_account']), styles['cell'])],
        [Paragraph('<b>Bank Name</b>', styles['cell']), Paragraph(_esc(COMPANY['bank_name']), styles['cell'])],
        [Paragraph('<b>IFSC Code</b>', styles['cell']), Paragraph(_esc(COMPANY['bank_ifsc']), styles['cell'])],
        [Paragraph('<b>Branch</b>', styles['cell']), Paragraph(_esc(COMPANY['bank_branch']), styles['cell'])],
        [Paragraph('<b>GST</b>', styles['cell']), Paragraph(_esc(COMPANY['gst']), styles['cell'])],
    ]
    table = Table(data, colWidths=[40 * mm, 135 * mm])
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f8fafc')),
        ('BOX', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
        ('INNERGRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#e2e8f0')),
        ('LEFTPADDING', (0, 0), (-1, -1), 6),
        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))
    return [Paragraph('OUR BANK &amp; GST DETAILS', styles['h2']), table]


def _signoff(fields: OfferLetterFields, styles):
    return [
        Spacer(1, 10),
        Paragraph('Thanking you and assuring our best services always.', styles['left']),
        Paragraph('With Regards,', styles['left']),
        Paragraph(f"<b>For {_esc(COMPANY['name'])}</b>", styles['left']),
        Spacer(1, 16),
        Paragraph(f"<b>{_esc(fields.signatory_name or 'Authorized Signatory')}</b>", styles['left']),
        Paragraph(
            f"Mob: {_esc(fields.signatory_phone or COMPANY['phone'])}"
            + (f" &nbsp;|&nbsp; {_esc(fields.signatory_email)}" if fields.signatory_email else ''),
            styles['small'],
        ),
    ]


def build_motor_pdf(fields: OfferLetterFields) -> bytes:
    styles = _styles()
    buf = io.BytesIO()
    story = []

    meta = Table(
        [[
            Paragraph(f"<b>REF:</b> {_esc(fields.offer_no or '—')}", styles['left']),
            Paragraph(f"<b>Date:</b> {_esc(fields.offer_date or '—')}", styles['meta']),
        ]],
        colWidths=[110 * mm, 65 * mm],
    )
    story.append(meta)
    story.append(Spacer(1, 8))
    story.append(Paragraph('To,', styles['left']))
    story.append(Paragraph(f"<b>{_esc(fields.client_name)}</b>", styles['left']))
    for line in str(fields.client_address or '').splitlines():
        if line.strip():
            story.append(Paragraph(_esc(line.strip()), styles['left']))
    if fields.kind_attn:
        story.append(Spacer(1, 4))
        story.append(Paragraph(f"<b>Kind Attn:</b> {_esc(fields.kind_attn)}", styles['left']))
    story.append(Spacer(1, 6))
    story.append(Paragraph(f"<b>Sub:</b> {_esc(fields.subject or 'Techno commercial offer')}", styles['left']))
    story.append(Spacer(1, 6))
    story.append(Paragraph('Dear Sir,', styles['left']))
    story.append(Paragraph(_esc(fields.intro_text), styles['body']))
    if fields.closing_text:
        story.append(Paragraph(_esc(fields.closing_text), styles['body']))

    story.append(Paragraph('<b>Scope of supply &amp; Basic Prices:</b>', styles['h2']))
    header = [
        Paragraph('<b>SL</b>', styles['cell_bold']),
        Paragraph('<b>DESCRIPTION</b>', styles['cell_bold']),
        Paragraph('<b>QTY</b>', styles['cell_bold']),
        Paragraph('<b>UOM</b>', styles['cell_bold']),
        Paragraph('<b>UNIT PRICE</b>', styles['cell_bold']),
        Paragraph('<b>TOTAL PRICE</b>', styles['cell_bold']),
    ]
    rows = [header]
    for i, item in enumerate(fields.line_items or [], 1):
        total = float(item.qty or 0) * float(item.unit_price or 0)
        rows.append([
            Paragraph(str(i), styles['cell']),
            Paragraph(_esc(item.description).replace('\n', '<br/>'), styles['cell']),
            Paragraph(str(item.qty), styles['cell']),
            Paragraph(_esc(item.uom or 'NOS'), styles['cell']),
            Paragraph(_money(item.unit_price), styles['cell']),
            Paragraph(_money(total), styles['cell']),
        ])
    if len(rows) == 1:
        rows.append([
            Paragraph('1', styles['cell']),
            Paragraph('—', styles['cell']),
            Paragraph('1', styles['cell']),
            Paragraph('NOS', styles['cell']),
            Paragraph(_money(0), styles['cell']),
            Paragraph(_money(0), styles['cell']),
        ])
    table = Table(rows, colWidths=[10 * mm, 78 * mm, 16 * mm, 16 * mm, 28 * mm, 28 * mm])
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e2e8f0')),
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#94a3b8')),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 4),
        ('RIGHTPADDING', (0, 0), (-1, -1), 4),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))
    story.append(table)
    story.append(Spacer(1, 10))
    story.extend(_commercial_block(fields, styles, include_packing=True))
    story.append(Spacer(1, 8))
    story.extend(_bank_block(styles))
    story.extend(_signoff(fields, styles))
    return _build_letterhead_pdf(buf, story)


def build_chemical_pdf(fields: OfferLetterFields) -> bytes:
    styles = _styles()
    buf = io.BytesIO()
    story = []

    # Cover
    story.append(Spacer(1, 8))
    story.append(Paragraph(_esc(fields.proposal_title or 'TECHNO & COMMERCIAL PROPOSAL'), styles['title']))
    story.append(Spacer(1, 20))
    story.append(Paragraph('SUBMITTED TO', styles['center_small']))
    story.append(Paragraph(f"<b>{_esc(fields.client_name)}</b>", styles['title']))
    for line in str(fields.client_address or '').splitlines():
        if line.strip():
            story.append(Paragraph(_esc(line.strip()), styles['center_small']))
    if fields.kind_attn:
        story.append(Spacer(1, 6))
        story.append(Paragraph(f"Kind Attn: {_esc(fields.kind_attn)}", styles['center_small']))
    story.append(Spacer(1, 16))
    story.append(Paragraph('SUBMITTED BY', styles['center_small']))
    contact_rows = [
        [Paragraph('<b>Contact Person</b>', styles['cell']), Paragraph(_esc(fields.contact_persons or fields.signatory_name), styles['cell'])],
        [Paragraph('<b>Phone Number</b>', styles['cell']), Paragraph(_esc(fields.signatory_phone or COMPANY['phone']), styles['cell'])],
        [Paragraph('<b>Email</b>', styles['cell']), Paragraph(_esc(fields.signatory_email or COMPANY['enquiry_email']), styles['cell'])],
        [Paragraph('<b>Offer No</b>', styles['cell']), Paragraph(_esc(fields.offer_no), styles['cell'])],
        [Paragraph('<b>Date</b>', styles['cell']), Paragraph(_esc(fields.offer_date), styles['cell'])],
        [Paragraph('<b>REV</b>', styles['cell']), Paragraph(_esc(fields.revision or '00'), styles['cell'])],
    ]
    meta = Table(contact_rows, colWidths=[45 * mm, 120 * mm])
    meta.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#ecfeff')),
        ('BOX', (0, 0), (-1, -1), 0.6, colors.HexColor('#06b6d4')),
        ('INNERGRID', (0, 0), (-1, -1), 0.3, colors.HexColor('#a5f3fc')),
        ('LEFTPADDING', (0, 0), (-1, -1), 6),
        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
    ]))
    story.append(meta)
    story.append(Spacer(1, 24))

    # Letter
    story.append(Paragraph(f"<b>{_esc(fields.client_name)}</b>", styles['left']))
    for line in str(fields.client_address or '').splitlines():
        if line.strip():
            story.append(Paragraph(_esc(line.strip()), styles['left']))
    if fields.kind_attn:
        story.append(Paragraph(f"<b>Kind Attn:</b> {_esc(fields.kind_attn)}", styles['left']))
    story.append(Spacer(1, 6))
    story.append(Paragraph(f"<b>Subject:</b> {_esc(fields.subject)}", styles['left']))
    story.append(Spacer(1, 4))
    story.append(Paragraph('Dear Sir,', styles['left']))
    story.append(Paragraph(_esc(fields.intro_text), styles['body']))
    if fields.closing_text:
        story.append(Paragraph(_esc(fields.closing_text), styles['body']))
    story.append(Spacer(1, 8))
    story.append(Paragraph('With Regards,', styles['left']))
    story.append(Paragraph(f"<b>FOR {_esc(COMPANY['name'])}</b>", styles['left']))
    story.append(Paragraph(_esc(fields.signatory_name or 'Authorized Signatory'), styles['left']))
    story.append(Paragraph(
        f"PH No: {_esc(fields.signatory_phone or COMPANY['phone'])} &nbsp;|&nbsp; "
        f"Email: {_esc(fields.signatory_email or COMPANY['enquiry_email'])}",
        styles['small'],
    ))

    # Executive summary / features
    story.append(Spacer(1, 10))
    story.append(Paragraph('EXECUTIVE SUMMARY', styles['h2']))
    story.append(Paragraph('<b>OUR AIM</b>', styles['bold']))
    aims = [
        'We have identified and would like you as one of our key business partners.',
        'We shall work in closer partnership.',
        'To build up a mutually beneficial longer-lasting business relationship.',
        'Give cost effective treatment program for trouble free continuous running of your plant.',
    ]
    for a in aims:
        story.append(Paragraph(f'• {_esc(a)}', styles['left']))
    story.append(Spacer(1, 6))
    story.append(Paragraph('<b>FEATURES OF OUR OFFER</b>', styles['bold']))
    feats = [
        'Saves Water (High COC)',
        'Keep Condenser, Scale & Corrosion free at high delta T',
        'Prevents microbiological fouling',
        'Moderate cost, no hidden aspects',
        'Advanced product technology with proven application capability',
        'Onsite analysis tools and trained technical manpower for site monitoring',
        'Round the clock support for start up and recovery procedures',
    ]
    for f in feats:
        story.append(Paragraph(f'• {_esc(f)}', styles['left']))

    story.append(Spacer(1, 8))
    story.append(Paragraph('INDION CHEMICAL TREATMENT RECOMMENDATION', styles['h2']))
    story.append(Paragraph(
        'Our recommendations are based on the make-up water analysis. As the system is new, '
        'pre-cleaning and initial filling is to be done to make the system free of loose suspended '
        'and deposited matters. Regular treatment program:',
        styles['body'],
    ))

    dose_header = [
        Paragraph('<b>Product</b>', styles['cell_bold']),
        Paragraph('<b>ppm</b>', styles['cell_bold']),
        Paragraph('<b>Freq</b>', styles['cell_bold']),
        Paragraph('<b>Function</b>', styles['cell_bold']),
        Paragraph('<b>Qty/Dose</b>', styles['cell_bold']),
        Paragraph('<b>Pack</b>', styles['cell_bold']),
    ]
    dose_rows = [dose_header]
    for p in fields.products or []:
        dose_rows.append([
            Paragraph(_esc(p.product), styles['cell']),
            Paragraph(_esc(p.ppm), styles['cell']),
            Paragraph(_esc(p.freq), styles['cell']),
            Paragraph(_esc(p.function), styles['cell']),
            Paragraph(_esc(p.qty_per_dose), styles['cell']),
            Paragraph(_esc(p.pack_size), styles['cell']),
        ])
    if len(dose_rows) == 1:
        dose_rows.append([Paragraph('—', styles['cell'])] * 6)
    dose_table = Table(dose_rows, colWidths=[35 * mm, 16 * mm, 18 * mm, 50 * mm, 22 * mm, 20 * mm])
    dose_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e2e8f0')),
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#94a3b8')),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 3),
        ('RIGHTPADDING', (0, 0), (-1, -1), 3),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ]))
    story.append(dose_table)
    story.append(Paragraph(
        'Note: Purchase order must be placed in multiples of the standard pack size.',
        styles['small'],
    ))

    # Price schedule
    story.append(Spacer(1, 10))
    story.append(Paragraph('PRICE SCHEDULE &amp; COMMERCIAL TERMS &amp; CONDITIONS', styles['h2']))
    price_header = [
        Paragraph('<b>PRODUCT</b>', styles['cell_bold']),
        Paragraph('<b>UOM</b>', styles['cell_bold']),
        Paragraph('<b>QNT</b>', styles['cell_bold']),
        Paragraph('<b>PRICE / KG</b>', styles['cell_bold']),
        Paragraph('<b>COST/DAY</b>', styles['cell_bold']),
        Paragraph('<b>COST/MONTH</b>', styles['cell_bold']),
    ]
    price_rows = [price_header]
    day_total = 0.0
    month_total = 0.0
    for p in fields.products or []:
        day = float(p.cost_per_day or 0)
        month = float(p.cost_per_month or 0)
        if not day and p.price_per_kg and p.qty_per_dose:
            try:
                day = float(p.price_per_kg) * float(re.sub(r'[^0-9.]', '', p.qty_per_dose) or 0)
            except ValueError:
                day = 0.0
        if not month:
            month = day * 30
        day_total += day
        month_total += month
        price_rows.append([
            Paragraph(_esc(p.product), styles['cell']),
            Paragraph('KG', styles['cell']),
            Paragraph(_esc(p.qty_per_dose), styles['cell']),
            Paragraph(_money(p.price_per_kg), styles['cell']),
            Paragraph(_money(day), styles['cell']),
            Paragraph(_money(month), styles['cell']),
        ])
    price_rows.append([
        Paragraph('<b>TOTAL MONTHLY / DAILY COST</b>', styles['cell_bold']),
        Paragraph('', styles['cell']),
        Paragraph('', styles['cell']),
        Paragraph('', styles['cell']),
        Paragraph(f'<b>{_money(day_total)}</b>', styles['cell_bold']),
        Paragraph(f'<b>{_money(month_total)}</b>', styles['cell_bold']),
    ])
    price_table = Table(price_rows, colWidths=[45 * mm, 16 * mm, 22 * mm, 28 * mm, 28 * mm, 32 * mm])
    price_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e2e8f0')),
        ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#f1f5f9')),
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#94a3b8')),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('LEFTPADDING', (0, 0), (-1, -1), 3),
        ('RIGHTPADDING', (0, 0), (-1, -1), 3),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('SPAN', (0, -1), (3, -1)),
    ]))
    story.append(price_table)
    story.append(Spacer(1, 8))
    story.extend(_commercial_block(fields, styles, include_packing=False))
    story.extend(_signoff(fields, styles))

    return _build_letterhead_pdf(buf, story)


def build_offer_pdf(fields: OfferLetterFields) -> bytes:
    tid = (fields.template_id or '').strip().lower()
    if tid == 'motor':
        return build_motor_pdf(fields)
    if tid == 'chemical':
        return build_chemical_pdf(fields)
    raise ValueError('Unknown offer template')


def _safe_filename(offer_no: str, template_id: str) -> str:
    base = re.sub(r'[^A-Za-z0-9._-]+', '-', (offer_no or template_id or 'offer').strip())[:80] or 'offer'
    return f'{base}.pdf'


def _revision_matches(revision: dict, revision_id: str) -> bool:
    key = str(revision_id or '')
    if not key or not isinstance(revision, dict):
        return False
    return str(revision.get('id') or '') == key or str(revision.get('offer_no') or '') == key


def _saved_offer_letter(revision: dict) -> Optional[dict]:
    saved = revision.get('offer_letter') if isinstance(revision, dict) else None
    return saved if isinstance(saved, dict) else None


def _revision_offer_files(revision: dict) -> List[dict]:
    rows = revision.get('attachments') if isinstance(revision.get('attachments'), list) else []
    files = [row for row in rows if isinstance(row, dict) and str(row.get('file_url') or row.get('url') or '').strip()]
    if not files and isinstance(revision.get('attachment'), dict) and revision['attachment'].get('file_url'):
        files = [revision['attachment']]
    return files


def _file_mime(filename: str) -> str:
    lower = str(filename or '').lower()
    if lower.endswith('.pdf'):
        return 'application/pdf'
    if lower.endswith('.png'):
        return 'image/png'
    if lower.endswith('.jpg') or lower.endswith('.jpeg'):
        return 'image/jpeg'
    if lower.endswith('.webp'):
        return 'image/webp'
    if lower.endswith('.doc'):
        return 'application/msword'
    if lower.endswith('.docx'):
        return 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    if lower.endswith('.xls'):
        return 'application/vnd.ms-excel'
    if lower.endswith('.xlsx'):
        return 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    return 'application/octet-stream'


def _read_offer_file_bytes(file_url: str) -> bytes:
    from urllib.parse import urlparse
    from server import S3_BUCKET_NAME, USE_S3, s3_client

    url = str(file_url or '').strip()
    if not url:
        raise HTTPException(status_code=400, detail='Offer file is missing')
    if USE_S3 and s3_client and S3_BUCKET_NAME and S3_BUCKET_NAME in url:
        key = (urlparse(url).path or '').lstrip('/')
        if not key:
            raise HTTPException(status_code=400, detail='Could not read the attached offer file')
        obj = s3_client.get_object(Bucket=S3_BUCKET_NAME, Key=key)
        return obj['Body'].read()
    path = Path(url)
    if path.exists() and path.is_file():
        return path.read_bytes()
    raise HTTPException(status_code=503, detail='Could not read the attached offer file')


def _store_offer_letter(revision: dict, fields: OfferLetterFields, to_email: str, cc_email: Optional[str], subject: str, message: str) -> dict:
    revision['offer_letter'] = {
        'fields': fields.model_dump(),
        'to_email': to_email or '',
        'cc_email': cc_email or '',
        'subject': subject or '',
        'message': message or '',
        'updated_at': datetime.now().isoformat(),
    }
    return revision


# ---------------------------------------------------------------- prefill

def prefill_fields(lead, revision: dict, template_id: str, sender_name: str, sender_email: str, customer=None) -> OfferLetterFields:
    tid = (template_id or 'motor').strip().lower()
    contacts = _parse_contacts(getattr(lead, 'contacts', None))
    attn = ''
    for c in contacts:
        name = str(c.get('name') or '').strip()
        if name:
            desig = str(c.get('designation') or '').strip()
            attn = f'{name} ({desig})' if desig else name
            break
    if not attn:
        attn = str(getattr(lead, 'contact_name', '') or '').strip()

    address_parts = []
    if customer is not None:
        for part in (
            getattr(customer, 'address_line', None),
            getattr(customer, 'city', None),
            getattr(customer, 'state', None),
            getattr(customer, 'pincode', None),
        ):
            if str(part or '').strip():
                address_parts.append(str(part).strip())
    client_address = '\n'.join(address_parts)

    offer_no = str(revision.get('offer_no') or '').strip()
    offer_date = str(revision.get('recorded_at') or '').strip()
    if offer_date and 'T' in offer_date:
        offer_date = offer_date[:10]
    if offer_date and re.match(r'\d{4}-\d{2}-\d{2}', offer_date):
        try:
            offer_date = datetime.strptime(offer_date, '%Y-%m-%d').strftime('%d %b %Y')
        except ValueError:
            pass

    company = str(getattr(lead, 'company', '') or '').strip()
    product_hint = str(getattr(lead, 'brief_of_enquiry', None) or getattr(lead, 'notes', '') or '').strip()
    offer_value = revision.get('offer_value')
    snapshot = revision.get('bom_snapshot') if isinstance(revision.get('bom_snapshot'), dict) else {}
    lines = snapshot.get('lines') if isinstance(snapshot.get('lines'), list) else []

    if tid == 'chemical':
        products = []
        for line in lines[:8]:
            if not isinstance(line, dict):
                continue
            name = str(line.get('item_name') or '').strip()
            if not name:
                continue
            amount = float(line.get('selling') or line.get('amount') or 0)
            products.append(ChemicalProduct(
                product=name,
                ppm='',
                freq='Daily',
                function='',
                qty_per_dose='',
                pack_size='30.0',
                price_per_kg=amount,
                cost_per_day=0,
                cost_per_month=0,
            ))
        if not products:
            products = [
                ChemicalProduct(product='INDION 2570', ppm='8', freq='Daily', function='Sludge Conditioner', qty_per_dose='0.32', pack_size='30.0', price_per_kg=0),
                ChemicalProduct(product='INDION 2586', ppm='10', freq='Daily', function='Carbonate Based', qty_per_dose='0.38', pack_size='30.0', price_per_kg=0),
            ]
        subject = product_hint or f'Proposal for boiler water treatment Chemicals'
        return OfferLetterFields(
            template_id='chemical',
            offer_no=offer_no,
            offer_date=offer_date,
            revision='00',
            client_name=company,
            client_address=client_address,
            kind_attn=attn,
            subject=subject,
            proposal_title='TECHNO & COMMERCIAL PROPOSAL FOR BOILER WATER TREATMENT CHEMICAL',
            intro_text=(
                'With reference to the discussion with you, we are pleased to submit our Techno & Commercial '
                'proposal for your boiler water treatment chemicals. We hope that you will find this in line '
                'with your requirements; however in case of any clarifications please feel free to contact us.'
            ),
            closing_text='We are looking forward to your valued purchase order.',
            products=products,
            price_basis='Above mentioned price Ex Bhubaneswar',
            taxes='GST @18% Extra on above quoted price.',
            freight="Will be in customer's Scope from our godown to your site.",
            payment_terms='30% advance along with the PO, Balance against Performa Invoice material prior to dispatch.',
            validity='Validity of this offer is for 15 Days. After the same period request to reconfirm the price.',
            signatory_name=sender_name,
            signatory_phone=COMPANY['phone'],
            signatory_email=sender_email or COMPANY['enquiry_email'],
            contact_persons=sender_name,
        )

    # motor
    line_items = []
    for line in lines[:12]:
        if not isinstance(line, dict):
            continue
        name = str(line.get('item_name') or '').strip()
        if not name:
            continue
        price = float(line.get('selling') or line.get('amount') or 0)
        line_items.append(OfferLineItem(description=name, qty=1, uom='NOS', unit_price=price))
    if not line_items:
        desc = product_hint or 'Supply as per enquiry'
        price = float(offer_value or 0)
        line_items = [OfferLineItem(description=desc, qty=1, uom='NOS', unit_price=price)]
    subject = f'Techno commercial offer for supply of {product_hint or "equipment"}'
    return OfferLetterFields(
        template_id='motor',
        offer_no=offer_no,
        offer_date=offer_date,
        client_name=company,
        client_address=client_address,
        kind_attn=attn,
        subject=subject,
        intro_text=(
            f'Thanks for your valuable enquiry for {product_hint or "the required items"}. '
            'With reference to your enquiry find the attached techno-commercial offer for your kind consideration.'
        ),
        closing_text=(
            'Hope this will fulfil your requirement. Also, we request you to revert us for any further '
            'discussion/ clarification in respect of this offer.'
        ),
        line_items=line_items,
        signatory_name=sender_name,
        signatory_phone=COMPANY['phone'],
        signatory_email=sender_email or COMPANY['email'],
    )


# ---------------------------------------------------------------- routes

def mount_offer_letter_routes(api_router: APIRouter) -> None:
    from server import (  # noqa: WPS433
        CustomerModel, LeadModel, UserModel, _customer_best_email, _lead_sender_identity,
        _parse_workflow_payload_raw, _serialize_workflow_payload, can_edit_lead, get_db,
        require_leads_access, send_email, upload_to_s3,
    )

    @api_router.get('/leads/{lead_id}/offer-letter/templates')
    def list_offer_templates(
        lead_id: str,
        current_user: UserModel = Depends(require_leads_access),
        db: Session = Depends(get_db),
    ):
        lead = db.query(LeadModel).filter(LeadModel.id == lead_id).first()
        if not lead:
            raise HTTPException(status_code=404, detail='Lead not found')
        return {'templates': TEMPLATES}

    @api_router.post('/leads/{lead_id}/offer-letter/draft')
    def draft_offer_letter(
        lead_id: str,
        body: OfferLetterDraftRequest,
        current_user: UserModel = Depends(require_leads_access),
        db: Session = Depends(get_db),
    ):
        lead = db.query(LeadModel).filter(LeadModel.id == lead_id).first()
        if not lead:
            raise HTTPException(status_code=404, detail='Lead not found')
        template_ids = {t['id'] for t in TEMPLATES}
        requested_template = str(body.template_id or '').strip().lower() or None
        if requested_template and requested_template not in template_ids:
            raise HTTPException(status_code=400, detail='Unknown template')
        payload = _parse_workflow_payload_raw(lead.workflow_payload) or {}
        revisions = payload.get('offer_revisions') if isinstance(payload.get('offer_revisions'), list) else []
        revision = next((r for r in revisions if _revision_matches(r, body.revision_id)), None)
        if not revision:
            raise HTTPException(status_code=404, detail='Offer revision not found — record the offer in the log first')
        customer = None
        if lead.customer_id:
            customer = db.query(CustomerModel).filter(CustomerModel.id == lead.customer_id).first()
        sender_name, sender_email = _lead_sender_identity(db, lead, current_user)
        saved = _saved_offer_letter(revision) or {}
        saved_fields = saved.get('fields') if isinstance(saved.get('fields'), dict) else None
        saved_template = str((saved_fields or {}).get('template_id') or '').strip().lower()
        use_saved = bool(saved_fields) and (requested_template is None or requested_template == saved_template)
        if use_saved:
            fields = OfferLetterFields(**saved_fields)
        else:
            fields = prefill_fields(lead, revision, requested_template or 'motor', sender_name, sender_email, customer)
        to_email = str(saved.get('to_email') or lead.email or '').strip()
        if not to_email or '@' not in to_email:
            for c in _parse_contacts(lead.contacts):
                em = str(c.get('email') or '').strip()
                if em and '@' in em:
                    to_email = em
                    break
        if (not to_email or '@' not in to_email) and lead.customer_id:
            to_email = _customer_best_email(db, lead.customer_id, None) or ''
        subject = str(saved.get('subject') or '').strip() or f"Offer {fields.offer_no or ''} — {fields.client_name or lead.company or 'client'}".strip(' —')
        message = str(saved.get('message') or '').strip() or (
            f"Dear Sir/Madam,\n\nPlease find attached our offer {fields.offer_no or ''}.\n\n"
            f"Regards,\n{sender_name}\n{COMPANY['name']}"
        )
        return {
            'fields': fields.model_dump(),
            'to_email': to_email,
            'cc_email': str(saved.get('cc_email') or sender_email or '').strip(),
            'subject': subject,
            'message': message,
            'saved': use_saved,
            'attachments': [
                {
                    'id': row.get('id'),
                    'file_name': row.get('file_name') or row.get('name') or 'Offer attachment',
                    'file_url': row.get('file_url') or row.get('url'),
                    'source': row.get('source') or '',
                }
                for row in _revision_offer_files(revision)
            ],
            'sender_name': sender_name,
            'sender_email': sender_email,
            'templates': TEMPLATES,
        }

    @api_router.post('/leads/{lead_id}/offer-letter/save')
    def save_offer_letter(
        lead_id: str,
        body: OfferLetterSaveRequest,
        current_user: UserModel = Depends(require_leads_access),
        db: Session = Depends(get_db),
    ):
        lead = db.query(LeadModel).filter(LeadModel.id == lead_id).first()
        if not lead:
            raise HTTPException(status_code=404, detail='Lead not found')
        if not can_edit_lead(lead, current_user, db):
            raise HTTPException(status_code=403, detail='You can only edit offers for leads you work on')
        if body.fields.template_id not in {t['id'] for t in TEMPLATES}:
            raise HTTPException(status_code=400, detail='Unknown template')
        payload = _parse_workflow_payload_raw(lead.workflow_payload) or {}
        revisions = payload.get('offer_revisions') if isinstance(payload.get('offer_revisions'), list) else []
        rev_idx = next((i for i, r in enumerate(revisions) if _revision_matches(r, body.revision_id)), -1)
        if rev_idx < 0:
            raise HTTPException(status_code=404, detail='Offer revision not found — record the offer in the log first')
        rev = dict(revisions[rev_idx])
        _store_offer_letter(
            rev,
            body.fields,
            str(body.to_email or '').strip(),
            str(body.cc_email or '').strip() or None,
            str(body.subject or '').strip(),
            str(body.message or '').strip(),
        )
        revisions[rev_idx] = rev
        payload['offer_revisions'] = revisions
        lead.workflow_payload = _serialize_workflow_payload(payload)
        lead.updated_at = datetime.now()
        db.commit()
        return {
            'message': 'Offer template saved',
            'revision': rev,
            'offer_revisions': revisions,
        }

    @api_router.post('/leads/{lead_id}/offer-letter/preview')
    def preview_offer_letter(
        lead_id: str,
        body: OfferLetterPreviewRequest,
        current_user: UserModel = Depends(require_leads_access),
        db: Session = Depends(get_db),
    ):
        lead = db.query(LeadModel).filter(LeadModel.id == lead_id).first()
        if not lead:
            raise HTTPException(status_code=404, detail='Lead not found')
        try:
            pdf = build_offer_pdf(body.fields)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        filename = _safe_filename(body.fields.offer_no, body.fields.template_id)
        return StreamingResponse(
            io.BytesIO(pdf),
            media_type='application/pdf',
            headers={'Content-Disposition': f'inline; filename="{filename}"'},
        )

    @api_router.post('/leads/{lead_id}/offer-letter/send')
    def send_offer_letter(
        lead_id: str,
        body: OfferLetterSendRequest,
        current_user: UserModel = Depends(require_leads_access),
        db: Session = Depends(get_db),
    ):
        lead = db.query(LeadModel).filter(LeadModel.id == lead_id).first()
        if not lead:
            raise HTTPException(status_code=404, detail='Lead not found')
        if not can_edit_lead(lead, current_user, db):
            raise HTTPException(status_code=403, detail='You can only send offers for leads you work on')

        to_email = str(body.to_email or '').strip()
        if not to_email or '@' not in to_email:
            raise HTTPException(status_code=400, detail='Enter a valid client email address')

        payload = _parse_workflow_payload_raw(lead.workflow_payload) or {}
        revisions = payload.get('offer_revisions') if isinstance(payload.get('offer_revisions'), list) else []
        rev_idx = next((i for i, r in enumerate(revisions) if _revision_matches(r, body.revision_id)), -1)
        if rev_idx < 0:
            raise HTTPException(status_code=404, detail='Offer revision not found — record the offer in the log first')

        sender_name, sender_email = _lead_sender_identity(db, lead, current_user)
        rev = dict(revisions[rev_idx])
        attachment = None
        if body.send_attached:
            files = _revision_offer_files(rev)
            chosen = None
            if body.attachment_id:
                chosen = next((row for row in files if str(row.get('id') or '') == str(body.attachment_id)), None)
            if chosen is None:
                chosen = next((row for row in reversed(files) if str(row.get('source') or '') != 'offer_letter_email'), None)
            if chosen is None and files:
                chosen = files[-1]
            if not chosen:
                raise HTTPException(status_code=400, detail='Attach the offer file first, then send that same offer')
            file_url = str(chosen.get('file_url') or chosen.get('url') or '').strip()
            filename = str(chosen.get('file_name') or chosen.get('name') or 'offer').strip() or 'offer'
            pdf = _read_offer_file_bytes(file_url)
            mime = str(chosen.get('file_type') or '').strip() or _file_mime(filename)
        else:
            if body.fields is None:
                raise HTTPException(status_code=400, detail='Edit the offer template before sending')
            try:
                pdf = build_offer_pdf(body.fields)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            filename = _safe_filename(body.fields.offer_no, body.fields.template_id)
            mime = 'application/pdf'
            file_url = upload_to_s3(pdf, f'offer_{uuid.uuid4().hex}.pdf', folder='lead_offer_letters')
            if not file_url:
                raise HTTPException(status_code=503, detail='Could not store the generated PDF. Try again in a moment.')
            attachment = {
                'id': str(uuid.uuid4()),
                'file_url': file_url,
                'file_name': filename,
                'file_type': 'application/pdf',
                'file_size': len(pdf),
                'uploaded_by_name': sender_name,
                'uploaded_at': datetime.now().isoformat(),
                'source': 'offer_letter_email',
                'template_id': body.fields.template_id,
                'sent_to': to_email,
            }

        offer_no = (body.fields.offer_no if body.fields else '') or rev.get('offer_no') or ''
        client_name = (body.fields.client_name if body.fields else '') or lead.company
        subject = str(body.subject or '').strip() or f"Offer {offer_no} — {client_name}".strip(' —')
        message = str(body.message or '').strip() or (
            f"Dear Sir/Madam,\n\nPlease find attached our offer {offer_no}.\n\n"
            f"Regards,\n{sender_name}\n{COMPANY['name']}"
        )
        html_body = (
            '<html><body style="font-family:Arial,sans-serif;font-size:14px;color:#0f172a">'
            + ''.join(f'<p>{_esc(line) if line else "&nbsp;"}</p>' for line in message.splitlines())
            + f'<p style="color:#64748b;font-size:12px">Attachment: {_esc(filename)}</p>'
            + '</body></html>'
        )
        cc = []
        if body.cc_email and '@' in body.cc_email:
            cc.append(body.cc_email.strip())
        if sender_email and '@' in sender_email:
            cc.append(sender_email)

        ok, err = send_email(
            to_email,
            subject,
            html_body,
            is_html=True,
            reply_to=sender_email or None,
            cc=cc or None,
            from_name=sender_name,
            attachments=[(filename, pdf, mime)],
        )
        if not ok:
            raise HTTPException(status_code=503, detail=err or 'Could not send the email. Check SMTP settings on the server.')

        if attachment:
            atts = list(rev.get('attachments') or [])
            atts.append(attachment)
            rev['attachments'] = atts
        if body.fields is not None:
            _store_offer_letter(
                rev,
                body.fields,
                to_email,
                str(body.cc_email or '').strip() or None,
                subject,
                message,
            )
        rev['last_offer_email'] = {
            'to': to_email,
            'subject': subject,
            'sent_at': datetime.now().isoformat(),
            'sent_by': sender_name,
            'template_id': body.fields.template_id if body.fields else 'attached',
            'file_url': file_url,
            'file_name': filename,
            'sent_as_attached': bool(body.send_attached),
        }
        revisions[rev_idx] = rev
        payload['offer_revisions'] = revisions
        lead.workflow_payload = _serialize_workflow_payload(payload)
        lead.updated_at = datetime.now()
        db.commit()
        return {
            'message': f'Offer emailed to {to_email}',
            'attachment': attachment,
            'revision': rev,
            'offer_revisions': revisions,
        }
