"""Throwaway local stub: real outstanding.py routes on SQLite, fake auth + customers. Not part of the app."""
import sys, types, tempfile
from pathlib import Path
from sqlalchemy import create_engine, Column, String
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi import FastAPI, APIRouter
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient

Base = declarative_base()
engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Session = sessionmaker(bind=engine)


class CustomerModel(Base):
    __tablename__ = "customers"
    id = Column(String(36), primary_key=True)
    customer_id = Column(String(50)); company_name = Column(String(255)); phone = Column(String(20))
    email = Column(String(255)); contact_person_name = Column(String(255)); gst_number = Column(String(50))


class AppSettingModel(Base):
    __tablename__ = "app_settings"
    key = Column(String(100), primary_key=True); value = Column(String(2000))


class UserModel:
    name = "Demo Admin"; email = "admin@demo.in"


def get_db():
    db = Session()
    try:
        yield db
    finally:
        db.close()


def require_permission(p):
    return lambda: UserModel()


UP = Path(tempfile.mkdtemp())


def upload_to_s3(data, filename, folder="uploads"):
    d = UP / folder; d.mkdir(parents=True, exist_ok=True); (d / filename).write_bytes(data)
    return f"/uploads/{folder}/{filename}"


def _customer_delete_attachment_files(items):
    for it in items:
        p = UP / it["url"].replace("/uploads/", "", 1)
        if p.is_file(): p.unlink()


def app_setting_get(db, k):
    r = db.query(AppSettingModel).filter_by(key=k).first(); return r.value if r else None


def app_setting_set(db, k, v):
    r = db.query(AppSettingModel).filter_by(key=k).first()
    if r: r.value = v
    else: db.add(AppSettingModel(key=k, value=v))
    db.commit()


fake = types.ModuleType("server")
for n in ("CustomerModel", "UserModel", "_customer_delete_attachment_files", "app_setting_get",
          "app_setting_set", "get_db", "require_permission", "upload_to_s3"):
    setattr(fake, n, globals()[n])
sys.modules["server"] = fake

import outstanding as o
o.setup(Base)
Base.metadata.create_all(engine)
router = APIRouter(prefix="/api")
o.mount_outstanding_routes(router)

CUSTOMERS = [
    ("CUST00001", "Abba Kaba Overseas Pvt Ltd", "9810011111", "accounts@abbakaba.in", "Rakesh Mehta"),
    ("CUST00002", "ABSS Construction", "9810022222", "abss@example.com", "Sandeep Kumar"),
    ("CUST00003", "Birla Global University", "9810033333", "finance@bgu.edu.in", "Anita Das"),
    ("CUST00004", "Viraj Steel & Energy Pvt. Ltd.", "9810044444", "ap@viraj.in", "Pooja Rao"),
    ("CUST00005", "Hindustan Petroleum Corp", "9810055555", "hpcl@example.com", "Vikram Singh"),
    ("CUST00006", "Odi Plast Industries", "9810066666", None, "Manoj Odi"),
]
with Session() as s:
    for i, (code, name, phone, email, person) in enumerate(CUSTOMERS, 1):
        s.add(CustomerModel(id=f"cid-{i}", customer_id=code, company_name=name, phone=phone, email=email, contact_person_name=person))
    s.commit()


@router.post("/auth/login")
def login(body: dict):
    return {"token": "demo-token", "user": {"id": "u1", "name": "Demo Admin", "role": "Admin", "email": "admin@demo.in"}}


@router.get("/auth/me")
def me():
    return {"id": "u1", "name": "Demo Admin", "role": "Admin", "email": "admin@demo.in", "is_admin": True, "permissions": []}


@router.get("/customers")
def customers(entity_type: int = 0):
    with Session() as s:
        return [
            {"id": c.id, "customer_id": c.customer_id, "company_name": c.company_name, "phone": c.phone,
             "email": c.email, "contact_person_name": c.contact_person_name, "entity_type": 0}
            for c in s.query(CustomerModel).all()
        ]


@router.get("/{rest:path}")
def anything(rest: str):
    return []


app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(router)
app.mount("/uploads", StaticFiles(directory=UP, check_dir=False), name="uploads")

# Seed the real sheet, then map two parties so both states show.
_seed = TestClient(app)
xlsx = open(r"C:\Users\erpri\Downloads\outstanding-14.12.26.xlsx", "rb").read()
_seed.post("/api/outstanding/import", files={"file": ("outstanding-14.12.26.xlsx", xlsx, "application/octet-stream")})
bills = _seed.get("/api/outstanding").json()["bills"]
for name, cid in (("Abba Kaba Overseas Private Limited", "cid-1"), ("ABSS CONSTRUCTION", "cid-2"), ("BIRLA GLOBAL UNIVERSITY", "cid-3")):
    b = next(x for x in bills if x["party_name"] == name)
    _seed.put(f"/api/outstanding/bills/{b['id']}/customer", json={"customer_id": cid, "apply_to_party": True})
print("stub ready:", len(bills), "bills")
