"""Site visit records for technicians.

A visit row is created when a technician is assigned on a lead site visit or on a
service request. The Site Visit screen reads these rows. Lead and service screens
stay the place where the assignment is made.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy import Column, DateTime, String, Text, or_
from sqlalchemy.orm import Session

SiteVisitModel = None

STATUSES = ('scheduled', 'in_progress', 'done', 'cancelled')
SOURCE_TYPES = ('lead', 'service')


def _uid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _text(value: Any) -> str:
    return str(value or '').strip()


def _loads(raw: Any, fallback):
    if isinstance(raw, (dict, list)):
        return raw
    if not raw:
        return fallback
    try:
        data = json.loads(raw)
    except Exception:
        return fallback
    return data if isinstance(data, type(fallback)) else fallback


def setup(Base) -> None:
    """Register the site_visits table on the app Base."""
    global SiteVisitModel

    class _SiteVisit(Base):
        __tablename__ = 'site_visits'
        id = Column(String(36), primary_key=True, default=_uid)
        visit_code = Column(String(20), unique=True, index=True)
        source_type = Column(String(20), index=True)
        source_id = Column(String(36), index=True)
        source_ref = Column(String(80), index=True)
        technician_employee_id = Column(String(50), index=True)
        technician_name = Column(String(255))
        assignee_role = Column(String(20), default='technician')
        visit_date = Column(String(10), index=True)
        visit_time = Column(String(10))
        status = Column(String(20), default='scheduled', index=True)
        customer_name = Column(String(255), index=True)
        contact_name = Column(String(255))
        phone = Column(String(30))
        email = Column(String(255))
        site_address = Column(String(500))
        city = Column(String(100))
        state = Column(String(100))
        pincode = Column(String(20))
        purpose = Column(String(1000))
        product_name = Column(String(255))
        findings = Column(Text)
        remarks = Column(String(1000))
        actual_date = Column(String(10))
        check_in = Column(String(20))
        check_out = Column(String(20))
        photos_json = Column(Text)
        assigned_by_name = Column(String(255))
        assigned_at = Column(DateTime, default=_now)
        created_at = Column(DateTime, default=_now)
        updated_at = Column(DateTime, default=_now, onupdate=_now)

    SiteVisitModel = _SiteVisit


def _next_code(db: Session) -> str:
    last = (
        db.query(SiteVisitModel.visit_code)
        .filter(SiteVisitModel.visit_code.like('SV%'))
        .order_by(SiteVisitModel.visit_code.desc())
        .first()
    )
    number = 0
    if last and last[0]:
        try:
            number = int(str(last[0])[2:])
        except ValueError:
            number = db.query(SiteVisitModel).count()
    return f'SV{number + 1:05d}'


def row_dict(row) -> Dict[str, Any]:
    return {
        'id': row.id,
        'visit_code': row.visit_code,
        'source_type': row.source_type,
        'source_id': row.source_id,
        'source_ref': row.source_ref,
        'technician_employee_id': row.technician_employee_id,
        'technician_name': row.technician_name,
        'assignee_role': row.assignee_role or 'technician',
        'visit_date': row.visit_date,
        'visit_time': row.visit_time,
        'status': row.status,
        'customer_name': row.customer_name,
        'contact_name': row.contact_name,
        'phone': row.phone,
        'email': row.email,
        'site_address': row.site_address,
        'city': row.city,
        'state': row.state,
        'pincode': row.pincode,
        'purpose': row.purpose,
        'product_name': row.product_name,
        'findings': row.findings,
        'remarks': row.remarks,
        'actual_date': row.actual_date,
        'check_in': row.check_in,
        'check_out': row.check_out,
        'photos': _loads(row.photos_json, []),
        'assigned_by_name': row.assigned_by_name,
        'assigned_at': row.assigned_at.isoformat() if row.assigned_at else None,
        'created_at': row.created_at.isoformat() if row.created_at else None,
        'updated_at': row.updated_at.isoformat() if row.updated_at else None,
    }


def _lead_assignees(oa: dict) -> List[dict]:
    rows = oa.get('site_visit_assignees') if isinstance(oa, dict) else None
    found: List[dict] = []
    seen = set()
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            emp_id = _text(row.get('employee_id') or row.get('id'))
            if not emp_id or emp_id.lower() == 'other' or emp_id in seen:
                continue
            seen.add(emp_id)
            found.append({'employee_id': emp_id, 'name': _text(row.get('name'))})
    if found:
        return found
    legacy = _text((oa or {}).get('site_visit_assignee_employee_id'))
    if legacy and legacy.lower() != 'other':
        return [{'employee_id': legacy, 'name': _text((oa or {}).get('site_visit_assignee_name'))}]
    return []


def _customer_place(db: Session, CustomerModel, customer_id: Optional[str]) -> Dict[str, str]:
    empty = {'site_address': '', 'city': '', 'state': '', 'pincode': '', 'phone': '', 'email': '', 'contact_name': ''}
    if not CustomerModel or not customer_id:
        return empty
    customer = db.query(CustomerModel).filter(CustomerModel.id == customer_id).first()
    if not customer:
        return empty
    return {
        'site_address': _text(getattr(customer, 'address_line', None)),
        'city': _text(getattr(customer, 'city', None)),
        'state': _text(getattr(customer, 'state', None)),
        'pincode': _text(getattr(customer, 'pincode', None)),
        'phone': _text(getattr(customer, 'phone', None)),
        'email': _text(getattr(customer, 'email', None)),
        'contact_name': _text(getattr(customer, 'contact_person_name', None)),
    }


def _existing(db: Session, source_type: str, source_id: str, employee_id: str):
    return (
        db.query(SiteVisitModel)
        .filter(
            SiteVisitModel.source_type == source_type,
            SiteVisitModel.source_id == source_id,
            SiteVisitModel.technician_employee_id == employee_id,
        )
        .first()
    )


def _apply_source_status(row, source_status: str) -> None:
    """Source cancellation or completion wins. Technician progress is kept otherwise."""
    if source_status == 'cancelled':
        row.status = 'cancelled'
        return
    if source_status == 'done' and row.status != 'cancelled':
        row.status = 'done'
        return
    if row.status == 'cancelled' and source_status == 'scheduled':
        row.status = 'scheduled'


def _upsert(
    db: Session,
    *,
    source_type: str,
    source_id: str,
    source_ref: str,
    employee_id: str,
    employee_name: str,
    assignee_role: str,
    visit_date: str,
    visit_time: str,
    source_status: str,
    details: Dict[str, Any],
    assigned_by_name: str,
) -> None:
    row = _existing(db, source_type, source_id, employee_id)
    created = row is None
    if created:
        row = SiteVisitModel(
            visit_code=_next_code(db),
            source_type=source_type,
            source_id=source_id,
            technician_employee_id=employee_id,
            status='scheduled',
            assigned_at=_now(),
        )
        db.add(row)
        db.flush()
    row.source_ref = source_ref
    row.technician_name = employee_name or row.technician_name
    row.assignee_role = assignee_role
    if row.status in ('scheduled', 'cancelled') or not row.visit_date:
        row.visit_date = visit_date or row.visit_date
        row.visit_time = visit_time or row.visit_time
    row.customer_name = details.get('customer_name') or row.customer_name
    row.contact_name = details.get('contact_name') or row.contact_name
    row.phone = details.get('phone') or row.phone
    row.email = details.get('email') or row.email
    row.site_address = details.get('site_address') or row.site_address
    row.city = details.get('city') or row.city
    row.state = details.get('state') or row.state
    row.pincode = details.get('pincode') or row.pincode
    row.purpose = details.get('purpose') or row.purpose
    row.product_name = details.get('product_name') or row.product_name
    if details.get('photos') is not None:
        row.photos_json = json.dumps(details.get('photos') or [])
    if details.get('findings') and not row.findings:
        row.findings = details.get('findings')
    if assigned_by_name and (created or not row.assigned_by_name):
        row.assigned_by_name = assigned_by_name
    _apply_source_status(row, source_status)
    row.updated_at = _now()


def _cancel_missing(db: Session, source_type: str, source_id: str, keep_ids: Iterable[str]) -> None:
    keep = {item for item in keep_ids if item}
    rows = (
        db.query(SiteVisitModel)
        .filter(SiteVisitModel.source_type == source_type, SiteVisitModel.source_id == source_id)
        .all()
    )
    for row in rows:
        if row.technician_employee_id not in keep and row.status != 'cancelled':
            row.status = 'cancelled'
            row.updated_at = _now()


def sync_lead_site_visits(
    db: Session,
    lead,
    payload: Optional[dict],
    *,
    CustomerModel=None,
    assigned_by_name: str = '',
) -> None:
    """Create or update technician visits from a lead opportunity assessment."""
    if SiteVisitModel is None or lead is None:
        return
    payload = payload if isinstance(payload, dict) else {}
    oa = payload.get('opportunity_assessment') if isinstance(payload.get('opportunity_assessment'), dict) else {}
    required = oa.get('site_visit_required') is True
    visit_date = _text(oa.get('site_visit_date'))
    assignees = _lead_assignees(oa) if required else []
    source_id = _text(getattr(lead, 'id', None))
    if not source_id:
        return
    if not required or not assignees:
        _cancel_missing(db, 'lead', source_id, [])
        return

    place = _customer_place(db, CustomerModel, getattr(lead, 'customer_id', None))
    lead_status = _text(oa.get('site_visit_status')).lower()
    source_status = 'done' if lead_status == 'done' else 'scheduled'
    details = {
        'customer_name': _text(getattr(lead, 'company', None)) or place.get('contact_name'),
        'contact_name': _text(getattr(lead, 'contact_name', None)) or place.get('contact_name'),
        'phone': _text(getattr(lead, 'phone', None)) or place.get('phone'),
        'email': _text(getattr(lead, 'email', None)) or place.get('email'),
        'site_address': place.get('site_address'),
        'city': place.get('city'),
        'state': place.get('state'),
        'pincode': place.get('pincode'),
        'purpose': _text(getattr(lead, 'brief_of_enquiry', None)),
        'product_name': _text(getattr(lead, 'category', None)),
        'photos': oa.get('site_visit_photos') if isinstance(oa.get('site_visit_photos'), list) else [],
        'findings': _text(oa.get('minutes_of_meeting')),
    }
    keep = []
    for person in assignees:
        keep.append(person['employee_id'])
        _upsert(
            db,
            source_type='lead',
            source_id=source_id,
            source_ref=_text(getattr(lead, 'company', None)) or source_id,
            employee_id=person['employee_id'],
            employee_name=person.get('name') or '',
            assignee_role='technician',
            visit_date=visit_date,
            visit_time='',
            source_status=source_status,
            details=details,
            assigned_by_name=assigned_by_name,
        )
    _cancel_missing(db, 'lead', source_id, keep)


def _service_intake(svc) -> dict:
    doc = _loads(getattr(svc, 'data_json', None), {})
    intake = doc.get('intake') if isinstance(doc.get('intake'), dict) else {}
    return intake


def _service_needs_visit(svc, intake: dict) -> bool:
    if _text(getattr(svc, 'status', None)) == 'Draft':
        return False
    if intake.get('site_visit_required') is True:
        return True
    if intake.get('site_visit_done') is True:
        return True
    return bool(_text(getattr(svc, 'planned_date', None)) or _text(getattr(svc, 'expected_visit_date', None)))


def sync_service_site_visit(db: Session, svc, assigned_by_name: str = '') -> None:
    """Create or update technician visits from a service assignment."""
    if SiteVisitModel is None or svc is None:
        return
    source_id = _text(getattr(svc, 'id', None))
    if not source_id:
        return
    intake = _service_intake(svc)
    status = _text(getattr(svc, 'status', None))
    people = []
    tech_id = _text(getattr(svc, 'assigned_employee_id', None))
    if tech_id:
        people.append({
            'employee_id': tech_id,
            'name': _text(getattr(svc, 'assigned_name', None)),
            'role': 'technician',
        })
    engineer_id = _text(getattr(svc, 'engineer_employee_id', None))
    if engineer_id and engineer_id != tech_id:
        people.append({
            'employee_id': engineer_id,
            'name': _text(getattr(svc, 'engineer_name', None)),
            'role': 'engineer',
        })

    if status == 'Cancelled' or not people or not _service_needs_visit(svc, intake):
        _cancel_missing(db, 'service', source_id, [])
        return

    if intake.get('site_visit_done') is True or status in ('Completed', 'Closed'):
        source_status = 'done'
    else:
        source_status = 'scheduled'
    visit_date = (
        _text(intake.get('site_visit_date'))
        or _text(getattr(svc, 'planned_date', None))
        or _text(getattr(svc, 'expected_visit_date', None))
    )
    details = {
        'customer_name': _text(getattr(svc, 'customer_name', None)) or _text(getattr(svc, 'company_name', None)),
        'contact_name': _text(getattr(svc, 'contact_person', None)),
        'phone': _text(getattr(svc, 'mobile', None)),
        'email': _text(getattr(svc, 'email', None)),
        'site_address': _text(getattr(svc, 'site_address', None)),
        'city': _text(getattr(svc, 'city', None)),
        'state': _text(getattr(svc, 'state', None)),
        'pincode': _text(getattr(svc, 'pincode', None)),
        'purpose': _text(getattr(svc, 'problem_description', None)),
        'product_name': ' '.join(
            part for part in (_text(getattr(svc, 'product_name', None)), _text(getattr(svc, 'product_model', None))) if part
        ),
        'findings': _text(intake.get('site_visit_findings')),
        'photos': None,
    }
    keep = []
    for person in people:
        keep.append(person['employee_id'])
        _upsert(
            db,
            source_type='service',
            source_id=source_id,
            source_ref=_text(getattr(svc, 'service_code', None)) or source_id,
            employee_id=person['employee_id'],
            employee_name=person['name'],
            assignee_role=person['role'],
            visit_date=visit_date,
            visit_time=_text(getattr(svc, 'planned_start_time', None)),
            source_status=source_status,
            details=details,
            assigned_by_name=assigned_by_name,
        )
    _cancel_missing(db, 'service', source_id, keep)


def backfill_site_visits(
    db: Session,
    *,
    LeadModel,
    CustomerModel,
    ServiceRequestModel,
    parse_payload: Callable[[Any], Optional[dict]],
) -> None:
    """Pull visits that were assigned before this screen existed."""
    if SiteVisitModel is None:
        return
    if LeadModel is not None:
        for lead in db.query(LeadModel).all():
            payload = parse_payload(getattr(lead, 'workflow_payload', None)) or {}
            sync_lead_site_visits(db, lead, payload, CustomerModel=CustomerModel)
    if ServiceRequestModel is not None:
        for svc in db.query(ServiceRequestModel).all():
            sync_service_site_visit(db, svc)
    db.commit()


def can_view_all(user, permissions: List[str]) -> bool:
    role = _text(getattr(user, 'role', None)).lower()
    if role in ('admin', 'manager'):
        return True
    allowed = set(permissions or [])
    return bool(allowed.intersection({
        'leads',
        'service-maintenance-coordinate',
        'service-maintenance-manage',
    }))


def _visible_query(db: Session, user, permissions: List[str], employee_id: Optional[str]):
    query = db.query(SiteVisitModel)
    if can_view_all(user, permissions):
        return query
    if not employee_id:
        return query.filter(SiteVisitModel.id == '')
    return query.filter(SiteVisitModel.technician_employee_id == employee_id)


def list_site_visits(
    db: Session,
    user,
    permissions: List[str],
    employee_id: Optional[str],
    *,
    q: str = '',
    source_type: str = '',
    status: str = '',
    technician: str = '',
    date_from: str = '',
    date_to: str = '',
    mine: bool = False,
    page: int = 1,
    page_size: int = 25,
) -> Dict[str, Any]:
    query = _visible_query(db, user, permissions, employee_id)
    if mine and employee_id:
        query = query.filter(SiteVisitModel.technician_employee_id == employee_id)
    if source_type in SOURCE_TYPES:
        query = query.filter(SiteVisitModel.source_type == source_type)
    if status in STATUSES:
        query = query.filter(SiteVisitModel.status == status)
    if technician and can_view_all(user, permissions):
        query = query.filter(SiteVisitModel.technician_employee_id == technician)
    if date_from:
        query = query.filter(SiteVisitModel.visit_date >= date_from)
    if date_to:
        query = query.filter(SiteVisitModel.visit_date <= date_to)
    needle = _text(q)
    if needle:
        like = f'%{needle}%'
        query = query.filter(or_(
            SiteVisitModel.visit_code.like(like),
            SiteVisitModel.customer_name.like(like),
            SiteVisitModel.contact_name.like(like),
            SiteVisitModel.source_ref.like(like),
            SiteVisitModel.technician_name.like(like),
            SiteVisitModel.site_address.like(like),
            SiteVisitModel.phone.like(like),
        ))
    total = query.count()
    rows = (
        query.order_by(SiteVisitModel.visit_date.desc(), SiteVisitModel.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return {
        'items': [row_dict(row) for row in rows],
        'total': total,
        'page': page,
        'page_size': page_size,
    }


def site_visit_stats(db: Session, user, permissions: List[str], employee_id: Optional[str]) -> Dict[str, int]:
    rows = _visible_query(db, user, permissions, employee_id).all()
    today = datetime.now().strftime('%Y-%m-%d')
    stats = {status: 0 for status in STATUSES}
    stats['total'] = len(rows)
    stats['today'] = 0
    for row in rows:
        if row.status in stats:
            stats[row.status] += 1
        if row.visit_date == today and row.status != 'cancelled':
            stats['today'] += 1
    return stats


def get_site_visit(db: Session, visit_id: str, user, permissions: List[str], employee_id: Optional[str]):
    row = db.query(SiteVisitModel).filter(SiteVisitModel.id == visit_id).first()
    if not row:
        raise HTTPException(status_code=404, detail='Site visit not found')
    if not can_view_all(user, permissions) and row.technician_employee_id != employee_id:
        raise HTTPException(status_code=403, detail='You can only view site visits assigned to you')
    return row


def update_site_visit(
    db: Session,
    row,
    body: Dict[str, Any],
    user,
    permissions: List[str],
    employee_id: Optional[str],
    *,
    LeadModel=None,
    serialize_payload: Optional[Callable[[dict], Any]] = None,
    parse_payload: Optional[Callable[[Any], Optional[dict]]] = None,
):
    assigned = bool(employee_id) and row.technician_employee_id == employee_id
    if not assigned and not can_view_all(user, permissions):
        raise HTTPException(status_code=403, detail='You can only update site visits assigned to you')
    if row.status == 'cancelled':
        raise HTTPException(status_code=409, detail='This site visit is cancelled')

    if 'status' in body and body.get('status') is not None:
        status = _text(body.get('status')).lower()
        if status not in STATUSES or status == 'cancelled':
            raise HTTPException(status_code=422, detail='Status must be scheduled, in_progress, or done')
        row.status = status
    for field, limit in (
        ('findings', 4000),
        ('remarks', 1000),
        ('actual_date', 10),
        ('check_in', 20),
        ('check_out', 20),
    ):
        if field in body:
            value = _text(body.get(field))
            setattr(row, field, value[:limit] if value else None)
    if row.status == 'done' and not row.actual_date:
        row.actual_date = datetime.now().strftime('%Y-%m-%d')
    row.updated_at = _now()

    if row.source_type == 'lead' and row.status == 'done' and LeadModel is not None and parse_payload and serialize_payload:
        _mark_lead_done_if_all_visits_done(db, row.source_id, LeadModel, parse_payload, serialize_payload)

    db.commit()
    db.refresh(row)
    return row


def _mark_lead_done_if_all_visits_done(db, lead_id, LeadModel, parse_payload, serialize_payload) -> None:
    visits = (
        db.query(SiteVisitModel)
        .filter(
            SiteVisitModel.source_type == 'lead',
            SiteVisitModel.source_id == lead_id,
            SiteVisitModel.status != 'cancelled',
        )
        .all()
    )
    if not visits or any(visit.status != 'done' for visit in visits):
        return
    lead = db.query(LeadModel).filter(LeadModel.id == lead_id).first()
    if not lead:
        return
    payload = parse_payload(getattr(lead, 'workflow_payload', None)) or {}
    oa = payload.get('opportunity_assessment') if isinstance(payload.get('opportunity_assessment'), dict) else {}
    oa['site_visit_status'] = 'done'
    findings = next((visit.findings for visit in visits if visit.findings), '')
    if findings and not _text(oa.get('minutes_of_meeting')):
        oa['minutes_of_meeting'] = findings
    payload['opportunity_assessment'] = oa
    lead.workflow_payload = serialize_payload(payload)


def mount_site_visit_routes(api_router: APIRouter) -> None:
    from server import (  # noqa: WPS433
        CustomerModel,
        LeadModel,
        _parse_workflow_payload_raw,
        _serialize_workflow_payload,
        get_current_user,
        get_db,
        get_permissions_for_role,
        is_admin_user,
    )
    import service_maintenance as sm

    def _employee_id(user, db: Session) -> Optional[str]:
        employee_id = _text(getattr(user, 'employee_id', None))
        if employee_id:
            return employee_id
        return None

    def _perms(user, db: Session) -> List[str]:
        if is_admin_user(user):
            return ['*']
        return get_permissions_for_role(db, user.role)

    def _refresh(db: Session) -> None:
        backfill_site_visits(
            db,
            LeadModel=LeadModel,
            CustomerModel=CustomerModel,
            ServiceRequestModel=sm.ServiceRequestModel,
            parse_payload=_parse_workflow_payload_raw,
        )

    @api_router.get('/site-visits/stats')
    def get_site_visit_stats(current_user=Depends(get_current_user), db: Session = Depends(get_db)):
        _refresh(db)
        return site_visit_stats(db, current_user, _perms(current_user, db), _employee_id(current_user, db))

    @api_router.get('/site-visits')
    def get_site_visits(
        q: str = '',
        source_type: str = '',
        status: str = '',
        technician: str = '',
        date_from: str = '',
        date_to: str = '',
        mine: bool = False,
        page: int = Query(1, ge=1),
        page_size: int = Query(25, ge=1, le=200),
        current_user=Depends(get_current_user),
        db: Session = Depends(get_db),
    ):
        _refresh(db)
        return list_site_visits(
            db,
            current_user,
            _perms(current_user, db),
            _employee_id(current_user, db),
            q=q,
            source_type=source_type,
            status=status,
            technician=technician,
            date_from=date_from,
            date_to=date_to,
            mine=mine,
            page=page,
            page_size=page_size,
        )

    @api_router.get('/site-visits/{visit_id}')
    def get_one_site_visit(visit_id: str, current_user=Depends(get_current_user), db: Session = Depends(get_db)):
        row = get_site_visit(db, visit_id, current_user, _perms(current_user, db), _employee_id(current_user, db))
        return row_dict(row)

    @api_router.put('/site-visits/{visit_id}')
    def put_site_visit(
        visit_id: str,
        body: Dict[str, Any] = Body(...),
        current_user=Depends(get_current_user),
        db: Session = Depends(get_db),
    ):
        perms = _perms(current_user, db)
        employee_id = _employee_id(current_user, db)
        row = get_site_visit(db, visit_id, current_user, perms, employee_id)
        updated = update_site_visit(
            db,
            row,
            body or {},
            current_user,
            perms,
            employee_id,
            LeadModel=LeadModel,
            serialize_payload=_serialize_workflow_payload,
            parse_payload=_parse_workflow_payload_raw,
        )
        return row_dict(updated)
