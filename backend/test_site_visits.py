"""Site visit sync from lead and service assignments."""
import json
from types import SimpleNamespace

from sqlalchemy import Column, String, Text, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

import site_visits as sv

Base = declarative_base()
sv.setup(Base)


class Lead(Base):
    __tablename__ = 'leads'
    id = Column(String(36), primary_key=True)
    company = Column(String(255))
    contact_name = Column(String(255))
    phone = Column(String(20))
    email = Column(String(255))
    brief_of_enquiry = Column(String(1000))
    category = Column(String(100))
    customer_id = Column(String(36))
    workflow_payload = Column(Text)


engine = create_engine('sqlite:///:memory:')
Base.metadata.create_all(engine)
Session = sessionmaker(bind=engine)


def _db():
    db = Session()
    db.query(sv.SiteVisitModel).delete()
    db.query(Lead).delete()
    db.commit()
    return db


def _lead_payload(**oa):
    base = {
        'site_visit_required': True,
        'site_visit_date': '2026-12-28',
        'site_visit_assignees': [
            {'employee_id': 'EMP001', 'name': 'Ravi'},
            {'employee_id': 'EMP002', 'name': 'Sita'},
        ],
        'site_visit_status': '',
        'site_visit_photos': [],
        'minutes_of_meeting': '',
    }
    base.update(oa)
    return {'opportunity_assessment': base}


def test_lead_assignment_creates_one_visit_per_technician():
    db = _db()
    lead = Lead(id='lead-1', company='KJSA', contact_name='Anil', phone='999', brief_of_enquiry='Pump check')
    db.add(lead)
    sv.sync_lead_site_visits(db, lead, _lead_payload(), assigned_by_name='Sales')
    db.commit()
    rows = db.query(sv.SiteVisitModel).order_by(sv.SiteVisitModel.technician_employee_id).all()
    assert [row.technician_employee_id for row in rows] == ['EMP001', 'EMP002']
    assert rows[0].source_type == 'lead'
    assert rows[0].customer_name == 'KJSA'
    assert rows[0].visit_date == '2026-12-28'
    assert rows[0].status == 'scheduled'
    assert rows[0].visit_code.startswith('SV')


def test_removing_a_lead_assignee_cancels_that_visit():
    db = _db()
    lead = Lead(id='lead-1', company='KJSA', contact_name='Anil')
    db.add(lead)
    sv.sync_lead_site_visits(db, lead, _lead_payload())
    sv.sync_lead_site_visits(db, lead, _lead_payload(site_visit_assignees=[{'employee_id': 'EMP001', 'name': 'Ravi'}]))
    db.commit()
    by_emp = {row.technician_employee_id: row.status for row in db.query(sv.SiteVisitModel).all()}
    assert by_emp['EMP001'] == 'scheduled'
    assert by_emp['EMP002'] == 'cancelled'


def test_service_assignment_creates_visits_for_technician_and_engineer():
    db = _db()
    svc = SimpleNamespace(
        id='svc-1',
        service_code='SR-100',
        status='Assigned',
        assigned_employee_id='EMP010',
        assigned_name='Kiran',
        engineer_employee_id='EMP011',
        engineer_name='Meera',
        planned_date='2026-12-29',
        planned_start_time='10:30',
        expected_visit_date='',
        customer_name='Suguna',
        company_name='Suguna Foods',
        contact_person='Plant Head',
        mobile='888',
        email='plant@example.com',
        site_address='Kalpana Square',
        city='Bhubaneswar',
        state='Odisha',
        pincode='751006',
        problem_description='Low pressure',
        product_name='Pump',
        product_model='P2',
        data_json=json.dumps({'intake': {'site_visit_required': True}}),
    )
    sv.sync_service_site_visit(db, svc, assigned_by_name='Coordinator')
    db.commit()
    rows = db.query(sv.SiteVisitModel).order_by(sv.SiteVisitModel.assignee_role).all()
    assert len(rows) == 2
    assert {row.technician_employee_id for row in rows} == {'EMP010', 'EMP011'}
    assert rows[0].source_ref == 'SR-100'
    assert rows[0].site_address == 'Kalpana Square'
    assert rows[0].visit_time == '10:30'


def test_technician_sees_only_assigned_visits():
    db = _db()
    lead = Lead(id='lead-1', company='KJSA')
    db.add(lead)
    sv.sync_lead_site_visits(db, lead, _lead_payload())
    db.commit()
    tech = SimpleNamespace(role='Employee')
    listed = sv.list_site_visits(db, tech, ['tasks'], 'EMP001')
    assert listed['total'] == 1
    assert listed['items'][0]['technician_employee_id'] == 'EMP001'
    admin = SimpleNamespace(role='Admin')
    assert sv.list_site_visits(db, admin, ['*'], None)['total'] == 2
    service_tech = SimpleNamespace(role='Technician')
    assert sv.list_site_visits(db, service_tech, ['service-maintenance', 'service-maintenance-edit'], 'EMP002')['total'] == 1


def test_technician_can_complete_a_visit_and_lead_becomes_done():
    db = _db()
    lead = Lead(
        id='lead-1',
        company='KJSA',
        workflow_payload=json.dumps(_lead_payload(site_visit_assignees=[{'employee_id': 'EMP001', 'name': 'Ravi'}])),
    )
    db.add(lead)
    sv.sync_lead_site_visits(db, lead, json.loads(lead.workflow_payload))
    db.commit()
    row = db.query(sv.SiteVisitModel).one()
    user = SimpleNamespace(role='Employee')
    updated = sv.update_site_visit(
        db,
        row,
        {'status': 'done', 'findings': 'Site is ready', 'check_in': '10:00', 'check_out': '11:15'},
        user,
        ['tasks'],
        'EMP001',
        LeadModel=Lead,
        parse_payload=lambda raw: json.loads(raw) if isinstance(raw, str) else raw,
        serialize_payload=lambda payload: json.dumps(payload),
    )
    assert updated.status == 'done'
    assert updated.findings == 'Site is ready'
    saved = json.loads(db.query(Lead).one().workflow_payload)
    assert saved['opportunity_assessment']['site_visit_status'] == 'done'
    assert saved['opportunity_assessment']['minutes_of_meeting'] == 'Site is ready'
