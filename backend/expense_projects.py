"""Link employee expenses to a lead or a service request."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

from fastapi import HTTPException
from sqlalchemy.orm import Session


SEE_ALL_ROLES = {'Admin', 'Manager', 'HR', 'Accountant'}


def _text(value: Any) -> str:
    return str(value or '').strip()


def _perms(user, db: Session) -> List[str]:
    from server import get_permissions_for_role, is_admin_user
    if is_admin_user(user):
        return ['*']
    return get_permissions_for_role(db, user.role)


def _see_all_leads(user, db: Session) -> bool:
    from server import user_has_leads_access
    role = _text(getattr(user, 'role', None))
    return role in SEE_ALL_ROLES or user_has_leads_access(user, db)


def _see_all_services(user, db: Session) -> bool:
    role = _text(getattr(user, 'role', None))
    if role in SEE_ALL_ROLES:
        return True
    perms = set(_perms(user, db))
    return bool(perms.intersection({
        '*',
        'service-maintenance',
        'service-maintenance-coordinate',
        'service-maintenance-manage',
    }))


def _lead_label(lead) -> str:
    name = _text(getattr(lead, 'company', None)) or _text(getattr(lead, 'contact_name', None)) or 'Lead'
    status = _text(getattr(lead, 'status', None))
    return f'{name} · {status}' if status else name


def _service_label(svc) -> str:
    code = _text(getattr(svc, 'service_code', None)) or 'Service'
    name = _text(getattr(svc, 'customer_name', None)) or _text(getattr(svc, 'company_name', None))
    return f'{code} · {name}' if name else code


def _visit_source_ids(db: Session, employee_id: str) -> Tuple[Set[str], Set[str]]:
    lead_ids: Set[str] = set()
    service_ids: Set[str] = set()
    if not employee_id:
        return lead_ids, service_ids
    try:
        from site_visits import SiteVisitModel
    except Exception:
        return lead_ids, service_ids
    if SiteVisitModel is None:
        return lead_ids, service_ids
    rows = (
        db.query(SiteVisitModel)
        .filter(
            SiteVisitModel.technician_employee_id == employee_id,
            SiteVisitModel.status != 'cancelled',
        )
        .all()
    )
    for row in rows:
        if row.source_type == 'lead' and row.source_id:
            lead_ids.add(row.source_id)
        elif row.source_type == 'service' and row.source_id:
            service_ids.add(row.source_id)
    return lead_ids, service_ids


def project_options(db: Session, user) -> Dict[str, List[Dict[str, str]]]:
    from server import LeadModel
    import service_maintenance as sm

    employee_id = _text(getattr(user, 'employee_id', None))
    visit_leads, visit_services = _visit_source_ids(db, employee_id)

    leads_out: List[Dict[str, str]] = []
    lead_query = db.query(LeadModel).filter(LeadModel.status != 'Lost')
    if not _see_all_leads(user, db):
        leads = lead_query.all()
        leads = [
            lead for lead in leads
            if lead.id in visit_leads or _text(lead.assigned_to_employee_id) == employee_id
        ]
    else:
        leads = lead_query.order_by(LeadModel.updated_at.desc()).limit(1000).all()
    for lead in leads:
        leads_out.append({
            'id': lead.id,
            'label': _lead_label(lead),
            'status': _text(lead.status),
        })
    leads_out.sort(key=lambda row: row['label'].lower())

    services_out: List[Dict[str, str]] = []
    if sm.ServiceRequestModel is not None:
        service_query = db.query(sm.ServiceRequestModel).filter(
            sm.ServiceRequestModel.status.notin_(['Draft', 'Cancelled'])
        )
        if not _see_all_services(user, db):
            services = service_query.all()
            services = [
                svc for svc in services
                if svc.id in visit_services
                or _text(svc.assigned_employee_id) == employee_id
                or _text(getattr(svc, 'engineer_employee_id', None)) == employee_id
            ]
        else:
            services = service_query.order_by(sm.ServiceRequestModel.updated_at.desc()).limit(1000).all()
        for svc in services:
            services_out.append({
                'id': svc.id,
                'label': _service_label(svc),
                'status': _text(svc.status),
            })
        services_out.sort(key=lambda row: row['label'].lower())

    return {'leads': leads_out, 'services': services_out}


def resolve_project(db: Session, user, project_type: str, project_id: str) -> Dict[str, str]:
    kind = _text(project_type).lower()
    pid = _text(project_id)
    if kind not in ('lead', 'service') or not pid:
        raise HTTPException(status_code=400, detail='Select the lead or service job this expense belongs to')

    options = project_options(db, user)
    rows = options['leads'] if kind == 'lead' else options['services']
    match = next((row for row in rows if row['id'] == pid), None)
    if not match:
        raise HTTPException(status_code=400, detail='That lead or service job is not available for this expense')
    return {'project_type': kind, 'project_id': pid, 'project_label': match['label']}


def _clip(value: Any, limit: int = 80) -> str:
    text = ' '.join(_text(value).split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + '…'


def work_details_for_expenses(db: Session, expenses) -> Dict[str, str]:
    """Readable work details for each expense, keyed by expense id."""
    from server import LeadModel
    import service_maintenance as sm

    lead_ids = {_text(row.project_id) for row in expenses if _text(row.project_type) == 'lead' and _text(row.project_id)}
    service_ids = {_text(row.project_id) for row in expenses if _text(row.project_type) == 'service' and _text(row.project_id)}
    leads = {}
    if lead_ids:
        leads = {lead.id: lead for lead in db.query(LeadModel).filter(LeadModel.id.in_(lead_ids)).all()}
    services = {}
    if service_ids and sm.ServiceRequestModel is not None:
        services = {
            svc.id: svc
            for svc in db.query(sm.ServiceRequestModel).filter(sm.ServiceRequestModel.id.in_(service_ids)).all()
        }

    out: Dict[str, str] = {}
    for row in expenses:
        kind = _text(row.project_type)
        pid = _text(row.project_id)
        if kind == 'lead' and pid in leads:
            lead = leads[pid]
            parts = [
                'Lead',
                _text(lead.company) or _text(lead.contact_name) or 'Lead',
                _text(lead.status),
                _text(lead.category),
                _clip(lead.brief_of_enquiry),
            ]
            out[row.id] = ' · '.join(part for part in parts if part)
        elif kind == 'service' and pid in services:
            svc = services[pid]
            parts = [
                'Service',
                _text(svc.service_code),
                _text(svc.customer_name),
                _text(svc.service_type),
                _text(svc.product_name),
                _clip(svc.problem_description),
            ]
            out[row.id] = ' · '.join(part for part in parts if part)
        elif _text(row.project_label):
            prefix = 'Service' if kind == 'service' else 'Lead' if kind == 'lead' else ''
            out[row.id] = ' · '.join(part for part in (prefix, _text(row.project_label)) if part)
        else:
            out[row.id] = ''
    return out


def can_view_project_expenses(db: Session, user, project_type: str, project_id: str) -> bool:
    kind = _text(project_type).lower()
    pid = _text(project_id)
    role = _text(getattr(user, 'role', None))
    if role in SEE_ALL_ROLES or role == 'Admin':
        return True
    if kind == 'lead':
        from server import LeadModel, user_has_leads_access
        lead = db.query(LeadModel).filter(LeadModel.id == pid).first()
        if not lead:
            return False
        if user_has_leads_access(user, db):
            return True
        employee_id = _text(getattr(user, 'employee_id', None))
        visit_leads, _ = _visit_source_ids(db, employee_id)
        return lead.id in visit_leads or _text(lead.assigned_to_employee_id) == employee_id
    if kind == 'service':
        import service_maintenance as sm
        if sm.ServiceRequestModel is None:
            return False
        svc = db.query(sm.ServiceRequestModel).filter(sm.ServiceRequestModel.id == pid).first()
        if not svc:
            return False
        if _see_all_services(user, db):
            return True
        employee_id = _text(getattr(user, 'employee_id', None))
        _, visit_services = _visit_source_ids(db, employee_id)
        return (
            svc.id in visit_services
            or _text(svc.assigned_employee_id) == employee_id
            or _text(getattr(svc, 'engineer_employee_id', None)) == employee_id
        )
    return False
