"""Outstanding balances from clients (Tally "Bills Receivable" export).

* `parse_bills_receivable` reads the Tally sheet: party -> pending bills -> vouchers.
* Each pending bill is one record. Staff map it to a ledger customer and attach documents.
* Importing again updates amounts, keeps mappings and attachments, and marks bills that
  are no longer in the file as Cleared.
"""
from __future__ import annotations

import io
import json
import logging
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel
from sqlalchemy import Column, DateTime, Float, Integer, String, Text, func
from sqlalchemy.orm import Session

PERMISSION_KEY = 'outstanding'
SETTING_LAST_IMPORT = 'outstanding_last_import'

# Dropdown choices for an attachment name. "other" lets the user type the name.
ATTACHMENT_TYPES: Dict[str, str] = {
    'invoice': 'Invoice',
    'purchase_order': 'Purchase Order',
    'receive_copy': 'Receive Copy',
    'service_note': 'Service Note',
    'other': 'Other',
}
ALLOWED_EXTENSIONS = {
    '.pdf', '.jpg', '.jpeg', '.png', '.webp', '.gif',
    '.doc', '.docx', '.xls', '.xlsx',
}
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_IMPORT_BYTES = 15 * 1024 * 1024
MAX_CUSTOM_NAME = 100

OutstandingBillModel = None
OutstandingTxnModel = None
OutstandingAttachmentModel = None


def setup(Base) -> None:
    """Define the tables on the app's declarative base (created by `create_all`)."""
    global OutstandingBillModel, OutstandingTxnModel, OutstandingAttachmentModel

    class _Bill(Base):
        __tablename__ = 'outstanding_bills'
        id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
        party_name = Column(String(255), index=True, nullable=False)
        bill_ref = Column(String(100), index=True, nullable=False)
        bill_date = Column(String(10), nullable=True)  # YYYY-MM-DD
        pending_amount = Column(Float, default=0)
        status = Column(String(20), default='Open', index=True)  # Open | Cleared
        # Ledger customer picked by staff (customers.id). Name/code are read live.
        customer_id = Column(String(36), nullable=True, index=True)
        mapped_by_name = Column(String(255), nullable=True)
        mapped_at = Column(DateTime, nullable=True)
        last_seen_at = Column(DateTime, nullable=True)
        cleared_at = Column(DateTime, nullable=True)
        created_at = Column(DateTime, default=datetime.now)
        updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    class _Txn(Base):
        __tablename__ = 'outstanding_transactions'
        id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
        bill_id = Column(String(36), index=True, nullable=False)
        seq = Column(Integer, default=0)
        txn_date = Column(String(10), nullable=True)
        voucher_type = Column(String(100), nullable=True)
        voucher_ref = Column(String(100), nullable=True)
        amount = Column(Float, default=0)

    class _Attachment(Base):
        __tablename__ = 'outstanding_attachments'
        id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
        bill_id = Column(String(36), index=True, nullable=False)
        attachment_type = Column(String(30), nullable=False)
        attachment_name = Column(String(255), nullable=False)
        file_name = Column(String(255), nullable=True)
        url = Column(Text, nullable=False)
        uploaded_by_name = Column(String(255), nullable=True)
        created_at = Column(DateTime, default=datetime.now)

    OutstandingBillModel = _Bill
    OutstandingTxnModel = _Txn
    OutstandingAttachmentModel = _Attachment


# ---------------------------------------------------------------- parsing

def _has(value: Any) -> bool:
    return value is not None and str(value).strip() != ''


def _text(value: Any) -> str:
    return ' '.join(str(value).split()) if _has(value) else ''


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return round(float(value), 2)
    s = str(value).strip().replace(',', '')
    if not s:
        return None
    try:
        return round(float(s), 2)
    except ValueError:
        return None


def _iso_date(value: Any) -> Optional[str]:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    s = str(value or '').strip()
    for fmt in ('%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y', '%d-%b-%Y', '%d-%b-%y', '%d.%m.%Y'):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def parse_bills_receivable(content: bytes) -> Dict[str, Any]:
    """Parse a Tally "Pending Bills" sheet.

    Row shapes (columns A..G):
      party      : C = party name, nothing else
      bill       : A = bill date, B = reference, G = pending amount
      voucher    : A = date, C = type (TAX INVOICE / Receipt / ...), D = voucher no, E = amount
      party total: only G
    """
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(content), data_only=True)
    except Exception as exc:
        raise ValueError('This file is not a readable Excel (.xlsx) workbook') from exc
    ws = wb.worksheets[0]

    parties: List[Dict[str, Any]] = []
    warnings: List[str] = []
    party: Optional[Dict[str, Any]] = None
    bill: Optional[Dict[str, Any]] = None

    for row_no, row in enumerate(ws.iter_rows(min_row=1, values_only=True), start=1):
        a, b, c, d, e, _f, g = (list(row) + [None] * 7)[:7]

        if _has(a) and _has(b) and not _has(c) and _num(g) is not None:
            if party is None:
                warnings.append(f'Row {row_no}: bill {_text(b)} appears before any party name; skipped')
                continue
            bill = {
                'bill_ref': _text(b),
                'bill_date': _iso_date(a),
                'pending_amount': _num(g),
                'transactions': [],
            }
            party['bills'].append(bill)
        elif _has(a) and not _has(b) and _has(c) and _num(e) is not None:
            if bill is None:
                warnings.append(f'Row {row_no}: voucher {_text(c)} appears before any bill; skipped')
                continue
            bill['transactions'].append({
                'txn_date': _iso_date(a),
                'voucher_type': _text(c),
                'voucher_ref': _text(d),
                'amount': _num(e),
            })
        elif not _has(a) and not _has(b) and _has(c) and not _has(e) and _num(g) is None:
            party = {'party_name': _text(c), 'bills': [], 'total': None}
            parties.append(party)
            bill = None
        elif not _has(a) and not _has(b) and not _has(c) and _num(g) is not None and party is not None:
            party['total'] = _num(g)

    parties = [p for p in parties if p['bills']]
    for p in parties:
        got = round(sum(x['pending_amount'] or 0 for x in p['bills']), 2)
        if p['total'] is not None and abs(got - p['total']) > 0.01:
            warnings.append(
                f"{p['party_name']}: bills add up to {got:,.2f} but the sheet total is {p['total']:,.2f}"
            )
    return {'parties': parties, 'warnings': warnings}


# ---------------------------------------------------------------- helpers

def _norm(value: Optional[str]) -> str:
    return ' '.join(str(value or '').split()).lower()


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt else None


def _file_ext(name: str) -> str:
    return Path(name or '').suffix.lower()


def _clean_name(name: str) -> str:
    return Path(name or 'file').name.replace('..', '_').replace('/', '_').replace('\\', '_') or 'file'


# ---------------------------------------------------------------- routes

class MapCustomerBody(BaseModel):
    customer_id: Optional[str] = None
    apply_to_party: bool = False


def mount_outstanding_routes(api_router) -> None:
    from server import (  # noqa: WPS433 - server.py mounts this module at its very end
        CustomerModel, UserModel, _customer_delete_attachment_files,
        app_setting_get, app_setting_set, get_db, require_permission, upload_to_s3,
    )

    Bill = OutstandingBillModel
    Txn = OutstandingTxnModel
    Att = OutstandingAttachmentModel
    guard = require_permission(PERMISSION_KEY)

    def _actor_name(user: UserModel) -> str:
        return (getattr(user, 'name', None) or getattr(user, 'email', None) or 'User')

    def _customer_info(db: Session, ids: List[str]) -> Dict[str, Dict[str, Any]]:
        ids = sorted({i for i in ids if i})
        if not ids:
            return {}
        rows = db.query(CustomerModel).filter(CustomerModel.id.in_(ids)).all()
        return {
            r.id: {
                'id': r.id,
                'customer_id': r.customer_id,
                'company_name': r.company_name,
                'phone': r.phone,
                'email': r.email,
                'contact_person_name': r.contact_person_name,
            }
            for r in rows
        }

    def _serialize(bills: List[Any], db: Session) -> List[Dict[str, Any]]:
        if not bills:
            return []
        bill_ids = [b.id for b in bills]
        txns: Dict[str, List[Dict[str, Any]]] = {}
        atts: Dict[str, List[Dict[str, Any]]] = {}
        for i in range(0, len(bill_ids), 500):
            chunk = bill_ids[i:i + 500]
            for t in db.query(Txn).filter(Txn.bill_id.in_(chunk)).order_by(Txn.seq.asc()).all():
                txns.setdefault(t.bill_id, []).append({
                    'id': t.id,
                    'txn_date': t.txn_date,
                    'voucher_type': t.voucher_type,
                    'voucher_ref': t.voucher_ref,
                    'amount': t.amount,
                })
            for x in db.query(Att).filter(Att.bill_id.in_(chunk)).order_by(Att.created_at.asc()).all():
                atts.setdefault(x.bill_id, []).append({
                    'id': x.id,
                    'attachment_type': x.attachment_type,
                    'attachment_name': x.attachment_name,
                    'file_name': x.file_name,
                    'url': x.url,
                    'uploaded_by_name': x.uploaded_by_name,
                    'created_at': _iso(x.created_at),
                })
        customers = _customer_info(db, [b.customer_id for b in bills])
        return [{
            'id': b.id,
            'party_name': b.party_name,
            'bill_ref': b.bill_ref,
            'bill_date': b.bill_date,
            'pending_amount': b.pending_amount or 0,
            'status': b.status or 'Open',
            'customer': customers.get(b.customer_id) if b.customer_id else None,
            'mapped_by_name': b.mapped_by_name,
            'mapped_at': _iso(b.mapped_at),
            'cleared_at': _iso(b.cleared_at),
            'transactions': txns.get(b.id, []),
            'attachments': atts.get(b.id, []),
        } for b in bills]

    def _get_bill(db: Session, bill_id: str):
        bill = db.query(Bill).filter(Bill.id == bill_id).first()
        if not bill:
            raise HTTPException(status_code=404, detail='Outstanding record not found')
        return bill

    def _last_import(db: Session) -> Optional[Dict[str, Any]]:
        raw = app_setting_get(db, SETTING_LAST_IMPORT)
        if not raw:
            return None
        try:
            return json.loads(raw)
        except Exception:
            return None

    @api_router.get('/outstanding')
    def list_outstanding(
        status: str = Query('Open', description='Open, Cleared or All'),
        current_user: UserModel = Depends(guard),
        db: Session = Depends(get_db),
    ):
        q = db.query(Bill)
        wanted = (status or 'Open').strip().lower()
        if wanted in ('open', 'cleared'):
            q = q.filter(Bill.status == wanted.capitalize())
        bills = q.order_by(func.lower(Bill.party_name).asc(), Bill.bill_date.asc(), Bill.bill_ref.asc()).all()
        return {
            'bills': _serialize(bills, db),
            'attachment_types': [{'value': k, 'label': v} for k, v in ATTACHMENT_TYPES.items()],
            'last_import': _last_import(db),
        }

    @api_router.post('/outstanding/import')
    def import_outstanding(
        file: UploadFile = File(...),
        current_user: UserModel = Depends(guard),
        db: Session = Depends(get_db),
    ):
        if _file_ext(file.filename or '') not in ('.xlsx', '.xlsm'):
            raise HTTPException(status_code=400, detail='Upload the Tally outstanding sheet as an .xlsx file')
        content = file.file.read()
        if not content:
            raise HTTPException(status_code=400, detail='The file is empty')
        if len(content) > MAX_IMPORT_BYTES:
            raise HTTPException(status_code=400, detail='The file must be 15 MB or smaller')
        try:
            parsed = parse_bills_receivable(content)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        parties = parsed['parties']
        if not parties:
            raise HTTPException(
                status_code=400,
                detail='No pending bills found. Use the Tally "Bills Receivable / Pending Bills" export.',
            )

        now = datetime.now()
        existing = {(_norm(b.party_name), _norm(b.bill_ref)): b for b in db.query(Bill).all()}
        # Customer already mapped for each party, so new bills of that party inherit it.
        party_customer: Dict[str, set] = {}
        for (pkey, _), b in existing.items():
            if b.customer_id:
                party_customer.setdefault(pkey, set()).add(b.customer_id)

        seen = set()
        created = updated = 0
        total_pending = 0.0
        for p in parties:
            pkey = _norm(p['party_name'])
            for item in p['bills']:
                key = (pkey, _norm(item['bill_ref']))
                if key in seen:
                    parsed['warnings'].append(f"{p['party_name']}: bill {item['bill_ref']} is listed twice; kept the last")
                seen.add(key)
                bill = existing.get(key)
                if bill is None:
                    bill = Bill(party_name=p['party_name'], bill_ref=item['bill_ref'])
                    owners = party_customer.get(pkey) or set()
                    if len(owners) == 1:
                        bill.customer_id = next(iter(owners))
                        bill.mapped_by_name = 'Auto (same party)'
                        bill.mapped_at = now
                    db.add(bill)
                    existing[key] = bill
                    created += 1
                else:
                    updated += 1
                    db.query(Txn).filter(Txn.bill_id == bill.id).delete(synchronize_session=False)
                bill.party_name = p['party_name']
                bill.bill_date = item['bill_date']
                bill.pending_amount = item['pending_amount'] or 0
                bill.status = 'Open'
                bill.cleared_at = None
                bill.last_seen_at = now
                db.flush()
                for seq, t in enumerate(item['transactions']):
                    db.add(Txn(
                        bill_id=bill.id, seq=seq, txn_date=t['txn_date'], voucher_type=t['voucher_type'],
                        voucher_ref=t['voucher_ref'], amount=t['amount'],
                    ))
                total_pending += item['pending_amount'] or 0

        cleared = 0
        for key, bill in existing.items():
            if key not in seen and (bill.status or 'Open') == 'Open':
                bill.status = 'Cleared'
                bill.cleared_at = now
                cleared += 1

        summary = {
            'file_name': _clean_name(file.filename or ''),
            'imported_at': now.isoformat(),
            'imported_by': _actor_name(current_user),
            'parties': len(parties),
            'bills': len(seen),
            'new_bills': created,
            'updated_bills': updated,
            'cleared_bills': cleared,
            'total_pending': round(total_pending, 2),
            'warnings': parsed['warnings'][:20],
        }
        try:
            db.commit()
        except Exception as exc:
            db.rollback()
            logging.exception('Outstanding import failed')
            raise HTTPException(status_code=500, detail='Could not save the imported data') from exc
        try:
            app_setting_set(db, SETTING_LAST_IMPORT, json.dumps(summary)[:1990])
        except Exception:
            logging.exception('Could not store outstanding import summary')
        return summary

    @api_router.put('/outstanding/bills/{bill_id}/customer')
    def map_outstanding_customer(
        bill_id: str,
        body: MapCustomerBody,
        current_user: UserModel = Depends(guard),
        db: Session = Depends(get_db),
    ):
        bill = _get_bill(db, bill_id)
        customer_id = (body.customer_id or '').strip() or None
        if customer_id:
            customer = db.query(CustomerModel).filter(CustomerModel.id == customer_id).first()
            if not customer:
                raise HTTPException(status_code=404, detail='Customer not found in the ledger')
        targets = [bill]
        if body.apply_to_party:
            targets = db.query(Bill).filter(func.lower(Bill.party_name) == _norm(bill.party_name)).all()
            targets = [t for t in targets if _norm(t.party_name) == _norm(bill.party_name)] or [bill]
        now = datetime.now()
        for t in targets:
            t.customer_id = customer_id
            t.mapped_by_name = _actor_name(current_user) if customer_id else None
            t.mapped_at = now if customer_id else None
        db.commit()
        return {'updated': len(targets), 'bills': _serialize(targets, db)}

    @api_router.post('/outstanding/bills/{bill_id}/attachments')
    def add_outstanding_attachments(
        bill_id: str,
        attachment_type: str = Form(...),
        custom_name: Optional[str] = Form(None),
        files: List[UploadFile] = File(...),
        current_user: UserModel = Depends(guard),
        db: Session = Depends(get_db),
    ):
        bill = _get_bill(db, bill_id)
        key = (attachment_type or '').strip().lower()
        if key not in ATTACHMENT_TYPES:
            raise HTTPException(status_code=400, detail='Choose a valid attachment name')
        if key == 'other':
            name = ' '.join((custom_name or '').split())
            if not name:
                raise HTTPException(status_code=400, detail='Type the attachment name when "Other" is selected')
            if len(name) > MAX_CUSTOM_NAME:
                raise HTTPException(status_code=400, detail=f'Attachment name must be {MAX_CUSTOM_NAME} characters or fewer')
        else:
            name = ATTACHMENT_TYPES[key]
        if not files:
            raise HTTPException(status_code=400, detail='Choose at least one file')

        # Validate everything first so a bad file does not leave half the upload saved.
        prepared = []
        for f in files:
            original = _clean_name(f.filename or '')
            ext = _file_ext(original)
            if ext not in ALLOWED_EXTENSIONS:
                raise HTTPException(
                    status_code=400,
                    detail=f'{original}: allowed types are PDF, images, Word and Excel files',
                )
            data = f.file.read()
            if not data:
                raise HTTPException(status_code=400, detail=f'{original} is empty')
            if len(data) > MAX_FILE_BYTES:
                raise HTTPException(status_code=400, detail=f'{original} is larger than 25 MB')
            prepared.append((original, ext, data))

        saved_urls: List[str] = []
        try:
            for original, ext, data in prepared:
                url = upload_to_s3(data, f'outstanding_{uuid.uuid4().hex}{ext}', folder='outstanding')
                if not url:
                    raise HTTPException(
                        status_code=503,
                        detail='File upload service is temporarily unavailable. Please try again in a few moments.',
                    )
                saved_urls.append(url)
                db.add(Att(
                    bill_id=bill.id, attachment_type=key, attachment_name=name, file_name=original,
                    url=url, uploaded_by_name=_actor_name(current_user),
                ))
            db.commit()
        except Exception:
            db.rollback()
            _customer_delete_attachment_files([{'url': u} for u in saved_urls])
            raise
        return _serialize([bill], db)[0]['attachments']

    @api_router.delete('/outstanding/bills/{bill_id}/attachments/{attachment_id}')
    def delete_outstanding_attachment(
        bill_id: str,
        attachment_id: str,
        current_user: UserModel = Depends(guard),
        db: Session = Depends(get_db),
    ):
        bill = _get_bill(db, bill_id)
        row = db.query(Att).filter(Att.id == attachment_id, Att.bill_id == bill.id).first()
        if not row:
            raise HTTPException(status_code=404, detail='Attachment not found')
        url = row.url
        db.delete(row)
        db.commit()
        _customer_delete_attachment_files([{'url': url}])
        return _serialize([bill], db)[0]['attachments']
