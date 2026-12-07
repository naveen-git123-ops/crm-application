from sqlalchemy import text
from fastapi import FastAPI, APIRouter, HTTPException, Depends, UploadFile, File, status, Form, Query, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from sqlalchemy import create_engine, Column, String, Float, Integer, DateTime, Text, Numeric, func, cast, ForeignKey, case, and_
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy.orm.attributes import flag_modified
from sqlalchemy.exc import IntegrityError, OperationalError
import os
import logging
import hashlib
import hmac
import secrets
from pathlib import Path
from pydantic import BaseModel, Field, EmailStr, ConfigDict, field_validator, AliasChoices
from typing import List, Optional, Literal, Any, Dict, Tuple
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta, date
from calendar import monthrange
import jwt
import bcrypt
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.pdfgen import canvas
import io
import uuid
import json
import re
import html
import time
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.utils import formataddr
import boto3
from botocore.exceptions import ClientError
import pandas as pd
from openpyxl import load_workbook
import zipfile
import threading
from urllib.parse import urlparse

from telegram_notify import (
    answer_telegram_callback_query,
    approve_reject_inline_keyboard,
    build_telegram_connect_url,
    delete_telegram_webhook,
    edit_telegram_message_text,
    get_telegram_updates,
    notify_telegram_targets,
    parse_user_id_from_start_payload,
    send_telegram_message,
    send_telegram_message_verbose,
    set_telegram_webhook,
    telegram_bot_username,
    telegram_enabled,
    telegram_mode,
)

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

app = FastAPI(
    title='Resoline CRM API',
    openapi_tags=[
        {
            'name': 'Lead Categories',
            'description': 'Lead category and subcategory options used in Admin Console and the New Lead form.',
        },
        {
            'name': 'Telegram',
            'description': 'Telegram bot notifications — link accounts, test messages, and leave alerts.',
        },
    ],
)

# CORS — S3 website + resoline.in frontends call https://api.resoline.in.
# Auth is Bearer tokens (Authorization header), not cookies.
_cors_from_env = [
    origin.strip()
    for origin in os.environ.get('CORS_ORIGINS', '').split(',')
    if origin.strip() and origin.strip() != '*'
]
ALLOWED_ORIGINS = list(dict.fromkeys(_cors_from_env + [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:3001",
    "http://127.0.0.1:3001",
    "http://resoline.in",
    "http://www.resoline.in",
    "https://resoline.in",
    "https://www.resoline.in",
    "http://crm.resoline.in",
    "https://crm.resoline.in",
    "http://crm-resoline-bucket.s3-website.ap-south-1.amazonaws.com",
    "https://crm-resoline-bucket.s3-website.ap-south-1.amazonaws.com",
]))
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_origin_regex=(
        r"^https?://("
        r"([a-z0-9-]+\.)*resoline\.in"
        r"|([a-z0-9.-]+\.)?s3-website[.-][a-z0-9-]+\.amazonaws\.com"
        r")$"
    ),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)


@app.get('/health')
def health():
    return {'ok': True}


# Attendance business rules use local wall-clock time (default: India).
# Set ATTENDANCE_TIMEZONE in .env e.g. Asia/Kolkata, Asia/Dubai
ATTENDANCE_TZ_NAME = os.environ.get('ATTENDANCE_TIMEZONE', 'Asia/Kolkata')


def attendance_local_now() -> datetime:
    """Current time in the configured attendance timezone (for punch-in/out thresholds)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(ATTENDANCE_TZ_NAME))
    except Exception:
        ist = timezone(timedelta(hours=5, minutes=30))
        return datetime.now(ist)


def attendance_local_date_str() -> str:
    return attendance_local_now().strftime('%Y-%m-%d')


# Database Setup - MySQL or PostgreSQL
DATABASE_URL = os.environ.get('DATABASE_URL')
if not DATABASE_URL:
    raise ValueError("DATABASE_URL environment variable is required")

# Configure based on database type
if DATABASE_URL.startswith('mysql'):
    # MySQL configuration
    engine = create_engine(DATABASE_URL, pool_pre_ping=True, pool_recycle=3600)
else:
    # PostgreSQL configuration
    engine = create_engine(DATABASE_URL, pool_pre_ping=True, pool_recycle=3600)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# JWT Configuration
JWT_SECRET = os.environ.get('JWT_SECRET', 'your-secret-key-change-in-production')
JWT_ALGORITHM = 'HS256'
JWT_EXPIRATION_HOURS = 168  # 7 days

# Create upload directory
UPLOAD_DIR = ROOT_DIR / 'uploads'
UPLOAD_DIR.mkdir(exist_ok=True)

# AWS S3 Configuration
AWS_ACCESS_KEY = os.environ.get('AWS_ACCESS_KEY_ID')
AWS_SECRET_KEY = os.environ.get('AWS_SECRET_ACCESS_KEY')
AWS_REGION = os.environ.get('AWS_S3_REGION', os.environ.get('AWS_REGION', 'us-east-1'))
S3_BUCKET_NAME = os.environ.get('AWS_S3_BUCKET_NAME', os.environ.get('S3_BUCKET_NAME'))


def _clean_val(v: str) -> Optional[str]:
    if v is None:
        return None
    return v.strip().strip('\"').strip("\'")


def _normalize_region(region: Optional[str]) -> Optional[str]:
    region = _clean_val(region)
    if not region:
        return region
    # Common case: user pasted a human-readable region like
    # "US East (N. Virginia) us-east-1" — prefer the token that looks like the AWS region code.
    import re
    m = re.search(r"([a-z]{2}-[a-z0-9-]+-\d)", region)
    if m:
        return m.group(1)
    # Otherwise, if region contains spaces, take last token
    if " " in region:
        return region.split()[-1]
    return region


# Clean inputs from environment (trim accidental spaces/quotes)
AWS_ACCESS_KEY = _clean_val(AWS_ACCESS_KEY)
AWS_SECRET_KEY = _clean_val(AWS_SECRET_KEY)
AWS_REGION = _normalize_region(AWS_REGION)
S3_BUCKET_NAME = _clean_val(S3_BUCKET_NAME)

USE_S3 = bool(AWS_ACCESS_KEY and AWS_SECRET_KEY and S3_BUCKET_NAME)

# Initialize S3 client if credentials provided
s3_client = None
if USE_S3:
    try:
        s3_client = boto3.client(
            's3',
            aws_access_key_id=AWS_ACCESS_KEY,
            aws_secret_access_key=AWS_SECRET_KEY,
            region_name=AWS_REGION
        )
    except Exception as e:
        logging.error(f"Failed to initialize S3 client: {e}")
        s3_client = None

api_router = APIRouter(prefix="/api")
security = HTTPBearer()

# api_router is mounted once at the bottom of this file after all routes are defined.

# ============= DATABASE MODELS =============

class UserModel(Base):
    __tablename__ = "users"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    email = Column(String(255), unique=True, index=True)
    password = Column(String(255))
    name = Column(String(255))
    role = Column(String(50))
    employee_id = Column(String(50), nullable=True)
    telegram_chat_id = Column(String(64), nullable=True)
    telegram_link_code = Column(String(12), nullable=True)
    telegram_link_expires = Column(DateTime, nullable=True)
    password_reset_code_hash = Column(String(128), nullable=True)
    password_reset_expires = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.now)


# Role definitions: name + which screens (permissions) the role can access. Admin is system and cannot be edited/deleted.
class RoleModel(Base):
    __tablename__ = "roles"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name = Column(String(255), unique=True, index=True)
    permissions = Column(String(1000))  # JSON array of permission keys, e.g. ["dashboard","leads","employees",...]
    is_system = Column(Integer, default=0)  # 1 = Admin only, cannot edit/delete
    created_at = Column(DateTime, default=datetime.now)


class EmployeeModel(Base):
    __tablename__ = "employees"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    employee_id = Column(String(50), unique=True, index=True)
    name = Column(String(255))
    email = Column(String(255), unique=True, index=True)
    phone = Column(String(20), nullable=True)
    department = Column(String(100))
    job_role = Column(String(100))
    joining_date = Column(String(10))
    salary = Column(Float)
    status = Column(String(50), default='Active')
    profile_photo = Column(String(500), nullable=True)
    address = Column(String(500), nullable=True)
    emergency_contact = Column(String(500), nullable=True)
    telegram_chat_id = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=datetime.now)

class AttendanceModel(Base):
    __tablename__ = "attendance"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    employee_id = Column(String(50), index=True)
    employee_name = Column(String(255))
    date = Column(String(10), index=True)
    punch_in = Column(String(8), nullable=True)
    punch_out = Column(String(8), nullable=True)
    work_hours = Column(Float, default=0.0)
    total_work_hours = Column(Float, default=0.0)  # Sum of all sessions
    status = Column(String(50), default='Present')
    created_at = Column(DateTime, default=datetime.now)
    # Location & tour (office vs official travel)
    punch_in_lat = Column(Float, nullable=True)
    punch_in_lng = Column(Float, nullable=True)
    punch_out_lat = Column(Float, nullable=True)
    punch_out_lng = Column(Float, nullable=True)
    is_tour = Column(Integer, default=0)
    tour_approval_status = Column(String(50), nullable=True)  # 'pending', 'approved', 'rejected'
    tour_place = Column(String(255), nullable=True)
    tour_reason = Column(String(500), nullable=True)
    is_active_session = Column(Integer, default=0)  # 1 if currently punched in


class AttendanceSessionModel(Base):
    __tablename__ = "attendance_sessions"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    attendance_id = Column(String(36), ForeignKey('attendance.id'), index=True)
    session_number = Column(Integer, default=1)
    punch_in = Column(String(8), nullable=False)
    punch_out = Column(String(8), nullable=True)
    work_hours = Column(Float, default=0.0)
    punch_in_lat = Column(Float, nullable=True)
    punch_in_lng = Column(Float, nullable=True)
    punch_out_lat = Column(Float, nullable=True)
    punch_out_lng = Column(Float, nullable=True)
    is_tour = Column(Integer, default=0)
    tour_approval_status = Column(String(50), nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class EmployeeLocationLogModel(Base):
    """Continuous GPS breadcrumbs while employee is punched in (field tracking)."""
    __tablename__ = "employee_location_logs"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    employee_id = Column(String(50), index=True, nullable=False)
    employee_name = Column(String(255), nullable=True)
    date = Column(String(10), index=True, nullable=False)
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    accuracy = Column(Float, nullable=True)
    speed = Column(Float, nullable=True)
    heading = Column(Float, nullable=True)
    recorded_at = Column(DateTime, default=datetime.now, index=True)
    source = Column(String(32), default="web")


class LatePunchInRequestModel(Base):
    __tablename__ = "late_punch_in_requests"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    attendance_id = Column(String(36), ForeignKey('attendance.id'), index=True)
    employee_id = Column(String(50), index=True)
    employee_name = Column(String(255))
    punch_in_time = Column(String(8))  # HH:MM:SS
    minutes_late = Column(Integer)  # how many minutes after 10:30
    status = Column(String(50), default='Pending')  # 'Pending', 'Approved', 'Rejected'
    employee_reason = Column(String(500), nullable=True)
    approver_id = Column(String(50), nullable=True)
    approver_name = Column(String(255), nullable=True)
    approval_reason = Column(String(500), nullable=True)
    punch_in_date = Column(String(10), index=True)
    requested_at = Column(DateTime, default=datetime.now)
    approved_at = Column(DateTime, nullable=True)


class LatePunchOutRequestModel(Base):
    __tablename__ = "late_punch_out_requests"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    attendance_id = Column(String(36), ForeignKey('attendance.id'), index=True)
    employee_id = Column(String(50), index=True)
    employee_name = Column(String(255))
    punch_out_time = Column(String(8))  # HH:MM:SS
    minutes_late = Column(Integer)  # how many minutes after 7 PM (19:00)
    status = Column(String(50), default='Pending')  # 'Pending', 'Approved', 'Rejected'
    employee_reason = Column(String(500), nullable=True)
    approver_id = Column(String(50), nullable=True)
    approver_name = Column(String(255), nullable=True)
    approval_reason = Column(String(500), nullable=True)
    punch_out_date = Column(String(10), index=True)
    requested_at = Column(DateTime, default=datetime.now)
    approved_at = Column(DateTime, nullable=True)


class EarlyPunchOutRequestModel(Base):
    __tablename__ = "early_punch_out_requests"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    attendance_id = Column(String(36), ForeignKey('attendance.id'), index=True)
    employee_id = Column(String(50), index=True)
    employee_name = Column(String(255))
    punch_out_time = Column(String(8))  # HH:MM:SS
    minutes_early = Column(Integer)  # minutes before 6:15 PM
    status = Column(String(50), default='Pending')  # 'Pending', 'Approved', 'Rejected'
    employee_reason = Column(String(500), nullable=True)
    approver_id = Column(String(50), nullable=True)
    approver_name = Column(String(255), nullable=True)
    approval_reason = Column(String(500), nullable=True)
    punch_out_date = Column(String(10), index=True)
    requested_at = Column(DateTime, default=datetime.now)
    approved_at = Column(DateTime, nullable=True)


class HalfDayPunchInRequestModel(Base):
    __tablename__ = "half_day_punch_in_requests"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    attendance_id = Column(String(36), ForeignKey('attendance.id'), index=True)
    employee_id = Column(String(50), index=True)
    employee_name = Column(String(255))
    punch_in_time = Column(String(8))  # HH:MM:SS
    minutes_after_threshold = Column(Integer)  # minutes after 10:00 AM
    status = Column(String(50), default='Pending')  # 'Pending', 'Approved', 'Rejected'
    employee_reason = Column(String(500), nullable=True)
    approver_id = Column(String(50), nullable=True)
    approver_name = Column(String(255), nullable=True)
    approval_reason = Column(String(500), nullable=True)
    punch_in_date = Column(String(10), index=True)
    requested_at = Column(DateTime, default=datetime.now)
    approved_at = Column(DateTime, nullable=True)


class SettingsModel(Base):
    __tablename__ = "settings"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    config_key = Column(String(255), unique=True, index=True)
    value = Column(String(1000), nullable=True)

class LeaveModel(Base):
    __tablename__ = "leaves"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    employee_id = Column(String(50), index=True)
    employee_name = Column(String(255))
    leave_type = Column(String(50))
    start_date = Column(String(10))
    end_date = Column(String(10))
    days = Column(Integer)
    half_day_session = Column(String(20), nullable=True)  # First Half | Second Half
    reason = Column(String(500))
    attachment_path = Column(String(500), nullable=True)
    status = Column(String(50), default='Pending')
    approver_id = Column(String(50), nullable=True)
    approver_name = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.now)


class LeavePolicyModel(Base):
    __tablename__ = "leave_policy"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    paid_leaves_per_year = Column(Integer, default=12)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class GovernmentHolidayModel(Base):
    __tablename__ = "government_holidays"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    date = Column(String(10), index=True)  # YYYY-MM-DD
    name = Column(String(255))
    description = Column(String(500), nullable=True)
    created_at = Column(DateTime, default=datetime.now)


class DocumentModel(Base):
    __tablename__ = "documents"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    employee_id = Column(String(50), index=True)
    employee_name = Column(String(255))
    document_type = Column(String(100))
    file_name = Column(String(255))
    file_path = Column(String(500))
    expiry_date = Column(String(10), nullable=True)
    uploaded_at = Column(DateTime, default=datetime.now)

class ExpenseModel(Base):
    __tablename__ = "expenses"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    employee_id = Column(String(50), index=True)
    employee_name = Column(String(255))
    amount = Column(Float)
    category = Column(String(100))
    description = Column(String(500))
    receipt_path = Column(String(500), nullable=True)
    attachment_path_1 = Column(String(500), nullable=True)
    attachment_path_2 = Column(String(500), nullable=True)
    status = Column(String(50), default='Pending')
    # First level approval (Accountant)
    accountant_approver_id = Column(String(50), nullable=True)
    accountant_approver_name = Column(String(255), nullable=True)
    accountant_approved_at = Column(DateTime, nullable=True)
    accountant_approved_amount = Column(Float, nullable=True)  # For partial approvals
    accountant_approval_reason = Column(String(500), nullable=True)  # For partial approval/rejection reason
    # Second level approval (Admin)
    admin_approver_id = Column(String(50), nullable=True)
    admin_approver_name = Column(String(255), nullable=True)
    admin_approved_at = Column(DateTime, nullable=True)
    # Keep old fields for backward compatibility
    approver_id = Column(String(50), nullable=True)
    approver_name = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.now)

class DailyWorkLogModel(Base):
    __tablename__ = "daily_work_logs"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    employee_id = Column(String(50), index=True)
    employee_name = Column(String(255))
    log_date = Column(String(10), index=True)
    summary = Column(String(2000))
    created_at = Column(DateTime, default=datetime.now)

class CustomerModel(Base):
    __tablename__ = "customers"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    customer_id = Column(String(50), unique=True, index=True)
    company_name = Column(String(255), index=True)
    gst_number = Column(String(50), nullable=True)
    contact_person_name = Column(String(255))
    phone = Column(String(20), nullable=True)
    email = Column(String(255), nullable=True)
    address_line = Column(String(500), nullable=True)
    city = Column(String(100), nullable=True)
    state = Column(String(100), nullable=True)
    pincode = Column(String(20), nullable=True)
    country = Column(String(100), nullable=True, default='India')
    status = Column(String(50), default='Active')
    entity_type = Column(Integer, default=0, index=True)  # 0 = customer, 1 = vendor
    # JSON array: [{"id": "...", "file_name": "...", "url": "/uploads/... or https://..."}]
    attachments_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

class CustomerContactModel(Base):
    __tablename__ = "customer_contacts"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    customer_id = Column(String(36), ForeignKey('customers.id'), index=True)
    contact_person_name = Column(String(255))
    designation = Column(String(255), nullable=True)
    phone = Column(String(20), nullable=True)
    email = Column(String(255), nullable=True)
    is_primary = Column(Integer, default=0)  # 0 or 1
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

class CustomerAddressModel(Base):
    __tablename__ = "customer_addresses"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    customer_id = Column(String(36), ForeignKey('customers.id'), index=True)
    address_line = Column(String(500))
    city = Column(String(100), nullable=True)
    state = Column(String(100), nullable=True)
    pincode = Column(String(20), nullable=True)
    country = Column(String(100), nullable=True, default='India')
    is_primary = Column(Integer, default=0)  # 0 or 1
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

class TaskModel(Base):
    __tablename__ = "tasks"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    task_id = Column(String(50), unique=True, index=True)
    title = Column(String(255), index=True)
    description = Column(String(1000), nullable=True)
    priority = Column(String(50), default='Medium')  # Low, Medium, High
    assigned_to_employee_id = Column(String(50), index=True)
    assigned_to_name = Column(String(255))
    created_by_employee_id = Column(String(50), nullable=True)
    created_by_name = Column(String(255), nullable=True)
    due_date = Column(String(50), index=True)  # YYYY-MM-DD
    status = Column(String(50), default='Pending', index=True)  # Pending, In Progress, Completed, Overdue, Approval Pending
    estimated_time_minutes = Column(Integer, nullable=True)  # Estimated time in minutes
    actual_time_minutes = Column(Integer, nullable=True)  # Actual time spent in minutes
    attachment_path = Column(String(500), nullable=True)
    completion_notes = Column(String(1000), nullable=True)
    completion_percentage = Column(Integer, default=0)  # 0-100, percentage of completion
    completed_at = Column(DateTime, nullable=True)
    # Set when the task was created for a service & maintenance ticket (opens that ticket from the task screen)
    service_request_id = Column(String(36), nullable=True, index=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

class TaskApprovalModel(Base):
    __tablename__ = "task_approvals"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    task_id = Column(String(50), index=True)
    request_type = Column(String(100))  # carry_forward, others in future
    requested_by_employee_id = Column(String(50))
    requested_by_name = Column(String(255))
    requested_at = Column(DateTime, default=datetime.now)
    reason = Column(String(500), nullable=True)
    status = Column(String(50), default='Pending')  # Pending, Approved, Rejected
    approver_id = Column(String(50), nullable=True)
    approver_name = Column(String(255), nullable=True)
    approved_at = Column(DateTime, nullable=True)
    approval_comment = Column(String(500), nullable=True)
    new_due_date = Column(String(50), nullable=True)  # When approved, shifts to this date
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

class TaskCommentModel(Base):
    __tablename__ = "task_comments"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    task_id = Column(String(50), index=True)
    author_employee_id = Column(String(50))
    author_name = Column(String(255))
    content = Column(String(2000))
    created_at = Column(DateTime, default=datetime.now, index=True)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

class TaskTimeLogModel(Base):
    __tablename__ = "task_time_logs"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    task_id = Column(String(50), index=True)
    logged_by_employee_id = Column(String(50))
    logged_by_name = Column(String(255))
    time_spent_minutes = Column(Integer)  # Time in minutes
    description = Column(String(500), nullable=True)  # What work was done
    log_date = Column(String(50), default=lambda: datetime.now().strftime('%Y-%m-%d'))
    created_at = Column(DateTime, default=datetime.now, index=True)

class TaskAttachmentModel(Base):
    __tablename__ = "task_attachments"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    task_id = Column(String(50), index=True)
    uploaded_by_employee_id = Column(String(50))
    uploaded_by_name = Column(String(255))
    file_name = Column(String(255))
    file_url = Column(String(500))  # S3 URL or local path
    file_size = Column(Integer, nullable=True)  # File size in bytes
    file_type = Column(String(50), nullable=True)  # e.g., 'pdf', 'image', 'document'
    created_at = Column(DateTime, default=datetime.now, index=True)

class LeadModel(Base):
    __tablename__ = "leads"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    contact_name = Column(String(255), index=True)
    company = Column(String(255), index=True)
    email = Column(String(255), index=True)
    phone = Column(String(20), nullable=True)
    source = Column(String(100), default='Other')
    status = Column(String(50), default='New', index=True)
    value = Column(Float, nullable=True)
    brief_of_enquiry = Column('notes', String(1000), nullable=True)
    assigned_to_employee_id = Column(String(50), nullable=True, index=True)
    assigned_to_name = Column(String(255), nullable=True)
    created_by_employee_id = Column(String(50), nullable=True, index=True)
    created_by_name = Column(String(255), nullable=True)
    category = Column(String(100), nullable=True)
    sub_category = Column(String(100), nullable=True)
    customer_id = Column(String(36), ForeignKey('customers.id'), nullable=True, index=True)
    vendor_id = Column(String(36), ForeignKey('customers.id'), nullable=True, index=True)
    vendor_name = Column(String(255), nullable=True)
    enquiry_date = Column(String(10), nullable=True)  # YYYY-MM-DD
    contacts = Column(String(2000), nullable=True)  # JSON string: list of {name, designation, email, number}
    negotiation_price = Column(Float, nullable=True)  # Price during negotiation phase
    negotiation_terms = Column(String(500), nullable=True)  # Terms and conditions during negotiation
    workflow_stage = Column(String(50), nullable=True, index=True)  # carry-and-order PRD pipeline
    workflow_payload = Column(Text, nullable=True)  # JSON: BOM, offers, follow-ups, closure
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

class LeadActivityModel(Base):
    __tablename__ = "lead_activities"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    lead_id = Column(String(36), index=True)
    activity_type = Column(String(100))
    summary = Column(String(500))
    created_by_id = Column(String(50), nullable=True)
    created_by_name = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.now)

class LeadStatusHistoryModel(Base):
    __tablename__ = "lead_status_history"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    lead_id = Column(String(36), index=True)
    old_status = Column(String(50))
    new_status = Column(String(50))
    changed_by_employee_id = Column(String(50), nullable=True, index=True)
    changed_by_name = Column(String(255), nullable=True)
    change_comment = Column(String(500), nullable=True)
    changed_at = Column(DateTime, default=datetime.now, index=True)

class LeadReminderModel(Base):
    __tablename__ = "lead_reminders"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    lead_id = Column(String(36), index=True)
    reminder_datetime = Column(DateTime, nullable=False, index=True)
    description = Column(String(500), nullable=False)
    is_completed = Column(String(50), default='False')
    created_by_id = Column(String(50), nullable=True)
    created_by_name = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.now)

class LeadAttachmentModel(Base):
    __tablename__ = "lead_attachments"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    lead_id = Column(String(36), index=True)
    file_url = Column(String(500), nullable=False)  # S3 URL
    file_name = Column(String(255), nullable=False)
    file_type = Column(String(50), nullable=True)  # e.g., 'image/png', 'application/pdf'
    file_size = Column(Integer, nullable=True)  # in bytes
    uploaded_by_id = Column(String(50), nullable=True)
    uploaded_by_name = Column(String(255), nullable=True)
    uploaded_at = Column(DateTime, default=datetime.now)


class LeadCategoryModel(Base):
    __tablename__ = "lead_categories"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name = Column(String(150), unique=True, nullable=False, index=True)
    sort_order = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.now)


class LeadSubCategoryModel(Base):
    __tablename__ = "lead_subcategories"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    category_id = Column(String(36), ForeignKey('lead_categories.id', ondelete='CASCADE'), index=True)
    name = Column(String(150), nullable=False)
    sort_order = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.now)


class OrderModel(Base):
    __tablename__ = "orders"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    order_id = Column(String(50), unique=True, index=True)  # Unique order number
    lead_id = Column(String(36), index=True)  # Link to the won lead
    customer_name = Column(String(255), index=True)
    contact_person = Column(String(255), nullable=True)
    contact_number = Column(String(20), nullable=True)
    mail_id = Column(String(255), nullable=True)
    offer_no = Column(String(100), nullable=True)
    offer_date = Column(DateTime, nullable=True)
    product = Column(String(255), nullable=True)
    cust_supply_po_value = Column(Float, nullable=True)
    cust_po_no = Column(String(100), nullable=True)
    po_date = Column(DateTime, nullable=True)
    order_copy_received_date = Column(DateTime, nullable=True)
    payment_terms = Column(String(255), nullable=True)
    advance_payment = Column(Float, nullable=True)
    delivery_committed = Column(DateTime, nullable=True)
    vendor_po_no = Column(String(100), nullable=True)
    vendor_name = Column(String(255), nullable=True)
    vendor_po_date = Column(DateTime, nullable=True)
    vendor_po_value = Column(Float, nullable=True)
    resoline_tax_invoice_no = Column(String(100), nullable=True)
    resoline_invoice_date = Column(DateTime, nullable=True)
    invoice_amount = Column(Float, nullable=True)
    vendor_invoice_no = Column(String(100), nullable=True)
    vendor_dispatch_lr_no = Column(String(100), nullable=True)
    vendor_dispatch_transport = Column(String(255), nullable=True)
    material_check = Column(String(50), nullable=True)  # Status
    customer_dispatch_details = Column(String(500), nullable=True)
    material_received_by_cust = Column(DateTime, nullable=True)
    installation_successful = Column(String(50), default='Pending')  # Pending/Completed
    installation_service_report_no = Column(String(100), nullable=True)
    service_report_date = Column(DateTime, nullable=True)
    service_charges = Column(Float, nullable=True)
    final_payment_due = Column(Float, nullable=True)
    final_payment_date = Column(DateTime, nullable=True)
    subscription_start_date = Column(DateTime, nullable=True)
    subscription_end_date = Column(DateTime, nullable=True)
    subscription_status = Column(String(50), default='Active')  # Active/Expiring Soon/Expired
    renewal_reminder_sent = Column(String(50), default='False')
    remarks = Column(String(500), nullable=True)  # REMARK/STATUS
    order_status = Column(String(50), default='Open')  # Open/In Progress/Completed/Cancelled
    offer_copy_path = Column(String(500), nullable=True)  # Path to uploaded offer copy
    order_copy_path = Column(String(500), nullable=True)  # Path to uploaded order copy
    estimation = Column(Float, nullable=True)  # Estimation value (similar to story points)
    subscription_reminder_sent_30 = Column(String(50), default='False')  # 30 days before
    subscription_reminder_sent_7 = Column(String(50), default='False')  # 7 days before
    subscription_reminder_sent_1 = Column(String(50), default='False')  # 1 day before
    assigned_to_employee_id = Column(String(50), nullable=True, index=True)
    assigned_to_name = Column(String(255), nullable=True)
    created_by_employee_id = Column(String(50), nullable=True)
    created_by_name = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

class OrderActivityModel(Base):
    __tablename__ = "order_activities"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    order_id = Column(String(36), index=True)  # Link to Order
    activity_type = Column(String(100))  # Update/Status Change/Renewal Reminder/Note
    summary = Column(String(500))
    details = Column(String(2000), nullable=True)  # JSON for additional details
    created_by_id = Column(String(50), nullable=True)
    created_by_name = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.now)

class SubscriptionReminderModel(Base):
    __tablename__ = "subscription_reminders"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    order_id = Column(String(36), index=True)
    reminder_date = Column(DateTime, nullable=False)
    reminder_type = Column(String(100))  # 30days_before/7days_before/on_expiry
    is_sent = Column(String(50), default='False')
    sent_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.now)

# ============= VEHICLE TRACKING MODELS =============

class VehicleModel(Base):
    __tablename__ = "vehicles"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    vehicle_name = Column(String(255), index=True)
    vehicle_type = Column(String(100))  # Car, Bike, Van, Truck, etc.
    fuel_type = Column(String(50))  # Petrol, Diesel, Electric, Hybrid
    registration_number = Column(String(50), unique=True, index=True)
    milage = Column(Float)  # km/liter or km/charge for electric
    current_meter_reading = Column(Float, nullable=True)  # Latest meter reading in km
    status = Column(String(50), default='Active')  # Active, Inactive, Under Maintenance
    photo_path = Column(String(500), nullable=True)  # Photo of the vehicle
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

class VehicleUsageModel(Base):
    __tablename__ = "vehicle_usage"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    vehicle_id = Column(String(36), ForeignKey('vehicles.id'), index=True, nullable=True)
    employee_id = Column(String(50), index=True)
    employee_name = Column(String(255))
    start_meter_reading = Column(Float)  # Starting km reading
    start_reading_photo_path = Column(String(500), nullable=True)  # Photo of meter at start
    end_meter_reading = Column(Float, nullable=True)  # Ending km reading
    end_reading_photo_path = Column(String(500), nullable=True)  # Photo of meter at end
    km_driven = Column(Float, nullable=True)  # Calculated distance (end - start)
    fuel_consumed = Column(Float, nullable=True)  # Calculated based on km_driven / milage
    own_vehicle_type = Column(String(100), nullable=True)  # Car, Bike, Van, etc. when using own vehicle
    own_vehicle_milage = Column(Float, nullable=True)  # Mileage when using own vehicle (km/liter)
    start_date = Column(DateTime, default=datetime.now)
    end_date = Column(DateTime, nullable=True)
    status = Column(String(50), default='Active')  # Active, Completed
    is_claimed = Column(Integer, default=0)  # 1 = already claimed in a fuel expense claim, 0 = not claimed
    notes = Column(String(500), nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

class FuelExpenseClaimModel(Base):
    __tablename__ = "fuel_expense_claims"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    vehicle_usage_id = Column(String(36), ForeignKey('vehicle_usage.id'), index=True)
    employee_id = Column(String(50), index=True)
    employee_name = Column(String(255))
    vehicle_id = Column(String(36), ForeignKey('vehicles.id'), index=True)
    vehicle_name = Column(String(255))
    km_driven = Column(Float)  # KM driven for this claim
    fuel_consumed = Column(Float)  # Fuel consumed based on milage
    claimed_amount = Column(Float)  # Amount claimed by employee
    price_per_liter = Column(Float)  # Current fuel price (Petrol rate, etc.)
    claim_status = Column(String(50), default='Pending')  # Pending, Approved, Rejected, Partially-Approved
    is_valid = Column(Integer, default=1)  # 1 = Valid (claim matches actual consumption), 0 = Invalid
    validation_message = Column(String(500), nullable=True)  # Message about validation
    approver_id = Column(String(50), nullable=True)
    approver_name = Column(String(255), nullable=True)
    approved_amount = Column(Float, nullable=True)  # Amount finally approved
    approval_notes = Column(String(500), nullable=True)
    approved_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

class CGWFlowMetreModel(Base):
    __tablename__ = "cgw_flow_metres"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    inventory_id = Column(String(50), unique=True, index=True)
    customer_id = Column(String(36), ForeignKey('customers.id'), index=True)
    customer_name = Column(String(255), index=True)
    location = Column(String(500), nullable=True)
    contact_person = Column(String(255), nullable=True)
    equipment_name = Column(String(255), nullable=True)
    flowmeter_details = Column(String(1000), nullable=True)
    product_code = Column(String(100), nullable=True)
    model_no = Column(String(100), nullable=True)
    system_mobile_number = Column(String(20), nullable=True)
    person_mobile_number = Column(String(20), nullable=True)
    email_id = Column(String(255), nullable=True)
    date_of_commissioning = Column(String(10), nullable=True)  # YYYY-MM-DD
    url_link = Column(String(500), nullable=True)
    user_id = Column(String(100), nullable=True)
    password = Column(String(255), nullable=True)
    status = Column(String(50), default='Active')  # Active, Inactive, Maintenance
    renewal_date = Column(String(10), nullable=True)  # YYYY-MM-DD
    review = Column(String(1000), nullable=True)
    calibration_certificate = Column(String(500), nullable=True)  # File URL
    flow_meter_make = Column(String(100), nullable=True)
    flow_meter_size = Column(String(200), nullable=True)
    flow_meter_serial = Column(String(200), nullable=True)
    flow_meter_commissioning_date = Column(String(10), nullable=True)  # YYYY-MM-DD
    calibration_valid_from = Column(String(10), nullable=True)
    calibration_valid_to = Column(String(10), nullable=True)
    telemetry_applicable = Column(String(10), nullable=True)
    telemetry_company = Column(String(50), nullable=True)
    telemetry_company_other = Column(String(200), nullable=True)
    telemetry_communication_via = Column(String(50), nullable=True)
    telemetry_sim_provider = Column(String(50), nullable=True)
    telemetry_sim_provider_other = Column(String(200), nullable=True)
    telemetry_sim_number = Column(String(100), nullable=True)
    telemetry_sim_valid_from = Column(String(10), nullable=True)
    telemetry_sim_valid_to = Column(String(10), nullable=True)
    telemetry_product_code = Column(String(100), nullable=True)
    telemetry_serial_number = Column(String(200), nullable=True)
    telemetry_commissioning_date = Column(String(10), nullable=True)  # YYYY-MM-DD
    telemetry_sim_changed_count = Column(String(50), nullable=True)
    telemetry_recharge_count = Column(String(50), nullable=True)
    telemetry_portal_url = Column(String(500), nullable=True)
    telemetry_username = Column(String(200), nullable=True)
    telemetry_password = Column(String(255), nullable=True)
    telemetry_valid_from = Column(String(10), nullable=True)
    telemetry_valid_to = Column(String(10), nullable=True)
    telemetry_uploaded_previous_year = Column(String(10), nullable=True)
    telemetry_previous_serial = Column(String(200), nullable=True)
    telemetry_previous_data_available = Column(String(10), nullable=True)
    telemetry_previous_data_from = Column(String(10), nullable=True)
    telemetry_previous_data_to = Column(String(10), nullable=True)
    # JSON blob for per-inventory piezometer details (wizard step 4); schema TBD
    piezometer_details_json = Column(Text, nullable=True)
    remarks = Column(String(1000), nullable=True)
    noc_document_url = Column(String(1000), nullable=True)
    noc_project_name = Column(String(500), nullable=True)
    noc_project_address = Column(String(1000), nullable=True)
    noc_communication_address = Column(String(1000), nullable=True)
    noc_no = Column(String(200), nullable=True)
    noc_application_no = Column(String(200), nullable=True)
    noc_project_status = Column(String(100), nullable=True)  # existing_ground_water | new_ground_water
    noc_type = Column(String(50), nullable=True)  # new | renewal
    noc_valid_from = Column(String(10), nullable=True)  # YYYY-MM-DD
    noc_valid_upto = Column(String(10), nullable=True)  # YYYY-MM-DD
    noc_permitted_m3_per_day = Column(String(100), nullable=True)
    noc_permitted_m3_per_year = Column(String(100), nullable=True)
    noc_existing_bw_count = Column(String(100), nullable=True)
    noc_total_proposed_bw_count = Column(String(100), nullable=True)
    noc_flowmeter_applicable = Column(String(10), nullable=True)  # yes | no
    noc_flowmeter_count = Column(String(100), nullable=True)
    noc_piezometer_applicable = Column(String(10), nullable=True)  # yes | no
    noc_piezometer_count = Column(String(100), nullable=True)
    noc_bhuneer_user_id = Column(String(200), nullable=True)
    noc_bhuneer_password = Column(String(255), nullable=True)
    noc_nocap_user_id = Column(String(200), nullable=True)
    noc_nocap_password = Column(String(255), nullable=True)
    # JSON list of NOC periods (each with its own validity dates and PDF)
    noc_records_json = Column(Text, nullable=True)
    # JSON: {"flow_meter":[{id,file_name,url}], "telemetry":[...], ...}
    cgw_attachments_json = Column(Text, nullable=True)
    wizard_draft_json = Column(Text, nullable=True)
    created_by_name = Column(String(255), nullable=True)
    last_modified_by_name = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class AppSettingModel(Base):
    """Key/value application settings (e.g. CGW renewal digest recipient)."""
    __tablename__ = 'app_settings'
    key = Column(String(100), primary_key=True)
    value = Column(String(2000), nullable=True)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class StockItemModel(Base):
    """Manual stock master (Tally-style stock items maintained in CRM)."""
    __tablename__ = 'stock_items'
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name = Column(String(255), index=True, nullable=False)
    alias = Column(String(255), nullable=True)
    item_code = Column(String(100), nullable=True, index=True)
    stock_group = Column(String(255), nullable=True, index=True)
    unit = Column(String(50), nullable=False, default='Nos')
    hsn_code = Column(String(50), nullable=True)
    godown = Column(String(255), nullable=True, index=True)
    opening_qty = Column(Float, default=0)
    quantity = Column(Float, default=0)  # current / closing qty
    rate = Column(Float, default=0)
    value = Column(Float, default=0)  # usually quantity * rate
    reorder_level = Column(Float, nullable=True)
    sku = Column(String(100), nullable=True, unique=True)
    barcode = Column(String(100), nullable=True)
    selling_price = Column(Numeric(14, 2), nullable=False, default=0)
    tax_percent = Column(Numeric(14, 2), nullable=False, default=0)
    min_stock = Column(Numeric(14, 3), nullable=True)
    reorder_qty = Column(Numeric(14, 3), nullable=True)
    preferred_supplier_id = Column(String(36), nullable=True)
    status = Column(String(20), nullable=False, default='active', index=True)
    notes = Column(String(1000), nullable=True)
    created_by_employee_id = Column(String(50), nullable=True)
    created_by_name = Column(String(255), nullable=True)
    updated_by_employee_id = Column(String(50), nullable=True)
    updated_by_name = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class BusinessPotentialModel(Base):
    """CRM business potential / opportunity tracker."""
    __tablename__ = 'business_potentials'
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    account_name = Column(String(255), index=True, nullable=False)
    customer_id = Column(String(36), nullable=True, index=True)
    customer_name = Column(String(255), nullable=True)
    location = Column(String(255), nullable=True)
    opportunity = Column(String(255), nullable=True)
    estimated_value = Column(Float, default=0)
    probability = Column(Integer, default=0)
    stage = Column(String(50), nullable=False, default='Identified', index=True)
    expected_date = Column(String(20), nullable=True)
    assigned_to_employee_id = Column(String(50), nullable=True, index=True)
    assigned_to_name = Column(String(255), nullable=True)
    notes = Column(String(2000), nullable=True)
    created_by_employee_id = Column(String(50), nullable=True)
    created_by_name = Column(String(255), nullable=True)
    updated_by_employee_id = Column(String(50), nullable=True)
    updated_by_name = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class BusinessPotentialRecordModel(Base):
    """Imported CGWA / NOCAP Excel rows shown on Business Potential."""
    __tablename__ = 'business_potential_records'
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    source_key = Column(String(50), index=True, nullable=False)
    source_label = Column(String(100), nullable=True)
    source_file = Column(String(255), nullable=True)
    source_sheet = Column(String(100), index=True, nullable=True)
    application_code = Column(String(80), index=True, nullable=True)
    application_type = Column(String(80), index=True, nullable=True)
    application_number = Column(String(120), index=True, nullable=True)
    application_status = Column(String(80), index=True, nullable=True)
    msme = Column(String(50), nullable=True)
    relaxation = Column(String(50), nullable=True)
    project_name = Column(String(500), index=True, nullable=True)
    geology = Column(String(255), nullable=True)
    category_description = Column(String(255), nullable=True)
    gw_utilisation_for = Column(String(255), nullable=True)
    state_name = Column(String(100), nullable=True)
    district_name = Column(String(120), index=True, nullable=True)
    sub_district_name = Column(String(120), nullable=True)
    village_name = Column(String(255), nullable=True)
    proposed_address = Column(Text, nullable=True)
    communication_address = Column(Text, nullable=True)
    contact_email = Column(String(255), nullable=True)
    contact_phone = Column(String(80), nullable=True)
    renewal_apply_area_type = Column(String(255), nullable=True)
    first_apply_area_type = Column(String(255), nullable=True)
    apply_area_type = Column(String(255), nullable=True)
    present_area_type = Column(String(255), nullable=True)
    eligible_exemption = Column(String(80), nullable=True)
    net_gw_requirement = Column(String(80), nullable=True)
    issued_letter_type = Column(String(120), nullable=True)
    latitude = Column(String(50), nullable=True)
    longitude = Column(String(50), nullable=True)
    validity_start = Column(String(40), nullable=True)
    validity_end = Column(String(40), nullable=True)
    noc_number = Column(String(160), index=True, nullable=True)
    application_created_date = Column(String(40), nullable=True)
    application_submitted_date = Column(String(40), nullable=True)
    application_approved_date = Column(String(40), nullable=True)
    date_of_commencement = Column(String(40), nullable=True)
    date_of_expansion = Column(String(40), nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    assigned_to_employee_id = Column(String(50), index=True, nullable=True)
    assigned_to_name = Column(String(255), nullable=True)
    bpo_status = Column(String(40), index=True, nullable=True)
    next_follow_up_date = Column(String(20), index=True, nullable=True)
    last_follow_up_at = Column(DateTime, nullable=True)
    follow_up_count = Column(Integer, default=0)
    converted_customer_id = Column(String(36), index=True, nullable=True)
    converted_customer_ledger_id = Column(String(40), nullable=True)
    converted_at = Column(DateTime, nullable=True)
    converted_by_employee_id = Column(String(50), nullable=True)
    converted_by_name = Column(String(255), nullable=True)
    bpo_disqualify_reason = Column(Text, nullable=True)
    last_follow_up_notes = Column(Text, nullable=True)


class BusinessPotentialFollowUpModel(Base):
    __tablename__ = 'business_potential_follow_ups'
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    record_id = Column(String(36), index=True, nullable=False)
    outcome = Column(String(40), index=True, nullable=False)
    notes = Column(Text, nullable=True)
    next_follow_up_date = Column(String(20), nullable=True)
    created_by_employee_id = Column(String(50), index=True, nullable=True)
    created_by_name = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.now, index=True)


class BusinessPotentialBpoTargetModel(Base):
    __tablename__ = 'business_potential_bpo_targets'
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    employee_id = Column(String(50), index=True, nullable=False)
    employee_name = Column(String(255), nullable=True)
    target_date = Column(String(20), index=True, nullable=False)
    target_count = Column(Integer, nullable=False, default=0)
    created_by_employee_id = Column(String(50), nullable=True)
    created_by_name = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.now)


# Create all tables. Do not crash the process — a hard fail here 502s nginx
# and browsers report the missing CORS headers as a CORS error.
try:
    Base.metadata.create_all(bind=engine)
except Exception as e:
    print(f'Base.metadata.create_all failed (API will still start): {e}')


def _safe_migrate(fn):
    """Import-time migrations must not take down uvicorn (nginx 502)."""
    try:
        fn()
    except Exception as e:
        print(f'Startup migration {fn.__name__} skipped (API will still start): {e}')

SETTING_CGW_DIGEST_EMAIL = 'cgw_renewal_digest_email'
SETTING_CGW_DIGEST_ENABLED = 'cgw_renewal_digest_enabled'


def app_setting_get(db: Session, key: str) -> Optional[str]:
    row = db.query(AppSettingModel).filter(AppSettingModel.key == key).first()
    return row.value if row else None


def app_setting_set(db: Session, key: str, value: Optional[str]):
    """Persist a setting; value None clears to empty string."""
    v = value if value is not None else ''
    row = db.query(AppSettingModel).filter(AppSettingModel.key == key).first()
    now = datetime.now(timezone.utc)
    if row:
        row.value = v
        row.updated_at = now
    else:
        db.add(AppSettingModel(key=key, value=v, updated_at=now))
    db.commit()


def parse_cgw_renewal_date(raw) -> Optional[date]:
    """Parse renewal_date from DB (YYYY-MM-DD, DD/MM/YYYY, etc.)."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    m = re.match(r'^(\d{4})-(\d{2})-(\d{2})', s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m = re.match(r'^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$', s)
    if m:
        try:
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            return date(y, mo, d)
        except ValueError:
            return None
    try:
        return datetime.strptime(s[:10], '%Y-%m-%d').date()
    except ValueError:
        pass
    try:
        t = datetime.fromisoformat(s.replace('Z', '+00:00'))
        return t.date()
    except ValueError:
        return None

def migrate_leads_add_created_by():
    """Add created_by_employee_id, created_by_name to leads if missing (for Sales ownership)."""
    from sqlalchemy import text
    with engine.connect() as conn:
        try:
            r = conn.execute(text("PRAGMA table_info(leads)"))
            cols = [row[1] for row in r.fetchall()]
            if 'created_by_employee_id' not in cols:
                conn.execute(text("ALTER TABLE leads ADD COLUMN created_by_employee_id VARCHAR"))
            if 'created_by_name' not in cols:
                conn.execute(text("ALTER TABLE leads ADD COLUMN created_by_name VARCHAR"))
            conn.commit()
        except Exception:
            pass

_safe_migrate(migrate_leads_add_created_by)
def migrate_attendance_location_and_tour():
    """Add location and tour columns to attendance if missing."""
    from sqlalchemy import text
    with engine.connect() as conn:
        try:
            r = conn.execute(text("PRAGMA table_info(attendance)"))
            cols = [row[1] for row in r.fetchall()]
            adds = [
                ('punch_in_lat', 'FLOAT'), ('punch_in_lng', 'FLOAT'),
                ('punch_out_lat', 'FLOAT'), ('punch_out_lng', 'FLOAT'),
                ('is_tour', 'INTEGER'), ('tour_approval_status', 'TEXT'),
            ]
            for col, typ in adds:
                if col not in cols:
                    conn.execute(text(f"ALTER TABLE attendance ADD COLUMN {col} {typ}"))
            conn.commit()
        except Exception:
            pass

_safe_migrate(migrate_attendance_location_and_tour)
def migrate_attendance_sessions_table():
    """Create attendance_sessions table if missing."""
    from sqlalchemy import text
    with engine.connect() as conn:
        try:
            # Check if table exists (works for both MySQL and SQLite)
            try:
                r = conn.execute(text("SHOW TABLES LIKE 'attendance_sessions'"))
                if not r.fetchone():
                    # Create the table for MySQL
                    conn.execute(text("""
                        CREATE TABLE attendance_sessions (
                            id VARCHAR(36) PRIMARY KEY,
                            attendance_id VARCHAR(36) NOT NULL,
                            session_number INTEGER DEFAULT 1,
                            punch_in VARCHAR(10),
                            punch_out VARCHAR(10),
                            work_hours FLOAT DEFAULT 0.0,
                            punch_in_lat FLOAT,
                            punch_in_lng FLOAT,
                            punch_out_lat FLOAT,
                            punch_out_lng FLOAT,
                            is_tour INTEGER DEFAULT 0,
                            tour_approval_status VARCHAR(50),
                            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                            FOREIGN KEY(attendance_id) REFERENCES attendance(id),
                            INDEX idx_attendance_sessions_attendance_id (attendance_id)
                        )
                    """))
            except:
                # Try SQLite syntax as fallback
                r = conn.execute(text("SELECT name FROM sqlite_master WHERE type='table' AND name='attendance_sessions'"))
                if not r.fetchone():
                    conn.execute(text("""
                        CREATE TABLE attendance_sessions (
                            id VARCHAR PRIMARY KEY,
                            attendance_id VARCHAR NOT NULL,
                            session_number INTEGER DEFAULT 1,
                            punch_in VARCHAR NOT NULL,
                            punch_out VARCHAR,
                            work_hours FLOAT DEFAULT 0.0,
                            punch_in_lat FLOAT,
                            punch_in_lng FLOAT,
                            punch_out_lat FLOAT,
                            punch_out_lng FLOAT,
                            is_tour INTEGER DEFAULT 0,
                            tour_approval_status VARCHAR,
                            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                            FOREIGN KEY(attendance_id) REFERENCES attendance(id)
                        )
                    """))
                    conn.execute(text("CREATE INDEX idx_attendance_sessions_attendance_id ON attendance_sessions(attendance_id)"))
            conn.commit()
        except Exception as e:
            print(f"Migration error for attendance_sessions: {e}")

_safe_migrate(migrate_attendance_sessions_table)
def migrate_employee_location_logs_table():
    """Create employee_location_logs table for continuous GPS tracking."""
    from sqlalchemy import text, inspect
    try:
        insp = inspect(engine)
        if "employee_location_logs" not in insp.get_table_names():
            EmployeeLocationLogModel.__table__.create(bind=engine, checkfirst=True)
            print("Created employee_location_logs table")
    except Exception as e:
        print(f"Migration error for employee_location_logs: {e}")


_safe_migrate(migrate_employee_location_logs_table)
def migrate_attendance_new_columns():
    """Add new columns to attendance if missing."""
    from sqlalchemy import text
    with engine.connect() as conn:
        try:
            # Try MySQL approach first
            try:
                r = conn.execute(text("SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME='attendance' AND TABLE_SCHEMA=DATABASE()"))
                cols = [row[0] for row in r.fetchall()]
            except:
                # Fall back to SQLite
                r = conn.execute(text("PRAGMA table_info(attendance)"))
                cols = [row[1] for row in r.fetchall()]
            
            new_cols = [
                ('total_work_hours', 'FLOAT DEFAULT 0.0'),
                ('is_active_session', 'INTEGER DEFAULT 0'),
            ]
            for col, typ in new_cols:
                col_name = col.split()[0]
                if col_name not in cols:
                    try:
                        conn.execute(text(f"ALTER TABLE attendance ADD COLUMN {col} {typ}"))
                        print(f"Added column {col_name} to attendance table")
                    except Exception as alter_err:
                        print(f"Could not add column {col_name}: {alter_err}")
            conn.commit()
        except Exception as e:
            print(f"Migration error for attendance new columns: {e}")

_safe_migrate(migrate_attendance_new_columns)
def migrate_late_punch_reason_columns():
    """Add employee_reason column to late punch request tables if missing."""
    from sqlalchemy import text, inspect
    with engine.connect() as conn:
        try:
            inspector = inspect(engine)
            in_cols = [col['name'] for col in inspector.get_columns('late_punch_in_requests')]
            out_cols = [col['name'] for col in inspector.get_columns('late_punch_out_requests')]

            if 'employee_reason' not in in_cols:
                conn.execute(text("ALTER TABLE late_punch_in_requests ADD COLUMN employee_reason VARCHAR(500) NULL"))
            if 'employee_reason' not in out_cols:
                conn.execute(text("ALTER TABLE late_punch_out_requests ADD COLUMN employee_reason VARCHAR(500) NULL"))
            conn.commit()
        except Exception:
            pass

_safe_migrate(migrate_late_punch_reason_columns)
def migrate_tour_reason_columns():
    """Add tour_place and tour_reason columns to attendance if missing."""
    from sqlalchemy import text, inspect
    with engine.connect() as conn:
        try:
            inspector = inspect(engine)
            cols = [col['name'] for col in inspector.get_columns('attendance')]
            if 'tour_place' not in cols:
                conn.execute(text("ALTER TABLE attendance ADD COLUMN tour_place VARCHAR(255) NULL"))
            if 'tour_reason' not in cols:
                conn.execute(text("ALTER TABLE attendance ADD COLUMN tour_reason VARCHAR(500) NULL"))
            conn.commit()
        except Exception:
            pass

_safe_migrate(migrate_tour_reason_columns)
def migrate_leads_add_category_and_contacts():
    """Add category, sub_category, and contacts columns to leads if missing (for new Leads UI)."""
    from sqlalchemy import text
    with engine.connect() as conn:
        try:
            r = conn.execute(text("PRAGMA table_info(leads)"))
            cols = [row[1] for row in r.fetchall()]
            if 'category' not in cols:
                conn.execute(text("ALTER TABLE leads ADD COLUMN category VARCHAR"))
            if 'sub_category' not in cols:
                conn.execute(text("ALTER TABLE leads ADD COLUMN sub_category VARCHAR"))
            if 'contacts' not in cols:
                conn.execute(text("ALTER TABLE leads ADD COLUMN contacts TEXT"))
            conn.commit()
        except Exception:
            pass

def migrate_leads_add_negotiation_fields():
    """Add negotiation_price and negotiation_terms columns to leads if missing."""
    from sqlalchemy import text
    with engine.connect() as conn:
        try:
            r = conn.execute(text("PRAGMA table_info(leads)"))
            cols = [row[1] for row in r.fetchall()]
            if 'negotiation_price' not in cols:
                conn.execute(text("ALTER TABLE leads ADD COLUMN negotiation_price FLOAT"))
            if 'negotiation_terms' not in cols:
                conn.execute(text("ALTER TABLE leads ADD COLUMN negotiation_terms TEXT"))
            conn.commit()
        except Exception:
            pass

def migrate_leads_add_enquiry_date():
    """Add enquiry_date column to leads if missing (MySQL and SQLite)."""
    from sqlalchemy import text, inspect
    try:
        inspector = inspect(engine)
        cols = [col['name'] for col in inspector.get_columns('leads')]
        if 'enquiry_date' not in cols:
            with engine.connect() as conn:
                if DATABASE_URL.startswith('mysql'):
                    conn.execute(text('ALTER TABLE leads ADD COLUMN enquiry_date VARCHAR(10) NULL'))
                else:
                    conn.execute(text('ALTER TABLE leads ADD COLUMN enquiry_date VARCHAR(10)'))
                conn.commit()
            print('leads.enquiry_date column added')
    except Exception as e:
        print(f'Migration error for leads enquiry_date: {e}')

def migrate_orders_add_attachments_and_estimation():
    """Add offer_copy_path, order_copy_path, estimation and subscription reminder tracking columns to orders if missing."""
    from sqlalchemy import text
    with engine.connect() as conn:
        try:
            r = conn.execute(text("PRAGMA table_info(orders)"))
            cols = [row[1] for row in r.fetchall()]
            if 'offer_copy_path' not in cols:
                conn.execute(text("ALTER TABLE orders ADD COLUMN offer_copy_path VARCHAR"))
            if 'order_copy_path' not in cols:
                conn.execute(text("ALTER TABLE orders ADD COLUMN order_copy_path VARCHAR"))
            if 'estimation' not in cols:
                conn.execute(text("ALTER TABLE orders ADD COLUMN estimation FLOAT"))
            if 'subscription_reminder_sent_30' not in cols:
                conn.execute(text("ALTER TABLE orders ADD COLUMN subscription_reminder_sent_30 VARCHAR DEFAULT 'False'"))
            if 'subscription_reminder_sent_7' not in cols:
                conn.execute(text("ALTER TABLE orders ADD COLUMN subscription_reminder_sent_7 VARCHAR DEFAULT 'False'"))
            if 'subscription_reminder_sent_1' not in cols:
                conn.execute(text("ALTER TABLE orders ADD COLUMN subscription_reminder_sent_1 VARCHAR DEFAULT 'False'"))
            conn.commit()
        except Exception:
            pass

def migrate_leads_add_customer_vendor():
    """Add customer_id, vendor_id, vendor_name to leads if missing."""
    from sqlalchemy import text, inspect
    try:
        inspector = inspect(engine)
        cols = [col['name'] for col in inspector.get_columns('leads')]
        with engine.connect() as conn:
            if 'customer_id' not in cols:
                conn.execute(text('ALTER TABLE leads ADD COLUMN customer_id VARCHAR(36)'))
            if 'vendor_id' not in cols:
                conn.execute(text('ALTER TABLE leads ADD COLUMN vendor_id VARCHAR(36)'))
            if 'vendor_name' not in cols:
                conn.execute(text('ALTER TABLE leads ADD COLUMN vendor_name VARCHAR(255)'))
            conn.commit()
        print('leads customer/vendor columns migration applied')
    except Exception as e:
        print(f'Migration error for leads customer/vendor: {e}')


_safe_migrate(migrate_leads_add_negotiation_fields)
_safe_migrate(migrate_leads_add_enquiry_date)
_safe_migrate(migrate_leads_add_customer_vendor)
def migrate_leads_carry_order_workflow():
    """Add workflow_stage and workflow_payload for carry-and-order PRD pipeline."""
    from sqlalchemy import text, inspect
    try:
        inspector = inspect(engine)
        cols = [col['name'] for col in inspector.get_columns('leads')]
        with engine.connect() as conn:
            if 'workflow_stage' not in cols:
                conn.execute(text('ALTER TABLE leads ADD COLUMN workflow_stage VARCHAR(50)'))
            if 'workflow_payload' not in cols:
                conn.execute(text('ALTER TABLE leads ADD COLUMN workflow_payload TEXT'))
            conn.commit()
        print('leads carry-order workflow columns migration applied')
    except Exception as e:
        print(f'Migration error for leads workflow: {e}')


_safe_migrate(migrate_leads_carry_order_workflow)
_safe_migrate(migrate_orders_add_attachments_and_estimation)
_safe_migrate(migrate_leads_add_category_and_contacts)
DEFAULT_LEAD_CATEGORIES = [
    'Electrical Automation',
    'Instrumentation',
    'Electrical & Electronics',
    'Water and Waste Water',
    'Environment Liaisoning',
]
REMOVED_LEAD_CATEGORIES = [
    'Project',
    'ION Exchange SSD',
    'ION Exchange Chemical',
    'CGWA NOC',
    'CGWA Flowmeter',
]
LEAD_CATEGORY_RENAMES = {
    'Automation': 'Electrical Automation',
}
DEFAULT_LEAD_SUBCATEGORIES_BY_CATEGORY = {}


def seed_default_lead_categories():
    """Seed lead categories/subcategories when table is empty."""
    db = SessionLocal()
    try:
        if db.query(LeadCategoryModel).count() > 0:
            return
        for idx, name in enumerate(DEFAULT_LEAD_CATEGORIES):
            cat = LeadCategoryModel(id=str(uuid.uuid4()), name=name, sort_order=idx)
            db.add(cat)
            db.flush()
            for sub_idx, sub_name in enumerate(DEFAULT_LEAD_SUBCATEGORIES_BY_CATEGORY.get(name, [])):
                db.add(LeadSubCategoryModel(
                    id=str(uuid.uuid4()),
                    category_id=cat.id,
                    name=sub_name,
                    sort_order=sub_idx,
                ))
        db.commit()
        print('Default lead categories seeded')
    except Exception as e:
        db.rollback()
        print(f'Lead category seed skipped: {e}')
    finally:
        db.close()


seed_default_lead_categories()


def _lead_category_key(name: Optional[str]) -> str:
    return re.sub(r'\s+', ' ', (name or '').strip()).casefold()


def sync_lead_product_categories():
    """Bring stored lead categories in line with the Requirement Analysis list.

    Renames Automation, removes the retired product categories, and adds any
    missing current options. Existing lead records keep their saved text.
    """
    db = SessionLocal()
    try:
        rows = db.query(LeadCategoryModel).all()
        by_key = {_lead_category_key(row.name): row for row in rows}
        for old_name, new_name in LEAD_CATEGORY_RENAMES.items():
            old_row = by_key.get(_lead_category_key(old_name))
            new_row = by_key.get(_lead_category_key(new_name))
            if old_row and new_row and old_row.id != new_row.id:
                db.query(LeadSubCategoryModel).filter(LeadSubCategoryModel.category_id == old_row.id).delete()
                db.delete(old_row)
                by_key.pop(_lead_category_key(old_name), None)
            elif old_row and not new_row:
                old_row.name = new_name
                by_key.pop(_lead_category_key(old_name), None)
                by_key[_lead_category_key(new_name)] = old_row
        removed = {_lead_category_key(name) for name in REMOVED_LEAD_CATEGORIES}
        for key, row in list(by_key.items()):
            if key not in removed:
                continue
            db.query(LeadSubCategoryModel).filter(LeadSubCategoryModel.category_id == row.id).delete()
            db.delete(row)
            by_key.pop(key, None)
        for idx, name in enumerate(DEFAULT_LEAD_CATEGORIES):
            row = by_key.get(_lead_category_key(name))
            if row:
                row.name = name
                row.sort_order = idx
            else:
                db.add(LeadCategoryModel(id=str(uuid.uuid4()), name=name, sort_order=idx))
        db.commit()
        print('Lead product categories synced')
    except Exception as e:
        db.rollback()
        print(f'Lead product category sync skipped: {e}')
    finally:
        db.close()


_safe_migrate(sync_lead_product_categories)

def migrate_lead_status_history():
    """Create lead_status_history table if missing."""
    from sqlalchemy import text
    with engine.connect() as conn:
        try:
            r = conn.execute(text("PRAGMA table_info(lead_status_history)"))
            # Table exists, no need to create
            r.fetchall()
        except Exception:
            # Table doesn't exist, it will be created by Base.metadata.create_all()
            pass

_safe_migrate(migrate_lead_status_history)
def migrate_customers():
    """Create customers table if missing."""
    from sqlalchemy import text
    with engine.connect() as conn:
        try:
            r = conn.execute(text("PRAGMA table_info(customers)"))
            # Table exists, no need to create
            r.fetchall()
        except Exception:
            # Table doesn't exist, it will be created by Base.metadata.create_all()
            pass

_safe_migrate(migrate_customers)
def migrate_customers_entity_type():
    """Add entity_type (0=customer, 1=vendor) and mark all existing rows as customers."""
    from sqlalchemy import text, inspect
    try:
        inspector = inspect(engine)
        existing_columns = [col['name'] for col in inspector.get_columns('customers')]
        if 'entity_type' not in existing_columns:
            with engine.connect() as conn:
                if DATABASE_URL.startswith('mysql'):
                    conn.execute(text('ALTER TABLE customers ADD COLUMN entity_type INT NOT NULL DEFAULT 0'))
                else:
                    conn.execute(text('ALTER TABLE customers ADD COLUMN entity_type INTEGER NOT NULL DEFAULT 0'))
                conn.commit()
        with engine.connect() as conn:
            # Ledger ids are the source of truth: CUST* is a customer, VEND* is a vendor.
            # NULL and any other value on a CUST row must stay selectable in Create Ledger and Create CGWA.
            conn.execute(text(
                "UPDATE customers SET entity_type = 0 "
                "WHERE customer_id LIKE 'CUST%' AND (entity_type IS NULL OR entity_type <> 0)"
            ))
            conn.execute(text(
                "UPDATE customers SET entity_type = 1 "
                "WHERE customer_id LIKE 'VEND%' AND (entity_type IS NULL OR entity_type <> 1)"
            ))
            conn.execute(text(
                'UPDATE customers SET entity_type = 0 '
                'WHERE entity_type IS NULL AND (customer_id IS NULL OR customer_id NOT LIKE \'VEND%\')'
            ))
            conn.commit()
        print('customers.entity_type migration applied (existing rows -> customers)')
    except Exception as e:
        print(f'Migration error for customers entity_type: {e}')


def migrate_customer_attachments_json():
    """Add attachments_json (multiple PDF metadata) to customers if missing."""
    from sqlalchemy import text, inspect
    try:
        inspector = inspect(engine)
        existing_columns = [col['name'] for col in inspector.get_columns('customers')]
        if 'attachments_json' not in existing_columns:
            with engine.connect() as conn:
                if DATABASE_URL.startswith('mysql'):
                    conn.execute(text('ALTER TABLE customers ADD COLUMN attachments_json TEXT NULL'))
                else:
                    conn.execute(text('ALTER TABLE customers ADD COLUMN attachments_json TEXT NULL'))
                conn.commit()
                print('Added column attachments_json to customers table')
    except Exception as e:
        print(f'Migration error for customer attachments_json: {e}')


_safe_migrate(migrate_customer_attachments_json)
_safe_migrate(migrate_customers_entity_type)
def migrate_vehicle_usage_is_claimed():
    """Add is_claimed column to vehicle_usage if missing."""
    from sqlalchemy import text, inspect
    try:
        # Use SQLAlchemy inspector to check for columns (works with all DB types)
        inspector = inspect(engine)
        existing_columns = [col['name'] for col in inspector.get_columns('vehicle_usage')]
        if 'is_claimed' not in existing_columns:
            with engine.connect() as conn:
                conn.execute(text("ALTER TABLE vehicle_usage ADD COLUMN is_claimed INTEGER DEFAULT 0"))
                conn.commit()
    except Exception as e:
        print(f"Migration error for vehicle_usage is_claimed: {e}")

_safe_migrate(migrate_vehicle_usage_is_claimed)
def migrate_vehicle_usage_own_vehicle():
    """Add own_vehicle_type and own_vehicle_milage columns to vehicle_usage if missing."""
    from sqlalchemy import text, inspect
    try:
        inspector = inspect(engine)
        existing_columns = [col['name'] for col in inspector.get_columns('vehicle_usage')]
        with engine.connect() as conn:
            if 'own_vehicle_type' not in existing_columns:
                conn.execute(text("ALTER TABLE vehicle_usage ADD COLUMN own_vehicle_type VARCHAR(100) NULL"))
            if 'own_vehicle_milage' not in existing_columns:
                conn.execute(text("ALTER TABLE vehicle_usage ADD COLUMN own_vehicle_milage FLOAT NULL"))
            conn.commit()
    except Exception as e:
        print(f"Migration error for vehicle_usage own vehicle fields: {e}")

_safe_migrate(migrate_vehicle_usage_own_vehicle)
def migrate_expenses_add_attachments():
    """Add attachment_path_1 and attachment_path_2 columns to expenses if missing."""
    from sqlalchemy import text, inspect
    try:
        # Use SQLAlchemy inspector to check for columns (works with all DB types)
        inspector = inspect(engine)
        existing_columns = [col['name'] for col in inspector.get_columns('expenses')]
        
        new_cols = [
            ('attachment_path_1', 'VARCHAR(500)'),
            ('attachment_path_2', 'VARCHAR(500)'),
        ]
        
        with engine.connect() as conn:
            for col, typ in new_cols:
                col_name = col.split()[0]
                if col_name not in existing_columns:
                    try:
                        conn.execute(text(f"ALTER TABLE expenses ADD COLUMN {col} {typ}"))
                        conn.commit()
                        print(f"Added column {col_name} to expenses table")
                    except Exception as alter_err:
                        print(f"Could not add column {col_name}: {alter_err}")
                        conn.rollback()
    except Exception as e:
        print(f"Migration error for expenses attachments: {e}")

_safe_migrate(migrate_expenses_add_attachments)
def migrate_leaves_add_attachment():
    """Add attachment_path column to leaves if missing."""
    from sqlalchemy import text, inspect
    try:
        inspector = inspect(engine)
        existing_columns = [col['name'] for col in inspector.get_columns('leaves')]
        
        if 'attachment_path' not in existing_columns:
            with engine.connect() as conn:
                try:
                    conn.execute(text("ALTER TABLE leaves ADD COLUMN attachment_path VARCHAR(500) NULL"))
                    conn.commit()
                    print("Added column attachment_path to leaves table")
                except Exception as alter_err:
                    print(f"Could not add column attachment_path: {alter_err}")
                    conn.rollback()
    except Exception as e:
        print(f"Migration error for leaves attachment: {e}")

_safe_migrate(migrate_leaves_add_attachment)
def migrate_leaves_add_half_day_session():
    """Add half_day_session column to leaves if missing."""
    from sqlalchemy import text, inspect
    try:
        inspector = inspect(engine)
        existing_columns = [col['name'] for col in inspector.get_columns('leaves')]
        if 'half_day_session' not in existing_columns:
            with engine.connect() as conn:
                try:
                    conn.execute(text('ALTER TABLE leaves ADD COLUMN half_day_session VARCHAR(20) NULL'))
                    conn.commit()
                    print('Added column half_day_session to leaves table')
                except Exception as alter_err:
                    print(f'Could not add column half_day_session: {alter_err}')
                    conn.rollback()
    except Exception as e:
        print(f'Migration error for leaves half_day_session: {e}')

_safe_migrate(migrate_leaves_add_half_day_session)
def migrate_users_telegram_columns():
    """Add Telegram notification columns to users if missing."""
    from sqlalchemy import inspect
    try:
        inspector = inspect(engine)
        existing_columns = [col['name'] for col in inspector.get_columns('users')]
        new_cols = [
            ('telegram_chat_id', 'VARCHAR(64) NULL'),
            ('telegram_link_code', 'VARCHAR(12) NULL'),
            ('telegram_link_expires', 'DATETIME NULL'),
        ]
        with engine.connect() as conn:
            for col_name, col_type in new_cols:
                if col_name not in existing_columns:
                    try:
                        conn.execute(text(f'ALTER TABLE users ADD COLUMN {col_name} {col_type}'))
                        conn.commit()
                        print(f'Added column {col_name} to users table')
                    except Exception as alter_err:
                        print(f'Could not add column {col_name}: {alter_err}')
                        conn.rollback()
    except Exception as e:
        print(f'Migration error for users telegram columns: {e}')


_safe_migrate(migrate_users_telegram_columns)


def migrate_users_password_reset_columns():
    from sqlalchemy import inspect
    try:
        inspector = inspect(engine)
        existing_columns = [col['name'] for col in inspector.get_columns('users')]
        new_cols = [
            ('password_reset_code_hash', 'VARCHAR(128) NULL'),
            ('password_reset_expires', 'DATETIME NULL'),
        ]
        with engine.connect() as conn:
            for col_name, col_type in new_cols:
                if col_name not in existing_columns:
                    try:
                        conn.execute(text(f'ALTER TABLE users ADD COLUMN {col_name} {col_type}'))
                        conn.commit()
                    except Exception as alter_err:
                        print(f'Could not add column {col_name}: {alter_err}')
                        conn.rollback()
    except Exception as e:
        print(f'Migration error for users password reset columns: {e}')


_safe_migrate(migrate_users_password_reset_columns)
def migrate_employees_telegram_chat_id():
    """Add telegram_chat_id to employees if missing (NULL for existing rows)."""
    from sqlalchemy import inspect
    try:
        inspector = inspect(engine)
        existing_columns = [col['name'] for col in inspector.get_columns('employees')]
        if 'telegram_chat_id' not in existing_columns:
            with engine.connect() as conn:
                try:
                    conn.execute(text('ALTER TABLE employees ADD COLUMN telegram_chat_id VARCHAR(64) NULL'))
                    conn.commit()
                    print('Added column telegram_chat_id to employees table')
                except Exception as alter_err:
                    print(f'Could not add column telegram_chat_id: {alter_err}')
                    conn.rollback()
    except Exception as e:
        print(f'Migration error for employees telegram_chat_id: {e}')


_safe_migrate(migrate_employees_telegram_chat_id)


def migrate_tasks_service_request_id():
    """Add tasks.service_request_id (links a task to its service ticket) if missing."""
    from sqlalchemy import inspect
    try:
        existing_columns = [col['name'] for col in inspect(engine).get_columns('tasks')]
        if 'service_request_id' not in existing_columns:
            with engine.connect() as conn:
                try:
                    conn.execute(text('ALTER TABLE tasks ADD COLUMN service_request_id VARCHAR(36) NULL'))
                    conn.commit()
                    print('Added column service_request_id to tasks table')
                except Exception as alter_err:
                    print(f'Could not add column service_request_id: {alter_err}')
                    conn.rollback()
    except Exception as e:
        print(f'Migration error for tasks service_request_id: {e}')


_safe_migrate(migrate_tasks_service_request_id)
def migrate_cgw_flow_metres_product_columns():
    """Add product_code/model_no to cgw_flow_metres and backfill from telemetric_system."""
    from sqlalchemy import text, inspect
    try:
        inspector = inspect(engine)
        existing_columns = [col['name'] for col in inspector.get_columns('cgw_flow_metres')]

        with engine.connect() as conn:
            if 'product_code' not in existing_columns:
                try:
                    conn.execute(text("ALTER TABLE cgw_flow_metres ADD COLUMN product_code VARCHAR(100) NULL"))
                    conn.commit()
                except Exception as alter_err:
                    print(f"Could not add column product_code: {alter_err}")
                    conn.rollback()

            if 'model_no' not in existing_columns:
                try:
                    conn.execute(text("ALTER TABLE cgw_flow_metres ADD COLUMN model_no VARCHAR(100) NULL"))
                    conn.commit()
                except Exception as alter_err:
                    print(f"Could not add column model_no: {alter_err}")
                    conn.rollback()

            # Preserve previously imported data that lived in the old single column.
            if 'telemetric_system' in existing_columns:
                try:
                    conn.execute(text("""
                        UPDATE cgw_flow_metres
                        SET product_code = telemetric_system
                        WHERE (product_code IS NULL OR product_code = '')
                          AND telemetric_system IS NOT NULL
                          AND telemetric_system <> ''
                    """))
                    conn.commit()
                except Exception as update_err:
                    print(f"Could not backfill product_code from telemetric_system: {update_err}")
                    conn.rollback()
    except Exception as e:
        print(f"Migration error for cgw_flow_metres product columns: {e}")

_safe_migrate(migrate_cgw_flow_metres_product_columns)
def migrate_cgw_flow_metres_noc_columns():
    """Add NOC PDF + metadata columns to cgw_flow_metres if missing."""
    from sqlalchemy import text, inspect
    try:
        inspector = inspect(engine)
        existing = {col['name'] for col in inspector.get_columns('cgw_flow_metres')}
        specs = [
            ('noc_document_url', 'VARCHAR(1000) NULL'),
            ('noc_project_name', 'VARCHAR(500) NULL'),
            ('noc_project_address', 'VARCHAR(1000) NULL'),
            ('noc_communication_address', 'VARCHAR(1000) NULL'),
            ('noc_no', 'VARCHAR(200) NULL'),
            ('noc_application_no', 'VARCHAR(200) NULL'),
            ('noc_project_status', 'VARCHAR(100) NULL'),
            ('noc_type', 'VARCHAR(50) NULL'),
            ('noc_valid_from', 'VARCHAR(10) NULL'),
            ('noc_valid_upto', 'VARCHAR(10) NULL'),
            ('noc_permitted_m3_per_day', 'VARCHAR(100) NULL'),
            ('noc_permitted_m3_per_year', 'VARCHAR(100) NULL'),
            ('noc_existing_bw_count', 'VARCHAR(100) NULL'),
            ('noc_total_proposed_bw_count', 'VARCHAR(100) NULL'),
            ('noc_flowmeter_applicable', 'VARCHAR(10) NULL'),
            ('noc_flowmeter_count', 'VARCHAR(100) NULL'),
            ('noc_piezometer_applicable', 'VARCHAR(10) NULL'),
            ('noc_piezometer_count', 'VARCHAR(100) NULL'),
            ('noc_bhuneer_user_id', 'VARCHAR(200) NULL'),
            ('noc_bhuneer_password', 'VARCHAR(255) NULL'),
            ('noc_nocap_user_id', 'VARCHAR(200) NULL'),
            ('noc_nocap_password', 'VARCHAR(255) NULL'),
        ]
        for col_name, ddl in specs:
            if col_name in existing:
                continue
            with engine.connect() as conn:
                if DATABASE_URL.startswith('mysql'):
                    conn.execute(text(f'ALTER TABLE cgw_flow_metres ADD COLUMN {col_name} {ddl}'))
                else:
                    conn.execute(text(f'ALTER TABLE cgw_flow_metres ADD COLUMN {col_name} {ddl}'))
                conn.commit()
            existing.add(col_name)
            print(f'Added column {col_name} to cgw_flow_metres')
    except Exception as e:
        print(f'Migration error for cgw_flow_metres NOC columns: {e}')


_safe_migrate(migrate_cgw_flow_metres_noc_columns)
def migrate_cgw_flow_metres_attachments_json():
    """Add cgw_attachments_json for multi-file S3 attachments per inventory row."""
    from sqlalchemy import text, inspect
    try:
        inspector = inspect(engine)
        existing = {col['name'] for col in inspector.get_columns('cgw_flow_metres')}
        if 'cgw_attachments_json' in existing:
            return
        with engine.connect() as conn:
            if DATABASE_URL.startswith('mysql'):
                conn.execute(text('ALTER TABLE cgw_flow_metres ADD COLUMN cgw_attachments_json LONGTEXT NULL'))
            else:
                conn.execute(text('ALTER TABLE cgw_flow_metres ADD COLUMN cgw_attachments_json TEXT NULL'))
            conn.commit()
        print('Added column cgw_attachments_json to cgw_flow_metres')
    except Exception as e:
        print(f'Migration error for cgw_flow_metres cgw_attachments_json: {e}')


_safe_migrate(migrate_cgw_flow_metres_attachments_json)

def migrate_cgw_flow_metres_noc_records_json():
    """Add noc_records_json so one CGWA row can store multiple NOC validity periods."""
    from sqlalchemy import text, inspect
    try:
        inspector = inspect(engine)
        existing = {col['name'] for col in inspector.get_columns('cgw_flow_metres')}
        if 'noc_records_json' in existing:
            return
        with engine.connect() as conn:
            if DATABASE_URL.startswith('mysql'):
                conn.execute(text('ALTER TABLE cgw_flow_metres ADD COLUMN noc_records_json LONGTEXT NULL'))
            else:
                conn.execute(text('ALTER TABLE cgw_flow_metres ADD COLUMN noc_records_json TEXT NULL'))
            conn.commit()
        print('Added column noc_records_json to cgw_flow_metres')
    except Exception as e:
        print(f'Migration error for cgw_flow_metres noc_records_json: {e}')


_safe_migrate(migrate_cgw_flow_metres_noc_records_json)
def migrate_cgw_flow_metres_flow_metre_details_columns():
    """Add flow metre / calibration / telemetry detail columns to cgw_flow_metres if missing."""
    from sqlalchemy import text, inspect
    try:
        inspector = inspect(engine)
        existing = {col['name'] for col in inspector.get_columns('cgw_flow_metres')}
        specs = [
            ('flow_meter_make', 'VARCHAR(100) NULL'),
            ('flow_meter_size', 'VARCHAR(200) NULL'),
            ('flow_meter_serial', 'VARCHAR(200) NULL'),
            ('flow_meter_commissioning_date', 'VARCHAR(10) NULL'),
            ('calibration_valid_from', 'VARCHAR(10) NULL'),
            ('calibration_valid_to', 'VARCHAR(10) NULL'),
            ('telemetry_applicable', 'VARCHAR(10) NULL'),
            ('telemetry_company', 'VARCHAR(50) NULL'),
            ('telemetry_company_other', 'VARCHAR(200) NULL'),
            ('telemetry_communication_via', 'VARCHAR(50) NULL'),
            ('telemetry_sim_provider', 'VARCHAR(50) NULL'),
            ('telemetry_sim_provider_other', 'VARCHAR(200) NULL'),
            ('telemetry_sim_number', 'VARCHAR(100) NULL'),
            ('telemetry_sim_valid_from', 'VARCHAR(10) NULL'),
            ('telemetry_sim_valid_to', 'VARCHAR(10) NULL'),
            ('telemetry_product_code', 'VARCHAR(100) NULL'),
            ('telemetry_serial_number', 'VARCHAR(200) NULL'),
            ('telemetry_commissioning_date', 'VARCHAR(10) NULL'),
            ('telemetry_sim_changed_count', 'VARCHAR(50) NULL'),
            ('telemetry_recharge_count', 'VARCHAR(50) NULL'),
            ('telemetry_valid_from', 'VARCHAR(10) NULL'),
            ('telemetry_valid_to', 'VARCHAR(10) NULL'),
            ('telemetry_uploaded_previous_year', 'VARCHAR(10) NULL'),
            ('telemetry_previous_serial', 'VARCHAR(200) NULL'),
            ('telemetry_previous_data_available', 'VARCHAR(10) NULL'),
            ('telemetry_previous_data_from', 'VARCHAR(10) NULL'),
            ('telemetry_previous_data_to', 'VARCHAR(10) NULL'),
        ]
        for col_name, ddl in specs:
            if col_name in existing:
                continue
            with engine.connect() as conn:
                if DATABASE_URL.startswith('mysql'):
                    conn.execute(text(f'ALTER TABLE cgw_flow_metres ADD COLUMN {col_name} {ddl}'))
                else:
                    conn.execute(text(f'ALTER TABLE cgw_flow_metres ADD COLUMN {col_name} {ddl}'))
                conn.commit()
            existing.add(col_name)
            print(f'Added column {col_name} to cgw_flow_metres')
    except Exception as e:
        print(f'Migration error for cgw_flow_metres flow metre details: {e}')


_safe_migrate(migrate_cgw_flow_metres_flow_metre_details_columns)
def migrate_cgw_flow_metres_piezometer_details_json():
    """Add piezometer_details_json to cgw_flow_metres if missing."""
    from sqlalchemy import text, inspect
    try:
        inspector = inspect(engine)
        existing = {col['name'] for col in inspector.get_columns('cgw_flow_metres')}
        if 'piezometer_details_json' in existing:
            return
        ddl = 'LONGTEXT NULL' if DATABASE_URL.startswith('mysql') else 'TEXT NULL'
        with engine.connect() as conn:
            conn.execute(text(f'ALTER TABLE cgw_flow_metres ADD COLUMN piezometer_details_json {ddl}'))
            conn.commit()
        print('Added column piezometer_details_json to cgw_flow_metres')
    except Exception as e:
        print(f'Migration error for piezometer_details_json: {e}')


_safe_migrate(migrate_cgw_flow_metres_piezometer_details_json)
def migrate_cgw_flow_metres_telemetry_portal_columns():
    """Add telemetry portal URL / login columns to cgw_flow_metres if missing."""
    from sqlalchemy import text, inspect
    try:
        inspector = inspect(engine)
        existing = {col['name'] for col in inspector.get_columns('cgw_flow_metres')}
        specs = [
            ('telemetry_portal_url', 'VARCHAR(500) NULL'),
            ('telemetry_username', 'VARCHAR(200) NULL'),
            ('telemetry_password', 'VARCHAR(255) NULL'),
        ]
        for col_name, ddl in specs:
            if col_name in existing:
                continue
            with engine.connect() as conn:
                if DATABASE_URL.startswith('mysql'):
                    conn.execute(text(f'ALTER TABLE cgw_flow_metres ADD COLUMN {col_name} {ddl}'))
                else:
                    conn.execute(text(f'ALTER TABLE cgw_flow_metres ADD COLUMN {col_name} {ddl}'))
                conn.commit()
            existing.add(col_name)
            print(f'Added column {col_name} to cgw_flow_metres')
    except Exception as e:
        print(f'Migration error for telemetry portal columns: {e}')


_safe_migrate(migrate_cgw_flow_metres_telemetry_portal_columns)
def migrate_cgw_flow_metres_audit_columns():
    """Add created_by_name / last_modified_by_name to cgw_flow_metres if missing."""
    from sqlalchemy import text, inspect
    try:
        insp = inspect(engine)
        existing = {col['name'] for col in insp.get_columns('cgw_flow_metres')}
        for col_name in ('created_by_name', 'last_modified_by_name'):
            if col_name in existing:
                continue
            with engine.begin() as conn:
                conn.execute(text(f'ALTER TABLE cgw_flow_metres ADD COLUMN {col_name} VARCHAR(255) NULL'))
            print(f'Added column {col_name} to cgw_flow_metres')
    except Exception as e:
        print(f'Migration error for cgw_flow_metres audit columns: {e}')


_safe_migrate(migrate_cgw_flow_metres_audit_columns)
def _cgw_sql_type_for_column(col) -> str:
    """Best-effort SQL type mapping for dynamic CGW column backfill."""
    t = col.type
    if isinstance(t, DateTime):
        return 'DATETIME'
    if isinstance(t, Integer):
        return 'INTEGER'
    if isinstance(t, Float):
        return 'FLOAT'
    if isinstance(t, Text):
        return 'TEXT'
    if isinstance(t, String):
        ln = getattr(t, 'length', None) or 255
        return f'VARCHAR({ln})'
    return 'VARCHAR(255)'


def migrate_cgw_flow_metres_model_columns():
    """
    Ensure cgw_flow_metres has every column present in CGWFlowMetreModel.
    This guards production servers that missed one or more incremental migrations.
    """
    from sqlalchemy import text, inspect
    try:
        insp = inspect(engine)
        existing = {c['name'] for c in insp.get_columns('cgw_flow_metres')}
        model_cols = [c for c in CGWFlowMetreModel.__table__.columns]
        missing = [c for c in model_cols if c.name not in existing]
        if not missing:
            return

        with engine.begin() as conn:
            for col in missing:
                ddl_type = _cgw_sql_type_for_column(col)
                conn.execute(text(f'ALTER TABLE cgw_flow_metres ADD COLUMN {col.name} {ddl_type} NULL'))
                print(f'Added missing model column {col.name} to cgw_flow_metres')
    except Exception as e:
        print(f'Migration error for cgw_flow_metres model column sync: {e}')


_safe_migrate(migrate_cgw_flow_metres_model_columns)
def migrate_cgw_flow_metres_wizard_draft_json():
    """Add wizard_draft_json to cgw_flow_metres if missing."""
    from sqlalchemy import text, inspect
    try:
        insp = inspect(engine)
        existing = {c['name'] for c in insp.get_columns('cgw_flow_metres')}
        if 'wizard_draft_json' in existing:
            return
        ddl = 'LONGTEXT NULL' if DATABASE_URL.startswith('mysql') else 'TEXT NULL'
        with engine.begin() as conn:
            conn.execute(text(f'ALTER TABLE cgw_flow_metres ADD COLUMN wizard_draft_json {ddl}'))
        print('Added column wizard_draft_json to cgw_flow_metres')
    except Exception as e:
        print(f'Migration error for cgw_flow_metres wizard_draft_json: {e}')


_safe_migrate(migrate_cgw_flow_metres_wizard_draft_json)
# Seed default roles (Admin cannot be edited/deleted; others can)
DEFAULT_PERMISSION_KEYS = [
    "dashboard", "leads", "employees", "attendance", "monthly-report", "leaves", "expenses",
    "roles", "workspace", "idcards", "documents", "settings", "holidays", "tasks", "customers",
    "cgw-flow-metre", "vehicles", "stock-management", "business-potential",
    "bpo-desk", "bpo-site-visit", "operations",
    "service-maintenance", "service-maintenance-edit", "service-maintenance-coordinate", "service-maintenance-manage",
]

def seed_roles_if_needed():
    db = SessionLocal()
    try:
        if db.query(RoleModel).first() is not None:
            return
        # Only create Admin role with full permissions (hardcoded, system role)
        # All other roles are managed dynamically through the UI
        admin_role = RoleModel(
            name="Admin", 
            permissions=json.dumps(DEFAULT_PERMISSION_KEYS), 
            is_system=1
        )
        db.add(admin_role)
        db.commit()
    finally:
        db.close()

def ensure_admin_has_all_permissions():
    """Ensure Admin role has all available permissions"""
    db = SessionLocal()
    try:
        admin_role = db.query(RoleModel).filter(RoleModel.name == "Admin").first()
        if admin_role:
            try:
                current_perms = json.loads(admin_role.permissions) if admin_role.permissions else []
            except:
                current_perms = []
            
            # Update admin role to have all permissions
            if set(current_perms) != set(DEFAULT_PERMISSION_KEYS):
                admin_role.permissions = json.dumps(DEFAULT_PERMISSION_KEYS)
                db.commit()
    finally:
        db.close()

_safe_migrate(seed_roles_if_needed)
_safe_migrate(ensure_admin_has_all_permissions)


def seed_business_potential_records_if_empty():
    db = SessionLocal()
    try:
        if db.query(BusinessPotentialRecordModel).first() is not None:
            return
        from business_potential_data import import_business_potential_records
        result = import_business_potential_records(db, BusinessPotentialRecordModel)
        print(f'Imported business potential records: {result}')
    finally:
        db.close()


_safe_migrate(seed_business_potential_records_if_empty)


def migrate_business_potential_contact_columns():
    """Add contact_email / contact_phone and backfill from Communication Address."""
    from sqlalchemy import text, inspect
    from business_potential_data import parse_communication_contacts

    inspector = inspect(engine)
    if 'business_potential_records' not in inspector.get_table_names():
        return
    existing = {col['name'] for col in inspector.get_columns('business_potential_records')}
    for col_name, ddl in (
        ('contact_email', 'VARCHAR(255) NULL'),
        ('contact_phone', 'VARCHAR(80) NULL'),
    ):
        if col_name in existing:
            continue
        with engine.connect() as conn:
            conn.execute(text(f'ALTER TABLE business_potential_records ADD COLUMN {col_name} {ddl}'))
            conn.commit()

    db = SessionLocal()
    try:
        rows = db.query(BusinessPotentialRecordModel).all()
        changed = 0
        for row in rows:
            email, phone = parse_communication_contacts(row.communication_address)
            next_email = row.contact_email or email
            next_phone = row.contact_phone or phone
            if next_email != row.contact_email or next_phone != row.contact_phone:
                row.contact_email = next_email
                row.contact_phone = next_phone
                changed += 1
        if changed:
            db.commit()
            print(f'Backfilled contact fields on {changed} business potential records')
    finally:
        db.close()


_safe_migrate(migrate_business_potential_contact_columns)


def migrate_business_potential_bpo_columns():
    from sqlalchemy import text, inspect
    inspector = inspect(engine)
    if 'business_potential_records' not in inspector.get_table_names():
        return
    existing = {col['name'] for col in inspector.get_columns('business_potential_records')}
    for col_name, ddl in (
        ('assigned_to_employee_id', 'VARCHAR(50) NULL'),
        ('assigned_to_name', 'VARCHAR(255) NULL'),
        ('bpo_status', 'VARCHAR(40) NULL'),
        ('next_follow_up_date', 'VARCHAR(20) NULL'),
        ('last_follow_up_at', 'DATETIME NULL'),
        ('follow_up_count', 'INT NULL'),
        ('converted_customer_id', 'VARCHAR(36) NULL'),
        ('converted_customer_ledger_id', 'VARCHAR(40) NULL'),
        ('converted_at', 'DATETIME NULL'),
        ('converted_by_employee_id', 'VARCHAR(50) NULL'),
        ('converted_by_name', 'VARCHAR(255) NULL'),
        ('bpo_disqualify_reason', 'TEXT NULL'),
        ('last_follow_up_notes', 'TEXT NULL'),
    ):
        if col_name in existing:
            continue
        with engine.connect() as conn:
            conn.execute(text(f'ALTER TABLE business_potential_records ADD COLUMN {col_name} {ddl}'))
            conn.commit()


_safe_migrate(migrate_business_potential_bpo_columns)


def migrate_grant_monthly_report_to_employee_role():
    """Ensure the Employee role includes monthly-report (new screen); other roles stay as configured in DB."""
    db = SessionLocal()
    try:
        emp = db.query(RoleModel).filter(RoleModel.name == 'Employee').first()
        if not emp or not emp.permissions:
            return
        try:
            perms = json.loads(emp.permissions) if isinstance(emp.permissions, str) else list(emp.permissions or [])
        except Exception:
            perms = []
        if 'monthly-report' not in perms:
            perms.append('monthly-report')
            emp.permissions = json.dumps(perms)
            db.commit()
    finally:
        db.close()


_safe_migrate(migrate_grant_monthly_report_to_employee_role)
# ============= PYDANTIC MODELS =============

class UserRole(BaseModel):
    role: Literal['Admin', 'Accountant', 'HR', 'Manager', 'Employee']

class User(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    email: EmailStr
    name: str
    role: Literal['Admin', 'Accountant', 'HR', 'Manager', 'Employee']
    employee_id: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class UserCreate(BaseModel):
    email: EmailStr
    password: str
    name: str
    employee_id: str
    role: str = 'Employee'

class UserLogin(BaseModel):
    email: EmailStr
    password: str


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    email: EmailStr
    code: str = Field(min_length=4, max_length=12)
    new_password: str = Field(min_length=6, max_length=255)

class UserDetails(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    email: EmailStr
    name: str
    role: str
    is_admin: Optional[bool] = False
    permissions: Optional[List[str]] = None
    employee_id: Optional[str] = None
    created_at: datetime
    
    # Employee details (only for employees)
    phone: Optional[str] = None
    department: Optional[str] = None
    job_role: Optional[str] = None
    joining_date: Optional[str] = None
    salary: Optional[float] = None
    status: Optional[Literal['Active', 'Inactive']] = None
    profile_photo: Optional[str] = None
    address: Optional[str] = None
    emergency_contact: Optional[str] = None
    telegram_chat_id: Optional[str] = None

class Employee(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    employee_id: str
    name: str
    email: EmailStr
    phone: Optional[str] = None
    department: str
    job_role: str
    joining_date: str
    salary: float
    status: Literal['Active', 'Inactive'] = 'Active'
    profile_photo: Optional[str] = None
    address: Optional[str] = None
    emergency_contact: Optional[str] = None
    telegram_chat_id: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class EmployeeCreate(BaseModel):
    name: str
    email: EmailStr
    phone: Optional[str] = None
    department: str
    job_role: str
    joining_date: str
    salary: float
    status: Literal['Active', 'Inactive'] = 'Active'
    address: Optional[str] = None
    emergency_contact: Optional[str] = None
    profile_photo: Optional[str] = None
    telegram_chat_id: Optional[str] = None

    @field_validator('telegram_chat_id', mode='before')
    @classmethod
    def normalize_telegram_chat_id(cls, value):
        if value is None:
            return None
        cleaned = str(value).strip().lstrip('@')
        return cleaned or None

class EmployeeUpdateProfile(BaseModel):
    phone: Optional[str] = None
    profile_photo: Optional[str] = None

def _ledger_text(value):
    return '' if value is None else value


def _ledger_flag(value):
    return 1 if value in (True, 1, '1') else 0


def _ledger_timestamp(value):
    return value or datetime.now(timezone.utc)


class CustomerContact(BaseModel):
    model_config = ConfigDict(extra="ignore", from_attributes=True)
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    customer_id: str
    contact_person_name: str
    designation: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    is_primary: int = 0
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: Optional[datetime] = None

    @field_validator('contact_person_name', 'customer_id', mode='before')
    @classmethod
    def blank_text(cls, value):
        return _ledger_text(value)

    @field_validator('is_primary', mode='before')
    @classmethod
    def primary_flag(cls, value):
        return _ledger_flag(value)

    @field_validator('created_at', mode='before')
    @classmethod
    def created_stamp(cls, value):
        return _ledger_timestamp(value)

class CustomerContactCreate(BaseModel):
    contact_person_name: str
    designation: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    is_primary: Optional[int] = 0

class CustomerAddress(BaseModel):
    model_config = ConfigDict(extra="ignore", from_attributes=True)
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    customer_id: str
    address_line: str
    city: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = None
    country: str = 'India'
    is_primary: int = 0
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: Optional[datetime] = None

    @field_validator('address_line', 'customer_id', mode='before')
    @classmethod
    def blank_text(cls, value):
        return _ledger_text(value)

    @field_validator('country', mode='before')
    @classmethod
    def country_text(cls, value):
        return value or 'India'

    @field_validator('is_primary', mode='before')
    @classmethod
    def primary_flag(cls, value):
        return _ledger_flag(value)

    @field_validator('created_at', mode='before')
    @classmethod
    def created_stamp(cls, value):
        return _ledger_timestamp(value)

class CustomerAddressCreate(BaseModel):
    address_line: str
    city: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = None
    country: str = 'India'
    is_primary: Optional[int] = 0


class CustomerAttachment(BaseModel):
    model_config = ConfigDict(extra='ignore')
    id: str
    file_name: str
    url: str


class Customer(BaseModel):
    # Required so FastAPI/Pydantic read ORM-only fields set on the instance (e.g. attachments, contacts).
    model_config = ConfigDict(extra="ignore", from_attributes=True)
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    customer_id: str
    company_name: str
    gst_number: Optional[str] = None
    contact_person_name: str
    phone: Optional[str] = None
    email: Optional[str] = None
    address_line: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = None
    country: str = 'India'
    status: Literal['Active', 'Inactive'] = 'Active'
    entity_type: int = 0  # 0 = customer, 1 = vendor
    contacts: Optional[List[CustomerContact]] = None
    addresses: Optional[List[CustomerAddress]] = None
    attachments: Optional[List[CustomerAttachment]] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator('customer_id', 'company_name', 'contact_person_name', mode='before')
    @classmethod
    def blank_text(cls, value):
        return _ledger_text(value)

    @field_validator('country', mode='before')
    @classmethod
    def country_text(cls, value):
        return value or 'India'

    @field_validator('status', mode='before')
    @classmethod
    def status_text(cls, value):
        text = str(value or '').strip().lower()
        return 'Inactive' if text == 'inactive' else 'Active'

    @field_validator('entity_type', mode='before')
    @classmethod
    def entity_int(cls, value):
        try:
            return 1 if int(value) == 1 else 0
        except (TypeError, ValueError):
            return 0

    @field_validator('created_at', 'updated_at', mode='before')
    @classmethod
    def stamp(cls, value):
        return _ledger_timestamp(value)

class CustomerCreateUpdate(BaseModel):
    company_name: str
    gst_number: Optional[str] = None
    contact_person_name: str
    phone: Optional[str] = None
    email: Optional[str] = None
    address_line: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = None
    country: str = 'India'
    status: Literal['Active', 'Inactive'] = 'Active'
    entity_type: int = 0  # 0 = customer, 1 = vendor
    contacts: Optional[List[CustomerContactCreate]] = None
    addresses: Optional[List[CustomerAddressCreate]] = None

class Task(BaseModel):
    model_config = ConfigDict(extra="ignore", from_attributes=True)
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    task_id: str
    title: str
    description: Optional[str] = None
    priority: Literal['Low', 'Medium', 'High'] = 'Medium'
    assigned_to_employee_id: str
    assigned_to_name: str
    created_by_employee_id: Optional[str] = None
    created_by_name: Optional[str] = None
    due_date: str
    status: Literal['Pending', 'In Progress', 'Completed', 'Overdue', 'Approval Pending'] = 'Pending'
    estimated_time_minutes: Optional[int] = None
    actual_time_minutes: Optional[int] = None
    attachment_path: Optional[str] = None
    completion_notes: Optional[str] = None
    completion_percentage: int = 0
    completed_at: Optional[datetime] = None
    service_request_id: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: Optional[datetime] = None

class TaskCreate(BaseModel):
    title: str
    description: Optional[str] = None
    assigned_to_employee_id: str
    due_date: str  # YYYY-MM-DD
    estimated_time_hours: Optional[float] = None

class TaskUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    assigned_to_employee_id: Optional[str] = None
    due_date: Optional[str] = None
    status: Optional[Literal['Pending', 'In Progress', 'Completed', 'Overdue', 'Approval Pending']] = None
    # Keep API in hours but store in minutes
    estimated_time_hours: Optional[float] = None
    actual_time_minutes: Optional[int] = None
    completion_notes: Optional[str] = None
    completion_percentage: Optional[int] = None

class TaskApproval(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    task_id: str
    request_type: str
    requested_by_employee_id: str
    requested_by_name: str
    requested_at: datetime
    reason: Optional[str] = None
    status: Literal['Pending', 'Approved', 'Rejected'] = 'Pending'
    approver_id: Optional[str] = None
    approver_name: Optional[str] = None
    approved_at: Optional[datetime] = None
    approval_comment: Optional[str] = None
    new_due_date: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class TaskComment(BaseModel):
    model_config = ConfigDict(extra="ignore", from_attributes=True)
    id: str
    task_id: str
    author_employee_id: str
    author_name: str
    content: str
    created_at: datetime
    updated_at: Optional[datetime] = None

class TaskCommentCreate(BaseModel):
    content: str

class TaskTimeLog(BaseModel):
    model_config = ConfigDict(extra="ignore", from_attributes=True)
    id: str
    task_id: str
    logged_by_employee_id: str
    logged_by_name: str
    time_spent_minutes: int
    description: Optional[str] = None
    log_date: str
    created_at: datetime

class TaskTimeLogCreate(BaseModel):
    time_spent_minutes: int
    description: Optional[str] = None
    log_date: str

class TaskAttachment(BaseModel):
    model_config = ConfigDict(extra="ignore", from_attributes=True)
    id: str
    task_id: str
    uploaded_by_employee_id: str
    uploaded_by_name: str
    file_name: str
    file_url: str
    file_size: Optional[int] = None
    file_type: Optional[str] = None
    created_at: datetime

class TaskApprovalRequest(BaseModel):
    reason: Optional[str] = None

class TaskBoardColumn(BaseModel):
    """Model for a column in the Kanban board"""
    status: str
    tasks: List[Task]
    count: int

class TaskBoardView(BaseModel):
    """Model for the full Kanban board view"""
    columns: List[TaskBoardColumn]
    total_tasks: int
    user_tasks: int

class TaskStatusChange(BaseModel):
    """Model for changing task status"""
    status: Literal['Pending', 'In Progress', 'Completed', 'Overdue', 'Approval Pending']
    completion_notes: Optional[str] = None
    actual_time_minutes: Optional[int] = None

class TaskApprovalAction(BaseModel):
    status: Literal['Approved', 'Rejected']
    approval_comment: Optional[str] = None

class EmployeeDashboardStats(BaseModel):
    """Stats for an employee in dashboard"""
    name: str
    employee_id: str
    total_tasks: int
    pending: int
    in_progress: int
    completed: int
    overdue: int
    avg_completion_percentage: float

class TaskDashboard(BaseModel):
    """Model for task dashboard view"""
    total_tasks: int
    pending_count: int
    in_progress_count: int
    completed_count: int
    overdue_count: int
    employees: List[EmployeeDashboardStats]
    tasks: Optional[List[Task]] = None

class AttendanceSession(BaseModel):
    model_config = ConfigDict(extra="ignore", from_attributes=True)
    id: str
    session_number: int
    punch_in: str
    punch_out: Optional[str] = None
    work_hours: float = 0.0
    punch_in_lat: Optional[float] = None
    punch_in_lng: Optional[float] = None
    punch_out_lat: Optional[float] = None
    punch_out_lng: Optional[float] = None
    is_tour: Optional[int] = None
    tour_approval_status: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class Attendance(BaseModel):
    model_config = ConfigDict(extra="ignore", from_attributes=True)
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    employee_id: str
    employee_name: Optional[str] = None
    date: str
    punch_in: Optional[str] = None
    punch_out: Optional[str] = None
    work_hours: float = 0.0
    total_work_hours: float = 0.0
    status: Literal['Present', 'Absent', 'Late', 'Half Day', 'Leave', 'Pending Approval', 'Incomplete'] = 'Present'
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    is_tour: Optional[int] = None
    tour_approval_status: Optional[str] = None
    tour_place: Optional[str] = None
    tour_reason: Optional[str] = None
    is_active_session: Optional[int] = None
    sessions: Optional[List[AttendanceSession]] = None


class LocationLogCreate(BaseModel):
    latitude: float
    longitude: float
    accuracy: Optional[float] = None
    speed: Optional[float] = None
    heading: Optional[float] = None
    recorded_at: Optional[datetime] = None
    source: Optional[str] = "web"


class LocationLogBatchCreate(BaseModel):
    points: List[LocationLogCreate] = Field(default_factory=list)


def _haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    import math
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _employee_is_punched_in(db: Session, employee_id: str) -> bool:
    today = attendance_local_date_str()
    rec = (
        db.query(AttendanceModel)
        .filter(AttendanceModel.employee_id == employee_id, AttendanceModel.date == today)
        .first()
    )
    return bool(rec and rec.is_active_session == 1)


def _should_skip_location_log(
    db: Session, employee_id: str, lat: float, lng: float, min_seconds: int = 90, min_meters: float = 25.0
) -> bool:
    last = (
        db.query(EmployeeLocationLogModel)
        .filter(EmployeeLocationLogModel.employee_id == employee_id)
        .order_by(EmployeeLocationLogModel.recorded_at.desc())
        .first()
    )
    if not last:
        return False
    try:
        dist = _haversine_meters(last.latitude, last.longitude, lat, lng)
    except Exception:
        dist = 9999.0
    if dist >= min_meters:
        return False
    rec_at = last.recorded_at
    if rec_at and hasattr(rec_at, "timestamp"):
        delta = (datetime.now() - rec_at).total_seconds()
        return delta < min_seconds
    return False


def _punch_time_to_minutes(value: Optional[str]) -> Optional[int]:
    """Parse HH:MM or HH:MM:SS to minutes since midnight; None if invalid."""
    if not value or not isinstance(value, str):
        return None
    parts = value.strip().split(':')
    if len(parts) < 2:
        return None
    try:
        h = int(parts[0])
        m = int(parts[1])
        return h * 60 + m
    except ValueError:
        return None


class LatePunchInRequest(BaseModel):
    model_config = ConfigDict(extra="ignore", from_attributes=True)
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    attendance_id: str
    employee_id: str
    employee_name: str
    punch_in_time: str
    minutes_late: int
    status: Literal['Pending', 'Approved', 'Rejected'] = 'Pending'
    employee_reason: Optional[str] = None
    approver_id: Optional[str] = None
    approver_name: Optional[str] = None
    approval_reason: Optional[str] = None
    punch_in_date: str
    requested_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    approved_at: Optional[datetime] = None

class LatePunchOutRequest(BaseModel):
    model_config = ConfigDict(extra="ignore", from_attributes=True)
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    attendance_id: str
    employee_id: str
    employee_name: str
    punch_out_time: str
    minutes_late: int
    status: Literal['Pending', 'Approved', 'Rejected'] = 'Pending'
    employee_reason: Optional[str] = None
    approver_id: Optional[str] = None
    approver_name: Optional[str] = None
    approval_reason: Optional[str] = None
    punch_out_date: str
    requested_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    approved_at: Optional[datetime] = None

class AttendancePunch(BaseModel):
    employee_id: str
    action: Literal['punch_in', 'punch_out']
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    late_reason: Optional[str] = None
    tour_place: Optional[str] = None
    tour_reason: Optional[str] = None

class AttendanceSummary(BaseModel):
    employee_id: str
    employee_name: str
    total_days: int
    present_days: float
    absent_days: float
    late_days: int
    half_day_days: int

class Leave(BaseModel):
    model_config = ConfigDict(extra="ignore", from_attributes=True)
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    employee_id: str
    employee_name: str
    leave_type: Literal['Casual', 'Sick', 'Paid', 'WFH', 'Half Day']
    start_date: str
    end_date: str
    days: int
    half_day_session: Optional[Literal['First Half', 'Second Half']] = None
    reason: str
    attachment_path: Optional[str] = None
    status: Literal['Pending', 'Approved', 'Rejected'] = 'Pending'
    approver_id: Optional[str] = None
    approver_name: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class LeaveCreate(BaseModel):
    employee_id: str
    employee_name: str
    leave_type: Literal['Casual', 'Sick', 'Paid', 'WFH', 'Half Day']
    start_date: str
    end_date: str
    days: int
    reason: str
    attachment_path: Optional[str] = None

class LeavePolicyUpdate(BaseModel):
    paid_leaves_per_year: int

class LeaveAction(BaseModel):
    status: Literal['Approved', 'Rejected']
    approver_id: str
    approver_name: str


class GovernmentHoliday(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    date: str
    name: str
    description: Optional[str] = None
    created_at: Optional[datetime] = None


class GovernmentHolidayCreate(BaseModel):
    date: str
    name: str
    description: Optional[str] = None


class StockItem(BaseModel):
    model_config = ConfigDict(extra="ignore", from_attributes=True)
    id: str
    name: str
    alias: Optional[str] = None
    item_code: Optional[str] = None
    stock_group: Optional[str] = None
    unit: str = 'Nos'
    hsn_code: Optional[str] = None
    godown: Optional[str] = None
    opening_qty: float = 0
    quantity: float = 0
    rate: float = 0
    value: float = 0
    reorder_level: Optional[float] = None
    sku: Optional[str] = None
    barcode: Optional[str] = None
    selling_price: float = 0
    tax_percent: float = 0
    min_stock: Optional[float] = None
    reorder_qty: Optional[float] = None
    preferred_supplier_id: Optional[str] = None
    status: str = 'active'
    notes: Optional[str] = None
    created_by_employee_id: Optional[str] = None
    created_by_name: Optional[str] = None
    updated_by_employee_id: Optional[str] = None
    updated_by_name: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class StockItemCreate(BaseModel):
    name: str
    alias: Optional[str] = None
    item_code: Optional[str] = None
    stock_group: Optional[str] = None
    unit: str = 'Nos'
    hsn_code: Optional[str] = None
    godown: Optional[str] = None
    opening_qty: float = 0
    quantity: Optional[float] = None  # defaults to opening_qty when omitted
    rate: float = 0
    reorder_level: Optional[float] = None
    notes: Optional[str] = None


class StockItemUpdate(BaseModel):
    name: Optional[str] = None
    alias: Optional[str] = None
    item_code: Optional[str] = None
    stock_group: Optional[str] = None
    unit: Optional[str] = None
    hsn_code: Optional[str] = None
    godown: Optional[str] = None
    opening_qty: Optional[float] = None
    quantity: Optional[float] = None
    rate: Optional[float] = None
    reorder_level: Optional[float] = None
    notes: Optional[str] = None


BUSINESS_POTENTIAL_STAGES = (
    'Identified',
    'In discussion',
    'Proposal',
    'Committed',
    'Converted',
    'Dropped',
)


class BusinessPotential(BaseModel):
    model_config = ConfigDict(extra="ignore", from_attributes=True)
    id: str
    account_name: str
    customer_id: Optional[str] = None
    customer_name: Optional[str] = None
    location: Optional[str] = None
    opportunity: Optional[str] = None
    estimated_value: float = 0
    probability: int = 0
    stage: str = 'Identified'
    expected_date: Optional[str] = None
    assigned_to_employee_id: Optional[str] = None
    assigned_to_name: Optional[str] = None
    notes: Optional[str] = None
    created_by_employee_id: Optional[str] = None
    created_by_name: Optional[str] = None
    updated_by_employee_id: Optional[str] = None
    updated_by_name: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class BusinessPotentialCreate(BaseModel):
    account_name: str
    customer_id: Optional[str] = None
    customer_name: Optional[str] = None
    location: Optional[str] = None
    opportunity: Optional[str] = None
    estimated_value: Optional[float] = 0
    probability: Optional[int] = 0
    stage: Optional[str] = 'Identified'
    expected_date: Optional[str] = None
    assigned_to_employee_id: Optional[str] = None
    assigned_to_name: Optional[str] = None
    notes: Optional[str] = None


class BusinessPotentialUpdate(BaseModel):
    account_name: Optional[str] = None
    customer_id: Optional[str] = None
    customer_name: Optional[str] = None
    location: Optional[str] = None
    opportunity: Optional[str] = None
    estimated_value: Optional[float] = None
    probability: Optional[int] = None
    stage: Optional[str] = None
    expected_date: Optional[str] = None
    assigned_to_employee_id: Optional[str] = None
    assigned_to_name: Optional[str] = None
    notes: Optional[str] = None


class BusinessPotentialRecord(BaseModel):
    model_config = ConfigDict(extra="ignore", from_attributes=True)
    id: str
    source_key: str
    source_label: Optional[str] = None
    source_file: Optional[str] = None
    source_sheet: Optional[str] = None
    application_code: Optional[str] = None
    application_type: Optional[str] = None
    application_number: Optional[str] = None
    application_status: Optional[str] = None
    msme: Optional[str] = None
    relaxation: Optional[str] = None
    project_name: Optional[str] = None
    geology: Optional[str] = None
    category_description: Optional[str] = None
    gw_utilisation_for: Optional[str] = None
    state_name: Optional[str] = None
    district_name: Optional[str] = None
    sub_district_name: Optional[str] = None
    village_name: Optional[str] = None
    proposed_address: Optional[str] = None
    communication_address: Optional[str] = None
    contact_email: Optional[str] = None
    contact_phone: Optional[str] = None
    renewal_apply_area_type: Optional[str] = None
    first_apply_area_type: Optional[str] = None
    apply_area_type: Optional[str] = None
    present_area_type: Optional[str] = None
    eligible_exemption: Optional[str] = None
    net_gw_requirement: Optional[str] = None
    issued_letter_type: Optional[str] = None
    latitude: Optional[str] = None
    longitude: Optional[str] = None
    validity_start: Optional[str] = None
    validity_end: Optional[str] = None
    noc_number: Optional[str] = None
    application_created_date: Optional[str] = None
    application_submitted_date: Optional[str] = None
    application_approved_date: Optional[str] = None
    date_of_commencement: Optional[str] = None
    date_of_expansion: Optional[str] = None
    created_at: Optional[datetime] = None
    assigned_to_employee_id: Optional[str] = None
    assigned_to_name: Optional[str] = None
    bpo_status: Optional[str] = None
    next_follow_up_date: Optional[str] = None
    last_follow_up_at: Optional[datetime] = None
    follow_up_count: Optional[int] = 0
    converted_customer_id: Optional[str] = None
    converted_customer_ledger_id: Optional[str] = None
    converted_at: Optional[datetime] = None
    converted_by_employee_id: Optional[str] = None
    converted_by_name: Optional[str] = None
    bpo_disqualify_reason: Optional[str] = None
    last_follow_up_notes: Optional[str] = None


class BusinessPotentialFollowUp(BaseModel):
    model_config = ConfigDict(extra="ignore", from_attributes=True)
    id: str
    record_id: str
    outcome: str
    notes: Optional[str] = None
    next_follow_up_date: Optional[str] = None
    created_by_employee_id: Optional[str] = None
    created_by_name: Optional[str] = None
    created_at: Optional[datetime] = None


class BusinessPotentialFollowUpCreate(BaseModel):
    outcome: str
    notes: Optional[str] = None
    next_follow_up_date: Optional[str] = None
    reason: Optional[str] = None


class BusinessPotentialConvertRequest(BaseModel):
    company_name: str
    contact_person_name: str
    phone: Optional[str] = None
    email: Optional[str] = None
    address_line: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = None
    notes: Optional[str] = None


class BusinessPotentialBpoTargetUpsert(BaseModel):
    employee_id: str
    target_date: Optional[str] = None
    target_count: int


class BusinessPotentialRecordPage(BaseModel):
    items: List[BusinessPotentialRecord]
    total: int
    page: int
    page_size: int


class Document(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    employee_id: str
    employee_name: str
    document_type: str
    file_name: str
    file_path: str
    expiry_date: Optional[str] = None
    uploaded_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class Expense(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    employee_id: str
    employee_name: str
    amount: float
    category: str
    description: str
    receipt_path: Optional[str] = None
    attachment_path_1: Optional[str] = None
    attachment_path_2: Optional[str] = None
    status: Literal['Pending', 'Partially-Approved', 'Accountant-Approved', 'Approved', 'Rejected'] = 'Pending'
    # First level approval (Accountant)
    accountant_approver_id: Optional[str] = None
    accountant_approver_name: Optional[str] = None
    accountant_approved_at: Optional[datetime] = None
    accountant_approved_amount: Optional[float] = None  # Partial approval amount
    accountant_approval_reason: Optional[str] = None  # Reason for partial approval/rejection
    # Second level approval (Admin)
    admin_approver_id: Optional[str] = None
    admin_approver_name: Optional[str] = None
    admin_approved_at: Optional[datetime] = None
    # Keep old fields for backward compatibility
    approver_id: Optional[str] = None
    approver_name: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class ExpenseCreate(BaseModel):
    employee_id: str
    employee_name: str
    amount: float
    category: str
    description: str

class ExpenseAction(BaseModel):
    status: Literal['Partially-Approved', 'Accountant-Approved', 'Approved', 'Rejected']
    approver_id: str
    approver_name: str
    approved_amount: Optional[float] = None  # For partial approval only
    approval_reason: Optional[str] = None  # For partial approval/rejection reason

class DailyWorkLog(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    employee_id: str
    employee_name: str
    log_date: str
    summary: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class DailyWorkLogCreate(BaseModel):
    employee_id: str
    employee_name: str
    log_date: str
    summary: str


class UserRoleUpdate(BaseModel):
    role: str  # must exist in roles table


class UserEmailUpdate(BaseModel):
    email: EmailStr


class AdminPasswordResetRequest(BaseModel):
    # Admin can set a new password for any user (no email verification flow).
    new_password: str = Field(min_length=6, max_length=255)

class RoleCreate(BaseModel):
    name: str
    permissions: List[str]

class RoleUpdate(BaseModel):
    name: Optional[str] = None
    permissions: Optional[List[str]] = None

class Lead(BaseModel):
    model_config = ConfigDict(extra="ignore", from_attributes=True, populate_by_name=True)
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    contact_name: str = ''
    company: str = ''
    email: str = ''
    phone: Optional[str] = None
    source: str = 'Other'
    status: str = 'New'
    value: Optional[float] = None
    brief_of_enquiry: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices('brief_of_enquiry', 'notes'),
    )
    assigned_to_employee_id: Optional[str] = None
    assigned_to_name: Optional[str] = None
    created_by_employee_id: Optional[str] = None
    created_by_name: Optional[str] = None
    category: Optional[str] = None
    sub_category: Optional[str] = None
    customer_id: Optional[str] = None
    vendor_id: Optional[str] = None
    vendor_name: Optional[str] = None
    enquiry_date: Optional[str] = None  # YYYY-MM-DD
    contacts: Optional[list] = None  # List of dicts: {name, designation, email, number}
    negotiation_price: Optional[float] = None  # Price during negotiation phase
    negotiation_terms: Optional[str] = None  # Terms and conditions during negotiation
    workflow_stage: Optional[str] = None
    workflow_payload: Optional[dict] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: Optional[datetime] = None

# Matches frontend LEAD_SOURCES; stored as plain str (no strict Literal) to avoid 422 on deploy drift.
LEAD_SOURCE_VALUES = (
    'India Mart', 'Mail Enquiry', 'Telephonic', 'Whats app', 'Ariba', 'Other',
    'Website', 'Referral', 'Cold Call', 'Social Media', 'Partner', 'Exhibition',
)


class LeadCreate(BaseModel):
    model_config = ConfigDict(extra='ignore', populate_by_name=True)

    contact_name: str
    company: str
    email: EmailStr
    phone: Optional[str] = None
    source: str = Field(default='Other', max_length=120)
    status: Literal['New', 'Contacted', 'Qualified', 'Proposal', 'Negotiation', 'Won', 'Lost'] = 'New'
    value: Optional[float] = None
    brief_of_enquiry: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices('brief_of_enquiry', 'notes'),
    )
    assigned_to_employee_id: Optional[str] = None
    assigned_to_name: Optional[str] = None
    category: Optional[str] = None
    sub_category: Optional[str] = None
    customer_id: Optional[str] = None
    vendor_id: Optional[str] = None
    vendor_name: Optional[str] = None
    enquiry_date: Optional[str] = None  # YYYY-MM-DD
    otx_date_from: Optional[str] = None  # YYYY-MM-DD — Enquiry Validity From (workflow)
    otx_date_to: Optional[str] = None  # YYYY-MM-DD — enquiry validity / OTX validity to
    contacts: Optional[list] = None  # List of dicts: {name, designation, email, number}

    @field_validator('contact_name', 'company', mode='before')
    @classmethod
    def strip_text_fields(cls, v):
        if v is None:
            return v
        return str(v).strip()

    @field_validator('source', mode='before')
    @classmethod
    def normalize_source(cls, v):
        if v is None or (isinstance(v, str) and not v.strip()):
            return 'Other'
        return str(v).strip()

class LeadUpdate(BaseModel):
    model_config = ConfigDict(extra='ignore', populate_by_name=True)
    contact_name: Optional[str] = None
    company: Optional[str] = None
    email: Optional[EmailStr] = None
    phone: Optional[str] = None
    source: Optional[str] = Field(default=None, max_length=120)
    status: Optional[Literal['New', 'Contacted', 'Qualified', 'Proposal', 'Negotiation', 'Won', 'Lost']] = None
    value: Optional[float] = None
    brief_of_enquiry: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices('brief_of_enquiry', 'notes'),
    )
    assigned_to_employee_id: Optional[str] = None
    assigned_to_name: Optional[str] = None
    category: Optional[str] = None
    sub_category: Optional[str] = None
    customer_id: Optional[str] = None
    vendor_id: Optional[str] = None
    vendor_name: Optional[str] = None
    enquiry_date: Optional[str] = None  # YYYY-MM-DD
    contacts: Optional[list] = None  # List of dicts: {name, designation, email, number}
    negotiation_price: Optional[float] = None  # Price during negotiation phase
    negotiation_terms: Optional[str] = None  # Terms and conditions during negotiation
    status_change_comment: Optional[str] = None  # Comment when status changes (required if status is changing)

class LeadActivity(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    lead_id: str
    activity_type: Literal['Call', 'Email', 'Meeting', 'Note'] = 'Note'
    summary: str
    created_by_id: Optional[str] = None
    created_by_name: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class LeadActivityCreate(BaseModel):
    activity_type: Literal['Call', 'Email', 'Meeting', 'Note'] = 'Note'
    summary: str

class LeadStatusHistory(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    lead_id: str
    old_status: str
    new_status: str
    changed_by_employee_id: Optional[str] = None
    changed_by_name: Optional[str] = None
    change_comment: Optional[str] = None
    changed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class LeadStatusHistoryCreate(BaseModel):
    old_status: str
    new_status: str
    change_comment: str

class LeadReminder(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    lead_id: str
    reminder_datetime: datetime
    description: str
    is_completed: str = 'False'
    created_by_id: Optional[str] = None
    created_by_name: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class LeadReminderCreate(BaseModel):
    reminder_datetime: datetime
    description: str

class LeadAttachment(BaseModel):
    model_config = ConfigDict(extra="ignore", from_attributes=True)
    id: str
    lead_id: str
    file_url: str
    file_name: str
    file_type: Optional[str] = None
    file_size: Optional[int] = None
    uploaded_by_id: Optional[str] = None
    uploaded_by_name: Optional[str] = None
    uploaded_at: Optional[datetime] = None

class LeadStats(BaseModel):
    total: int
    by_status: dict

class Order(BaseModel):
    id: str
    order_id: str
    lead_id: str
    customer_name: str
    contact_person: Optional[str] = None
    contact_number: Optional[str] = None
    mail_id: Optional[str] = None
    offer_no: Optional[str] = None
    offer_date: Optional[datetime] = None
    product: Optional[str] = None
    cust_supply_po_value: Optional[float] = None
    cust_po_no: Optional[str] = None
    po_date: Optional[datetime] = None
    order_copy_received_date: Optional[datetime] = None
    payment_terms: Optional[str] = None
    advance_payment: Optional[float] = None
    delivery_committed: Optional[datetime] = None
    vendor_po_no: Optional[str] = None
    vendor_name: Optional[str] = None
    vendor_po_date: Optional[datetime] = None
    vendor_po_value: Optional[float] = None
    resoline_tax_invoice_no: Optional[str] = None
    resoline_invoice_date: Optional[datetime] = None
    invoice_amount: Optional[float] = None
    vendor_invoice_no: Optional[str] = None
    vendor_dispatch_lr_no: Optional[str] = None
    vendor_dispatch_transport: Optional[str] = None
    material_check: Optional[str] = None
    customer_dispatch_details: Optional[str] = None
    material_received_by_cust: Optional[datetime] = None
    installation_successful: str = 'Pending'
    installation_service_report_no: Optional[str] = None
    service_report_date: Optional[datetime] = None
    service_charges: Optional[float] = None
    final_payment_due: Optional[float] = None
    final_payment_date: Optional[datetime] = None
    subscription_start_date: Optional[datetime] = None
    subscription_end_date: Optional[datetime] = None
    subscription_status: str = 'Active'
    renewal_reminder_sent: str = 'False'
    remarks: Optional[str] = None
    order_status: str = 'Open'
    offer_copy_path: Optional[str] = None
    order_copy_path: Optional[str] = None
    estimation: Optional[float] = None
    subscription_reminder_sent_30: str = 'False'
    subscription_reminder_sent_7: str = 'False'
    subscription_reminder_sent_1: str = 'False'
    assigned_to_employee_id: Optional[str] = None
    assigned_to_name: Optional[str] = None
    created_by_employee_id: Optional[str] = None
    created_by_name: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True

class OrderCreate(BaseModel):
    lead_id: str
    customer_name: str
    contact_person: Optional[str] = None
    contact_number: Optional[str] = None
    mail_id: Optional[str] = None
    offer_no: Optional[str] = None
    offer_date: Optional[datetime] = None
    product: Optional[str] = None
    cust_supply_po_value: Optional[float] = None
    cust_po_no: Optional[str] = None
    po_date: Optional[datetime] = None
    offer_copy_path: Optional[str] = None
    order_copy_path: Optional[str] = None
    estimation: Optional[float] = None
    subscription_start_date: Optional[datetime] = None
    subscription_end_date: Optional[datetime] = None
    assigned_to_employee_id: Optional[str] = None
    assigned_to_name: Optional[str] = None

class OrderUpdate(BaseModel):
    customer_name: Optional[str] = None
    contact_person: Optional[str] = None
    contact_number: Optional[str] = None
    mail_id: Optional[str] = None
    offer_no: Optional[str] = None
    offer_date: Optional[datetime] = None
    product: Optional[str] = None
    cust_supply_po_value: Optional[float] = None
    cust_po_no: Optional[str] = None
    po_date: Optional[datetime] = None
    offer_copy_path: Optional[str] = None
    order_copy_path: Optional[str] = None
    estimation: Optional[float] = None
    order_copy_received_date: Optional[datetime] = None
    payment_terms: Optional[str] = None
    advance_payment: Optional[float] = None
    delivery_committed: Optional[datetime] = None
    vendor_po_no: Optional[str] = None
    vendor_name: Optional[str] = None
    vendor_po_date: Optional[datetime] = None
    vendor_po_value: Optional[float] = None
    resoline_tax_invoice_no: Optional[str] = None
    resoline_invoice_date: Optional[datetime] = None
    invoice_amount: Optional[float] = None
    vendor_invoice_no: Optional[str] = None
    vendor_dispatch_lr_no: Optional[str] = None
    vendor_dispatch_transport: Optional[str] = None
    material_check: Optional[str] = None
    customer_dispatch_details: Optional[str] = None
    material_received_by_cust: Optional[datetime] = None
    installation_successful: Optional[str] = None
    installation_service_report_no: Optional[str] = None
    service_report_date: Optional[datetime] = None
    service_charges: Optional[float] = None
    final_payment_due: Optional[float] = None
    final_payment_date: Optional[datetime] = None
    subscription_start_date: Optional[datetime] = None
    subscription_end_date: Optional[datetime] = None
    subscription_reminder_sent_30: Optional[str] = None
    subscription_reminder_sent_7: Optional[str] = None
    subscription_reminder_sent_1: Optional[str] = None
    order_status: Optional[str] = None
    remarks: Optional[str] = None
    assigned_to_employee_id: Optional[str] = None
    assigned_to_name: Optional[str] = None

class OrderActivity(BaseModel):
    id: str
    order_id: str
    activity_type: str
    summary: str
    details: Optional[str] = None
    created_by_id: Optional[str] = None
    created_by_name: Optional[str] = None
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True

class OrderActivityCreate(BaseModel):
    order_id: str
    activity_type: str
    summary: str
    details: Optional[str] = None

class SubscriptionReminder(BaseModel):
    id: str
    order_id: str
    reminder_date: datetime
    reminder_type: str
    is_sent: str
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True

class DashboardStats(BaseModel):
    total_employees: int
    present_today: int
    absent_today: int
    pending_leaves: int
    total_departments: int

# ============= VEHICLE TRACKING PYDANTIC MODELS =============

class Vehicle(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    vehicle_name: str
    vehicle_type: str
    fuel_type: str
    registration_number: str
    milage: float
    current_meter_reading: Optional[float] = None
    status: str = 'Active'
    photo_path: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: Optional[datetime] = None

class VehicleCreate(BaseModel):
    vehicle_name: str
    vehicle_type: str
    fuel_type: Literal['Petrol', 'Diesel', 'Electric', 'Hybrid']
    registration_number: str
    milage: float
    status: str = 'Active'

class VehicleUsage(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    vehicle_id: Optional[str] = None
    employee_id: str
    employee_name: str
    start_meter_reading: float
    start_reading_photo_path: Optional[str] = None
    end_meter_reading: Optional[float] = None
    end_reading_photo_path: Optional[str] = None
    km_driven: Optional[float] = None
    fuel_consumed: Optional[float] = None
    own_vehicle_type: Optional[str] = None
    own_vehicle_milage: Optional[float] = None
    start_date: datetime
    end_date: Optional[datetime] = None
    status: str = 'Active'
    notes: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class VehicleUsageCreate(BaseModel):
    vehicle_id: Optional[str] = None
    employee_id: str
    employee_name: str
    start_meter_reading: float
    own_vehicle_type: Optional[str] = None
    own_vehicle_milage: Optional[float] = None
    notes: Optional[str] = None

class VehicleUsageUpdate(BaseModel):
    end_meter_reading: float
    notes: Optional[str] = None

class FuelExpenseClaim(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    vehicle_usage_id: str
    employee_id: str
    employee_name: str
    vehicle_id: str
    vehicle_name: str
    km_driven: float
    fuel_consumed: float
    claimed_amount: float
    price_per_liter: float
    claim_status: str = 'Pending'
    is_valid: int = 1
    validation_message: Optional[str] = None
    approver_id: Optional[str] = None
    approver_name: Optional[str] = None
    approved_amount: Optional[float] = None
    approval_notes: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class FuelExpenseClaimCreate(BaseModel):
    vehicle_usage_id: str
    claimed_amount: float
    price_per_liter: float = 100.0  # Default price

class FuelExpenseClaimAction(BaseModel):
    claim_status: Literal['Approved', 'Rejected', 'Partially-Approved']
    approver_id: str
    approver_name: str
    approved_amount: Optional[float] = None
    approval_notes: Optional[str] = None

class CgwFileAttachment(BaseModel):
    model_config = ConfigDict(extra='ignore')
    id: str
    file_name: str = 'File'
    url: str
    mime_type: Optional[str] = None


CGW_MEDIA_ATTACHMENT_KEYS = (
    'flow_meter',
    'telemetry',
    'bw_geo_flowmeter',
    'service_report',
    'calibration_certificate',
    'tax_invoice',
    'telemetry_excel_prior',
    'telemetry_service_prior',
    'telemetry_service_report',
    'piezometer_bw',
    'piezometer_calibration',
    'piezometer_telemetry',
    'piezometer_excel_prior',
    'piezometer_service_report',
    'piezometer_service',
    'piezometer_telemetry_service',
    'water_quality_certificate',
    'cte',
    'cto',
    'rwss_watco_phed_noc',
    'approval_letter',
    'rain_water_harvesting_data',
    'additional_doc',
)


class CGWFlowMetre(BaseModel):
    model_config = ConfigDict(extra="ignore", from_attributes=True)
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    inventory_id: str
    customer_id: str
    customer_name: str
    location: Optional[str] = None
    contact_person: Optional[str] = None
    equipment_name: Optional[str] = None
    flowmeter_details: Optional[str] = None
    product_code: Optional[str] = None
    model_no: Optional[str] = None
    system_mobile_number: Optional[str] = None
    person_mobile_number: Optional[str] = None
    email_id: Optional[str] = None
    date_of_commissioning: Optional[str] = None
    url_link: Optional[str] = None
    user_id: Optional[str] = None
    password: Optional[str] = None
    status: Optional[str] = 'Active'
    renewal_date: Optional[str] = None
    review: Optional[str] = None
    calibration_certificate: Optional[str] = None
    flow_meter_make: Optional[str] = None
    flow_meter_size: Optional[str] = None
    flow_meter_serial: Optional[str] = None
    flow_meter_commissioning_date: Optional[str] = None
    calibration_valid_from: Optional[str] = None
    calibration_valid_to: Optional[str] = None
    telemetry_applicable: Optional[str] = None
    telemetry_company: Optional[str] = None
    telemetry_company_other: Optional[str] = None
    telemetry_communication_via: Optional[str] = None
    telemetry_sim_provider: Optional[str] = None
    telemetry_sim_provider_other: Optional[str] = None
    telemetry_sim_number: Optional[str] = None
    telemetry_sim_valid_from: Optional[str] = None
    telemetry_sim_valid_to: Optional[str] = None
    telemetry_product_code: Optional[str] = None
    telemetry_serial_number: Optional[str] = None
    telemetry_commissioning_date: Optional[str] = None
    telemetry_sim_changed_count: Optional[str] = None
    telemetry_recharge_count: Optional[str] = None
    telemetry_portal_url: Optional[str] = None
    telemetry_username: Optional[str] = None
    telemetry_password: Optional[str] = None
    telemetry_valid_from: Optional[str] = None
    telemetry_valid_to: Optional[str] = None
    telemetry_uploaded_previous_year: Optional[str] = None
    telemetry_previous_serial: Optional[str] = None
    telemetry_previous_data_available: Optional[str] = None
    telemetry_previous_data_from: Optional[str] = None
    telemetry_previous_data_to: Optional[str] = None
    piezometer_details_json: Optional[str] = None
    remarks: Optional[str] = None
    noc_document_url: Optional[str] = None
    noc_project_name: Optional[str] = None
    noc_project_address: Optional[str] = None
    noc_communication_address: Optional[str] = None
    noc_no: Optional[str] = None
    noc_application_no: Optional[str] = None
    noc_project_status: Optional[str] = None
    noc_type: Optional[str] = None
    noc_valid_from: Optional[str] = None
    noc_valid_upto: Optional[str] = None
    noc_permitted_m3_per_day: Optional[str] = None
    noc_permitted_m3_per_year: Optional[str] = None
    noc_existing_bw_count: Optional[str] = None
    noc_total_proposed_bw_count: Optional[str] = None
    noc_flowmeter_applicable: Optional[str] = None
    noc_flowmeter_count: Optional[str] = None
    noc_piezometer_applicable: Optional[str] = None
    noc_piezometer_count: Optional[str] = None
    noc_bhuneer_user_id: Optional[str] = None
    noc_bhuneer_password: Optional[str] = None
    noc_nocap_user_id: Optional[str] = None
    noc_nocap_password: Optional[str] = None
    noc_records: Optional[List[Dict[str, Any]]] = None
    cgw_attachments: Optional[Dict[str, List[CgwFileAttachment]]] = None
    wizard_draft_json: Optional[str] = None
    created_by_name: Optional[str] = None
    last_modified_by_name: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: Optional[datetime] = None

class CGWFlowMetreCreate(BaseModel):
    customer_id: str
    customer_name: str
    location: Optional[str] = None
    contact_person: Optional[str] = None
    equipment_name: Optional[str] = None
    flowmeter_details: Optional[str] = None
    product_code: Optional[str] = None
    model_no: Optional[str] = None
    system_mobile_number: Optional[str] = None
    person_mobile_number: Optional[str] = None
    email_id: Optional[str] = None
    date_of_commissioning: Optional[str] = None
    url_link: Optional[str] = None
    user_id: Optional[str] = None
    password: Optional[str] = None
    status: Optional[str] = 'Active'
    renewal_date: Optional[str] = None
    review: Optional[str] = None
    remarks: Optional[str] = None
    flow_meter_make: Optional[str] = None
    flow_meter_size: Optional[str] = None
    flow_meter_serial: Optional[str] = None
    flow_meter_commissioning_date: Optional[str] = None
    calibration_valid_from: Optional[str] = None
    calibration_valid_to: Optional[str] = None
    telemetry_applicable: Optional[str] = None
    telemetry_company: Optional[str] = None
    telemetry_company_other: Optional[str] = None
    telemetry_communication_via: Optional[str] = None
    telemetry_sim_provider: Optional[str] = None
    telemetry_sim_provider_other: Optional[str] = None
    telemetry_sim_number: Optional[str] = None
    telemetry_sim_valid_from: Optional[str] = None
    telemetry_sim_valid_to: Optional[str] = None
    telemetry_product_code: Optional[str] = None
    telemetry_serial_number: Optional[str] = None
    telemetry_commissioning_date: Optional[str] = None
    telemetry_sim_changed_count: Optional[str] = None
    telemetry_recharge_count: Optional[str] = None
    telemetry_portal_url: Optional[str] = None
    telemetry_username: Optional[str] = None
    telemetry_password: Optional[str] = None
    telemetry_valid_from: Optional[str] = None
    telemetry_valid_to: Optional[str] = None
    telemetry_uploaded_previous_year: Optional[str] = None
    telemetry_previous_serial: Optional[str] = None
    telemetry_previous_data_available: Optional[str] = None
    telemetry_previous_data_from: Optional[str] = None
    telemetry_previous_data_to: Optional[str] = None
    piezometer_details_json: Optional[str] = None
    

class CGWFlowMetreEquipmentLine(BaseModel):
    equipment_name: Optional[str] = None
    flowmeter_details: Optional[str] = None
    product_code: Optional[str] = None
    model_no: Optional[str] = None
    flow_meter_make: Optional[str] = None
    flow_meter_size: Optional[str] = None
    flow_meter_serial: Optional[str] = None
    flow_meter_commissioning_date: Optional[str] = None
    calibration_valid_from: Optional[str] = None
    calibration_valid_to: Optional[str] = None
    telemetry_applicable: Optional[str] = None
    telemetry_company: Optional[str] = None
    telemetry_company_other: Optional[str] = None
    telemetry_communication_via: Optional[str] = None
    telemetry_sim_provider: Optional[str] = None
    telemetry_sim_provider_other: Optional[str] = None
    telemetry_sim_number: Optional[str] = None
    telemetry_sim_valid_from: Optional[str] = None
    telemetry_sim_valid_to: Optional[str] = None
    telemetry_product_code: Optional[str] = None
    telemetry_serial_number: Optional[str] = None
    telemetry_commissioning_date: Optional[str] = None
    telemetry_sim_changed_count: Optional[str] = None
    telemetry_recharge_count: Optional[str] = None
    telemetry_portal_url: Optional[str] = None
    telemetry_username: Optional[str] = None
    telemetry_password: Optional[str] = None
    telemetry_valid_from: Optional[str] = None
    telemetry_valid_to: Optional[str] = None
    telemetry_uploaded_previous_year: Optional[str] = None
    telemetry_previous_serial: Optional[str] = None
    telemetry_previous_data_available: Optional[str] = None
    telemetry_previous_data_from: Optional[str] = None
    telemetry_previous_data_to: Optional[str] = None
    piezometer_details_json: Optional[str] = None

class CGWFlowMetreBulkCreate(BaseModel):
    customer_id: str
    customer_name: str
    location: Optional[str] = None
    contact_person: Optional[str] = None
    system_mobile_number: Optional[str] = None
    person_mobile_number: Optional[str] = None
    email_id: Optional[str] = None
    date_of_commissioning: Optional[str] = None
    url_link: Optional[str] = None
    user_id: Optional[str] = None
    password: Optional[str] = None
    status: Optional[str] = 'Active'
    renewal_date: Optional[str] = None
    review: Optional[str] = None
    remarks: Optional[str] = None
    equipments: List[CGWFlowMetreEquipmentLine] = Field(default_factory=list)

class CGWFlowMetreDraftSave(BaseModel):
    """Persist in-progress wizard state (status remains Draft on the row)."""
    wizard: Dict[str, Any]
    customer_id: Optional[str] = None
    customer_name: Optional[str] = None


class CGWFlowMetreUpdate(BaseModel):
    customer_id: Optional[str] = None
    customer_name: Optional[str] = None
    wizard_draft_json: Optional[str] = None
    location: Optional[str] = None
    contact_person: Optional[str] = None
    equipment_name: Optional[str] = None
    flowmeter_details: Optional[str] = None
    product_code: Optional[str] = None
    model_no: Optional[str] = None
    system_mobile_number: Optional[str] = None
    person_mobile_number: Optional[str] = None
    email_id: Optional[str] = None
    date_of_commissioning: Optional[str] = None
    url_link: Optional[str] = None
    user_id: Optional[str] = None
    password: Optional[str] = None
    status: Optional[str] = None
    renewal_date: Optional[str] = None
    review: Optional[str] = None
    remarks: Optional[str] = None
    noc_document_url: Optional[str] = None
    noc_project_name: Optional[str] = None
    noc_project_address: Optional[str] = None
    noc_communication_address: Optional[str] = None
    noc_no: Optional[str] = None
    noc_application_no: Optional[str] = None
    noc_project_status: Optional[str] = None
    noc_type: Optional[str] = None
    noc_valid_from: Optional[str] = None
    noc_valid_upto: Optional[str] = None
    noc_permitted_m3_per_day: Optional[str] = None
    noc_permitted_m3_per_year: Optional[str] = None
    noc_existing_bw_count: Optional[str] = None
    noc_total_proposed_bw_count: Optional[str] = None
    noc_flowmeter_applicable: Optional[str] = None
    noc_flowmeter_count: Optional[str] = None
    noc_piezometer_applicable: Optional[str] = None
    noc_piezometer_count: Optional[str] = None
    noc_bhuneer_user_id: Optional[str] = None
    noc_bhuneer_password: Optional[str] = None
    noc_nocap_user_id: Optional[str] = None
    noc_nocap_password: Optional[str] = None
    flow_meter_make: Optional[str] = None
    flow_meter_size: Optional[str] = None
    flow_meter_serial: Optional[str] = None
    flow_meter_commissioning_date: Optional[str] = None
    calibration_valid_from: Optional[str] = None
    calibration_valid_to: Optional[str] = None
    telemetry_applicable: Optional[str] = None
    telemetry_company: Optional[str] = None
    telemetry_company_other: Optional[str] = None
    telemetry_communication_via: Optional[str] = None
    telemetry_sim_provider: Optional[str] = None
    telemetry_sim_provider_other: Optional[str] = None
    telemetry_sim_number: Optional[str] = None
    telemetry_sim_valid_from: Optional[str] = None
    telemetry_sim_valid_to: Optional[str] = None
    telemetry_product_code: Optional[str] = None
    telemetry_serial_number: Optional[str] = None
    telemetry_commissioning_date: Optional[str] = None
    telemetry_sim_changed_count: Optional[str] = None
    telemetry_recharge_count: Optional[str] = None
    telemetry_portal_url: Optional[str] = None
    telemetry_username: Optional[str] = None
    telemetry_password: Optional[str] = None
    telemetry_valid_from: Optional[str] = None
    telemetry_valid_to: Optional[str] = None
    telemetry_uploaded_previous_year: Optional[str] = None
    telemetry_previous_serial: Optional[str] = None
    telemetry_previous_data_available: Optional[str] = None
    telemetry_previous_data_from: Optional[str] = None
    telemetry_previous_data_to: Optional[str] = None
    piezometer_details_json: Optional[str] = None

# ============= DEPENDENCY =============

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# ============= S3 HELPER FUNCTIONS =============

def upload_to_s3(file_content: bytes, filename: str, folder: str = 'uploads') -> Optional[str]:
    """
    Upload file to S3 and return the public URL when credentials and bucket are set.
    If S3 is not configured, save under UPLOAD_DIR and return a /uploads/... URL (same mount as StaticFiles).
    """
    if not USE_S3 or not s3_client:
        try:
            parts = [p for p in str(folder).replace('\\', '/').split('/') if p and p not in ('..', '.')]
            safe_folder = '/'.join(parts) if parts else 'uploads'
            dest_dir = UPLOAD_DIR / safe_folder.replace('/', os.sep)
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest_path = dest_dir / Path(filename).name
            with open(dest_path, 'wb') as out:
                out.write(file_content)
            return f'/uploads/{safe_folder}/{Path(filename).name}'
        except OSError as e:
            logging.error('Local file upload error: %s', e)
            return None

    try:
        # Create S3 key with folder prefix
        s3_key = f"{folder}/{uuid.uuid4()}/{filename}"
        
        ext = Path(filename).suffix.lower()
        if ext == '.pdf':
            content_type = 'application/pdf'
        elif ext in ('.png',):
            content_type = 'image/png'
        elif ext in ('.jpg', '.jpeg'):
            content_type = 'image/jpeg'
        elif ext == '.gif':
            content_type = 'image/gif'
        elif ext == '.webp':
            content_type = 'image/webp'
        elif ext == '.psd':
            content_type = 'image/vnd.adobe.photoshop'
        elif ext == '.msg':
            content_type = 'application/vnd.ms-outlook'
        elif ext == '.pst':
            content_type = 'application/vnd.ms-outlook-pst'
        elif ext == '.eml':
            content_type = 'message/rfc822'
        else:
            content_type = 'application/octet-stream'
        # Upload to S3
        logging.info('Uploading to S3: bucket=%s, key=%s, content_type=%s', S3_BUCKET_NAME, s3_key, content_type)
        s3_client.put_object(
            Bucket=S3_BUCKET_NAME,
            Key=s3_key,
            Body=file_content,
            ContentType=content_type,
        )

        # Generate public URL
        s3_url = f"https://{S3_BUCKET_NAME}.s3.{AWS_REGION}.amazonaws.com/{s3_key}"
        logging.info('S3 upload successful: %s', s3_url)
        return s3_url

    except ClientError as e:
        logging.exception('S3 upload ClientError')
        return None
    except Exception as e:
        logging.exception('Unexpected error during S3 upload')
        return None

def _s3_key_from_url(file_url: str) -> Optional[str]:
    if not file_url or not S3_BUCKET_NAME or S3_BUCKET_NAME not in file_url:
        return None
    key = (urlparse(file_url).path or '').lstrip('/')
    return key or None


def delete_from_s3(file_url: str) -> bool:
    """Delete a file from S3 using the object key in the stored URL."""
    if not USE_S3 or not s3_client or not file_url:
        return False
    s3_key = _s3_key_from_url(file_url)
    if not s3_key:
        return False
    try:
        s3_client.delete_object(Bucket=S3_BUCKET_NAME, Key=s3_key)
        return True
    except ClientError as e:
        logging.error('S3 delete error: %s', e)
        return False

# ============= HELPER FUNCTIONS =============

def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

def verify_password(password: str, hashed: str) -> bool:
    return bcrypt.checkpw(password.encode('utf-8'), hashed.encode('utf-8'))


_PASSWORD_RESET_REQUESTS: Dict[str, List[float]] = {}


def _password_reset_rate_ok(email: str, limit: int = 3, window_sec: int = 900) -> bool:
    now = time.time()
    stamps = [t for t in _PASSWORD_RESET_REQUESTS.get(email, []) if now - t < window_sec]
    if len(stamps) >= limit:
        _PASSWORD_RESET_REQUESTS[email] = stamps
        return False
    stamps.append(now)
    _PASSWORD_RESET_REQUESTS[email] = stamps
    return True


def _hash_password_reset_code(user_id: str, code: str) -> str:
    payload = f'{user_id}:{code}'.encode('utf-8')
    return hmac.new(JWT_SECRET.encode('utf-8'), payload, hashlib.sha256).hexdigest()


def _telegram_chat_id_for_user(db: Session, user: UserModel) -> Optional[str]:
    chat_id = (user.telegram_chat_id or '').strip()
    if chat_id:
        return chat_id
    if user.employee_id:
        return _telegram_chat_id_for_employee(db, user.employee_id)
    return None

def create_access_token(user_id: str, email: str, role: str) -> str:
    expiration = datetime.now(timezone.utc) + timedelta(hours=JWT_EXPIRATION_HOURS)
    payload = {
        'user_id': user_id,
        'email': email,
        'role': role,
        'exp': expiration
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)

def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(security), db: Session = Depends(get_db)):
    try:
        token = credentials.credentials
        # Allow small clock skew between client and server when validating expiry
        payload = jwt.decode(
            token,
            JWT_SECRET,
            algorithms=[JWT_ALGORITHM],
            leeway=300,  # 5 minutes grace period
        )
        user = db.query(UserModel).filter(UserModel.id == payload['user_id']).first()
        if not user:
            raise HTTPException(status_code=401, detail='User not found')
        return user
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail='Token expired')
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail='Invalid token')

def _user_role_normalized(user: UserModel) -> str:
    return (user.role or '').strip().lower()


def is_admin_user(user: UserModel) -> bool:
    return _user_role_normalized(user) == 'admin'


def user_has_role(user: UserModel, *roles: str) -> bool:
    allowed = {r.strip().lower() for r in roles}
    return _user_role_normalized(user) in allowed


def can_manage_any_record(user: UserModel) -> bool:
    """Admin may edit/delete any business record regardless of ownership."""
    return is_admin_user(user)


def _require_customers_manage(current_user: UserModel, db: Session) -> None:
    """Admin or roles with customers permission may create/update/delete ledger records."""
    if is_admin_user(current_user):
        return
    perms = get_permissions_for_role(db, current_user.role)
    if 'customers' not in perms:
        raise HTTPException(status_code=403, detail='Not authorized to manage customers or vendors')


def require_permission(permission: str):
    """Dependency for checking user has specific permission"""
    def verify_permission(current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
        if is_admin_user(current_user):
            return current_user  # Admins have all permissions
        
        # Get role permissions from database
        role = db.query(RoleModel).filter(RoleModel.name == current_user.role).first()
        if not role:
            raise HTTPException(status_code=403, detail='Role not found')
        
        permissions = json.loads(role.permissions) if isinstance(role.permissions, str) else role.permissions
        if permission not in permissions:
            raise HTTPException(status_code=403, detail=f'Permission "{permission}" denied')
        
        return current_user
    return verify_permission


def can_manage_cgw(current_user: UserModel, db: Session) -> bool:
    """Allow Admin and any role with cgw-flow-metre permission (view/create/drafts)."""
    if is_admin_user(current_user):
        return True
    perms = get_permissions_for_role(db, current_user.role)
    return 'cgw-flow-metre' in perms


def can_delete_cgw(current_user: UserModel) -> bool:
    """Delete entire submitted CGW inventory rows — Admin only."""
    return is_admin_user(current_user)


def _is_cgw_draft_record(item) -> bool:
    return (
        str(getattr(item, 'status', None) or '').strip().lower() == 'draft'
        or _is_cgw_draft_inventory_id(getattr(item, 'inventory_id', None))
    )


def can_mutate_cgw_item(current_user: UserModel, item, db: Session) -> bool:
    """Admin and every employee whose role has CGWA access may edit any row (drafts and submitted).
    Deleting a submitted row stays admin-only (see can_delete_cgw)."""
    if is_admin_user(current_user):
        return True
    return can_manage_cgw(current_user, db)


def _require_cgw_item_mutation(current_user: UserModel, item, db: Session) -> None:
    if can_mutate_cgw_item(current_user, item, db):
        return
    raise HTTPException(
        status_code=403,
        detail='You do not have CGWA access to edit this record',
    )


# ============= HEALTH CHECK ROUTES =============

@api_router.get('/db-check')
def db_check():
    """Check database connectivity"""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            return {"db": "connected", "status": "ok"}
    except Exception as e:
        return {"db": "disconnected", "status": "error", "message": str(e)}

# ============= AUTH ROUTES =============

@api_router.post('/auth/register')
def register(user_data: UserCreate, db: Session = Depends(get_db)):
    # Check if email is already registered
    existing_user = db.query(UserModel).filter(UserModel.email == user_data.email).first()
    if existing_user:
        raise HTTPException(status_code=400, detail='Email already registered')
    
    # Check if employee exists with the provided employee_id
    employee = db.query(EmployeeModel).filter(EmployeeModel.employee_id == user_data.employee_id).first()
    if not employee:
        raise HTTPException(status_code=404, detail='Employee ID not found. Please contact HR to get registered as an employee first.')
    
    # Check if this employee already has a registered user account
    existing_employee_user = db.query(UserModel).filter(UserModel.employee_id == user_data.employee_id).first()
    if existing_employee_user:
        raise HTTPException(status_code=400, detail='This employee ID is already registered. Please login instead.')
    
    # Verify that the email matches the employee's email
    if employee.email != user_data.email:
        raise HTTPException(status_code=400, detail='Email does not match the registered employee email.')
    
    role_name = user_data.role.strip()
    if not db.query(RoleModel).filter(RoleModel.name == role_name).first():
        raise HTTPException(status_code=400, detail='Invalid role name.')

    hashed_pw = hash_password(user_data.password)
    new_user = UserModel(
        email=user_data.email,
        password=hashed_pw,
        name=user_data.name,
        role=role_name,
        employee_id=user_data.employee_id
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    
    token = create_access_token(new_user.id, new_user.email, new_user.role)
    
    # Prepare complete user details
    user_data = {
        'id': new_user.id,
        'email': new_user.email,
        'name': new_user.name,
        'role': new_user.role,
        'employee_id': new_user.employee_id,
        'created_at': new_user.created_at
    }
    
    # If user is an employee, fetch additional employee details
    if new_user.role == 'Employee' and new_user.employee_id:
        employee = db.query(EmployeeModel).filter(
            EmployeeModel.employee_id == new_user.employee_id
        ).first()
        
        if employee:
            user_data.update({
                'phone': employee.phone,
                'department': employee.department,
                'job_role': employee.job_role,
                'joining_date': employee.joining_date,
                'salary': employee.salary,
                'status': employee.status,
                'profile_photo': employee.profile_photo,
                'address': employee.address,
                'emergency_contact': employee.emergency_contact
            })
    
    user_data['permissions'] = get_permissions_for_role(db, new_user.role)
    return {'token': token, 'user': user_data}


def _telegram_notify_async(message: str, user_chat_id: Optional[str] = None) -> None:
    if not telegram_enabled():
        logging.warning('Telegram notify skipped: TELEGRAM_BOT_TOKEN not set on server')
        return
    if not user_chat_id and not os.environ.get('TELEGRAM_CHAT_ID', '').strip():
        logging.warning('Telegram notify skipped: no chat_id for user and no TELEGRAM_CHAT_ID fallback')
        return
    threading.Thread(
        target=notify_telegram_targets,
        args=(message, user_chat_id),
        daemon=True,
    ).start()


def _format_leave_telegram_message(leave) -> str:
    lines = [
        'Leave applied successfully',
        '',
        f'Employee: {leave.employee_name}',
        f'Type: {leave.leave_type}',
        f'From: {leave.start_date}',
        f'To: {leave.end_date}',
        f'Days: {leave.days}',
        f'Status: {getattr(leave, "status", None) or "Pending"}',
    ]
    half_day = getattr(leave, 'half_day_session', None)
    if half_day:
        lines.append(f'Session: {half_day}')
    return '\n'.join(lines)


def _send_leave_telegram(db: Session, leave) -> dict:
    """Send leave notification to Telegram. Returns {sent, reason?, chat_id?}."""
    if not telegram_enabled():
        return {'sent': False, 'reason': 'TELEGRAM_BOT_TOKEN not configured on server'}
    chat_id = _telegram_chat_id_for_employee(db, leave.employee_id)
    if not chat_id:
        return {
            'sent': False,
            'reason': 'No Telegram Chat ID on employee record or linked user account',
        }
    message = _format_leave_telegram_message(leave)
    ok, error = send_telegram_message_verbose(message, chat_id)
    if ok:
        return {'sent': True, 'chat_id': chat_id}
    return {
        'sent': False,
        'chat_id': chat_id,
        'reason': f'Telegram rejected the message: {error}',
    }


def _format_task_assigned_telegram_message(task, assigned_by_name: str) -> str:
    lines = [
        '📋 New task assigned to you',
        '',
        f'Task ID: {task.task_id}',
        f'Title: {task.title}',
        f'Assigned to: {getattr(task, "assigned_to_name", None) or "-"}',
        f'Due date: {task.due_date}',
        f'Status: {getattr(task, "status", None) or "Pending"}',
        f'Priority: {getattr(task, "priority", None) or "Medium"}',
        f'Assigned by: {assigned_by_name}',
    ]
    est = getattr(task, 'estimated_time_minutes', None)
    if est is not None:
        hours = est / 60
        if hours == int(hours):
            lines.append(f'Estimated time: {int(hours)} hr' + ('' if int(hours) == 1 else 's'))
        else:
            lines.append(f'Estimated time: {hours:.1f} hrs')
    desc = (getattr(task, 'description', None) or '').strip()
    if desc:
        # Telegram message limit is generous; keep a readable chunk of the description
        preview = desc if len(desc) <= 1500 else desc[:1497] + '...'
        lines.extend(['', 'Description:', preview])
    if getattr(task, 'service_request_id', None):
        lines.extend(['', 'Open Tasks in Resoline CRM and tap the task to go to the service ticket.'])
    else:
        lines.extend(['', 'Open Tasks in Resoline CRM to update progress.'])
    return '\n'.join(lines)


def _notify_task_assigned_telegram(
    db: Session,
    task,
    assigned_by_name: str,
    *,
    previous_assignee_id: Optional[str] = None,
) -> None:
    """Notify the assignee on Telegram when a task is created or reassigned to them."""
    assignee_id = getattr(task, 'assigned_to_employee_id', None)
    if not assignee_id:
        return
    # Only notify when newly assigned / reassigned (not every unrelated edit)
    if previous_assignee_id is not None and previous_assignee_id == assignee_id:
        return
    if not telegram_enabled():
        logging.warning('Task assign Telegram skipped: bot token not configured')
        return
    chat_id = _telegram_chat_id_for_employee(db, assignee_id)
    if not chat_id:
        logging.warning(
            'Task assign Telegram skipped: no chat_id for employee %s (task %s)',
            assignee_id,
            getattr(task, 'task_id', None),
        )
        return
    message = _format_task_assigned_telegram_message(task, assigned_by_name)

    def _send():
        ok, err = send_telegram_message_verbose(message, chat_id)
        if ok:
            logging.info(
                'Task assign Telegram sent task=%s employee=%s chat=%s',
                getattr(task, 'task_id', None),
                assignee_id,
                chat_id,
            )
        else:
            logging.warning(
                'Task assign Telegram failed task=%s employee=%s: %s',
                getattr(task, 'task_id', None),
                assignee_id,
                err,
            )

    threading.Thread(target=_send, daemon=True).start()


# Primary operations approver for Telegram (default: Subhashree Sahoo)
TELEGRAM_APPROVER_EMPLOYEE_ID = (os.environ.get('TELEGRAM_APPROVER_EMPLOYEE_ID') or 'EMP0005').strip()


def _telegram_approver_chat_ids(db: Session) -> List[str]:
    """Chat IDs that receive approval requests (primary approver + optional admin env)."""
    chats: List[str] = []
    seen = set()
    primary = _telegram_chat_id_for_employee(db, TELEGRAM_APPROVER_EMPLOYEE_ID)
    if primary:
        chats.append(str(primary))
        seen.add(str(primary))
    for key in ('TELEGRAM_ADMIN_CHAT_ID', 'TELEGRAM_CHAT_ID'):
        extra = (os.environ.get(key) or '').strip()
        if extra and extra not in seen:
            chats.append(extra)
            seen.add(extra)
    return chats


def _telegram_approver_user(db: Session) -> Optional[UserModel]:
    """CRM user for the primary Telegram approver (used as approver_id/name)."""
    user = db.query(UserModel).filter(UserModel.employee_id == TELEGRAM_APPROVER_EMPLOYEE_ID).first()
    if user:
        return user
    emp = db.query(EmployeeModel).filter(EmployeeModel.employee_id == TELEGRAM_APPROVER_EMPLOYEE_ID).first()
    if not emp:
        return None
    return db.query(UserModel).filter(UserModel.employee_id == emp.employee_id).first()


def _is_telegram_approver_chat(db: Session, chat_id: str) -> bool:
    return str(chat_id) in set(_telegram_approver_chat_ids(db))


def _approval_callback_data(action: str, kind: str, record_id: str) -> str:
    """Compact callback_data: A|li|<uuid> or R|lv|<uuid> (Telegram max 64 bytes)."""
    return f'{action}|{kind}|{record_id}'[:64]


def _notify_approvers_telegram(db: Session, title: str, lines: List[str], kind: str, record_id: str) -> None:
    """Send an approval request with Approve/Reject buttons to the operations approver."""
    if not telegram_enabled():
        return
    chats = _telegram_approver_chat_ids(db)
    if not chats:
        logging.warning(
            'Approval Telegram skipped: no chat for approver %s (and no TELEGRAM_ADMIN_CHAT_ID)',
            TELEGRAM_APPROVER_EMPLOYEE_ID,
        )
        return
    text = '\n'.join([title, ''] + lines + ['', 'Tap a button below to approve or reject.'])
    markup = approve_reject_inline_keyboard(
        _approval_callback_data('A', kind, record_id),
        _approval_callback_data('R', kind, record_id),
    )

    def _send_all():
        for chat_id in chats:
            ok, err = send_telegram_message_verbose(text, chat_id, reply_markup=markup)
            if not ok:
                logging.warning('Approval Telegram failed chat=%s kind=%s: %s', chat_id, kind, err)

    threading.Thread(target=_send_all, daemon=True).start()


def _notify_late_punch_in_approval(db: Session, req: LatePunchInRequestModel) -> None:
    _notify_approvers_telegram(
        db,
        '⏰ Late punch-in request',
        [
            f'Employee: {req.employee_name} ({req.employee_id})',
            f'Date: {req.punch_in_date}',
            f'Time: {req.punch_in_time}',
            f'Minutes late: {req.minutes_late}',
            f'Reason: {(req.employee_reason or "-").strip() or "-"}',
        ],
        'li',
        req.id,
    )


def _notify_half_day_punch_in_approval(db: Session, req: HalfDayPunchInRequestModel) -> None:
    _notify_approvers_telegram(
        db,
        '🕐 Half-day punch-in request',
        [
            f'Employee: {req.employee_name} ({req.employee_id})',
            f'Date: {req.punch_in_date}',
            f'Time: {req.punch_in_time}',
            f'Minutes after 10:00: {req.minutes_after_threshold}',
            f'Reason: {(req.employee_reason or "-").strip() or "-"}',
        ],
        'hd',
        req.id,
    )


def _notify_late_punch_out_approval(db: Session, req: LatePunchOutRequestModel) -> None:
    _notify_approvers_telegram(
        db,
        '🌙 Late punch-out request',
        [
            f'Employee: {req.employee_name} ({req.employee_id})',
            f'Date: {req.punch_out_date}',
            f'Time: {req.punch_out_time}',
            f'Minutes late: {req.minutes_late}',
            f'Reason: {(req.employee_reason or "-").strip() or "-"}',
        ],
        'lo',
        req.id,
    )


def _notify_early_punch_out_approval(db: Session, req: EarlyPunchOutRequestModel) -> None:
    _notify_approvers_telegram(
        db,
        '🚪 Early punch-out request',
        [
            f'Employee: {req.employee_name} ({req.employee_id})',
            f'Date: {req.punch_out_date}',
            f'Time: {req.punch_out_time}',
            f'Minutes early: {req.minutes_early}',
            f'Reason: {(req.employee_reason or "-").strip() or "-"}',
        ],
        'eo',
        req.id,
    )


def _notify_tour_approval(db: Session, attendance: AttendanceModel) -> None:
    _notify_approvers_telegram(
        db,
        '✈️ Tour request',
        [
            f'Employee: {attendance.employee_name} ({attendance.employee_id})',
            f'Date: {attendance.date}',
            f'Punch in: {attendance.punch_in or "-"}',
            f'Punch out: {attendance.punch_out or "-"}',
            f'Place: {(attendance.tour_place or "-").strip() or "-"}',
            f'Reason: {(attendance.tour_reason or "-").strip() or "-"}',
        ],
        'tr',
        attendance.id,
    )


def _notify_leave_approval(db: Session, leave: LeaveModel) -> None:
    lines = [
        f'Employee: {leave.employee_name} ({leave.employee_id})',
        f'Type: {leave.leave_type}',
        f'From: {leave.start_date}',
        f'To: {leave.end_date}',
        f'Days: {leave.days}',
    ]
    if getattr(leave, 'half_day_session', None):
        lines.append(f'Session: {leave.half_day_session}')
    lines.append(f'Reason: {(leave.reason or "-").strip() or "-"}')
    _notify_approvers_telegram(db, '📝 Leave request', lines, 'lv', leave.id)


def _apply_telegram_approval(
    db: Session,
    kind: str,
    approve: bool,
    record_id: str,
    approver: UserModel,
) -> str:
    """Apply approve/reject from Telegram. Returns human message."""
    status_cap = 'Approved' if approve else 'Rejected'
    status_tour = 'approved' if approve else 'rejected'
    reason = 'Via Telegram'

    if kind == 'li':
        req = db.query(LatePunchInRequestModel).filter(LatePunchInRequestModel.id == record_id).first()
        if not req:
            return 'Late punch-in request not found'
        if req.status != 'Pending':
            return f'Already {req.status}'
        req.status = status_cap
        req.approver_id = approver.id
        req.approver_name = approver.name
        req.approval_reason = reason
        req.approved_at = datetime.now(timezone.utc)
        att = db.query(AttendanceModel).filter(AttendanceModel.id == req.attendance_id).first()
        if att:
            att.status = 'Present' if approve else 'Absent'
        db.commit()
        return f'Late punch-in {status_cap.lower()} for {req.employee_name}'

    if kind == 'hd':
        req = db.query(HalfDayPunchInRequestModel).filter(HalfDayPunchInRequestModel.id == record_id).first()
        if not req:
            return 'Half-day punch-in request not found'
        if req.status != 'Pending':
            return f'Already {req.status}'
        req.status = status_cap
        req.approver_id = approver.id
        req.approver_name = approver.name
        req.approval_reason = reason
        req.approved_at = datetime.now(timezone.utc)
        att = db.query(AttendanceModel).filter(AttendanceModel.id == req.attendance_id).first()
        if att:
            att.status = 'Half Day' if approve else 'Absent'
        db.commit()
        return f'Half-day punch-in {status_cap.lower()} for {req.employee_name}'

    if kind == 'lo':
        req = db.query(LatePunchOutRequestModel).filter(LatePunchOutRequestModel.id == record_id).first()
        if not req:
            return 'Late punch-out request not found'
        if req.status != 'Pending':
            return f'Already {req.status}'
        req.status = status_cap
        req.approver_id = approver.id
        req.approver_name = approver.name
        req.approval_reason = reason
        req.approved_at = datetime.now(timezone.utc)
        att = db.query(AttendanceModel).filter(AttendanceModel.id == req.attendance_id).first()
        if att:
            if approve:
                had_half = (
                    db.query(HalfDayPunchInRequestModel)
                    .filter(
                        HalfDayPunchInRequestModel.attendance_id == att.id,
                        HalfDayPunchInRequestModel.status == 'Approved',
                    )
                    .first()
                    is not None
                    or att.status == 'Half Day'
                )
                att.status = 'Half Day' if had_half else 'Present'
            else:
                att.status = 'Absent'
        db.commit()
        return f'Late punch-out {status_cap.lower()} for {req.employee_name}'

    if kind == 'eo':
        req = db.query(EarlyPunchOutRequestModel).filter(EarlyPunchOutRequestModel.id == record_id).first()
        if not req:
            return 'Early punch-out request not found'
        if req.status != 'Pending':
            return f'Already {req.status}'
        req.status = status_cap
        req.approver_id = approver.id
        req.approver_name = approver.name
        req.approval_reason = reason
        req.approved_at = datetime.now(timezone.utc)
        att = db.query(AttendanceModel).filter(AttendanceModel.id == req.attendance_id).first()
        if att:
            if approve:
                had_half = (
                    db.query(HalfDayPunchInRequestModel)
                    .filter(
                        HalfDayPunchInRequestModel.attendance_id == att.id,
                        HalfDayPunchInRequestModel.status == 'Approved',
                    )
                    .first()
                    is not None
                    or att.status == 'Half Day'
                )
                att.status = 'Half Day' if had_half else 'Present'
            else:
                att.status = 'Absent'
        db.commit()
        return f'Early punch-out {status_cap.lower()} for {req.employee_name}'

    if kind == 'tr':
        rec = db.query(AttendanceModel).filter(
            AttendanceModel.id == record_id,
            AttendanceModel.is_tour == 1,
        ).first()
        if not rec:
            return 'Tour request not found'
        if rec.tour_approval_status != 'pending':
            return f'Already {rec.tour_approval_status or "processed"}'
        rec.tour_approval_status = status_tour
        db.commit()
        return f'Tour {status_tour} for {rec.employee_name}'

    if kind == 'lv':
        leave = db.query(LeaveModel).filter(LeaveModel.id == record_id).first()
        if not leave:
            return 'Leave request not found'
        if (leave.status or '').lower() not in ('pending',):
            return f'Already {leave.status}'
        leave.status = status_cap
        leave.approver_id = approver.id
        leave.approver_name = approver.name
        db.commit()
        return f'Leave {status_cap.lower()} for {leave.employee_name}'

    return f'Unknown approval type: {kind}'


def _handle_telegram_callback_query(payload: dict, db: Session) -> None:
    cq = payload.get('callback_query') or {}
    data = (cq.get('data') or '').strip()
    cq_id = cq.get('id')
    from_user = cq.get('from') or {}
    message = cq.get('message') or {}
    chat = message.get('chat') or {}
    chat_id = str(chat.get('id') or '')
    message_id = message.get('message_id')
    original_text = message.get('text') or ''

    if not data or '|' not in data:
        answer_telegram_callback_query(cq_id, 'Invalid action', show_alert=True)
        return
    if not _is_telegram_approver_chat(db, chat_id):
        answer_telegram_callback_query(cq_id, 'You are not authorized to approve', show_alert=True)
        return

    parts = data.split('|', 2)
    if len(parts) != 3:
        answer_telegram_callback_query(cq_id, 'Invalid action', show_alert=True)
        return
    action, kind, record_id = parts[0], parts[1], parts[2]
    if action not in ('A', 'R') or not kind or not record_id:
        answer_telegram_callback_query(cq_id, 'Invalid action', show_alert=True)
        return

    approver = _telegram_approver_user(db)
    if not approver:
        # Fallback: resolve by telegram chat on users table
        approver = db.query(UserModel).filter(UserModel.telegram_chat_id == chat_id).first()
    if not approver:
        answer_telegram_callback_query(cq_id, 'Approver CRM user not found', show_alert=True)
        return

    try:
        result_msg = _apply_telegram_approval(db, kind, action == 'A', record_id, approver)
    except Exception as exc:
        logging.error('Telegram approval failed: %s', exc)
        answer_telegram_callback_query(cq_id, 'Failed to process', show_alert=True)
        return

    answer_telegram_callback_query(cq_id, result_msg)
    if message_id is not None:
        stamp = attendance_local_now().strftime('%d %b %Y %I:%M %p')
        edited = f'{original_text}\n\n———\n✅ {result_msg}\nBy: {approver.name}\nAt: {stamp}'
        edit_telegram_message_text(chat_id, int(message_id), edited)


TELEGRAM_OPENAPI_TAG = ['Telegram']


class TelegramConnectLinkResponse(BaseModel):
    url: str
    bot_username: str = 'Resoline_bot'
    instructions: str


class TelegramStatusResponse(BaseModel):
    enabled: bool
    linked: bool
    bot_username: str = 'Resoline_bot'
    chat_id_configured: bool = False
    chat_id: Optional[str] = None


class TelegramChatIdUpdate(BaseModel):
    chat_id: str

    @field_validator('chat_id')
    @classmethod
    def validate_chat_id(cls, value):
        cleaned = str(value).strip().lstrip('@')
        if not cleaned:
            raise ValueError('Chat ID is required')
        if not re.fullmatch(r'-?\d+', cleaned):
            raise ValueError('Chat ID must be numeric (e.g. 123456789) — not a @username. Get it from the bot or use "Connect to Telegram" instead.')
        return cleaned


def _link_telegram_chat_to_user(db: Session, user_id: str, chat_id: str) -> Optional[UserModel]:
    user = db.query(UserModel).filter(UserModel.id == user_id).first()
    if not user:
        return None
    user.telegram_chat_id = chat_id
    user.telegram_link_code = None
    user.telegram_link_expires = None
    if user.employee_id:
        employee = db.query(EmployeeModel).filter(EmployeeModel.employee_id == user.employee_id).first()
        if employee:
            employee.telegram_chat_id = chat_id
    db.commit()
    db.refresh(user)
    return user


def _sync_employee_telegram_to_user(db: Session, employee: EmployeeModel) -> None:
    user = db.query(UserModel).filter(UserModel.employee_id == employee.employee_id).first()
    if user:
        user.telegram_chat_id = employee.telegram_chat_id


def _telegram_chat_id_for_employee(db: Session, employee_id: str) -> Optional[str]:
    employee = db.query(EmployeeModel).filter(EmployeeModel.employee_id == employee_id).first()
    if employee and employee.telegram_chat_id:
        return employee.telegram_chat_id
    user = db.query(UserModel).filter(UserModel.employee_id == employee_id).first()
    if user and user.telegram_chat_id:
        return user.telegram_chat_id
    return None


# In-memory state for the Telegram-bot punch in/out conversation flow.
# Keyed by chat_id -> {action, employee_id, role, latitude, longitude, late_reason, tour_place, tour_reason, need}
TELEGRAM_PUNCH_PENDING: dict = {}


def _resolve_employee_and_role_for_chat(db: Session, chat_id: str):
    """Find the CRM employee + effective permission role linked to a Telegram chat id."""
    user = db.query(UserModel).filter(UserModel.telegram_chat_id == chat_id).first()
    employee = None
    role = 'Employee'
    if user:
        role = user.role or 'Employee'
        if user.employee_id:
            employee = db.query(EmployeeModel).filter(EmployeeModel.employee_id == user.employee_id).first()
    if not employee:
        employee = db.query(EmployeeModel).filter(EmployeeModel.telegram_chat_id == chat_id).first()
        if employee and not user:
            linked_user = db.query(UserModel).filter(UserModel.employee_id == employee.employee_id).first()
            if linked_user:
                role = linked_user.role or 'Employee'
    return employee, role


def _format_punch_telegram_message(result: dict, action: str) -> str:
    lines = [f"✅ {result.get('message', 'Done')}"]
    if action == 'punch_in':
        attendance = result.get('attendance')
        if attendance is not None:
            lines.append(f"🕒 Punch-in time: {getattr(attendance, 'punch_in', None)}")
    else:
        if result.get('session_work_hours') is not None:
            lines.append(f"⏱ This session: {result['session_work_hours']} hrs")
        if result.get('total_work_hours') is not None:
            lines.append(f"📊 Total today: {result['total_work_hours']} hrs")
    return '\n'.join(lines)


def _process_pending_telegram_punch(db: Session, chat_id: str) -> None:
    pending = TELEGRAM_PUNCH_PENDING.get(chat_id)
    if not pending:
        return
    try:
        result = _perform_attendance_punch(
            db,
            employee_id=pending['employee_id'],
            action=pending['action'],
            latitude=pending.get('latitude'),
            longitude=pending.get('longitude'),
            late_reason=pending.get('late_reason'),
            tour_place=pending.get('tour_place'),
            tour_reason=pending.get('tour_reason'),
            actor_role=pending.get('role', 'Employee'),
        )
    except HTTPException as exc:
        detail = str(exc.detail)
        lower = detail.lower()
        if 'reason is required' in lower:
            pending['need'] = 'reason'
            send_telegram_message(f'⚠️ {detail}\n\nPlease reply with your reason as a text message.', chat_id)
            return
        if 'tour place and reason are required' in lower:
            pending['need'] = 'tour'
            send_telegram_message(f'⚠️ {detail}\n\nPlease reply in the format: Place | Reason', chat_id)
            return
        TELEGRAM_PUNCH_PENDING.pop(chat_id, None)
        send_telegram_message(f'❌ {detail}', chat_id)
        return
    except Exception as exc:
        TELEGRAM_PUNCH_PENDING.pop(chat_id, None)
        logging.error('Telegram bot punch error: %s', exc)
        send_telegram_message('Something went wrong while recording your punch. Please try again or use the CRM app.', chat_id)
        return

    action = pending['action']
    TELEGRAM_PUNCH_PENDING.pop(chat_id, None)
    send_telegram_message(_format_punch_telegram_message(result, action), chat_id)


def _start_telegram_punch_flow(db: Session, chat_id: str, action: str) -> None:
    employee, role = _resolve_employee_and_role_for_chat(db, chat_id)
    if not employee:
        send_telegram_message(
            'Your Telegram is not linked to an employee record yet. Open CRM Settings → Connect to Telegram first.',
            chat_id,
        )
        return

    office = get_office_location(db)
    needs_location = office is not None and role not in ('Admin', 'HR', 'Accountant')
    TELEGRAM_PUNCH_PENDING[chat_id] = {
        'action': action,
        'employee_id': employee.employee_id,
        'role': role,
        'latitude': None,
        'longitude': None,
    }
    if needs_location:
        verb = 'punch in' if action == 'punch_in' else 'punch out'
        send_telegram_message(
            f'📍 Please share your current location to {verb}.\n\nTap the 📎 (attach) icon → Location → Send your current location.',
            chat_id,
        )
    else:
        _process_pending_telegram_punch(db, chat_id)


@api_router.get(
    '/telegram/status',
    response_model=TelegramStatusResponse,
    tags=TELEGRAM_OPENAPI_TAG,
    summary='Telegram link status',
)
def telegram_link_status(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    chat_id = None
    if current_user.employee_id:
        chat_id = _telegram_chat_id_for_employee(db, current_user.employee_id)
    if not chat_id:
        chat_id = getattr(current_user, 'telegram_chat_id', None)
    return TelegramStatusResponse(
        enabled=telegram_enabled(),
        linked=bool(chat_id),
        bot_username=telegram_bot_username(),
        chat_id_configured=bool(chat_id),
        chat_id=chat_id,
    )


@api_router.put(
    '/telegram/chat-id',
    response_model=TelegramStatusResponse,
    tags=TELEGRAM_OPENAPI_TAG,
    summary='Set my Telegram Chat ID (self-service)',
)
def telegram_set_chat_id(
    data: TelegramChatIdUpdate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Lets the logged-in user manually set their own Telegram Chat ID, without needing an admin."""
    current_user.telegram_chat_id = data.chat_id
    current_user.telegram_link_code = None
    current_user.telegram_link_expires = None
    if current_user.employee_id:
        employee = db.query(EmployeeModel).filter(EmployeeModel.employee_id == current_user.employee_id).first()
        if employee:
            employee.telegram_chat_id = data.chat_id
    db.commit()

    chat_id = (
        _telegram_chat_id_for_employee(db, current_user.employee_id)
        if current_user.employee_id
        else current_user.telegram_chat_id
    )
    return TelegramStatusResponse(
        enabled=telegram_enabled(),
        linked=bool(chat_id),
        bot_username=telegram_bot_username(),
        chat_id_configured=bool(chat_id),
        chat_id=chat_id,
    )


@api_router.post(
    '/telegram/test-notification',
    tags=TELEGRAM_OPENAPI_TAG,
    summary='Send test Telegram message',
)
def telegram_test_notification(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Send a test message to the current user's Telegram chat id."""
    if not telegram_enabled():
        raise HTTPException(
            status_code=503,
            detail='Telegram is not configured on the server (TELEGRAM_BOT_TOKEN missing).',
        )
    chat_id = None
    if current_user.employee_id:
        chat_id = _telegram_chat_id_for_employee(db, current_user.employee_id)
    if not chat_id:
        chat_id = getattr(current_user, 'telegram_chat_id', None)
    if not chat_id:
        raise HTTPException(
            status_code=400,
            detail='No Telegram Chat ID on your profile. Open Settings and tap Connect to Telegram.',
        )
    message = (
        'Resoline CRM — test notification\n\n'
        f'Hi {current_user.name}, your Telegram notifications are working correctly.'
    )
    ok, error = send_telegram_message_verbose(message, chat_id)
    if not ok:
        raise HTTPException(
            status_code=502,
            detail=(
                f'Telegram rejected the message (chat_id={chat_id}): {error}. '
                'Common causes: you have not tapped Start on @Resoline_bot yet, '
                'or the Chat ID is wrong.'
            ),
        )
    return {'message': 'Test notification sent successfully', 'chat_id': chat_id}


@api_router.post(
    '/telegram/notify-leave/{leave_id}',
    tags=TELEGRAM_OPENAPI_TAG,
    summary='Send leave applied notification to Telegram',
)
def telegram_notify_leave(
    leave_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Manually send (or re-send) the leave-applied Telegram message for a leave request."""
    leave = db.query(LeaveModel).filter(LeaveModel.id == leave_id).first()
    if not leave:
        raise HTTPException(status_code=404, detail='Leave not found')
    if current_user.role not in ('Admin', 'HR', 'Manager'):
        if str(current_user.employee_id or '') != str(leave.employee_id):
            raise HTTPException(status_code=403, detail='Not authorized')

    result = _send_leave_telegram(db, leave)
    if not result.get('sent'):
        raise HTTPException(status_code=400, detail=result.get('reason') or 'Failed to send Telegram notification')
    return {
        'message': 'Leave notification sent to Telegram',
        'chat_id': result.get('chat_id'),
        'leave_id': leave_id,
    }


@api_router.get(
    '/telegram/connect-link',
    response_model=TelegramConnectLinkResponse,
    tags=TELEGRAM_OPENAPI_TAG,
    summary='Get Telegram deep link',
)
def telegram_connect_link(current_user: UserModel = Depends(get_current_user)):
    """Deep link: opens @Resoline_bot with signed user id; /start payload links telegram_chat_id."""
    if not telegram_enabled():
        raise HTTPException(status_code=503, detail='Telegram notifications are not configured')
    bot = telegram_bot_username()
    url = build_telegram_connect_url(current_user.id, JWT_SECRET)
    return TelegramConnectLinkResponse(
        url=url,
        bot_username=bot,
        instructions='Telegram will open. Tap Start to link this CRM account to your Telegram.',
    )


@api_router.post(
    '/telegram/webhook',
    tags=TELEGRAM_OPENAPI_TAG,
    summary='Telegram bot webhook (Telegram servers)',
)
async def telegram_webhook(request: Request, db: Session = Depends(get_db)):
    webhook_secret = os.environ.get('TELEGRAM_WEBHOOK_SECRET', '').strip()
    if webhook_secret:
        incoming = request.headers.get('X-Telegram-Bot-Api-Secret-Token', '')
        if incoming != webhook_secret:
            raise HTTPException(status_code=403, detail='Invalid webhook secret')

    try:
        payload = await request.json()
    except Exception:
        return {'ok': True}

    process_telegram_update(payload, db)
    return {'ok': True}


def process_telegram_update(payload: dict, db: Session) -> None:
    """Handle one Telegram update (webhook or long-polling)."""
    if payload.get('callback_query'):
        _handle_telegram_callback_query(payload, db)
        return

    message = payload.get('message') or payload.get('edited_message')
    if not message or 'chat' not in message:
        return

    chat_id = str(message['chat']['id'])
    text = (message.get('text') or '').strip()
    location = message.get('location')

    # User shared their location in response to a pending /punchin or /punchout request.
    if location and chat_id in TELEGRAM_PUNCH_PENDING:
        pending = TELEGRAM_PUNCH_PENDING[chat_id]
        pending['latitude'] = location.get('latitude')
        pending['longitude'] = location.get('longitude')
        _process_pending_telegram_punch(db, chat_id)
        return

    # Normalize bot commands: "/punchin@Resoline_bot" → "/punchin"
    cmd = text.split()[0] if text else ''
    if cmd.startswith('/'):
        cmd = cmd.split('@', 1)[0]
    normalized = cmd.lower().replace(' ', '')

    if normalized in ('/punchin', 'punchin'):
        _start_telegram_punch_flow(db, chat_id, 'punch_in')
        return

    if normalized in ('/punchout', 'punchout'):
        _start_telegram_punch_flow(db, chat_id, 'punch_out')
        return

    # Free-text reply while we're waiting for a late/tour reason to complete a punch.
    if chat_id in TELEGRAM_PUNCH_PENDING and TELEGRAM_PUNCH_PENDING[chat_id].get('need') and text and not text.startswith('/'):
        pending = TELEGRAM_PUNCH_PENDING[chat_id]
        need = pending.pop('need')
        if need == 'reason':
            pending['late_reason'] = text.strip()
        elif need == 'tour':
            parts = [p.strip() for p in text.split('|') if p.strip()]
            pending['tour_place'] = parts[0] if parts else text.strip()
            pending['tour_reason'] = parts[1] if len(parts) > 1 else (parts[0] if parts else text.strip())
        _process_pending_telegram_punch(db, chat_id)
        return

    full_normalized = text.lower().replace(' ', '')
    if full_normalized in ('/help', 'help', '/commands') or normalized in ('/help', 'help', '/commands'):
        send_telegram_message(
            'Available commands:\n'
            '/punchin — Punch in for the day\n'
            '/punchout — Punch out for the day\n'
            '/start — Link your CRM account',
            chat_id,
        )
        return

    if text.startswith('/start'):
        parts = text.split(maxsplit=1)
        if len(parts) == 2:
            start_payload = parts[1].strip()
            user_id = parse_user_id_from_start_payload(start_payload, JWT_SECRET)
            if not user_id:
                send_telegram_message(
                    'Invalid or expired connect link. Open CRM Settings and tap "Connect to Telegram" again.',
                    chat_id,
                )
            else:
                user = _link_telegram_chat_to_user(db, user_id, chat_id)
                if not user:
                    send_telegram_message('CRM user not found. Please contact your administrator.', chat_id)
                else:
                    send_telegram_message(
                        f'Your Telegram is linked to Resoline CRM.\nHi {user.name}, you will receive login and leave notifications here.\n\n'
                        'You can also punch in/out right from here:\n/punchin — Punch in\n/punchout — Punch out',
                        chat_id,
                    )
        else:
            send_telegram_message(
                'Welcome to Resoline CRM notifications.\n\n'
                'To link your account, open Settings in the web app and tap "Connect to Telegram".',
                chat_id,
            )
    elif text.upper().startswith('/LINK'):
        parts = text.split(maxsplit=1)
        if len(parts) < 2:
            send_telegram_message('Usage: /link YOUR_CODE', chat_id)
        else:
            code = parts[1].strip().upper()
            user = db.query(UserModel).filter(UserModel.telegram_link_code == code).first()
            if not user or not user.telegram_link_expires or user.telegram_link_expires < datetime.now():
                send_telegram_message(
                    'Invalid or expired link code. Use Settings → Connect to Telegram instead.',
                    chat_id,
                )
            else:
                linked = _link_telegram_chat_to_user(db, user.id, chat_id)
                if linked:
                    send_telegram_message(
                        f'Your Telegram is linked to Resoline CRM.\nHi {linked.name}, you will receive login and leave notifications here.\n\n'
                        'You can also punch in/out right from here:\n/punchin — Punch in\n/punchout — Punch out',
                        chat_id,
                    )


_telegram_poller_stop = threading.Event()
_telegram_poller_thread = None


def _telegram_poller_loop():
    """Outbound long-poll — works when Telegram cannot open an inbound webhook to the API host."""
    offset = None
    logging.info('Telegram long-polling started (TELEGRAM_MODE=polling)')
    while not _telegram_poller_stop.is_set():
        try:
            updates = get_telegram_updates(offset=offset, timeout=25)
            if not updates:
                continue
            db = SessionLocal()
            try:
                for update in updates:
                    update_id = update.get('update_id')
                    if update_id is not None:
                        offset = int(update_id) + 1
                    try:
                        process_telegram_update(update, db)
                    except Exception as exc:
                        logging.error('Telegram update handling failed: %s', exc)
                        try:
                            db.rollback()
                        except Exception:
                            pass
            finally:
                db.close()
        except Exception as exc:
            logging.error('Telegram poller loop error: %s', exc)
            time.sleep(3)


def _start_telegram_poller():
    global _telegram_poller_thread
    if not telegram_enabled():
        return
    if telegram_mode() != 'polling':
        logging.info('Telegram mode=%s (webhook). Set TELEGRAM_MODE=polling if Telegram cannot reach this host.', telegram_mode())
        return
    try:
        delete_telegram_webhook(drop_pending_updates=False)
        logging.info('Telegram webhook deleted; using long-polling')
    except Exception as exc:
        logging.warning('Could not delete Telegram webhook before polling: %s', exc)
    if _telegram_poller_thread and _telegram_poller_thread.is_alive():
        return
    _telegram_poller_stop.clear()
    _telegram_poller_thread = threading.Thread(target=_telegram_poller_loop, name='telegram-poller', daemon=True)
    _telegram_poller_thread.start()


def _stop_telegram_poller():
    _telegram_poller_stop.set()



@api_router.post(
    '/telegram/set-webhook',
    tags=TELEGRAM_OPENAPI_TAG,
    summary='Register Telegram webhook (Admin)',
)
def telegram_register_webhook(current_user: UserModel = Depends(get_current_user)):
    if current_user.role != 'Admin':
        raise HTTPException(status_code=403, detail='Admin only')
    try:
        return set_telegram_webhook()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logging.error('Telegram setWebhook failed: %s', exc)
        raise HTTPException(status_code=502, detail='Failed to register Telegram webhook')


@api_router.post('/auth/forgot-password')
def forgot_password(payload: ForgotPasswordRequest, db: Session = Depends(get_db)):
    email = str(payload.email or '').strip().lower()
    if not email:
        raise HTTPException(status_code=400, detail='Email is required')
    if not _password_reset_rate_ok(email):
        raise HTTPException(status_code=429, detail='Too many reset requests. Try again in a few minutes.')
    if not telegram_enabled():
        raise HTTPException(status_code=503, detail='Telegram is not configured on the server')

    user = db.query(UserModel).filter(func.lower(UserModel.email) == email).first()
    if not user:
        raise HTTPException(status_code=404, detail='No account found for this email')
    chat_id = _telegram_chat_id_for_user(db, user)
    if not chat_id:
        raise HTTPException(
            status_code=400,
            detail='Telegram is not connected for this account. Connect Telegram in Settings, or ask Admin to reset your password.',
        )

    code = f'{secrets.randbelow(1000000):06d}'
    user.password_reset_code_hash = _hash_password_reset_code(user.id, code)
    user.password_reset_expires = datetime.now(timezone.utc) + timedelta(minutes=10)
    db.commit()

    message = (
        f'Resoline CRM password reset\n\n'
        f'Hi {user.name or "there"},\n'
        f'Your verification code is: {code}\n\n'
        f'This code expires in 10 minutes. If you did not request a reset, ignore this message.'
    )
    ok, error = send_telegram_message_verbose(message, chat_id)
    if not ok:
        user.password_reset_code_hash = None
        user.password_reset_expires = None
        db.commit()
        raise HTTPException(status_code=502, detail=f'Could not send the code on Telegram. {error or ""}'.strip())
    return {'message': 'A verification code was sent to your Telegram.'}


@api_router.post('/auth/reset-password')
def reset_password_with_telegram_code(payload: ResetPasswordRequest, db: Session = Depends(get_db)):
    email = str(payload.email or '').strip().lower()
    code = re.sub(r'\s+', '', str(payload.code or '').strip())
    new_password = (payload.new_password or '').strip()
    if not email or not code or not new_password:
        raise HTTPException(status_code=400, detail='Email, verification code, and new password are required')
    if len(new_password) < 6:
        raise HTTPException(status_code=400, detail='Password must be at least 6 characters')

    user = db.query(UserModel).filter(func.lower(UserModel.email) == email).first()
    if not user or not user.password_reset_code_hash or not user.password_reset_expires:
        raise HTTPException(status_code=400, detail='Invalid or expired verification code')

    expires = user.password_reset_expires
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) > expires:
        user.password_reset_code_hash = None
        user.password_reset_expires = None
        db.commit()
        raise HTTPException(status_code=400, detail='Verification code expired. Request a new one.')

    expected = _hash_password_reset_code(user.id, code)
    if not hmac.compare_digest(expected, user.password_reset_code_hash):
        raise HTTPException(status_code=400, detail='Invalid verification code')

    user.password = hash_password(new_password)
    user.password_reset_code_hash = None
    user.password_reset_expires = None
    db.commit()
    return {'message': 'Password updated. You can log in with your new password.'}


@api_router.post('/auth/login')
def login(credentials: UserLogin, db: Session = Depends(get_db)):
    email = str(credentials.email).strip().lower()
    password = credentials.password
    user = db.query(UserModel).filter(UserModel.email == email).first()
    if not user or not verify_password(password, user.password):
        raise HTTPException(status_code=401, detail='Invalid credentials')

    # Block login for users linked to an inactive employee profile.
    if user.employee_id:
        employee = db.query(EmployeeModel).filter(
            EmployeeModel.employee_id == user.employee_id
        ).first()
        if employee and employee.status == 'Inactive':
            raise HTTPException(status_code=403, detail='Your employee account is inactive. Please contact HR/Admin.')
    
    token = create_access_token(user.id, user.email, user.role)
    
    # Prepare complete user details
    user_data = {
        'id': user.id,
        'email': user.email,
        'name': user.name,
        'role': user.role,
        'is_admin': is_admin_user(user),
        'employee_id': user.employee_id,
        'created_at': user.created_at
    }

    # If user is an employee, fetch additional employee details
    if user.role == 'Employee' and user.employee_id:
        employee = db.query(EmployeeModel).filter(
            EmployeeModel.employee_id == user.employee_id
        ).first()
        
        if employee:
            user_data.update({
                'phone': employee.phone,
                'department': employee.department,
                'job_role': employee.job_role,
                'joining_date': employee.joining_date,
                'salary': employee.salary,
                'status': employee.status,
                'profile_photo': employee.profile_photo,
                'address': employee.address,
                'emergency_contact': employee.emergency_contact
            })
    
    user_data['permissions'] = get_permissions_for_role(db, user.role)

    login_time = attendance_local_now().strftime('%d %b %Y, %I:%M %p')
    user_telegram = (
        _telegram_chat_id_for_employee(db, user.employee_id)
        if user.employee_id
        else getattr(user, 'telegram_chat_id', None)
    )
    _telegram_notify_async(
        '\n'.join([
            'Login successful',
            '',
            f'Name: {user.name}',
            f'Email: {user.email}',
            f'Role: {user.role}',
            f'Time: {login_time}',
        ]),
        user_telegram,
    )

    return {'token': token, 'user': user_data}

@api_router.get('/auth/me', response_model=UserDetails)
def get_me(current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    # Base user details
    user_data = {
        'id': current_user.id,
        'email': current_user.email,
        'name': current_user.name,
        'role': current_user.role,
        'is_admin': is_admin_user(current_user),
        'employee_id': current_user.employee_id,
        'created_at': current_user.created_at
    }

    # If user is an employee, fetch additional employee details
    if current_user.role == 'Employee' and current_user.employee_id:
        employee = db.query(EmployeeModel).filter(
            EmployeeModel.employee_id == current_user.employee_id
        ).first()
        
        if employee:
            user_data.update({
                'phone': employee.phone,
                'department': employee.department,
                'job_role': employee.job_role,
                'joining_date': employee.joining_date,
                'salary': employee.salary,
                'status': employee.status,
                'profile_photo': employee.profile_photo,
                'address': employee.address,
                'emergency_contact': employee.emergency_contact
            })
    
    user_data['permissions'] = get_permissions_for_role(db, current_user.role)
    return user_data

# ============= EMPLOYEE ROUTES =============

@api_router.post('/employees', response_model=Employee)
def create_employee(emp_data: EmployeeCreate, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    if not user_has_role(current_user, 'Admin', 'HR'):
        raise HTTPException(status_code=403, detail='Not authorized')
    
    max_emp_num = db.query(
        func.max(cast(func.substr(EmployeeModel.employee_id, 4), Integer))
    ).scalar()
    next_emp_num = (max_emp_num or 0) + 1
    emp_id = f'EMP{str(next_emp_num).zfill(4)}'
    
    new_employee = EmployeeModel(
        employee_id=emp_id,
        name=emp_data.name,
        email=emp_data.email,
        phone=emp_data.phone,
        department=emp_data.department,
        job_role=emp_data.job_role,
        joining_date=emp_data.joining_date,
        salary=emp_data.salary,
        status=emp_data.status,
        address=emp_data.address,
        emergency_contact=emp_data.emergency_contact,
        telegram_chat_id=emp_data.telegram_chat_id,
    )
    db.add(new_employee)
    try:
        db.commit()
        db.refresh(new_employee)
        _sync_employee_telegram_to_user(db, new_employee)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail='Employee email or ID already exists')

    return new_employee

@api_router.get('/employees', response_model=List[Employee])
def get_employees(current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    employees = db.query(EmployeeModel).all()
    return employees

@api_router.get('/employees/{employee_id}', response_model=Employee)
def get_employee(employee_id: str, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    employee = db.query(EmployeeModel).filter(EmployeeModel.id == employee_id).first()
    if not employee:
        raise HTTPException(status_code=404, detail='Employee not found')
    return employee

@api_router.put('/employees/{employee_id}', response_model=Employee)
def update_employee(employee_id: str, emp_data: EmployeeCreate, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    if not user_has_role(current_user, 'Admin', 'HR'):
        raise HTTPException(status_code=403, detail='Not authorized')
    
    employee = db.query(EmployeeModel).filter(EmployeeModel.id == employee_id).first()
    if not employee:
        raise HTTPException(status_code=404, detail='Employee not found')
    
    for key, value in emp_data.model_dump().items():
        setattr(employee, key, value)
    _sync_employee_telegram_to_user(db, employee)
    db.commit()
    db.refresh(employee)
    
    return employee

@api_router.delete('/employees/{employee_id}')
def delete_employee(employee_id: str, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    if not user_has_role(current_user, 'Admin', 'HR'):
        raise HTTPException(status_code=403, detail='Not authorized')
    
    employee = db.query(EmployeeModel).filter(EmployeeModel.id == employee_id).first()
    if not employee:
        raise HTTPException(status_code=404, detail='Employee not found')
    
    db.delete(employee)
    db.commit()
    
    return {'message': 'Employee deleted successfully'}

@api_router.post('/employees/profile/photo-upload')
def upload_profile_photo(
    file: UploadFile = File(...),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Upload profile photo for current employee"""
    try:
        # Find employee by email
        employee = db.query(EmployeeModel).filter(EmployeeModel.email == current_user.email).first()
        if not employee:
            raise HTTPException(status_code=404, detail='Employee record not found')
        
        # Read file content
        file_content = file.file.read()
        filename = f"profile_{uuid.uuid4()}{Path(file.filename).suffix}"
        
        # Upload to S3 (required, no local fallback)
        photo_path = upload_to_s3(file_content, filename, folder='profile_photos')
        
        if not photo_path:
            raise HTTPException(
                status_code=503,
                detail='File upload service is temporarily unavailable. Please try again in a few moments.'
            )
        
        # Update employee profile_photo path
        employee.profile_photo = photo_path
        db.commit()
        db.refresh(employee)
        
        return {'photo_path': photo_path, 'message': 'Profile photo uploaded successfully'}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@api_router.put('/employees/profile/update')
def update_employee_profile(
    data: EmployeeUpdateProfile,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Update employee profile (phone and profile photo) - self-service"""
    employee = db.query(EmployeeModel).filter(EmployeeModel.email == current_user.email).first()
    if not employee:
        raise HTTPException(status_code=404, detail='Employee record not found')
    
    if data.phone:
        employee.phone = data.phone
    if data.profile_photo:
        employee.profile_photo = data.profile_photo
    
    db.commit()
    db.refresh(employee)
    
    return employee

# ============= OFFICE LOCATION & DISTANCE =============
OFFICE_RADIUS_METRES = 50

def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distance in metres between two (lat, lon) points."""
    import math
    R = 6371000  # Earth radius in metres
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c

def get_office_location(db: Session):
    """Return (lat, lng) from settings or env. None if not configured."""
    row_lat = db.query(SettingsModel).filter(SettingsModel.config_key == 'office_lat').first()
    row_lng = db.query(SettingsModel).filter(SettingsModel.config_key == 'office_lng').first()
    if row_lat and row_lng:
        try:
            return float(row_lat.value), float(row_lng.value)
        except (TypeError, ValueError):
            pass
    lat_env = os.environ.get('OFFICE_LAT')
    lng_env = os.environ.get('OFFICE_LNG')
    if lat_env is not None and lng_env is not None:
        try:
            return float(lat_env), float(lng_env)
        except ValueError:
            pass
    return None

def is_within_office(db: Session, lat: float, lng: float) -> bool:
    office = get_office_location(db)
    if office is None:
        return True  # No office set: allow without location check (e.g. admin override)
    dist = _haversine_m(office[0], office[1], lat, lng)
    return dist <= OFFICE_RADIUS_METRES


def _coord_pair_outside_office(office, lat, lng) -> bool:
    if office is None or lat is None or lng is None:
        return False
    try:
        lat_f = float(lat)
        lng_f = float(lng)
    except (TypeError, ValueError):
        return False
    return _haversine_m(office[0], office[1], lat_f, lng_f) > OFFICE_RADIUS_METRES


def backfill_outside_office_tours(db: Session) -> dict:
    """Mark historical punches outside the office as pending tour requests (blank reason)."""
    office = get_office_location(db)
    if office is None:
        raise HTTPException(status_code=400, detail='Office location is not set')

    already_in_queue = {'pending', 'approved', 'rejected'}
    updated = []
    records = db.query(AttendanceModel).filter(
        (AttendanceModel.punch_in_lat.isnot(None))
        | (AttendanceModel.punch_out_lat.isnot(None))
    ).all()
    session_parents = {
        row[0]
        for row in db.query(AttendanceSessionModel.attendance_id)
        .filter(
            (AttendanceSessionModel.punch_in_lat.isnot(None))
            | (AttendanceSessionModel.punch_out_lat.isnot(None))
        )
        .distinct()
        .all()
        if row[0]
    }
    extra_ids = session_parents - {r.id for r in records}
    if extra_ids:
        records.extend(
            db.query(AttendanceModel).filter(AttendanceModel.id.in_(list(extra_ids))).all()
        )

    for rec in records:
        current_status = (rec.tour_approval_status or '').strip().lower()
        if rec.is_tour == 1 and current_status in already_in_queue:
            continue
        outside = (
            _coord_pair_outside_office(office, rec.punch_in_lat, rec.punch_in_lng)
            or _coord_pair_outside_office(office, rec.punch_out_lat, rec.punch_out_lng)
        )
        sessions = db.query(AttendanceSessionModel).filter(
            AttendanceSessionModel.attendance_id == rec.id
        ).all()
        if not outside:
            for ses in sessions:
                if (
                    _coord_pair_outside_office(office, ses.punch_in_lat, ses.punch_in_lng)
                    or _coord_pair_outside_office(office, ses.punch_out_lat, ses.punch_out_lng)
                ):
                    outside = True
                    break
        if not outside:
            continue
        rec.is_tour = 1
        rec.tour_approval_status = 'pending'
        rec.tour_reason = None
        for ses in sessions:
            ses.is_tour = 1
            ses.tour_approval_status = 'pending'
        updated.append({
            'id': rec.id,
            'employee_id': rec.employee_id,
            'employee_name': rec.employee_name,
            'date': rec.date,
            'punch_in': rec.punch_in,
        })
    db.commit()
    return {
        'office': {'latitude': office[0], 'longitude': office[1], 'radius_metres': OFFICE_RADIUS_METRES},
        'updated_count': len(updated),
        'updated': updated,
    }


def migrate_backfill_outside_office_tours():
    """One-time: after office GPS is set, convert historical outside punches to pending tours."""
    db = SessionLocal()
    try:
        flag = db.query(SettingsModel).filter(
            SettingsModel.config_key == 'outside_office_tours_backfilled'
        ).first()
        if flag and str(flag.value or '').strip() == '1':
            return
        office = get_office_location(db)
        if office is None:
            print('Outside-office tour backfill skipped: office location not set')
            return
        result = backfill_outside_office_tours(db)
        if flag:
            flag.value = '1'
        else:
            db.add(SettingsModel(config_key='outside_office_tours_backfilled', value='1'))
        db.commit()
        print(
            f'Outside-office tour backfill updated {result.get("updated_count", 0)} attendance record(s)'
        )
    finally:
        db.close()


_safe_migrate(migrate_backfill_outside_office_tours)

# ============= CUSTOMERS =============

def _clean_customer_attachments(items) -> List[dict]:
    cleaned = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        url = item.get('url')
        if not url:
            continue
        cleaned.append({
            'id': str(item.get('id') or uuid.uuid4()),
            'file_name': str(item.get('file_name') or 'document.pdf'),
            'url': str(url),
        })
    return cleaned


def _customer_attachments_from_db(customer: CustomerModel) -> List[dict]:
    raw = getattr(customer, 'attachments_json', None)
    if raw is None or raw == '':
        return []
    if isinstance(raw, list):
        return _clean_customer_attachments(raw)
    if isinstance(raw, dict):
        return _clean_customer_attachments([raw])
    if isinstance(raw, (bytes, bytearray)):
        try:
            raw = raw.decode('utf-8')
        except Exception:
            return []
    if not isinstance(raw, str):
        return []
    try:
        data = json.loads(raw)
        return _clean_customer_attachments(data if isinstance(data, list) else [])
    except Exception:
        return []


def _customer_delete_attachment_files(items: List[dict]) -> None:
    for item in items:
        url = (item or {}).get('url') or ''
        if url.startswith('/uploads/'):
            rel = url.replace('/uploads/', '', 1)
            fp = UPLOAD_DIR / rel
            try:
                if fp.is_file():
                    fp.unlink()
            except Exception as ex:
                logging.warning('Could not delete local customer attachment %s: %s', fp, ex)
        elif url and USE_S3:
            try:
                delete_from_s3(url)
            except Exception:
                pass


def _normalize_ledger_name(value: Optional[str]) -> str:
    return re.sub(r'\s+', ' ', (value or '').strip())


def _ledger_name_key(value: Optional[str]) -> str:
    return _normalize_ledger_name(value).casefold()


def _normalize_gst(value: Optional[str]) -> Optional[str]:
    cleaned = re.sub(r'[^A-Za-z0-9]', '', (value or '')).upper()
    return cleaned or None


def _ledger_kind(entity_type: int) -> str:
    return 'vendor' if int(entity_type or 0) == 1 else 'customer'


def _assert_unique_ledger(
    db: Session,
    entity_type: int,
    company_name: Optional[str],
    gst_number: Optional[str],
    exclude_id: Optional[str] = None,
) -> None:
    """Reject the same company name or GST inside one ledger section.

    Customers are compared only with customers, and vendors only with vendors.
    Matching ignores letter case and extra spaces.
    """
    from sqlalchemy import or_

    kind = _ledger_kind(entity_type)
    name_key = _ledger_name_key(company_name)
    if not name_key:
        raise HTTPException(status_code=400, detail='Company name is required')
    gst_key = _normalize_gst(gst_number)
    query = db.query(
        CustomerModel.id,
        CustomerModel.customer_id,
        CustomerModel.company_name,
        CustomerModel.gst_number,
    )
    if int(entity_type or 0) == 1:
        query = query.filter(CustomerModel.entity_type == 1)
    else:
        query = query.filter(or_(CustomerModel.entity_type == 0, CustomerModel.entity_type.is_(None)))
    for row in query.all():
        if exclude_id and row.id == exclude_id:
            continue
        if _ledger_name_key(row.company_name) == name_key:
            existing_name = _normalize_ledger_name(row.company_name)
            raise HTTPException(
                status_code=409,
                detail=f'A {kind} named "{existing_name}" already exists ({row.customer_id}).',
            )
        existing_gst = _normalize_gst(row.gst_number)
        if gst_key and existing_gst == gst_key:
            raise HTTPException(
                status_code=409,
                detail=f'GST number {gst_key} is already used by {kind} {row.customer_id} ({row.company_name}).',
            )


def _next_ledger_id(db: Session, entity_type: int) -> str:
    """Generate the next CUST##### or VEND##### id.

    The number is taken from every existing id with that prefix, so a row stored
    under the wrong ledger type cannot reuse an id that is already taken.
    """
    prefix = 'VEND' if entity_type == 1 else 'CUST'
    rows = db.query(CustomerModel.customer_id).filter(
        CustomerModel.customer_id.like(f'{prefix}%')
    ).all()
    max_num = 0
    for (customer_id,) in rows:
        suffix = (customer_id or '')[len(prefix):]
        digits = ''.join(ch for ch in suffix if ch.isdigit())
        if digits:
            max_num = max(max_num, int(digits))
    return f'{prefix}{str(max_num + 1).zfill(5)}'


def _sync_customer_summary_from_related(customer: CustomerModel, db: Session) -> None:
    """Copy phone/email/city from primary (or first) contact/address onto the customer row for list views."""
    contacts = db.query(CustomerContactModel).filter(CustomerContactModel.customer_id == customer.id).all()
    addresses = db.query(CustomerAddressModel).filter(CustomerAddressModel.customer_id == customer.id).all()
    primary_contact = next((c for c in contacts if c.is_primary), contacts[0] if contacts else None)
    primary_address = next((a for a in addresses if a.is_primary), addresses[0] if addresses else None)
    if primary_contact:
        if primary_contact.phone:
            customer.phone = primary_contact.phone
        if primary_contact.email:
            customer.email = primary_contact.email
        if primary_contact.contact_person_name and not (customer.contact_person_name or '').strip():
            customer.contact_person_name = primary_contact.contact_person_name
    if primary_address:
        if primary_address.address_line:
            customer.address_line = primary_address.address_line
        if primary_address.city:
            customer.city = primary_address.city
        if primary_address.state:
            customer.state = primary_address.state
        if primary_address.pincode:
            customer.pincode = primary_address.pincode
        if primary_address.country:
            customer.country = primary_address.country


@api_router.post('/customers', response_model=Customer)
def create_customer(cust_data: CustomerCreateUpdate, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    _require_customers_manage(current_user, db)
    entity_type = 1 if int(getattr(cust_data, 'entity_type', 0) or 0) == 1 else 0
    company_name = _normalize_ledger_name(cust_data.company_name)
    gst_number = _normalize_gst(cust_data.gst_number)
    _assert_unique_ledger(db, entity_type, company_name, gst_number)
    cust_id = _next_ledger_id(db, entity_type)
    
    new_customer = CustomerModel(
        customer_id=cust_id,
        company_name=company_name,
        gst_number=gst_number,
        contact_person_name=cust_data.contact_person_name,
        phone=cust_data.phone,
        email=cust_data.email,
        address_line=cust_data.address_line,
        city=cust_data.city,
        state=cust_data.state,
        pincode=cust_data.pincode,
        country=cust_data.country,
        status=cust_data.status,
        entity_type=entity_type,
    )
    db.add(new_customer)
    try:
        db.commit()
        db.refresh(new_customer)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail='Customer already exists')
    
    # Add contacts
    if cust_data.contacts:
        for contact in cust_data.contacts:
            new_contact = CustomerContactModel(
                customer_id=new_customer.id,
                contact_person_name=contact.contact_person_name,
                designation=contact.designation,
                phone=contact.phone,
                email=contact.email,
                is_primary=contact.is_primary
            )
            db.add(new_contact)
    
    # Add addresses
    if cust_data.addresses:
        for address in cust_data.addresses:
            new_address = CustomerAddressModel(
                customer_id=new_customer.id,
                address_line=address.address_line,
                city=address.city,
                state=address.state,
                pincode=address.pincode,
                country=address.country,
                is_primary=address.is_primary
            )
            db.add(new_address)
    
    _sync_customer_summary_from_related(new_customer, db)
    db.commit()
    db.refresh(new_customer)
    
    # Load relationships for response
    new_customer.contacts = db.query(CustomerContactModel).filter(CustomerContactModel.customer_id == new_customer.id).all()
    new_customer.addresses = db.query(CustomerAddressModel).filter(CustomerAddressModel.customer_id == new_customer.id).all()
    new_customer.attachments = _customer_attachments_from_db(new_customer)
    
    return new_customer

@api_router.get('/customers', response_model=List[Customer])
def get_customers(
    entity_type: int = Query(0, ge=0, le=1, description='0=customer, 1=vendor'),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from sqlalchemy import or_

    q = db.query(CustomerModel).filter(or_(
        func.lower(CustomerModel.status) == 'active',
        CustomerModel.status.is_(None),
        CustomerModel.status == '',
    ))
    if entity_type == 1:
        q = q.filter(CustomerModel.entity_type == 1)
    else:
        # Older rows were saved before entity_type existed. They are customers.
        q = q.filter(or_(CustomerModel.entity_type == 0, CustomerModel.entity_type.is_(None)))
    customers = q.all()
    
    # Attach contacts and addresses
    for customer in customers:
        customer.contacts = db.query(CustomerContactModel).filter(CustomerContactModel.customer_id == customer.id).all()
        customer.addresses = db.query(CustomerAddressModel).filter(CustomerAddressModel.customer_id == customer.id).all()
        customer.attachments = _customer_attachments_from_db(customer)
    
    return customers


def _load_customer(db: Session, customer_ref: str) -> CustomerModel:
    """Find a ledger row by internal id or by the visible CUST##### / VEND##### code."""
    key = (customer_ref or '').strip()
    customer = None
    if key:
        customer = db.query(CustomerModel).filter(CustomerModel.id == key).first()
        if not customer:
            customer = db.query(CustomerModel).filter(CustomerModel.customer_id == key).first()
    if not customer:
        raise HTTPException(status_code=404, detail='Customer not found')
    return customer


@api_router.get('/customers/{customer_id}', response_model=Customer)
def get_customer(customer_id: str, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    customer = _load_customer(db, customer_id)
    
    # Attach contacts and addresses
    customer.contacts = db.query(CustomerContactModel).filter(CustomerContactModel.customer_id == customer.id).all()
    customer.addresses = db.query(CustomerAddressModel).filter(CustomerAddressModel.customer_id == customer.id).all()
    customer.attachments = _customer_attachments_from_db(customer)
    
    return customer

@api_router.put('/customers/{customer_id}', response_model=Customer)
def update_customer(customer_id: str, cust_data: CustomerCreateUpdate, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    _require_customers_manage(current_user, db)
    customer = _load_customer(db, customer_id)
    
    company_name = _normalize_ledger_name(cust_data.company_name)
    gst_number = _normalize_gst(cust_data.gst_number)
    entity_type = 1 if int(getattr(customer, 'entity_type', 0) or 0) == 1 else 0
    _assert_unique_ledger(db, entity_type, company_name, gst_number, exclude_id=customer.id)

    # Update basic customer fields
    basic_fields = ['contact_person_name', 'phone', 'email', 'address_line', 'city', 'state', 'pincode', 'country', 'status']
    for field in basic_fields:
        if hasattr(cust_data, field):
            setattr(customer, field, getattr(cust_data, field))
    customer.company_name = company_name
    customer.gst_number = gst_number
    
    customer.updated_at = datetime.now()
    db.commit()
    db.refresh(customer)
    
    # Delete and recreate contacts
    if cust_data.contacts is not None:
        db.query(CustomerContactModel).filter(CustomerContactModel.customer_id == customer.id).delete()
        for contact in cust_data.contacts:
            new_contact = CustomerContactModel(
                customer_id=customer.id,
                contact_person_name=contact.contact_person_name,
                designation=contact.designation,
                phone=contact.phone,
                email=contact.email,
                is_primary=contact.is_primary
            )
            db.add(new_contact)
    
    # Delete and recreate addresses
    if cust_data.addresses is not None:
        db.query(CustomerAddressModel).filter(CustomerAddressModel.customer_id == customer.id).delete()
        for address in cust_data.addresses:
            new_address = CustomerAddressModel(
                customer_id=customer.id,
                address_line=address.address_line,
                city=address.city,
                state=address.state,
                pincode=address.pincode,
                country=address.country,
                is_primary=address.is_primary
            )
            db.add(new_address)
    
    _sync_customer_summary_from_related(customer, db)
    db.commit()
    db.refresh(customer)
    
    # Load relationships for response
    customer.contacts = db.query(CustomerContactModel).filter(CustomerContactModel.customer_id == customer.id).all()
    customer.addresses = db.query(CustomerAddressModel).filter(CustomerAddressModel.customer_id == customer.id).all()
    customer.attachments = _customer_attachments_from_db(customer)

    return customer


@api_router.post('/customers/{customer_id}/attachments', response_model=List[CustomerAttachment])
def upload_customer_pdf_attachment(
    customer_id: str,
    file: UploadFile = File(...),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Upload one PDF to S3 and append URL to customer.attachments_json (same pattern as /documents/upload)."""
    customer = _load_customer(db, customer_id)
    if not file.filename:
        raise HTTPException(status_code=400, detail='No file provided')
    fn_lower = file.filename.lower()
    if not fn_lower.endswith('.pdf'):
        raise HTTPException(status_code=400, detail='Only PDF files are allowed')

    file_content = file.file.read()
    if len(file_content) > 25 * 1024 * 1024:
        raise HTTPException(status_code=400, detail='PDF must be 25 MB or smaller')

    safe_base = Path(file.filename).name.replace('..', '_').replace('/', '_') or 'document.pdf'
    new_filename = f'customer_{uuid.uuid4().hex}.pdf'

    # S3 required (no local fallback) — same as document upload
    attachment_url = upload_to_s3(file_content, new_filename, folder='customers')
    if not attachment_url:
        raise HTTPException(
            status_code=503,
            detail='File upload service is temporarily unavailable. Please try again in a few moments.',
        )

    items = _customer_attachments_from_db(customer)
    att_id = str(uuid.uuid4())
    items.append({'id': att_id, 'file_name': safe_base, 'url': attachment_url})
    customer.attachments_json = json.dumps(items)
    customer.updated_at = datetime.now()
    flag_modified(customer, 'attachments_json')
    try:
        db.commit()
    except Exception as e:
        db.rollback()
        logging.exception('Failed to persist customer NOC metadata for %s', customer_id)
        raise HTTPException(status_code=500, detail='Could not save attachment to customer record') from e
    db.refresh(customer)
    return [CustomerAttachment.model_validate(x) for x in items]


@api_router.delete('/customers/{customer_id}/attachments/{attachment_id}', response_model=List[CustomerAttachment])
def delete_customer_pdf_attachment(
    customer_id: str,
    attachment_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    customer = _load_customer(db, customer_id)
    items = _customer_attachments_from_db(customer)
    removed = [x for x in items if x.get('id') == attachment_id]
    if not removed:
        raise HTTPException(status_code=404, detail='Attachment not found')
    _customer_delete_attachment_files(removed)
    new_items = [x for x in items if x.get('id') != attachment_id]
    customer.attachments_json = json.dumps(new_items) if new_items else None
    customer.updated_at = datetime.now()
    flag_modified(customer, 'attachments_json')
    try:
        db.commit()
    except Exception as e:
        db.rollback()
        logging.exception('Failed to persist customer NOC delete for %s', customer_id)
        raise HTTPException(status_code=500, detail='Could not update customer attachments') from e
    db.refresh(customer)
    return [CustomerAttachment.model_validate(x) for x in new_items]


@api_router.get('/customers/{customer_id}/contacts', response_model=List[CustomerContact])
def get_customer_contacts(customer_id: str, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    customer = _load_customer(db, customer_id)
    contacts = db.query(CustomerContactModel).filter(CustomerContactModel.customer_id == customer.id).all()
    return contacts

@api_router.delete('/customers/{customer_id}')
def delete_customer(customer_id: str, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    _require_customers_manage(current_user, db)
    customer = _load_customer(db, customer_id)
    _customer_delete_attachment_files(_customer_attachments_from_db(customer))
    
    db.delete(customer)
    db.commit()
    
    return {'message': 'Customer deleted successfully'}

# ============= CGW FLOW METRE INVENTORY =============

_CGW_MEDIA_ALLOWED_EXT = frozenset({'.pdf', '.jpg', '.jpeg', '.png', '.webp', '.gif'})
_CGW_MEDIA_EXCEL_EXT = frozenset({'.xlsx', '.xls', '.csv'})


def _cgw_media_allowed_extensions_for_category(category: str) -> frozenset:
    if category in ('telemetry_excel_prior', 'piezometer_excel_prior'):
        return _CGW_MEDIA_EXCEL_EXT
    if category == 'additional_doc':
        return _CGW_MEDIA_ALLOWED_EXT | _CGW_MEDIA_EXCEL_EXT
    return _CGW_MEDIA_ALLOWED_EXT


def _cgw_media_buckets_empty() -> Dict[str, List[dict]]:
    return {k: [] for k in CGW_MEDIA_ATTACHMENT_KEYS}


def _cgw_media_buckets_from_stored_json(item: CGWFlowMetreModel) -> Dict[str, List[dict]]:
    buckets = _cgw_media_buckets_empty()
    raw = getattr(item, 'cgw_attachments_json', None)
    if not raw:
        return buckets
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
        if isinstance(data, dict):
            for k in CGW_MEDIA_ATTACHMENT_KEYS:
                v = data.get(k)
                if isinstance(v, list):
                    cleaned = []
                    for x in v:
                        if not isinstance(x, dict):
                            continue
                        url = (x.get('url') or x.get('file_url') or '').strip()
                        att_id = (x.get('id') or '').strip() or url
                        if not url:
                            continue
                        cleaned.append({
                            'id': att_id,
                            'file_name': (x.get('file_name') or x.get('name') or x.get('filename') or 'File'),
                            'url': url,
                            **({'mime_type': x['mime_type']} if x.get('mime_type') else {}),
                        })
                    buckets[k] = cleaned
    except Exception:
        pass
    return buckets


def _cgw_media_buckets_for_api(item: CGWFlowMetreModel) -> Dict[str, List[dict]]:
    """Stored JSON plus legacy single calibration_certificate URL for API display."""
    buckets = _cgw_media_buckets_from_stored_json(item)
    if not buckets['calibration_certificate']:
        leg = (getattr(item, 'calibration_certificate', None) or '').strip()
        if leg:
            buckets['calibration_certificate'] = [
                {'id': 'legacy-calibration', 'file_name': 'Legacy calibration file', 'url': leg}
            ]
    return buckets


def _hydrate_cgw_flow_metre_attachments(item: CGWFlowMetreModel) -> None:
    setattr(item, 'cgw_attachments', _cgw_media_buckets_for_api(item))
    setattr(item, 'noc_records', _cgw_noc_records_for_api(item))


def _cgw_persist_media_buckets(item: CGWFlowMetreModel, buckets: Dict[str, List[dict]]) -> None:
    clean = {k: [x for x in buckets.get(k, []) if x.get('id') != 'legacy-calibration'] for k in CGW_MEDIA_ATTACHMENT_KEYS}
    has_any = any(len(clean[k]) > 0 for k in CGW_MEDIA_ATTACHMENT_KEYS)
    item.cgw_attachments_json = json.dumps(clean) if has_any else None
    flag_modified(item, 'cgw_attachments_json')


def _cgw_legacy_noc_as_record(item: CGWFlowMetreModel) -> Optional[dict]:
    url = (getattr(item, 'noc_document_url', None) or '').strip()
    noc_no = (getattr(item, 'noc_no', None) or '').strip()
    vf = (getattr(item, 'noc_valid_from', None) or '').strip()
    vu = (getattr(item, 'noc_valid_upto', None) or '').strip()
    if not url and not noc_no and not vf and not vu:
        return None
    return {
        'id': 'legacy-current',
        'document_url': url or None,
        'file_name': 'NOC PDF' if url else None,
        'project_name': getattr(item, 'noc_project_name', None),
        'project_address': getattr(item, 'noc_project_address', None),
        'communication_address': getattr(item, 'noc_communication_address', None),
        'noc_no': getattr(item, 'noc_no', None),
        'application_no': getattr(item, 'noc_application_no', None),
        'project_status': getattr(item, 'noc_project_status', None),
        'noc_type': getattr(item, 'noc_type', None),
        'valid_from': getattr(item, 'noc_valid_from', None),
        'valid_upto': getattr(item, 'noc_valid_upto', None),
        'permitted_m3_per_day': getattr(item, 'noc_permitted_m3_per_day', None),
        'permitted_m3_per_year': getattr(item, 'noc_permitted_m3_per_year', None),
        'existing_bw_count': getattr(item, 'noc_existing_bw_count', None),
        'total_proposed_bw_count': getattr(item, 'noc_total_proposed_bw_count', None),
        'flowmeter_applicable': getattr(item, 'noc_flowmeter_applicable', None),
        'flowmeter_count': getattr(item, 'noc_flowmeter_count', None),
        'piezometer_applicable': getattr(item, 'noc_piezometer_applicable', None),
        'piezometer_count': getattr(item, 'noc_piezometer_count', None),
        'bhuneer_user_id': getattr(item, 'noc_bhuneer_user_id', None),
        'bhuneer_password': getattr(item, 'noc_bhuneer_password', None),
        'nocap_user_id': getattr(item, 'noc_nocap_user_id', None),
        'nocap_password': getattr(item, 'noc_nocap_password', None),
    }


def _cgw_noc_records_from_stored(item: CGWFlowMetreModel) -> List[dict]:
    raw = getattr(item, 'noc_records_json', None)
    records: List[dict] = []
    if raw:
        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
            if isinstance(data, list):
                records = [x for x in data if isinstance(x, dict)]
        except Exception:
            records = []
    if not records:
        legacy = _cgw_legacy_noc_as_record(item)
        if legacy:
            records = [legacy]
    return records


def _cgw_noc_records_for_api(item: CGWFlowMetreModel) -> List[dict]:
    records = _cgw_noc_records_from_stored(item)
    records.sort(key=lambda r: ((r.get('valid_from') or ''), (r.get('valid_upto') or ''), (r.get('id') or '')))
    return records


def _cgw_pick_current_noc(records: List[dict]) -> Optional[dict]:
    if not records:
        return None
    today = datetime.now().strftime('%Y-%m-%d')
    covering = []
    for rec in records:
        vf = str(rec.get('valid_from') or '').strip()
        vu = str(rec.get('valid_upto') or '').strip()
        if vf and vf > today:
            continue
        if vu and vu < today:
            continue
        covering.append(rec)
    pool = covering or [r for r in records if (r.get('valid_upto') or r.get('valid_from'))] or records
    pool = list(pool)
    pool.sort(key=lambda r: (str(r.get('valid_upto') or ''), str(r.get('valid_from') or '')), reverse=True)
    return pool[0]


def _cgw_apply_noc_record_to_columns(item: CGWFlowMetreModel, rec: dict) -> None:
    mapping = {
        'document_url': 'noc_document_url',
        'project_name': 'noc_project_name',
        'project_address': 'noc_project_address',
        'communication_address': 'noc_communication_address',
        'noc_no': 'noc_no',
        'application_no': 'noc_application_no',
        'project_status': 'noc_project_status',
        'noc_type': 'noc_type',
        'valid_from': 'noc_valid_from',
        'valid_upto': 'noc_valid_upto',
        'permitted_m3_per_day': 'noc_permitted_m3_per_day',
        'permitted_m3_per_year': 'noc_permitted_m3_per_year',
        'existing_bw_count': 'noc_existing_bw_count',
        'total_proposed_bw_count': 'noc_total_proposed_bw_count',
        'flowmeter_applicable': 'noc_flowmeter_applicable',
        'flowmeter_count': 'noc_flowmeter_count',
        'piezometer_applicable': 'noc_piezometer_applicable',
        'piezometer_count': 'noc_piezometer_count',
        'bhuneer_user_id': 'noc_bhuneer_user_id',
        'bhuneer_password': 'noc_bhuneer_password',
        'nocap_user_id': 'noc_nocap_user_id',
        'nocap_password': 'noc_nocap_password',
    }
    for src, dest in mapping.items():
        val = rec.get(src)
        if isinstance(val, str):
            val = val.strip() or None
        setattr(item, dest, val)
        flag_modified(item, dest)


def _cgw_persist_noc_records(item: CGWFlowMetreModel, records: List[dict]) -> None:
    clean = [r for r in records if isinstance(r, dict)]
    item.noc_records_json = json.dumps(clean) if clean else None
    flag_modified(item, 'noc_records_json')
    current = _cgw_pick_current_noc(clean)
    if current:
        _cgw_apply_noc_record_to_columns(item, current)


def _cgw_delete_stored_attachment_file(url: str) -> None:
    if not url:
        return
    if url.startswith('/uploads/'):
        rel = url.replace('/uploads/', '', 1)
        fp = UPLOAD_DIR / rel
        try:
            if fp.is_file():
                fp.unlink()
        except Exception as ex:
            logging.warning('Could not delete local CGW attachment %s: %s', fp, ex)
    elif USE_S3 and S3_BUCKET_NAME and S3_BUCKET_NAME in url:
        try:
            delete_from_s3(url)
        except Exception:
            pass


def _cgw_iter_record_attachment_urls(item: CGWFlowMetreModel) -> List[str]:
    urls: List[str] = []
    noc = (getattr(item, 'noc_document_url', None) or '').strip()
    if noc:
        urls.append(noc)
    for rec in _cgw_noc_records_from_stored(item):
        u = (rec.get('document_url') or '').strip()
        if u:
            urls.append(u)
    cal = (getattr(item, 'calibration_certificate', None) or '').strip()
    if cal:
        urls.append(cal)
    buckets = _cgw_media_buckets_from_stored_json(item)
    for files in buckets.values():
        for att in files or []:
            u = (att.get('url') or '').strip()
            if u:
                urls.append(u)
    return urls


def _cgw_delete_all_record_attachments(item: CGWFlowMetreModel) -> None:
    seen = set()
    for url in _cgw_iter_record_attachment_urls(item):
        if url in seen:
            continue
        seen.add(url)
        _cgw_delete_stored_attachment_file(url)


def _cgw_zip_safe_stem(value: str) -> str:
    raw = (value or '').strip()
    if not raw:
        return 'record'
    return re.sub(r'[^A-Za-z0-9_-]+', '', raw) or 'record'


def _cgw_attachment_suffix_for_category(category: str) -> str:
    mapping = {
        'bw_geo_flowmeter': 'FLOW_BW_GEO',
        'calibration_certificate': 'CALIBRATION_CERTIFICATE',
        'service_report': 'SERVICE_REPORT',
        'piezometer_bw': 'PIEZOMETER_BW',
        'piezometer_calibration': 'PIEZOMETER_CALIBRATION',
        'telemetry_photo': 'TELEMETRY_PHOTO',
        'telemetry_service_report': 'TELEMETRY_SERVICE_REPORT',
        'telemetry_excel_prior': 'TELEMETRY_EXCEL_PRIOR',
        'telemetry_service_report_prior': 'TELEMETRY_SERVICE_REPORT',
        'telemetry_service_prior': 'TELEMETRY_SERVICE_PRIOR',
        'piezometer_telemetry': 'PIEZOMETER_TELEMETRY',
        'piezometer_excel_prior': 'PIEZOMETER_EXCEL_PRIOR',
        'piezometer_service_report': 'PIEZOMETER_SERVICE_REPORT',
        'piezometer_service': 'PIEZOMETER_SERVICE',
        'piezometer_telemetry_service': 'PIEZOMETER_TELEMETRY_SERVICE',
        'water_quality_certificate': 'WATER_QUALITY_CERTIFICATE',
        'cte': 'CTE',
        'cto': 'CTO',
        'rwss_watco_phed_noc': 'RWSS_WATCO_PHED_NOC',
        'approval_letter': 'APPROVAL_LETTER',
        'rain_water_harvesting_data': 'RAIN_WATER_HARVESTING_DATA',
        'additional_doc': 'ADDITIONAL_DOC',
    }
    return mapping.get(category, category.upper())


def _cgw_read_attachment_bytes(url: str) -> bytes:
    if not url:
        raise HTTPException(status_code=404, detail='File URL is empty')
    # S3 URL
    if url.startswith('http://') or url.startswith('https://'):
        if not S3_BUCKET_NAME or S3_BUCKET_NAME not in url:
            raise HTTPException(status_code=400, detail='Invalid file URL')
        if not s3_client or not USE_S3:
            raise HTTPException(status_code=503, detail='File service is unavailable')
        parsed_url = urlparse(url)
        s3_key = parsed_url.path.lstrip('/')
        if not s3_key:
            raise HTTPException(status_code=404, detail='File not found')
        obj = s3_client.get_object(Bucket=S3_BUCKET_NAME, Key=s3_key)
        return obj['Body'].read()
    # Local uploads fallback
    if url.startswith('/uploads/'):
        rel = url.replace('/uploads/', '', 1)
        fp = UPLOAD_DIR / rel
        if not fp.is_file():
            raise HTTPException(status_code=404, detail='File not found')
        return fp.read_bytes()
    raise HTTPException(status_code=400, detail='Unsupported file URL')


CGWA_INVENTORY_ID_RE = re.compile(r'^CGWA(\d+)(?:-(\d+))?$', re.IGNORECASE)


def _parse_cgwa_inventory_id(value: Optional[str]) -> Optional[Tuple[int, int]]:
    """Return (root_number, suffix) where suffix 0 is the parent id CGWA001."""
    match = CGWA_INVENTORY_ID_RE.match((value or '').strip())
    if not match:
        return None
    root = int(match.group(1))
    suffix = int(match.group(2)) if match.group(2) is not None else 0
    return root, suffix


def _format_cgwa_inventory_id(root_num: int, suffix: int = 0) -> str:
    base = f'CGWA{int(root_num):03d}'
    if suffix and int(suffix) > 0:
        return f'{base}-{int(suffix)}'
    return base


def _is_cgw_draft_inventory_id(inventory_id: Optional[str]) -> bool:
    return (inventory_id or '').strip().upper().startswith('DRAFT')


def _cgwa_ids_from_rows(rows, extra_ids: Optional[List[str]] = None) -> List[str]:
    ids = [inv for inv in rows if inv]
    if extra_ids:
        ids.extend([x for x in extra_ids if x])
    return ids


def _next_global_cgwa_root_num(db: Session, extra_ids: Optional[List[str]] = None) -> int:
    rows = [r[0] for r in db.query(CGWFlowMetreModel.inventory_id).all()]
    max_root = 0
    for inv in _cgwa_ids_from_rows(rows, extra_ids):
        parsed = _parse_cgwa_inventory_id(inv)
        if parsed:
            max_root = max(max_root, parsed[0])
    return max_root + 1


def _cgwa_family_for_customer(
    db: Session,
    customer_id: Optional[str],
    extra_ids: Optional[List[str]] = None,
) -> Tuple[Optional[int], int]:
    """Return (root_number, max_suffix) for this customer's CGWA family, or (None, 0)."""
    rows = []
    if customer_id:
        rows = db.query(CGWFlowMetreModel.inventory_id, CGWFlowMetreModel.status).filter(
            CGWFlowMetreModel.customer_id == customer_id
        ).all()
    ids = []
    for inv, status in rows:
        if str(status or '').lower() == 'draft':
            continue
        if inv:
            ids.append(inv)
    if extra_ids:
        ids.extend([x for x in extra_ids if x])

    families: Dict[int, int] = {}
    for inv in ids:
        parsed = _parse_cgwa_inventory_id(inv)
        if not parsed:
            continue
        root, suffix = parsed
        families[root] = max(families.get(root, -1), suffix)
    if not families:
        return None, 0
    root_num = min(families)
    return root_num, max(families[root_num], 0)


def _allocate_cgwa_inventory_ids(
    db: Session,
    customer_id: Optional[str],
    count: int,
    extra_customer_ids: Optional[List[str]] = None,
    extra_all_ids: Optional[List[str]] = None,
) -> List[str]:
    """First record for a customer is CGWA001; later records are CGWA001-1, CGWA001-2, ..."""
    if count < 1:
        return []
    extra_customer_ids = extra_customer_ids or []
    extra_all_ids = extra_all_ids or []
    allocated: List[str] = []
    root_num, max_suffix = _cgwa_family_for_customer(db, customer_id, extra_ids=extra_customer_ids)
    if root_num is None:
        root_num = _next_global_cgwa_root_num(db, extra_ids=extra_all_ids)
        allocated.append(_format_cgwa_inventory_id(root_num, 0))
        for i in range(1, count):
            allocated.append(_format_cgwa_inventory_id(root_num, i))
        return allocated
    start = max_suffix + 1
    for i in range(count):
        allocated.append(_format_cgwa_inventory_id(root_num, start + i))
    return allocated


@api_router.post('/cgw-flow-metres/bulk', response_model=List[CGWFlowMetre])
def create_cgw_flow_metres_bulk(
    data: CGWFlowMetreBulkCreate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    if not can_manage_cgw(current_user, db):
        raise HTTPException(status_code=403, detail='Not authorized')

    if not data.equipments:
        raise HTTPException(status_code=400, detail='At least one equipment row is required')

    # Draft rows should only be created via the explicit draft endpoints.
    normalized_status = (data.status or 'Active').strip()
    if normalized_status.lower() == 'draft':
        normalized_status = 'Active'

    allocated_ids = _allocate_cgwa_inventory_ids(db, data.customer_id, len(data.equipments))

    new_items: List[CGWFlowMetreModel] = []
    for eq, inv_id in zip(data.equipments, allocated_ids):
        new_items.append(CGWFlowMetreModel(
            inventory_id=inv_id,
            customer_id=data.customer_id,
            customer_name=data.customer_name,
            location=data.location,
            contact_person=data.contact_person,
            equipment_name=eq.equipment_name,
            flowmeter_details=eq.flowmeter_details,
            product_code=eq.product_code,
            model_no=eq.model_no,
            flow_meter_make=eq.flow_meter_make,
            flow_meter_size=eq.flow_meter_size,
            flow_meter_serial=eq.flow_meter_serial,
            flow_meter_commissioning_date=eq.flow_meter_commissioning_date,
            calibration_valid_from=eq.calibration_valid_from,
            calibration_valid_to=eq.calibration_valid_to,
            telemetry_applicable=eq.telemetry_applicable,
            telemetry_company=eq.telemetry_company,
            telemetry_company_other=eq.telemetry_company_other,
            telemetry_communication_via=eq.telemetry_communication_via,
            telemetry_sim_provider=eq.telemetry_sim_provider,
            telemetry_sim_provider_other=eq.telemetry_sim_provider_other,
            telemetry_sim_number=eq.telemetry_sim_number,
            telemetry_sim_valid_from=eq.telemetry_sim_valid_from,
            telemetry_sim_valid_to=eq.telemetry_sim_valid_to,
            telemetry_product_code=eq.telemetry_product_code,
            telemetry_serial_number=eq.telemetry_serial_number,
            telemetry_commissioning_date=eq.telemetry_commissioning_date,
            telemetry_sim_changed_count=eq.telemetry_sim_changed_count,
            telemetry_recharge_count=eq.telemetry_recharge_count,
            telemetry_portal_url=eq.telemetry_portal_url,
            telemetry_username=eq.telemetry_username,
            telemetry_password=eq.telemetry_password,
            telemetry_valid_from=eq.telemetry_valid_from,
            telemetry_valid_to=eq.telemetry_valid_to,
            telemetry_uploaded_previous_year=eq.telemetry_uploaded_previous_year,
            telemetry_previous_serial=eq.telemetry_previous_serial,
            telemetry_previous_data_available=eq.telemetry_previous_data_available,
            telemetry_previous_data_from=eq.telemetry_previous_data_from,
            telemetry_previous_data_to=eq.telemetry_previous_data_to,
            piezometer_details_json=eq.piezometer_details_json,
            system_mobile_number=data.system_mobile_number,
            person_mobile_number=data.person_mobile_number,
            email_id=data.email_id,
            date_of_commissioning=data.date_of_commissioning,
            url_link=data.url_link,
            user_id=data.user_id,
            password=data.password,
            status=normalized_status,
            renewal_date=data.renewal_date,
            review=data.review,
            remarks=data.remarks,
            created_by_name=current_user.name,
            last_modified_by_name=current_user.name,
        ))

    db.add_all(new_items)
    try:
        db.commit()
        for item in new_items:
            db.refresh(item)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail='One or more inventory items already exist')

    for it in new_items:
        _hydrate_cgw_flow_metre_attachments(it)
    return new_items

@api_router.post('/cgw-flow-metres', response_model=CGWFlowMetre)
def create_cgw_flow_metre(data: CGWFlowMetreCreate, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    if not can_manage_cgw(current_user, db):
        raise HTTPException(status_code=403, detail='Not authorized')
    
    inv_id = _allocate_cgwa_inventory_ids(db, data.customer_id, 1)[0]
    
    normalized_status = (data.status or 'Active').strip()
    if normalized_status.lower() == 'draft':
        normalized_status = 'Active'

    new_item = CGWFlowMetreModel(
        inventory_id=inv_id,
        customer_id=data.customer_id,
        customer_name=data.customer_name,
        location=data.location,
        contact_person=data.contact_person,
        equipment_name=data.equipment_name,
        flowmeter_details=data.flowmeter_details,
        # UI sends `product_code` + `model_no`; the DB does not have `telemetric_system`.
        product_code=data.product_code,
        model_no=data.model_no,
        flow_meter_make=data.flow_meter_make,
        flow_meter_size=data.flow_meter_size,
        flow_meter_serial=data.flow_meter_serial,
        flow_meter_commissioning_date=data.flow_meter_commissioning_date,
        calibration_valid_from=data.calibration_valid_from,
        calibration_valid_to=data.calibration_valid_to,
        telemetry_applicable=data.telemetry_applicable,
        telemetry_company=data.telemetry_company,
        telemetry_company_other=data.telemetry_company_other,
        telemetry_communication_via=data.telemetry_communication_via,
        telemetry_sim_provider=data.telemetry_sim_provider,
        telemetry_sim_provider_other=data.telemetry_sim_provider_other,
        telemetry_sim_number=data.telemetry_sim_number,
        telemetry_sim_valid_from=data.telemetry_sim_valid_from,
        telemetry_sim_valid_to=data.telemetry_sim_valid_to,
        telemetry_product_code=data.telemetry_product_code,
        telemetry_serial_number=data.telemetry_serial_number,
        telemetry_commissioning_date=data.telemetry_commissioning_date,
        telemetry_sim_changed_count=data.telemetry_sim_changed_count,
        telemetry_recharge_count=data.telemetry_recharge_count,
        telemetry_portal_url=data.telemetry_portal_url,
        telemetry_username=data.telemetry_username,
        telemetry_password=data.telemetry_password,
        telemetry_valid_from=data.telemetry_valid_from,
        telemetry_valid_to=data.telemetry_valid_to,
        telemetry_uploaded_previous_year=data.telemetry_uploaded_previous_year,
        telemetry_previous_serial=data.telemetry_previous_serial,
        telemetry_previous_data_available=data.telemetry_previous_data_available,
        telemetry_previous_data_from=data.telemetry_previous_data_from,
        telemetry_previous_data_to=data.telemetry_previous_data_to,
        piezometer_details_json=data.piezometer_details_json,
        system_mobile_number=data.system_mobile_number,
        person_mobile_number=data.person_mobile_number,
        email_id=data.email_id,
        date_of_commissioning=data.date_of_commissioning,
        url_link=data.url_link,
        user_id=data.user_id,
        password=data.password,
        status=normalized_status,
        renewal_date=data.renewal_date,
        review=data.review,
        remarks=data.remarks,
        created_by_name=current_user.name,
        last_modified_by_name=current_user.name,
    )
    db.add(new_item)
    try:
        db.commit()
        db.refresh(new_item)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail='Inventory item already exists')

    _hydrate_cgw_flow_metre_attachments(new_item)
    return new_item

@api_router.get('/cgw-flow-metres', response_model=List[CGWFlowMetre])
def get_cgw_flow_metres(current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        items = db.query(CGWFlowMetreModel).all()
    except OperationalError as ex:
        # Production-safe fallback: if DB is missing newly-added CGW columns,
        # rerun migrations and retry once before returning an explicit schema error.
        logging.exception('CGW fetch failed due to DB schema mismatch; attempting migrations')
        db.rollback()
        migrate_cgw_flow_metres_product_columns()
        migrate_cgw_flow_metres_noc_columns()
        migrate_cgw_flow_metres_attachments_json()
        migrate_cgw_flow_metres_flow_metre_details_columns()
        migrate_cgw_flow_metres_piezometer_details_json()
        migrate_cgw_flow_metres_telemetry_portal_columns()
        migrate_cgw_flow_metres_audit_columns()
        migrate_cgw_flow_metres_model_columns()
        migrate_cgw_flow_metres_wizard_draft_json()
        try:
            items = db.query(CGWFlowMetreModel).all()
        except OperationalError:
            db.rollback()
            raise HTTPException(
                status_code=500,
                detail='CGW table schema is out of date. Please run backend migrations and retry.',
            ) from ex

    for it in items:
        _hydrate_cgw_flow_metre_attachments(it)
    return items

@api_router.get('/cgw-flow-metres/{inventory_id}', response_model=CGWFlowMetre)
def get_cgw_flow_metre(inventory_id: str, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    item = db.query(CGWFlowMetreModel).filter(CGWFlowMetreModel.id == inventory_id).first()
    if not item:
        raise HTTPException(status_code=404, detail='Inventory item not found')
    _hydrate_cgw_flow_metre_attachments(item)
    return item

@api_router.get('/cgw-flow-metres/customer/{customer_id}', response_model=List[CGWFlowMetre])
def get_cgw_by_customer(customer_id: str, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    items = db.query(CGWFlowMetreModel).filter(CGWFlowMetreModel.customer_id == customer_id).all()
    for it in items:
        _hydrate_cgw_flow_metre_attachments(it)
    return items


@api_router.get('/cgw-flow-metres/customer/{customer_id}/telemetry-serial-options')
def cgw_telemetry_serial_options(
    customer_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Distinct telemetry serial values for this customer (for prior-year serial dropdown)."""
    rows = db.query(CGWFlowMetreModel).filter(CGWFlowMetreModel.customer_id == customer_id).all()
    found: set = set()
    for it in rows:
        for col in ('telemetry_serial_number', 'telemetry_previous_serial'):
            v = (getattr(it, col, None) or '').strip()
            if v:
                found.add(v)
    return {'serials': sorted(found)}


@api_router.put('/cgw-flow-metres/{inventory_id}', response_model=CGWFlowMetre)
def update_cgw_flow_metre(inventory_id: str, data: CGWFlowMetreUpdate, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    if not can_manage_cgw(current_user, db):
        raise HTTPException(status_code=403, detail='Not authorized')
    
    item = db.query(CGWFlowMetreModel).filter(CGWFlowMetreModel.id == inventory_id).first()
    if not item:
        raise HTTPException(status_code=404, detail='Inventory item not found')
    _require_cgw_item_mutation(current_user, item, db)

    needs_cgwa_id = _is_cgw_draft_inventory_id(item.inventory_id)
    for key, value in data.model_dump(exclude_unset=True).items():
        setattr(item, key, value)
    if needs_cgwa_id and str(item.status or '').lower() != 'draft':
        item.inventory_id = _allocate_cgwa_inventory_ids(db, item.customer_id, 1)[0]
    item.last_modified_by_name = current_user.name
    item.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(item)

    _hydrate_cgw_flow_metre_attachments(item)
    return item


def _cgw_apply_draft_wizard_to_row(item: CGWFlowMetreModel, data: CGWFlowMetreDraftSave) -> None:
    """Mirror key wizard fields onto the draft inventory row."""
    item.wizard_draft_json = json.dumps(data.wizard)
    if data.customer_id is not None:
        item.customer_id = data.customer_id or item.customer_id
    if data.customer_name is not None:
        item.customer_name = data.customer_name or item.customer_name
    wiz = data.wizard if isinstance(data.wizard, dict) else {}
    form = wiz.get('formData') if isinstance(wiz.get('formData'), dict) else {}
    for key in (
        'location', 'contact_person', 'system_mobile_number', 'person_mobile_number',
        'email_id', 'date_of_commissioning', 'url_link', 'user_id', 'password',
        'renewal_date', 'review', 'remarks',
    ):
        if key in form and form[key] is not None:
            setattr(item, key, form[key] or None)
    eq_rows = wiz.get('equipmentRows')
    if isinstance(eq_rows, list) and eq_rows:
        eq0 = eq_rows[0] if isinstance(eq_rows[0], dict) else {}
        for key in (
            'equipment_name', 'flowmeter_details', 'product_code', 'model_no',
            'flow_meter_make', 'flow_meter_size', 'flow_meter_serial',
            'flow_meter_commissioning_date',
            'calibration_valid_from', 'calibration_valid_to',
            'telemetry_applicable', 'telemetry_company', 'telemetry_company_other',
            'telemetry_communication_via', 'telemetry_sim_provider', 'telemetry_sim_provider_other',
            'telemetry_sim_number', 'telemetry_sim_valid_from', 'telemetry_sim_valid_to',
            'telemetry_product_code', 'telemetry_serial_number',
            'telemetry_commissioning_date', 'telemetry_sim_changed_count', 'telemetry_recharge_count',
            'telemetry_portal_url',
            'telemetry_username', 'telemetry_password', 'telemetry_valid_from', 'telemetry_valid_to',
            'telemetry_uploaded_previous_year', 'telemetry_previous_serial',
            'telemetry_previous_data_available', 'telemetry_previous_data_from', 'telemetry_previous_data_to',
        ):
            if key in eq0:
                val = eq0.get(key)
                setattr(item, key, val if val != '' else None)
        if 'telemetry_previous_serial' in eq0 and eq0.get('telemetry_previous_serial'):
            item.telemetry_previous_serial = eq0.get('telemetry_previous_serial')
    noc = wiz.get('addNocForm') if isinstance(wiz.get('addNocForm'), dict) else {}
    noc_map = {
        'project_name': 'noc_project_name',
        'project_address': 'noc_project_address',
        'communication_address': 'noc_communication_address',
        'noc_no': 'noc_no',
        'application_no': 'noc_application_no',
        'project_status': 'noc_project_status',
        'noc_type': 'noc_type',
        'valid_from': 'noc_valid_from',
        'valid_upto': 'noc_valid_upto',
        'permitted_m3_per_day': 'noc_permitted_m3_per_day',
        'permitted_m3_per_year': 'noc_permitted_m3_per_year',
        'existing_bw_count': 'noc_existing_bw_count',
        'total_proposed_bw_count': 'noc_total_proposed_bw_count',
        'flowmeter_applicable': 'noc_flowmeter_applicable',
        'flowmeter_count': 'noc_flowmeter_count',
        'piezometer_applicable': 'noc_piezometer_applicable',
        'piezometer_count': 'noc_piezometer_count',
        'bhuneer_user_id': 'noc_bhuneer_user_id',
        'bhuneer_password': 'noc_bhuneer_password',
        'nocap_user_id': 'noc_nocap_user_id',
        'nocap_password': 'noc_nocap_password',
    }
    for src, dest in noc_map.items():
        if src in noc:
            setattr(item, dest, noc.get(src) or None)
    pz_rows = wiz.get('piezometerRows')
    if isinstance(pz_rows, list) and pz_rows:
        item.piezometer_details_json = json.dumps({
            'schema_version': 2,
            'piezometers': pz_rows,
        })


@api_router.post('/cgw-flow-metres/draft', response_model=CGWFlowMetre)
def create_cgw_flow_metre_draft(
    data: CGWFlowMetreDraftSave,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not can_manage_cgw(current_user, db):
        raise HTTPException(status_code=403, detail='Not authorized')
    cust_id = (data.customer_id or '').strip()
    cust_name = (data.customer_name or '').strip()
    if not cust_id:
        raise HTTPException(status_code=400, detail='Customer is required to save a draft')
    inv_id = f'DRAFT-{uuid.uuid4().hex[:8].upper()}'
    item = CGWFlowMetreModel(
        inventory_id=inv_id,
        customer_id=cust_id,
        customer_name=cust_name or 'Draft',
        status='Draft',
        created_by_name=current_user.name,
        last_modified_by_name=current_user.name,
    )
    _cgw_apply_draft_wizard_to_row(item, data)
    db.add(item)
    db.commit()
    db.refresh(item)
    _hydrate_cgw_flow_metre_attachments(item)
    return item


@api_router.put('/cgw-flow-metres/{inventory_id}/draft', response_model=CGWFlowMetre)
def save_cgw_flow_metre_draft(
    inventory_id: str,
    data: CGWFlowMetreDraftSave,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not can_manage_cgw(current_user, db):
        raise HTTPException(status_code=403, detail='Not authorized')
    item = db.query(CGWFlowMetreModel).filter(CGWFlowMetreModel.id == inventory_id).first()
    if not item:
        raise HTTPException(status_code=404, detail='Inventory item not found')
    if not _is_cgw_draft_record(item) and not is_admin_user(current_user):
        raise HTTPException(
            status_code=403,
            detail='Only an administrator can edit a submitted CGWA record',
        )
    _cgw_apply_draft_wizard_to_row(item, data)
    item.status = 'Draft'
    item.last_modified_by_name = current_user.name
    item.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(item)
    _hydrate_cgw_flow_metre_attachments(item)
    return item


def _cgw_collect_upload_files(
    file: Optional[UploadFile],
    files: Optional[List[UploadFile]],
) -> List[UploadFile]:
    """Merge single `file` and multi `files` form parts into one upload list."""
    out: List[UploadFile] = []
    if file and file.filename:
        out.append(file)
    for f in files or []:
        if f and f.filename:
            out.append(f)
    return out


def _cgw_append_uploaded_file_to_bucket(
    item: CGWFlowMetreModel,
    category: str,
    buckets: Dict[str, List[dict]],
    upload: UploadFile,
) -> None:
    if not upload.filename:
        return
    ext = Path(upload.filename).suffix.lower()
    allowed_ext = _cgw_media_allowed_extensions_for_category(category)
    if ext not in allowed_ext:
        if category in ('telemetry_excel_prior', 'piezometer_excel_prior'):
            detail = 'Allowed file types for Excel upload: XLSX, XLS, CSV'
        else:
            detail = 'Allowed file types: PDF, JPG, JPEG, PNG, WEBP, GIF'
        raise HTTPException(status_code=400, detail=f'{upload.filename}: {detail}')

    file_content = upload.file.read()
    if len(file_content) > 25 * 1024 * 1024:
        raise HTTPException(status_code=400, detail=f'{upload.filename}: file must be 25 MB or smaller')

    safe_base = Path(upload.filename).name.replace('..', '_').replace('/', '_') or f'file{ext}'
    new_filename = f'{item.id}_{uuid.uuid4().hex}_{safe_base}'
    file_url = upload_to_s3(file_content, new_filename, folder='cgw_media')
    if not file_url:
        raise HTTPException(
            status_code=503,
            detail='File upload service is temporarily unavailable. Please try again in a few moments.',
        )
    buckets[category].append({'id': str(uuid.uuid4()), 'file_name': safe_base, 'url': file_url})


@api_router.post('/cgw-flow-metres/{inventory_id}/media-attachments', response_model=CGWFlowMetre)
def cgw_upload_media_attachment(
    inventory_id: str,
    category: str = Form(...),
    file: Optional[UploadFile] = File(None),
    files: Optional[List[UploadFile]] = File(None),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Append one or more photos/PDFs to the given attachment bucket (S3 required)."""
    if not can_manage_cgw(current_user, db):
        raise HTTPException(status_code=403, detail='Not authorized')
    if not USE_S3 or not s3_client:
        raise HTTPException(
            status_code=503,
            detail='S3 must be configured to upload CGW flow metre attachments.',
        )
    if category not in CGW_MEDIA_ATTACHMENT_KEYS:
        raise HTTPException(
            status_code=400,
            detail=f'Invalid category. Use one of: {", ".join(CGW_MEDIA_ATTACHMENT_KEYS)}',
        )

    uploads = _cgw_collect_upload_files(file, files)
    if not uploads:
        raise HTTPException(status_code=400, detail='No file provided')

    item = db.query(CGWFlowMetreModel).filter(CGWFlowMetreModel.id == inventory_id).first()
    if not item:
        raise HTTPException(status_code=404, detail='Inventory item not found')

    buckets = _cgw_media_buckets_from_stored_json(item)
    if category == 'calibration_certificate' and (getattr(item, 'calibration_certificate', None) or '').strip():
        item.calibration_certificate = None
    for uf in uploads:
        _cgw_append_uploaded_file_to_bucket(item, category, buckets, uf)
    _cgw_persist_media_buckets(item, buckets)
    item.last_modified_by_name = current_user.name
    item.updated_at = datetime.now(timezone.utc)
    try:
        db.commit()
    except Exception as e:
        db.rollback()
        logging.exception('Failed to save CGW media attachment for %s', inventory_id)
        raise HTTPException(status_code=500, detail='Could not save attachment metadata') from e
    db.refresh(item)
    _hydrate_cgw_flow_metre_attachments(item)
    return item


@api_router.delete('/cgw-flow-metres/{inventory_id}/media-attachments/{category}/{attachment_id}', response_model=CGWFlowMetre)
def cgw_delete_media_attachment(
    inventory_id: str,
    category: str,
    attachment_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not can_manage_cgw(current_user, db):
        raise HTTPException(status_code=403, detail='Not authorized')
    if category not in CGW_MEDIA_ATTACHMENT_KEYS:
        raise HTTPException(status_code=400, detail='Invalid category')

    item = db.query(CGWFlowMetreModel).filter(CGWFlowMetreModel.id == inventory_id).first()
    if not item:
        raise HTTPException(status_code=404, detail='Inventory item not found')

    if attachment_id == 'legacy-calibration':
        item.calibration_certificate = None
        item.updated_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(item)
        _hydrate_cgw_flow_metre_attachments(item)
        return item

    buckets = _cgw_media_buckets_from_stored_json(item)
    lst = buckets.get(category) or []
    removed = None
    kept = []
    for x in lst:
        if x.get('id') == attachment_id:
            removed = x
        else:
            kept.append(x)
    if not removed:
        raise HTTPException(status_code=404, detail='Attachment not found')
    buckets[category] = kept
    _cgw_delete_stored_attachment_file((removed or {}).get('url') or '')
    _cgw_persist_media_buckets(item, buckets)
    item.last_modified_by_name = current_user.name
    item.updated_at = datetime.now(timezone.utc)
    try:
        db.commit()
    except Exception as e:
        db.rollback()
        logging.exception('Failed to delete CGW media attachment for %s', inventory_id)
        raise HTTPException(status_code=500, detail='Could not update attachments') from e
    db.refresh(item)
    _hydrate_cgw_flow_metre_attachments(item)
    return item


def _cgw_norm_form_str(v: Optional[str]) -> Optional[str]:
    if v is None:
        return None
    s = str(v).strip()
    return s or None


@api_router.post('/cgw-flow-metres/{inventory_id}/noc', response_model=CGWFlowMetre)
def upload_or_update_cgw_noc(
    inventory_id: str,
    file: Optional[UploadFile] = File(None),
    project_name: Optional[str] = Form(None),
    project_address: Optional[str] = Form(None),
    communication_address: Optional[str] = Form(None),
    noc_no: Optional[str] = Form(None),
    application_no: Optional[str] = Form(None),
    project_status: Optional[str] = Form(None),
    noc_type: Optional[str] = Form(None),
    valid_from: Optional[str] = Form(None),
    valid_upto: Optional[str] = Form(None),
    permitted_m3_per_day: Optional[str] = Form(None),
    permitted_m3_per_year: Optional[str] = Form(None),
    existing_bw_count: Optional[str] = Form(None),
    total_proposed_bw_count: Optional[str] = Form(None),
    flowmeter_applicable: Optional[str] = Form(None),
    flowmeter_count: Optional[str] = Form(None),
    piezometer_applicable: Optional[str] = Form(None),
    piezometer_count: Optional[str] = Form(None),
    bhuneer_user_id: Optional[str] = Form(None),
    bhuneer_password: Optional[str] = Form(None),
    nocap_user_id: Optional[str] = Form(None),
    nocap_password: Optional[str] = Form(None),
    save_mode: Optional[str] = Form('update'),
    noc_record_id: Optional[str] = Form(None),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Save a NOC period (add, renew, or update) with optional PDF for one CGW inventory row."""
    if not can_manage_cgw(current_user, db):
        raise HTTPException(status_code=403, detail='Not authorized')

    item = db.query(CGWFlowMetreModel).filter(CGWFlowMetreModel.id == inventory_id).first()
    if not item:
        raise HTTPException(status_code=404, detail='Inventory item not found')

    mode = (save_mode or 'update').strip().lower()
    if mode not in ('update', 'add', 'renew'):
        mode = 'update'

    records = _cgw_noc_records_from_stored(item)
    has_file = bool(file and file.filename)
    doc_url = None
    original_name = None
    if has_file:
        fn_lower = file.filename.lower()
        if not fn_lower.endswith('.pdf'):
            raise HTTPException(status_code=400, detail='Only PDF files are allowed')
        file_content = file.file.read()
        if len(file_content) > 25 * 1024 * 1024:
            raise HTTPException(status_code=400, detail='PDF must be 25 MB or smaller')
        original_name = Path(file.filename).name.replace('..', '_').replace('/', '_') or 'noc.pdf'
        new_filename = f'cgw_noc_{uuid.uuid4().hex}.pdf'
        doc_url = upload_to_s3(file_content, new_filename, folder='cgw_noc')
        if not doc_url:
            raise HTTPException(
                status_code=503,
                detail='File upload service is temporarily unavailable. Please try again in a few moments.',
            )

    _nocap_uid = _cgw_norm_form_str(nocap_user_id)
    fm_app = (_cgw_norm_form_str(flowmeter_applicable) or '').lower()
    pz_app = (_cgw_norm_form_str(piezometer_applicable) or '').lower()
    payload = {
        'project_name': _cgw_norm_form_str(project_name),
        'project_address': _cgw_norm_form_str(project_address),
        'communication_address': _cgw_norm_form_str(communication_address),
        'noc_no': _cgw_norm_form_str(noc_no),
        'application_no': _cgw_norm_form_str(application_no),
        'project_status': _cgw_norm_form_str(project_status),
        'noc_type': _cgw_norm_form_str(noc_type),
        'valid_from': _cgw_norm_form_str(valid_from),
        'valid_upto': _cgw_norm_form_str(valid_upto),
        'permitted_m3_per_day': _cgw_norm_form_str(permitted_m3_per_day),
        'permitted_m3_per_year': _cgw_norm_form_str(permitted_m3_per_year),
        'existing_bw_count': _cgw_norm_form_str(existing_bw_count),
        'total_proposed_bw_count': _cgw_norm_form_str(total_proposed_bw_count),
        'flowmeter_applicable': _cgw_norm_form_str(flowmeter_applicable),
        'flowmeter_count': _cgw_norm_form_str(flowmeter_count) if fm_app == 'yes' else None,
        'piezometer_applicable': _cgw_norm_form_str(piezometer_applicable),
        'piezometer_count': _cgw_norm_form_str(piezometer_count) if pz_app == 'yes' else None,
        'bhuneer_user_id': _cgw_norm_form_str(bhuneer_user_id),
        'bhuneer_password': _cgw_norm_form_str(bhuneer_password),
        'nocap_user_id': _nocap_uid.lower() if _nocap_uid else None,
        'nocap_password': _cgw_norm_form_str(nocap_password),
    }

    if mode in ('add', 'renew'):
        if not has_file:
            raise HTTPException(status_code=400, detail='Upload a NOC PDF for this validity period')
        if mode == 'renew' and not payload.get('noc_type'):
            payload['noc_type'] = 'renewal'
        payload['id'] = str(uuid.uuid4())
        payload['document_url'] = doc_url
        payload['file_name'] = original_name
        payload['created_at'] = datetime.now(timezone.utc).isoformat()
        records.append(payload)
    else:
        target_id = (noc_record_id or '').strip()
        found = None
        if target_id:
            found = next((r for r in records if str(r.get('id') or '') == target_id), None)
        if found is None and records:
            found = _cgw_pick_current_noc(records) or records[-1]
        if found is None:
            if not has_file:
                raise HTTPException(status_code=400, detail='Upload a NOC PDF first, or use an existing row that already has a NOC document.')
            payload['id'] = str(uuid.uuid4())
            payload['document_url'] = doc_url
            payload['file_name'] = original_name
            payload['created_at'] = datetime.now(timezone.utc).isoformat()
            records.append(payload)
        else:
            old_url = (found.get('document_url') or '').strip()
            found.update({k: v for k, v in payload.items() if v is not None or k in payload})
            for k, v in payload.items():
                found[k] = v
            if has_file:
                found['document_url'] = doc_url
                found['file_name'] = original_name
                still_used = any(
                    (r.get('document_url') or '').strip() == old_url
                    for r in records
                    if r is not found
                )
                if old_url and old_url != doc_url and not still_used:
                    _cgw_delete_stored_attachment_file(old_url)
            elif not (found.get('document_url') or '').strip():
                raise HTTPException(status_code=400, detail='Upload a NOC PDF first, or use an existing row that already has a NOC document.')

    _cgw_persist_noc_records(item, records)
    item.last_modified_by_name = current_user.name
    item.updated_at = datetime.now(timezone.utc)
    try:
        db.commit()
    except Exception as e:
        db.rollback()
        logging.exception('Failed to save CGW NOC for %s', inventory_id)
        raise HTTPException(status_code=500, detail='Could not save NOC data') from e
    db.refresh(item)
    _hydrate_cgw_flow_metre_attachments(item)
    return item


@api_router.get('/cgw-flow-metres/{inventory_id}/attachments/download-zip')
def download_cgw_attachments_zip(
    inventory_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not can_manage_cgw(current_user, db):
        raise HTTPException(status_code=403, detail='Not authorized')

    item = db.query(CGWFlowMetreModel).filter(CGWFlowMetreModel.id == inventory_id).first()
    if not item:
        raise HTTPException(status_code=404, detail='Inventory item not found')

    customer_stem = _cgw_zip_safe_stem((getattr(item, 'customer_name', None) or 'record'))
    zip_name = f'{customer_stem}documents.zip'

    entries: List[Tuple[str, str, str]] = []
    noc_records = _cgw_noc_records_for_api(item)
    if noc_records:
        for idx, rec in enumerate(noc_records, start=1):
            noc_url = (rec.get('document_url') or '').strip()
            if not noc_url:
                continue
            vf = (rec.get('valid_from') or '').replace('-', '')
            vu = (rec.get('valid_upto') or '').replace('-', '')
            period = f'{vf}-{vu}' if vf or vu else str(idx)
            entries.append((noc_url, f'{customer_stem}-noc-{period}', rec.get('file_name') or 'noc.pdf'))
    else:
        noc_url = (getattr(item, 'noc_document_url', None) or '').strip()
        if noc_url:
            entries.append((noc_url, f'{customer_stem}-noc', 'noc.pdf'))

    buckets = _cgw_media_buckets_for_api(item)
    for category, files in buckets.items():
        suffix = _cgw_attachment_suffix_for_category(category)
        for idx, att in enumerate(files or [], start=1):
            file_name = (att.get('file_name') or '').strip()
            ext = Path(file_name).suffix or Path(urlparse(att.get('url') or '').path).suffix or '.bin'
            base = f'{customer_stem}-{suffix}'
            if idx > 1:
                base = f'{base}_{idx}'
            entries.append((att.get('url') or '', base, file_name or f'{base}{ext}'))

    if not entries:
        raise HTTPException(status_code=400, detail='No attachments found for this record')

    used_names: set = set()
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, mode='w', compression=zipfile.ZIP_DEFLATED) as zf:
        for file_url, preferred_base, fallback_name in entries:
            if not file_url:
                continue
            try:
                file_bytes = _cgw_read_attachment_bytes(file_url)
            except Exception:
                continue
            ext = Path(fallback_name).suffix or Path(urlparse(file_url).path).suffix or '.bin'
            zip_entry = f'{preferred_base}{ext}'
            name_try = zip_entry
            dup = 2
            while name_try in used_names:
                name_try = f'{preferred_base}_{dup}{ext}'
                dup += 1
            used_names.add(name_try)
            zf.writestr(name_try, file_bytes)

    if not used_names:
        raise HTTPException(status_code=400, detail='No downloadable attachments found')

    zip_buffer.seek(0)
    return StreamingResponse(
        zip_buffer,
        media_type='application/zip',
        headers={'Content-Disposition': f'attachment; filename="{zip_name}"'},
    )


@api_router.delete('/cgw-flow-metres/{inventory_id}')
def delete_cgw_flow_metre(inventory_id: str, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    item = db.query(CGWFlowMetreModel).filter(CGWFlowMetreModel.id == inventory_id).first()
    if not item:
        raise HTTPException(status_code=404, detail='Inventory item not found')

    is_draft = str(item.status or '').strip().lower() == 'draft'
    owner_name = (item.created_by_name or '').strip().lower()
    my_name = (current_user.name or '').strip().lower()
    can_delete_own_draft = (
        is_draft
        and can_manage_cgw(current_user, db)
        and (not owner_name or owner_name == my_name)
    )
    if not can_delete_cgw(current_user) and not can_delete_own_draft:
        raise HTTPException(status_code=403, detail='Not authorized')

    _cgw_delete_all_record_attachments(item)
    db.delete(item)
    db.commit()

    return {'message': 'Inventory item deleted successfully'}


class CGWRenewalDigestSettingsResponse(BaseModel):
    notification_email: Optional[str] = None
    enabled: bool = False
    schedule_timezone: str = ATTENDANCE_TZ_NAME


class CGWRenewalDigestSettingsUpdate(BaseModel):
    notification_email: Optional[str] = None
    enabled: Optional[bool] = None


@api_router.get('/settings/cgw-renewal-digest', response_model=CGWRenewalDigestSettingsResponse)
def get_cgw_renewal_digest_settings(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not can_manage_cgw(current_user, db):
        raise HTTPException(status_code=403, detail='Not authorized')
    email = (app_setting_get(db, SETTING_CGW_DIGEST_EMAIL) or '').strip() or None
    en = (app_setting_get(db, SETTING_CGW_DIGEST_ENABLED) or '0').strip().lower()
    enabled = en in ('1', 'true', 'yes', 'on')
    return CGWRenewalDigestSettingsResponse(
        notification_email=email,
        enabled=enabled,
        schedule_timezone=ATTENDANCE_TZ_NAME,
    )


@api_router.put('/settings/cgw-renewal-digest', response_model=CGWRenewalDigestSettingsResponse)
def update_cgw_renewal_digest_settings(
    data: CGWRenewalDigestSettingsUpdate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not can_manage_cgw(current_user, db):
        raise HTTPException(status_code=403, detail='Not authorized')
    payload = data.model_dump(exclude_unset=True)
    if 'notification_email' in payload:
        cleaned = (payload['notification_email'] or '').strip()
        if cleaned:
            try:
                from pydantic import TypeAdapter
                TypeAdapter(EmailStr).validate_python(cleaned)
            except Exception:
                raise HTTPException(status_code=422, detail='Invalid notification email address')
            app_setting_set(db, SETTING_CGW_DIGEST_EMAIL, cleaned)
        else:
            app_setting_set(db, SETTING_CGW_DIGEST_EMAIL, '')
    if 'enabled' in payload and payload['enabled'] is not None:
        app_setting_set(db, SETTING_CGW_DIGEST_ENABLED, '1' if payload['enabled'] else '0')
    return get_cgw_renewal_digest_settings(current_user=current_user, db=db)


@api_router.post('/settings/cgw-renewal-digest/run-now')
def run_cgw_renewal_digest_now(current_user: UserModel = Depends(get_current_user)):
    """Manually trigger the digest (Admin/HR).

    Does not require "Enable daily digest" so you can test SMTP and recipient settings.
    If there are no past-due rows, still sends a short verification email when SMTP is OK.
    """
    if not can_manage_cgw(current_user, db):
        raise HTTPException(status_code=403, detail='Not authorized')
    result = run_cgw_renewal_digest_job(require_enabled=False, send_empty_digest=True)
    return result


@api_router.post('/cgw-flow-metres/{inventory_id}/upload-certificate')
def upload_calibration_certificate(
    inventory_id: str,
    file: UploadFile = File(...),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    if not can_manage_cgw(current_user, db):
        raise HTTPException(status_code=403, detail='Not authorized')
    
    item = db.query(CGWFlowMetreModel).filter(CGWFlowMetreModel.id == inventory_id).first()
    if not item:
        raise HTTPException(status_code=404, detail='Inventory item not found')
    
    # Upload to S3 or local storage
    try:
        file_data = file.file.read()
        file_name = f"certificates/{inventory_id}/{file.filename}"
        
        if USE_S3:
            s3_client.put_object(
                Bucket=S3_BUCKET_NAME,
                Key=file_name,
                Body=file_data,
                ContentType=file.content_type
            )
            file_url = f"s3://{S3_BUCKET_NAME}/{file_name}"
        else:
            cert_path = UPLOAD_DIR / file_name
            cert_path.parent.mkdir(parents=True, exist_ok=True)
            with open(cert_path, 'wb') as f:
                f.write(file_data)
            file_url = f"uploads/{file_name}"
        
        item.calibration_certificate = file_url
        item.updated_at = datetime.now(timezone.utc)
        db.commit()
        
        return {'file_url': file_url, 'message': 'Certificate uploaded successfully'}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f'Upload failed: {str(e)}')

@api_router.post('/cgw-flow-metres/import/excel')
def import_cgw_from_excel(
    file: UploadFile = File(...),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Import CGW Flow Metre items from Excel file"""
    if not is_admin_user(current_user):
        raise HTTPException(status_code=403, detail='Only an administrator can import CGWA records')
    
    try:
        # Read Excel file. This workbook uses a two-row header where
        # "TELEMETRIC SYSTEM" expands into PRODUCT CODE / MODEL NO.
        contents = file.file.read()
        df = pd.read_excel(io.BytesIO(contents))
        df.columns = [str(col).strip() for col in df.columns]
        df = df.rename(columns={
            'Unnamed: 7': 'MODEL NO',
            'Unnamed: 20': 'EXTRA_NOTES',
        })

        # Drop the second header row embedded inside the sheet body.
        if not df.empty and str(df.iloc[0].get('TELEMETRIC SYSTEM', '')).strip().upper() == 'PRODUCT CODE':
            df = df.iloc[1:].copy()

        inherited_columns = [
            'SL NO',
            'CUSTOMER NAME',
            'LOCATION',
            'CONTACT PERSON',
            'SYSTEM MOBILE NUMBER',
            'PERSON MOBILE NUMBER',
            'EMAIL ID',
            'DATE OF COMMISSONING',
            'URL LINK',
            'USER ID',
            'PASSWORD',
            'STATUS',
            'RENEWAL DATE WILL BE',
            'REVIEW',
            'CALIBARATION CERTIFICATE',
        ]
        for col in inherited_columns:
            if col in df.columns:
                df[col] = df[col].ffill()

        def clean_cell(value):
            if pd.isna(value):
                return None
            text_value = str(value).strip()
            return text_value or None

        def clean_date(value):
            if pd.isna(value):
                return None
            if isinstance(value, pd.Timestamp):
                return value.strftime('%Y-%m-%d')
            text_value = str(value).strip()
            if not text_value:
                return None
            parsed = pd.to_datetime(text_value, errors='coerce')
            if pd.isna(parsed):
                return text_value
            return parsed.strftime('%Y-%m-%d')

        def normalize_status(value: Optional[str]) -> str:
            """
            Excel has values like 'ACTIVE', 'INACTIVE', '3 INACTIVE', notes, etc.
            Normalize to the UI-friendly values.
            """
            if not value:
                return 'Active'
            s = str(value).strip().lower()
            if 'inactive' in s:
                return 'Inactive'
            if 'maint' in s:
                return 'Maintenance'
            if 'active' in s:
                return 'Active'
            return str(value).strip() or 'Active'

        max_cust_num = db.query(
            func.max(cast(func.substr(CustomerModel.customer_id, 5), Integer))
        ).scalar()
        next_cust_num = (max_cust_num or 0) + 1
        import_ids_by_customer: Dict[str, List[str]] = {}
        import_all_ids: List[str] = []

        imported_count = 0
        failed_count = 0
        errors = []
        
        for index, row in df.iterrows():
            try:
                customer_name = clean_cell(row.get('CUSTOMER NAME'))
                if not customer_name:
                    errors.append(f"Row {index + 2}: Missing customer name")
                    failed_count += 1
                    continue
                
                customer = db.query(CustomerModel).filter(
                    CustomerModel.company_name == customer_name
                ).first()

                if not customer:
                    customer = CustomerModel(
                        customer_id=f'CUST{str(next_cust_num).zfill(5)}',
                        company_name=customer_name,
                        contact_person_name=clean_cell(row.get('CONTACT PERSON')) or customer_name,
                        phone=clean_cell(row.get('PERSON MOBILE NUMBER')),
                        email=clean_cell(row.get('EMAIL ID')),
                        address_line=clean_cell(row.get('LOCATION')),
                        status='Active',
                        entity_type=0,
                    )
                    next_cust_num += 1
                    db.add(customer)
                    db.flush()

                cust_key = customer.id
                extra_for_cust = import_ids_by_customer.get(cust_key, [])
                inv_id = _allocate_cgwa_inventory_ids(
                    db,
                    cust_key,
                    1,
                    extra_customer_ids=extra_for_cust,
                    extra_all_ids=import_all_ids,
                )[0]
                import_ids_by_customer.setdefault(cust_key, []).append(inv_id)
                import_all_ids.append(inv_id)

                data = {
                    'inventory_id': inv_id,
                    'customer_id': customer.id,
                    'customer_name': customer_name,
                    'location': clean_cell(row.get('LOCATION')),
                    'contact_person': clean_cell(row.get('CONTACT PERSON')),
                    'equipment_name': clean_cell(row.get('NAME OF EQUIPMENT')),
                    'flowmeter_details': clean_cell(row.get('FLOWMETER/PIEZOMETER DETAILS')),
                    'product_code': clean_cell(row.get('TELEMETRIC SYSTEM')),
                    'model_no': clean_cell(row.get('MODEL NO')),
                    'system_mobile_number': clean_cell(row.get('SYSTEM MOBILE NUMBER')),
                    'person_mobile_number': clean_cell(row.get('PERSON MOBILE NUMBER')),
                    'email_id': clean_cell(row.get('EMAIL ID')),
                    'date_of_commissioning': clean_date(row.get('DATE OF COMMISSONING')),
                    'url_link': clean_cell(row.get('URL LINK')),
                    'user_id': clean_cell(row.get('USER ID')),
                    'password': clean_cell(row.get('PASSWORD')),
                    'status': normalize_status(clean_cell(row.get('STATUS'))),
                    'renewal_date': clean_date(row.get('RENEWAL DATE WILL BE')),
                    'review': clean_cell(row.get('REVIEW')),
                    'calibration_certificate': clean_cell(row.get('CALIBARATION CERTIFICATE')),
                    'remarks': clean_cell(row.get('REMARKS')) or clean_cell(row.get('EXTRA_NOTES')),
                }

                new_item = CGWFlowMetreModel(**data)
                db.add(new_item)
                imported_count += 1
                
            except Exception as e:
                errors.append(f"Row {index + 2}: {str(e)}")
                failed_count += 1
                continue
        
        # Commit all items at once
        try:
            db.commit()
        except Exception as e:
            db.rollback()
            raise HTTPException(status_code=400, detail=f'Database error: {str(e)}')
        
        return {
            'message': 'Import completed',
            'imported': imported_count,
            'failed': failed_count,
            'errors': errors if errors else []
        }
        
    except Exception as e:
        raise HTTPException(status_code=400, detail=f'Import failed: {str(e)}')

# ============= TASKS =============

@api_router.post('/tasks', response_model=Task)
def create_task(task_data: TaskCreate, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    # Any authenticated user can create tasks (no role restrictions)
    
    # Validate due date is not in the past
    due_date_obj = datetime.strptime(task_data.due_date, '%Y-%m-%d')
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    if due_date_obj < today:
        raise HTTPException(status_code=400, detail='Due date cannot be in the past')
    
    # Generate task_id
    max_task_num = db.query(
        func.max(cast(func.substr(TaskModel.task_id, 5), Integer))
    ).scalar()
    next_task_num = (max_task_num or 0) + 1
    task_id = f'TASK{str(next_task_num).zfill(5)}'
    
    # Verify assigned employee exists and get their employee_id
    # task_data.assigned_to_employee_id could be either the employee's id (UUID) or employee_id (human-readable)
    employee = db.query(EmployeeModel).filter(
        (EmployeeModel.id == task_data.assigned_to_employee_id) |
        (EmployeeModel.employee_id == task_data.assigned_to_employee_id)
    ).first()
    if not employee:
        raise HTTPException(status_code=404, detail='Assigned employee not found')
    
    # Convert estimated time from hours (API) to minutes (DB)
    estimated_minutes = None
    if task_data.estimated_time_hours is not None:
        try:
            estimated_minutes = int(task_data.estimated_time_hours * 60)
        except (TypeError, ValueError):
            estimated_minutes = None

    new_task = TaskModel(
        task_id=task_id,
        title=task_data.title,
        description=task_data.description,
        # Priority is no longer part of the create API; default DB value will be used
        assigned_to_employee_id=employee.employee_id,  # Use human-readable employee_id
        assigned_to_name=employee.name,
        created_by_employee_id=current_user.employee_id,
        created_by_name=current_user.name,
        due_date=task_data.due_date,
        estimated_time_minutes=estimated_minutes,
        status='Pending'
    )
    
    db.add(new_task)
    db.commit()
    db.refresh(new_task)

    _notify_task_assigned_telegram(db, new_task, current_user.name)

    return new_task

@api_router.post('/tasks/{task_id}/upload-attachment')
def upload_task_attachment(
    task_id: str,
    file: UploadFile = File(...),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Upload attachment to S3 for a task"""
    task = db.query(TaskModel).filter(TaskModel.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    
    # Check authorization - only manager/admin or task assignee can upload
    is_assignee = task.assigned_to_employee_id == current_user.employee_id
    is_creator = task.created_by_employee_id == current_user.employee_id
    is_admin = current_user.role in ['Admin', 'Manager']
    
    if not (is_assignee or is_creator or is_admin):
        raise HTTPException(status_code=403, detail='Not authorized to upload attachment for this task')
    
    try:
        # Read file content
        file_content = file.file.read()
        filename = file.filename or 'attachment'
        
        # Upload to S3 (required, no local fallback)
        attachment_url = upload_to_s3(file_content, filename, folder='tasks')
        
        if not attachment_url:
            raise HTTPException(
                status_code=503,
                detail='File upload service is temporarily unavailable. Please try again in a few moments.'
            )
        
        # Delete old attachment from S3 if it exists
        if task.attachment_path:
            delete_from_s3(task.attachment_path)
        
        task.attachment_path = attachment_url
        db.commit()
        db.refresh(task)
        
        return {'attachment_url': attachment_url, 'message': 'Attachment uploaded successfully'}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@api_router.get('/tasks/board', response_model=TaskBoardView)
def get_tasks_board(
    search: Optional[str] = None,
    employee_id: Optional[str] = None,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get tasks grouped by status for Kanban board view."""
    # Define the order of statuses
    status_order = ['Pending', 'In Progress', 'Completed', 'Overdue']
    
    # Auto-update overdue tasks
    today = datetime.now().strftime('%Y-%m-%d')
    overdue_tasks = db.query(TaskModel).filter(
        (TaskModel.due_date < today) &
        (TaskModel.status != 'Completed') &
        (TaskModel.status != 'Overdue')
    ).all()
    
    for task in overdue_tasks:
        task.status = 'Overdue'
    
    db.commit()
    
    # Build base query
    query = db.query(TaskModel)
    
    # If employee, filter to own tasks
    if current_user.role == 'Employee':
        query = query.filter(TaskModel.assigned_to_employee_id == current_user.employee_id)
    # If admin/manager with employee filter, apply it
    elif employee_id:
        query = query.filter(TaskModel.assigned_to_employee_id == employee_id)
    
    # Apply search filter
    if search:
        query = query.filter(
            (TaskModel.title.ilike(f'%{search}%')) |
            (TaskModel.description.ilike(f'%{search}%'))
        )
    
    all_tasks = query.all()
    
    # Count user's assigned tasks
    user_task_count = len([t for t in all_tasks if t.assigned_to_employee_id == current_user.employee_id])
    
    # Group tasks by status and convert to Pydantic models
    columns = []
    for status in status_order:
        status_tasks_models = [t for t in all_tasks if t.status == status]
        # Convert SQLAlchemy models to Pydantic models
        status_tasks = [Task.model_validate(t) for t in status_tasks_models]
        column = TaskBoardColumn(
            status=status,
            tasks=status_tasks,
            count=len(status_tasks)
        )
        columns.append(column)
    
    return TaskBoardView(
        columns=columns,
        total_tasks=len(all_tasks),
        user_tasks=user_task_count
    )

@api_router.get('/tasks/dashboard', response_model=TaskDashboard)
def get_tasks_dashboard(
    employee_id: Optional[str] = None,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get task dashboard with statistics for all employees or specific employee."""
    # Check permission - only admin/manager can view dashboard
    if current_user.role not in ['Admin', 'Manager']:
        raise HTTPException(status_code=403, detail='Not authorized to view dashboard')
    
    # Auto-update overdue tasks
    today = datetime.now().strftime('%Y-%m-%d')
    overdue_tasks = db.query(TaskModel).filter(
        (TaskModel.due_date < today) &
        (TaskModel.status != 'Completed') &
        (TaskModel.status != 'Overdue')
    ).all()
    
    for task in overdue_tasks:
        task.status = 'Overdue'
    
    db.commit()
    
    # Get all tasks
    all_tasks = db.query(TaskModel).all()
    
    # Count tasks by status
    pending_count = len([t for t in all_tasks if t.status == 'Pending'])
    in_progress_count = len([t for t in all_tasks if t.status == 'In Progress'])
    completed_count = len([t for t in all_tasks if t.status == 'Completed'])
    overdue_count = len([t for t in all_tasks if t.status == 'Overdue'])
    
    # Get unique employees and their stats
    employees_data = {}
    for task in all_tasks:
        emp_id = task.assigned_to_employee_id
        if emp_id not in employees_data:
            employees_data[emp_id] = {
                'employee_id': emp_id,
                'name': task.assigned_to_name,
                'total': 0,
                'pending': 0,
                'in_progress': 0,
                'completed': 0,
                'overdue': 0,
                'completion_percentages': []
            }
        
        employees_data[emp_id]['total'] += 1
        if task.status == 'Pending':
            employees_data[emp_id]['pending'] += 1
        elif task.status == 'In Progress':
            employees_data[emp_id]['in_progress'] += 1
        elif task.status == 'Completed':
            employees_data[emp_id]['completed'] += 1
        elif task.status == 'Overdue':
            employees_data[emp_id]['overdue'] += 1
        
        employees_data[emp_id]['completion_percentages'].append(task.completion_percentage or 0)
    
    # Build employee stats list
    employee_stats = []
    for emp_id, data in employees_data.items():
        avg_completion = sum(data['completion_percentages']) / len(data['completion_percentages']) if data['completion_percentages'] else 0
        employee_stats.append(EmployeeDashboardStats(
            name=data['name'],
            employee_id=emp_id,
            total_tasks=data['total'],
            pending=data['pending'],
            in_progress=data['in_progress'],
            completed=data['completed'],
            overdue=data['overdue'],
            avg_completion_percentage=avg_completion
        ))
    
    # Sort by name
    employee_stats.sort(key=lambda x: x.name)
    
    # If specific employee filter is applied, get their tasks
    filtered_tasks = None
    if employee_id:
        filtered_tasks = [Task.model_validate(t) for t in all_tasks if t.assigned_to_employee_id == employee_id]
    
    return TaskDashboard(
        total_tasks=len(all_tasks),
        pending_count=pending_count,
        in_progress_count=in_progress_count,
        completed_count=completed_count,
        overdue_count=overdue_count,
        employees=employee_stats,
        tasks=filtered_tasks
    )

@api_router.get('/tasks', response_model=List[Task])
def get_tasks(
    filter_type: Optional[str] = None,  # today, tomorrow, overdue, completed, my_tasks
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get tasks. Employees see their own tasks; Managers/Admins see all or filtered tasks."""
    # Auto-update overdue tasks
    today = datetime.now().strftime('%Y-%m-%d')
    overdue_tasks = db.query(TaskModel).filter(
        (TaskModel.due_date < today) &
        (TaskModel.status != 'Completed') &
        (TaskModel.status != 'Overdue')
    ).all()
    
    for task in overdue_tasks:
        task.status = 'Overdue'
    
    db.commit()
    
    query = db.query(TaskModel)
    
    # If employee, filter to own tasks
    if current_user.role == 'Employee':
        query = query.filter(TaskModel.assigned_to_employee_id == current_user.employee_id)
    
    # Apply filter
    tomorrow = (datetime.now() + timedelta(days=1)).strftime('%Y-%m-%d')
    
    if filter_type == 'today':
        query = query.filter(TaskModel.due_date == today)
    elif filter_type == 'tomorrow':
        query = query.filter(TaskModel.due_date == tomorrow)
    elif filter_type == 'overdue':
        query = query.filter(
            (TaskModel.due_date < today) &
            (TaskModel.status.in_(['Pending', 'In Progress', 'Overdue']))
        )
    elif filter_type == 'completed':
        query = query.filter(TaskModel.status == 'Completed')
    
    tasks = query.order_by(TaskModel.due_date, TaskModel.priority.desc()).all()
    
    return tasks


@api_router.delete('/tasks/clear-all')
def clear_all_tasks(current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    """Delete every Tasks-screen record and related comments, time logs, attachments, and approvals. Admin only."""
    if not is_admin_user(current_user):
        raise HTTPException(status_code=403, detail='Not authorized')
    deleted = {
        'task_attachments': db.query(TaskAttachmentModel).delete(),
        'task_time_logs': db.query(TaskTimeLogModel).delete(),
        'task_comments': db.query(TaskCommentModel).delete(),
        'task_approvals': db.query(TaskApprovalModel).delete(),
        'tasks': db.query(TaskModel).delete(),
    }
    db.commit()
    total = sum(deleted.values())
    logging.info('Admin %s cleared all tasks: %s', current_user.email, deleted)
    return {
        'message': f'Deleted {deleted["tasks"]} task(s) and {total} related row(s).',
        'deleted': deleted,
    }


@api_router.get('/tasks/{task_id}', response_model=Task)
def get_task(task_id: str, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    task = db.query(TaskModel).filter(TaskModel.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    
    # Check permission to view
    if current_user.role == 'Employee' and task.assigned_to_employee_id != current_user.employee_id:
        raise HTTPException(status_code=403, detail='Not authorized to view this task')
    
    return task

@api_router.put('/tasks/{task_id}', response_model=Task)
def update_task(task_id: str, task_data: TaskUpdate, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    task = db.query(TaskModel).filter(TaskModel.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    
    # Allow updates by: Admin, Manager, creator, or assignee
    is_creator = task.created_by_employee_id == current_user.employee_id
    is_assignee = task.assigned_to_employee_id == current_user.employee_id
    is_admin_or_manager = can_manage_any_record(current_user) or user_has_role(current_user, 'Manager')
    
    if not (is_admin_or_manager or is_creator or is_assignee):
        raise HTTPException(status_code=403, detail='Not authorized to update this task')

    previous_assignee_id = task.assigned_to_employee_id
    
    # Update fields
    if task_data.title is not None:
        task.title = task_data.title
    if task_data.description is not None:
        task.description = task_data.description
    if task_data.assigned_to_employee_id is not None:
        employee = db.query(EmployeeModel).filter(
            (EmployeeModel.id == task_data.assigned_to_employee_id) |
            (EmployeeModel.employee_id == task_data.assigned_to_employee_id)
        ).first()
        if not employee:
            raise HTTPException(status_code=404, detail='Assigned employee not found')
        task.assigned_to_employee_id = employee.employee_id  # Use human-readable employee_id
        task.assigned_to_name = employee.name
    if task_data.due_date is not None:
        task.due_date = task_data.due_date
    if task_data.status is not None:
        task.status = task_data.status
        if task_data.status == 'Completed':
            task.completed_at = datetime.now()
    # Convert estimated time from hours (API) to minutes (DB)
    if task_data.estimated_time_hours is not None:
        try:
            task.estimated_time_minutes = int(task_data.estimated_time_hours * 60)
        except (TypeError, ValueError):
            task.estimated_time_minutes = None
    if task_data.actual_time_minutes is not None:
        task.actual_time_minutes = task_data.actual_time_minutes
    if task_data.completion_notes is not None:
        task.completion_notes = task_data.completion_notes
    if task_data.completion_percentage is not None:
        task.completion_percentage = task_data.completion_percentage
    
    task.updated_at = datetime.now()
    db.commit()
    db.refresh(task)

    if task_data.assigned_to_employee_id is not None:
        _notify_task_assigned_telegram(
            db,
            task,
            current_user.name,
            previous_assignee_id=previous_assignee_id,
        )
    
    return task

@api_router.delete('/tasks/{task_id}')
def delete_task(task_id: str, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    task = db.query(TaskModel).filter(TaskModel.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    
    # Allow deletion by: Admin, Manager, or the creator of the task
    is_creator = task.created_by_employee_id == current_user.employee_id
    is_admin_or_manager = can_manage_any_record(current_user) or user_has_role(current_user, 'Manager')
    
    if not (is_admin_or_manager or is_creator):
        raise HTTPException(status_code=403, detail='Not authorized to delete this task')
    
    db.delete(task)
    db.commit()
    
    return {'message': 'Task deleted successfully'}

@api_router.put('/tasks/{task_id}/status')
def change_task_status(
    task_id: str,
    status_data: TaskStatusChange,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Quick status change endpoint for Kanban board drag-and-drop."""
    task = db.query(TaskModel).filter(TaskModel.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    
    # Check permission - assignee can update their own task, manager/admin can update any
    is_assignee = task.assigned_to_employee_id == current_user.employee_id
    is_admin_or_manager = current_user.role in ['Admin', 'Manager']
    
    if not (is_assignee or is_admin_or_manager):
        raise HTTPException(status_code=403, detail='Not authorized to update this task')
    
    # Update status
    task.status = status_data.status
    if status_data.status == 'Completed':
        task.completed_at = datetime.now()
    if status_data.completion_notes is not None:
        task.completion_notes = status_data.completion_notes
    if status_data.actual_time_minutes is not None:
        task.actual_time_minutes = status_data.actual_time_minutes
    
    task.updated_at = datetime.now()
    db.commit()
    db.refresh(task)
    
    return task

@api_router.post('/tasks/{task_id}/mark-in-progress')
def mark_task_in_progress(task_id: str, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    """Employee marks task as In Progress"""
    task = db.query(TaskModel).filter(TaskModel.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    
    if task.assigned_to_employee_id != current_user.employee_id:
        raise HTTPException(status_code=403, detail='Not authorized')
    
    task.status = 'In Progress'
    task.updated_at = datetime.now()
    db.commit()
    db.refresh(task)
    
    return task

@api_router.post('/tasks/{task_id}/complete')
def complete_task(task_id: str, completion_data: TaskUpdate, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    """Employee marks task as Completed"""
    task = db.query(TaskModel).filter(TaskModel.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    
    if task.assigned_to_employee_id != current_user.employee_id:
        raise HTTPException(status_code=403, detail='Not authorized')
    
    task.status = 'Completed'
    if completion_data.completion_notes:
        task.completion_notes = completion_data.completion_notes
    if completion_data.actual_time_minutes:
        task.actual_time_minutes = completion_data.actual_time_minutes
    task.completed_at = datetime.now()
    task.updated_at = datetime.now()
    db.commit()
    db.refresh(task)
    
    return task

@api_router.post('/tasks/{task_id}/update-completion')
def update_task_completion(task_id: str, completion_data: TaskUpdate, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    """Employee updates task completion notes and hours - can be called at any time"""
    task = db.query(TaskModel).filter(TaskModel.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    
    if task.assigned_to_employee_id != current_user.employee_id:
        raise HTTPException(status_code=403, detail='Not authorized')
    
    # Allow updating notes and hours for assigned tasks
    if completion_data.completion_notes is not None:
        task.completion_notes = completion_data.completion_notes
    if completion_data.actual_time_minutes is not None:
        task.actual_time_minutes = completion_data.actual_time_minutes
    
    task.updated_at = datetime.now()
    db.commit()
    db.refresh(task)
    
    return task

@api_router.post('/tasks/{task_id}/request-carryforward')
def request_task_carryforward(task_id: str, approval_data: TaskApprovalRequest, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    """Employee requests to carry forward task to next day"""
    task = db.query(TaskModel).filter(TaskModel.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    
    if task.assigned_to_employee_id != current_user.employee_id:
        raise HTTPException(status_code=403, detail='Not authorized')
    
    # Check if already has pending approval
    existing_approval = db.query(TaskApprovalModel).filter(
        TaskApprovalModel.task_id == task_id,
        TaskApprovalModel.status == 'Pending'
    ).first()
    if existing_approval:
        raise HTTPException(status_code=400, detail='Task already has a pending approval request')
    
    task.status = 'Approval Pending'
    
    approval = TaskApprovalModel(
        task_id=task_id,
        request_type='carry_forward',
        requested_by_employee_id=current_user.employee_id,
        requested_by_name=current_user.name,
        reason=approval_data.reason
    )
    
    task.updated_at = datetime.now()
    db.add(approval)
    db.commit()
    db.refresh(task)
    
    return task

@api_router.get('/tasks/approvals/pending', response_model=List[TaskApproval])
def get_pending_approvals(current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    """Get pending task approvals for manager"""
    if current_user.role not in ['Admin', 'Manager']:
        raise HTTPException(status_code=403, detail='Not authorized')
    
    approvals = db.query(TaskApprovalModel).filter(
        TaskApprovalModel.status == 'Pending'
    ).order_by(TaskApprovalModel.requested_at.desc()).all()
    
    return approvals

@api_router.post('/task-approvals/{approval_id}/decide')
def decide_task_approval(approval_id: str, decision: TaskApprovalAction, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    """Approve or reject task carryforward request"""
    if current_user.role not in ['Admin', 'Manager']:
        raise HTTPException(status_code=403, detail='Not authorized')
    
    approval = db.query(TaskApprovalModel).filter(TaskApprovalModel.id == approval_id).first()
    if not approval:
        raise HTTPException(status_code=404, detail='Approval request not found')
    
    task = db.query(TaskModel).filter(TaskModel.id == approval.task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    
    approval.status = decision.status
    approval.approver_id = current_user.id
    approval.approver_name = current_user.name
    approval.approved_at = datetime.now()
    approval.approval_comment = decision.approval_comment
    
    if decision.status == 'Approved':
        # Shift due date to next day
        current_due_date = datetime.strptime(task.due_date, '%Y-%m-%d')
        new_due_date = (current_due_date + timedelta(days=1)).strftime('%Y-%m-%d')
        
        task.due_date = new_due_date
        task.status = 'Pending'
        approval.new_due_date = new_due_date
    else:  # Rejected
        task.status = 'Overdue'
    
    task.updated_at = datetime.now()
    db.commit()
    
    return {'message': f'Task approval {decision.status.lower()}', 'approval': approval}

# ============= TASK COMMENTS =============

@api_router.get('/tasks/{task_id}/comments', response_model=List[TaskComment])
def get_task_comments(
    task_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get all comments for a task"""
    task = db.query(TaskModel).filter(TaskModel.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    
    comments = db.query(TaskCommentModel).filter(
        TaskCommentModel.task_id == task.task_id
    ).order_by(TaskCommentModel.created_at.desc()).all()
    
    return [TaskComment.model_validate(c) for c in comments]

@api_router.post('/tasks/{task_id}/comments', response_model=TaskComment)
def add_task_comment(
    task_id: str,
    comment: TaskCommentCreate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Add a comment to a task"""
    task = db.query(TaskModel).filter(TaskModel.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    
    new_comment = TaskCommentModel(
        task_id=task.task_id,
        author_employee_id=current_user.employee_id,
        author_name=current_user.name,
        content=comment.content
    )
    
    db.add(new_comment)
    db.commit()
    db.refresh(new_comment)
    
    return TaskComment.model_validate(new_comment)

# ============= TASK TIME LOGS =============

@api_router.get('/tasks/{task_id}/time-logs', response_model=List[TaskTimeLog])
def get_task_time_logs(
    task_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get all time logs for a task"""
    task = db.query(TaskModel).filter(TaskModel.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    
    logs = db.query(TaskTimeLogModel).filter(
        TaskTimeLogModel.task_id == task.task_id
    ).order_by(TaskTimeLogModel.created_at.desc()).all()
    
    return [TaskTimeLog.model_validate(log) for log in logs]

@api_router.post('/tasks/{task_id}/time-logs', response_model=TaskTimeLog)
def add_task_time_log(
    task_id: str,
    time_log: TaskTimeLogCreate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Log time spent on a task"""
    task = db.query(TaskModel).filter(TaskModel.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    
    new_log = TaskTimeLogModel(
        task_id=task.task_id,
        logged_by_employee_id=current_user.employee_id,
        logged_by_name=current_user.name,
        time_spent_minutes=time_log.time_spent_minutes,
        description=time_log.description,
        log_date=time_log.log_date
    )
    
    db.add(new_log)
    db.commit()
    db.refresh(new_log)
    
    return TaskTimeLog.model_validate(new_log)

# ============= TASK ATTACHMENTS =============

@api_router.get('/tasks/{task_id}/attachments', response_model=List[TaskAttachment])
def get_task_attachments(
    task_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get all attachments for a task"""
    task = db.query(TaskModel).filter(TaskModel.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    
    attachments = db.query(TaskAttachmentModel).filter(
        TaskAttachmentModel.task_id == task.task_id
    ).order_by(TaskAttachmentModel.created_at.desc()).all()
    
    return [TaskAttachment.model_validate(att) for att in attachments]

@api_router.post('/tasks/{task_id}/attachments')
def add_task_attachment(
    task_id: str,
    file: UploadFile = File(...),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Upload an attachment to a task"""
    task = db.query(TaskModel).filter(TaskModel.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    
    try:
        # Read file content
        file_content = file.file.read()
        filename = file.filename or 'attachment'
        
        # Upload to S3 (required, no local fallback)
        attachment_url = upload_to_s3(file_content, filename, folder='task_attachments')
        
        if not attachment_url:
            raise HTTPException(
                status_code=503,
                detail='File upload service is temporarily unavailable. Please try again in a few moments.'
            )
        
        # Determine file type
        file_ext = filename.split('.')[-1].lower() if '.' in filename else 'unknown'
        
        new_attachment = TaskAttachmentModel(
            task_id=task.task_id,
            uploaded_by_employee_id=current_user.employee_id,
            uploaded_by_name=current_user.name,
            file_name=filename,
            file_url=attachment_url,
            file_size=len(file_content),
            file_type=file_ext
        )
        
        db.add(new_attachment)
        db.commit()
        db.refresh(new_attachment)
        
        return TaskAttachment.model_validate(new_attachment)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@api_router.delete('/tasks/{task_id}/attachments/{attachment_id}')
def delete_task_attachment(
    task_id: str,
    attachment_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Delete an attachment from a task"""
    task = db.query(TaskModel).filter(TaskModel.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    
    attachment = db.query(TaskAttachmentModel).filter(
        TaskAttachmentModel.id == attachment_id,
        TaskAttachmentModel.task_id == task.task_id
    ).first()
    if not attachment:
        raise HTTPException(status_code=404, detail='Attachment not found')
    
    db.delete(attachment)
    db.commit()
    
    return {'message': 'Attachment deleted successfully'}

# ============= ATTENDANCE ROUTES =============


def finalize_stale_attendance_without_punch_out(db: Session) -> None:
    """Past calendar days with punch in but no punch out → Incomplete. Records with no punch_in → Absent."""
    today_str = attendance_local_date_str()
    stale = db.query(AttendanceModel).filter(
        AttendanceModel.date < today_str,
        AttendanceModel.punch_out.is_(None),
    ).all()
    changed = False
    for rec in stale:
        if rec.status == 'Leave':
            continue
        # If they have a punch_in but no punch_out, they started work but didn't finish → Incomplete
        # If they have NO punch_in, they didn't work at all → Absent
        if rec.punch_in is not None:
            # Has punch_in but no punch_out: keep as Incomplete (don't mark as Absent)
            if rec.status != 'Incomplete':
                rec.status = 'Incomplete'
                rec.is_active_session = 0
                changed = True
        else:
            # No punch_in and no punch_out: truly absent
            rec.status = 'Absent'
            rec.is_active_session = 0
            changed = True
    if changed:
        db.commit()


# Attendance punch thresholds (IST wall-clock, matches frontend attendanceRules.js)
ATTENDANCE_PUNCH_IN_ON_TIME_END = 9 * 60 + 15   # 9:15 AM
ATTENDANCE_PUNCH_IN_LATE_END = 10 * 60            # 10:00 AM — after = half day
ATTENDANCE_PUNCH_OUT_EARLY_BEFORE = 18 * 60 + 15  # 6:15 PM
ATTENDANCE_PUNCH_OUT_LATE_AFTER = 19 * 60 + 30    # 7:30 PM
ATTENDANCE_LATE_HOUR, ATTENDANCE_LATE_MINUTE = 9, 15


def _punch_hm_to_minutes(hour: int, minute: int) -> int:
    return hour * 60 + minute


def classify_punch_in_time(current_time: str) -> tuple:
    """Return (kind, minutes) — kind: on_time | late | half_day."""
    hour, minute = int(current_time.split(':')[0]), int(current_time.split(':')[1])
    mins = _punch_hm_to_minutes(hour, minute)
    if mins <= ATTENDANCE_PUNCH_IN_ON_TIME_END:
        return 'on_time', 0
    if mins <= ATTENDANCE_PUNCH_IN_LATE_END:
        pt = datetime.strptime(current_time, '%H:%M:%S')
        th = datetime.strptime('09:15:00', '%H:%M:%S')
        return 'late', int((pt - th).total_seconds() / 60)
    pt = datetime.strptime(current_time, '%H:%M:%S')
    th = datetime.strptime('10:00:00', '%H:%M:%S')
    return 'half_day', int((pt - th).total_seconds() / 60)


def classify_punch_out_time(current_time: str) -> tuple:
    """Return (kind, minutes) — kind: on_time | early | late."""
    hour, minute = int(current_time.split(':')[0]), int(current_time.split(':')[1])
    mins = _punch_hm_to_minutes(hour, minute)
    if mins < ATTENDANCE_PUNCH_OUT_EARLY_BEFORE:
        pt = datetime.strptime(current_time, '%H:%M:%S')
        th = datetime.strptime('18:15:00', '%H:%M:%S')
        return 'early', int((th - pt).total_seconds() / 60)
    if mins <= ATTENDANCE_PUNCH_OUT_LATE_AFTER:
        return 'on_time', 0
    pt = datetime.strptime(current_time, '%H:%M:%S')
    th = datetime.strptime('19:30:00', '%H:%M:%S')
    return 'late', int((pt - th).total_seconds() / 60)


def _punch_in_status_for_kind(kind: str) -> str:
    if kind == 'late':
        return 'Late'
    if kind == 'half_day':
        return 'Half Day'
    return 'Incomplete'


def _create_punch_in_approval_request(db, kind, attendance, employee, employee_id, current_time, today, minutes, reason):
    if kind == 'late':
        pending = db.query(LatePunchInRequestModel).filter(
            LatePunchInRequestModel.attendance_id == attendance.id,
            LatePunchInRequestModel.status == 'Pending',
        ).first()
        if pending:
            return pending
        req = LatePunchInRequestModel(
            attendance_id=attendance.id,
            employee_id=employee_id,
            employee_name=employee.name,
            punch_in_time=current_time,
            minutes_late=minutes,
            employee_reason=reason,
            punch_in_date=today,
            status='Pending',
        )
        db.add(req)
        db.flush()
        return req
    elif kind == 'half_day':
        pending = db.query(HalfDayPunchInRequestModel).filter(
            HalfDayPunchInRequestModel.attendance_id == attendance.id,
            HalfDayPunchInRequestModel.status == 'Pending',
        ).first()
        if pending:
            return pending
        req = HalfDayPunchInRequestModel(
            attendance_id=attendance.id,
            employee_id=employee_id,
            employee_name=employee.name,
            punch_in_time=current_time,
            minutes_after_threshold=minutes,
            employee_reason=reason,
            punch_in_date=today,
            status='Pending',
        )
        db.add(req)
        db.flush()
        return req
    return None


def _perform_attendance_punch(
    db: Session,
    employee_id: str,
    action: str,
    latitude: Optional[float] = None,
    longitude: Optional[float] = None,
    late_reason: Optional[str] = None,
    tour_place: Optional[str] = None,
    tour_reason: Optional[str] = None,
    actor_role: str = 'Employee',
) -> dict:
    """Core punch in/out logic, shared by the HTTP endpoint and the Telegram bot handler."""
    finalize_stale_attendance_without_punch_out(db)
    today = attendance_local_date_str()

    employee = db.query(EmployeeModel).filter(EmployeeModel.employee_id == employee_id).first()
    if not employee:
        raise HTTPException(status_code=404, detail='Employee not found')

    existing = db.query(AttendanceModel).filter(
        AttendanceModel.employee_id == employee_id,
        AttendanceModel.date == today
    ).first()

    current_time = attendance_local_now().strftime('%H:%M:%S')
    office = get_office_location(db)
    # Roles that can manage attendance from the grid (Admin, HR, Accountant)
    # should not be forced to send location for punch in/out.
    is_admin_hr_or_accountant = actor_role in ['Admin', 'HR', 'Accountant']
    # Employees must send location when office is configured
    if office is not None and not is_admin_hr_or_accountant:
        if latitude is None or longitude is None:
            raise HTTPException(
                status_code=400,
                detail='Location is required. Please enable location access to punch in/out.'
            )
    # Determine if this punch is at office or tour (only when location is provided and office is set)
    at_office = True
    if office is not None and latitude is not None and longitude is not None:
        at_office = is_within_office(db, latitude, longitude)

    if action == 'punch_in':
        if existing:
            # If they already have an active session, don't allow another punch in
            if existing.is_active_session == 1:
                raise HTTPException(status_code=400, detail='Already punched in today')
            # New session after a previous punch-out: update session start time and late rules
            punch_in_kind, minutes_offset = classify_punch_in_time(current_time)
            is_late = punch_in_kind == 'late'
            is_half_day = punch_in_kind == 'half_day'
            late_reason_in = (late_reason or '').strip()
            if punch_in_kind in ('late', 'half_day') and not late_reason_in:
                detail = 'Reason is required for half-day punch-in before approval can be requested' if is_half_day else 'Reason is required for late punch-in before approval can be requested'
                raise HTTPException(status_code=400, detail=detail)
            tour_place_in = (tour_place or '').strip()
            tour_reason_in = (tour_reason or '').strip()
            if not at_office and (not tour_place_in or not tour_reason_in):
                raise HTTPException(status_code=400, detail='Tour place and reason are required for tour punch-in')
            existing.punch_in = current_time
            existing.punch_in_lat = latitude
            existing.punch_in_lng = longitude
            existing.is_tour = 1 if not at_office else 0
            existing.tour_approval_status = 'pending' if not at_office else None
            existing.tour_place = tour_place_in if not at_office else None
            existing.tour_reason = tour_reason_in if not at_office else None
            existing.is_active_session = 1
            existing.status = _punch_in_status_for_kind(punch_in_kind)
            db.commit()
            db.refresh(existing)
            if punch_in_kind in ('late', 'half_day'):
                created_req = _create_punch_in_approval_request(
                    db, punch_in_kind, existing, employee, employee_id,
                    current_time, today, minutes_offset, late_reason_in
                )
                db.commit()
                if created_req is not None:
                    if punch_in_kind == 'late':
                        _notify_late_punch_in_approval(db, created_req)
                    else:
                        _notify_half_day_punch_in_approval(db, created_req)
            if not at_office and existing.tour_approval_status == 'pending':
                _notify_tour_approval(db, existing)
            return {
                'message': (
                    'Punched in again successfully (new session)' if at_office else 'Recorded as Tour (official travel). Pending approval from Admin/Manager.'
                ),
                'attendance': existing,
                'is_tour': not at_office,
                'is_new_session': True,
                'is_late': is_late,
                'is_half_day': is_half_day,
                'minutes_late': minutes_offset if punch_in_kind in ('late', 'half_day') else None,
            }
        
        # First punch in of the day
        punch_in_kind, minutes_offset = classify_punch_in_time(current_time)
        is_late = punch_in_kind == 'late'
        is_half_day = punch_in_kind == 'half_day'

        late_reason_first = (late_reason or '').strip()
        if punch_in_kind in ('late', 'half_day') and not late_reason_first:
            detail = 'Reason is required for half-day punch-in before approval can be requested' if is_half_day else 'Reason is required for late punch-in before approval can be requested'
            raise HTTPException(status_code=400, detail=detail)
        tour_place_first = (tour_place or '').strip()
        tour_reason_first = (tour_reason or '').strip()
        if not at_office and (not tour_place_first or not tour_reason_first):
            raise HTTPException(status_code=400, detail='Tour place and reason are required for tour punch-in')
        
        # On-time punch-in: day not complete until punch-out and approvals
        status = _punch_in_status_for_kind(punch_in_kind)
        
        new_attendance = AttendanceModel(
            employee_id=employee_id,
            employee_name=employee.name,
            date=today,
            punch_in=current_time,
            status=status,
            punch_in_lat=latitude,
            punch_in_lng=longitude,
            is_tour=1 if not at_office else 0,
            tour_approval_status='pending' if not at_office else None,
            tour_place=tour_place_first if not at_office else None,
            tour_reason=tour_reason_first if not at_office else None,
            is_active_session=1,
        )
        db.add(new_attendance)
        db.commit()
        db.refresh(new_attendance)
        
        # If late or half-day punch-in, create approval request
        if punch_in_kind in ('late', 'half_day'):
            created_req = _create_punch_in_approval_request(
                db, punch_in_kind, new_attendance, employee, employee_id,
                current_time, today, minutes_offset, late_reason_first
            )
            db.commit()
            if created_req is not None:
                if punch_in_kind == 'late':
                    _notify_late_punch_in_approval(db, created_req)
                else:
                    _notify_half_day_punch_in_approval(db, created_req)

        if not at_office and new_attendance.tour_approval_status == 'pending':
            _notify_tour_approval(db, new_attendance)

        approval_msg = ' Waiting for admin approval due to half-day punch-in.' if is_half_day else ' Waiting for admin approval due to late punch-in.' if is_late else ''
        return {
            'message': ('Punched in successfully.' + approval_msg) if at_office else 'Recorded as Tour (official travel). Pending approval from Admin/Manager.',
            'attendance': new_attendance,
            'is_tour': not at_office,
            'is_new_session': False,
            'is_late': is_late,
            'is_half_day': is_half_day,
            'minutes_late': minutes_offset if punch_in_kind in ('late', 'half_day') else None,
        }
    
    else:  # punch_out
        if not existing:
            raise HTTPException(status_code=400, detail='No punch in record found')
        if existing.is_active_session == 0:
            raise HTTPException(status_code=400, detail='Not currently punched in')
        
        # Check if work log has been submitted for today (for employees only, not admin)
        if actor_role == 'Employee':
            work_log_exists = db.query(DailyWorkLogModel).filter(
                DailyWorkLogModel.employee_id == employee_id,
                DailyWorkLogModel.log_date == today
            ).first()
            if not work_log_exists:
                raise HTTPException(
                    status_code=400, 
                    detail='Work log submission is mandatory before punch out. Please submit your work summary first.'
                )
        
        punch_out_kind, minutes_offset = classify_punch_out_time(current_time)
        is_early_punch_out = punch_out_kind == 'early'
        is_late_punch_out = punch_out_kind == 'late'
        late_reason_out = (late_reason or '').strip()
        if punch_out_kind in ('early', 'late') and not late_reason_out:
            detail = 'Reason is required for early punch-out before approval can be requested' if is_early_punch_out else 'Reason is required for late punch-out before approval can be requested'
            raise HTTPException(status_code=400, detail=detail)
        tour_place_out = (tour_place or '').strip()
        tour_reason_out = (tour_reason or '').strip()
        if not at_office and (not tour_place_out or not tour_reason_out):
            raise HTTPException(status_code=400, detail='Tour place and reason are required for tour punch-out')
        
        # Find the session number for this session
        last_session = db.query(AttendanceSessionModel).filter(
            AttendanceSessionModel.attendance_id == existing.id
        ).order_by(AttendanceSessionModel.session_number.desc()).first()
        
        session_number = (last_session.session_number + 1) if last_session else 1
        
        # Calculate this session's work hours
        punch_in_time = datetime.strptime(existing.punch_in, '%H:%M:%S')
        punch_out_time = datetime.strptime(current_time, '%H:%M:%S')
        work_hours = (punch_out_time - punch_in_time).total_seconds() / 3600
        
        # Create session record
        new_session = AttendanceSessionModel(
            attendance_id=existing.id,
            session_number=session_number,
            punch_in=existing.punch_in,
            punch_out=current_time,
            work_hours=round(work_hours, 2),
            punch_in_lat=existing.punch_in_lat,
            punch_in_lng=existing.punch_in_lng,
            punch_out_lat=latitude,
            punch_out_lng=longitude,
            is_tour=existing.is_tour,
            tour_approval_status=existing.tour_approval_status,
        )
        db.add(new_session)
        
        # Update attendance record - set status based on late punch-out
        existing.punch_out = current_time
        existing.work_hours = round(work_hours, 2)
        existing.punch_out_lat = latitude
        existing.punch_out_lng = longitude
        existing.is_active_session = 0  # Mark as not active
        
        # Punch-out outside normal window → admin approval required
        if punch_out_kind in ('early', 'late'):
            existing.status = 'Pending Approval'
        else:
            if existing.status == 'Incomplete':
                existing.status = 'Present'
            elif existing.status == 'Half Day':
                existing.status = 'Half Day'
            elif existing.status == 'Present':
                existing.status = 'Present'
        
        # Calculate total work hours from all sessions
        all_sessions = db.query(AttendanceSessionModel).filter(
            AttendanceSessionModel.attendance_id == existing.id
        ).all()
        total_hours = sum(s.work_hours for s in all_sessions) + round(work_hours, 2)
        existing.total_work_hours = round(total_hours, 2)
        
        # If punch out is outside office, ensure record is marked as tour if not already
        if not at_office:
            if existing.is_tour != 1:
                existing.is_tour = 1
                existing.tour_approval_status = 'pending'
            existing.tour_place = tour_place_out
            existing.tour_reason = tour_reason_out
        
        db.commit()
        db.refresh(existing)
        
        if is_late_punch_out:
            late_out_request = LatePunchOutRequestModel(
                attendance_id=existing.id,
                employee_id=employee_id,
                employee_name=employee.name,
                punch_out_time=current_time,
                minutes_late=minutes_offset,
                employee_reason=late_reason_out,
                punch_out_date=today,
                status='Pending'
            )
            db.add(late_out_request)
            db.commit()
            db.refresh(late_out_request)
            _notify_late_punch_out_approval(db, late_out_request)
        elif is_early_punch_out:
            early_out_request = EarlyPunchOutRequestModel(
                attendance_id=existing.id,
                employee_id=employee_id,
                employee_name=employee.name,
                punch_out_time=current_time,
                minutes_early=minutes_offset,
                employee_reason=late_reason_out,
                punch_out_date=today,
                status='Pending'
            )
            db.add(early_out_request)
            db.commit()
            db.refresh(early_out_request)
            _notify_early_punch_out_approval(db, early_out_request)

        if not at_office and existing.tour_approval_status == 'pending':
            _notify_tour_approval(db, existing)

        if is_late_punch_out:
            out_msg = 'Punched out successfully. Waiting for admin approval due to late punch-out.'
        elif is_early_punch_out:
            out_msg = 'Punched out successfully. Waiting for admin approval due to early punch-out.'
        else:
            out_msg = 'Punched out successfully' if at_office else 'Punch out recorded as Tour. Pending approval from Admin/Manager.'
        return {
            'message': out_msg,
            'attendance': existing,
            'is_tour': not at_office,
            'session_number': session_number,
            'session_work_hours': round(work_hours, 2),
            'total_work_hours': existing.total_work_hours,
            'can_punch_in_again': True,
            'is_late_punch_out': is_late_punch_out,
            'is_early_punch_out': is_early_punch_out,
            'minutes_late_out': minutes_offset if is_late_punch_out else None,
            'minutes_early_out': minutes_offset if is_early_punch_out else None,
        }


@api_router.post('/attendance/punch')
def punch_attendance(punch_data: AttendancePunch, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    return _perform_attendance_punch(
        db,
        employee_id=punch_data.employee_id,
        action=punch_data.action,
        latitude=punch_data.latitude,
        longitude=punch_data.longitude,
        late_reason=punch_data.late_reason,
        tour_place=punch_data.tour_place,
        tour_reason=punch_data.tour_reason,
        actor_role=current_user.role,
    )



@api_router.get('/attendance/today')
def get_today_attendance(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get today's attendance with all sessions for current user."""
    finalize_stale_attendance_without_punch_out(db)
    today = attendance_local_date_str()
    existing = db.query(AttendanceModel).filter(
        AttendanceModel.employee_id == current_user.employee_id,
        AttendanceModel.date == today
    ).first()
    
    if not existing:
        return {
            'attendance': None,
            'sessions': [],
            'total_work_hours': 0.0,
            'is_punched_in': False,
        }
    
    # Get all sessions
    sessions = db.query(AttendanceSessionModel).filter(
        AttendanceSessionModel.attendance_id == existing.id
    ).order_by(AttendanceSessionModel.session_number).all()
    
    session_list = [
        {
            'id': s.id,
            'session_number': s.session_number,
            'punch_in': s.punch_in,
            'punch_out': s.punch_out,
            'work_hours': s.work_hours,
            'punch_in_lat': s.punch_in_lat,
            'punch_in_lng': s.punch_in_lng,
            'punch_out_lat': s.punch_out_lat,
            'punch_out_lng': s.punch_out_lng,
            'is_tour': s.is_tour,
        }
        for s in sessions
    ]
    
    return {
        'attendance': {
            'id': existing.id,
            'employee_id': existing.employee_id,
            'employee_name': existing.employee_name,
            'date': existing.date,
            'punch_in': existing.punch_in,
            'punch_out': existing.punch_out,
            'work_hours': existing.work_hours,
            'total_work_hours': existing.total_work_hours,
            'status': existing.status,
            'is_active_session': existing.is_active_session,
            'tour_place': getattr(existing, 'tour_place', None),
            'tour_reason': getattr(existing, 'tour_reason', None),
        },
        'sessions': session_list,
        'total_work_hours': existing.total_work_hours,
        'is_punched_in': existing.is_active_session == 1,
    }

@api_router.get('/settings/office-location')
def get_office_location_api(current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    """Return office lat/lng if set. Admin, HR, Manager only (so employees cannot see exact coordinates)."""
    if current_user.role not in ['Admin', 'HR', 'Manager']:
        raise HTTPException(status_code=403, detail='Not allowed')
    loc = get_office_location(db)
    if loc is None:
        return {'latitude': None, 'longitude': None, 'configured': False}
    return {'latitude': loc[0], 'longitude': loc[1], 'configured': True}


class OfficeLocationUpdate(BaseModel):
    latitude: float
    longitude: float


@api_router.put('/settings/office-location')
def set_office_location_api(
    body: OfficeLocationUpdate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Set office location (e.g. from Admin's current location). Admin only."""
    try:
        if current_user.role != 'Admin':
            raise HTTPException(status_code=403, detail='Only Admin can set office location')
        
        # Update or create latitude setting
        lat_row = db.query(SettingsModel).filter(SettingsModel.config_key == 'office_lat').first()
        if lat_row:
            lat_row.value = str(body.latitude)
        else:
            lat_row = SettingsModel(config_key='office_lat', value=str(body.latitude))
            db.add(lat_row)
        
        # Update or create longitude setting
        lng_row = db.query(SettingsModel).filter(SettingsModel.config_key == 'office_lng').first()
        if lng_row:
            lng_row.value = str(body.longitude)
        else:
            lng_row = SettingsModel(config_key='office_lng', value=str(body.longitude))
            db.add(lng_row)
        
        db.commit()
        return {'message': 'Office location updated', 'latitude': body.latitude, 'longitude': body.longitude}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f'Error setting office location: {str(e)}')


@api_router.post('/attendance/backfill-outside-office-tours')
def backfill_outside_office_tours_api(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """One-time: convert punches outside the office into pending tour requests (blank reason). Admin only."""
    if current_user.role != 'Admin':
        raise HTTPException(status_code=403, detail='Only Admin can backfill tour requests')
    return backfill_outside_office_tours(db)


@api_router.get('/attendance/tour-pending')
def get_tour_pending(
    status: str = 'pending',
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List attendance tour requests by approval status. Admin and Manager only."""
    if current_user.role not in ['Admin', 'Manager']:
        raise HTTPException(status_code=403, detail='Only Admin and Manager can view tour requests')
    normalized = (status or 'pending').strip().lower()
    if normalized == 'all':
        records = db.query(AttendanceModel).filter(
            AttendanceModel.is_tour == 1,
        ).order_by(AttendanceModel.date.desc(), AttendanceModel.punch_in.desc()).all()
    else:
        if normalized not in {'pending', 'approved', 'rejected'}:
            raise HTTPException(status_code=400, detail='Invalid status. Use Pending, Approved, Rejected, or All')
        records = db.query(AttendanceModel).filter(
            AttendanceModel.is_tour == 1,
            AttendanceModel.tour_approval_status == normalized,
        ).order_by(AttendanceModel.date.desc(), AttendanceModel.punch_in.desc()).all()
    return [
        {
            'id': r.id,
            'employee_id': r.employee_id,
            'employee_name': r.employee_name,
            'date': r.date,
            'punch_in': r.punch_in,
            'punch_out': r.punch_out,
            'work_hours': r.work_hours,
            'status': r.status,
            'tour_approval_status': r.tour_approval_status,
            'tour_place': getattr(r, 'tour_place', None),
            'tour_reason': getattr(r, 'tour_reason', None),
            'punch_in_lat': getattr(r, 'punch_in_lat', None),
            'punch_in_lng': getattr(r, 'punch_in_lng', None),
        }
        for r in records
    ]


class TourApproveAction(BaseModel):
    attendance_id: str
    status: Literal['approved', 'rejected']


class LatePunchInApproveAction(BaseModel):
    request_id: str
    status: Literal['Approved', 'Rejected']
    reason: Optional[str] = None


class RegularizeAttendanceRequest(BaseModel):
    employee_id: str
    date: str
    action: Literal['present', 'absent'] = 'present'


@api_router.post('/attendance/tour-approve')
def approve_tour(
    body: TourApproveAction,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Approve or reject a tour punch. Admin and Manager only."""
    if current_user.role not in ['Admin', 'Manager']:
        raise HTTPException(status_code=403, detail='Only Admin and Manager can approve tour requests')
    rec = db.query(AttendanceModel).filter(
        AttendanceModel.id == body.attendance_id,
        AttendanceModel.is_tour == 1,
        AttendanceModel.tour_approval_status == 'pending',
    ).first()
    if not rec:
        raise HTTPException(status_code=404, detail='Tour request not found or already processed')
    rec.tour_approval_status = body.status
    db.commit()
    return {'message': f'Tour {body.status}', 'attendance_id': rec.id}


@api_router.post('/attendance/location-log')
def create_location_log(
    data: LocationLogCreate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Record a GPS breadcrumb while punched in (employee's own device)."""
    employee_id = (current_user.employee_id or '').strip()
    if not employee_id:
        raise HTTPException(status_code=400, detail='Employee ID is required for location tracking')

    if not _employee_is_punched_in(db, employee_id):
        raise HTTPException(status_code=400, detail='Location tracking is only active while punched in')

    lat, lng = float(data.latitude), float(data.longitude)
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise HTTPException(status_code=400, detail='Invalid coordinates')

    if data.accuracy is not None and data.accuracy > 150:
        raise HTTPException(status_code=400, detail='GPS accuracy too low; wait for a better signal')

    if _should_skip_location_log(db, employee_id, lat, lng):
        return {'message': 'skipped_duplicate', 'saved': False}

    recorded = data.recorded_at or datetime.now()
    row = EmployeeLocationLogModel(
        employee_id=employee_id,
        employee_name=current_user.name,
        date=attendance_local_date_str(),
        latitude=lat,
        longitude=lng,
        accuracy=data.accuracy,
        speed=data.speed,
        heading=data.heading,
        recorded_at=recorded,
        source=(data.source or 'web')[:32],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {'message': 'saved', 'saved': True, 'id': row.id}


@api_router.post('/attendance/location-logs/batch')
def create_location_logs_batch(
    data: LocationLogBatchCreate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Batch upload GPS points (e.g. after connectivity loss). Max 100 per request."""
    employee_id = (current_user.employee_id or '').strip()
    if not employee_id:
        raise HTTPException(status_code=400, detail='Employee ID is required')

    if not _employee_is_punched_in(db, employee_id):
        raise HTTPException(status_code=400, detail='Not punched in')

    points = data.points or []
    if len(points) > 100:
        raise HTTPException(status_code=400, detail='Maximum 100 points per batch')

    saved = 0
    today = attendance_local_date_str()
    for pt in points:
        lat, lng = float(pt.latitude), float(pt.longitude)
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            continue
        if pt.accuracy is not None and pt.accuracy > 150:
            continue
        if _should_skip_location_log(db, employee_id, lat, lng):
            continue
        db.add(
            EmployeeLocationLogModel(
                employee_id=employee_id,
                employee_name=current_user.name,
                date=today,
                latitude=lat,
                longitude=lng,
                accuracy=pt.accuracy,
                speed=pt.speed,
                heading=pt.heading,
                recorded_at=pt.recorded_at or datetime.now(),
                source=(pt.source or 'web')[:32],
            )
        )
        saved += 1
    db.commit()
    return {'message': 'batch_saved', 'saved_count': saved}


@api_router.get('/attendance/employee-locations')
def get_employee_locations(
    employee_id: str,
    date: Optional[str] = None,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get punch-in/out GPS points + continuous track logs for an employee on a given day. Admin only."""
    if current_user.role != 'Admin':
        raise HTTPException(status_code=403, detail='Only Admin can view employee locations')

    effective_date = (date or '').strip() or attendance_local_date_str()

    records = (
        db.query(AttendanceModel)
        .filter(
            AttendanceModel.employee_id == employee_id,
            AttendanceModel.date == effective_date,
        )
        .order_by(AttendanceModel.created_at.asc())
        .all()
    )

    locations: List[Dict[str, Any]] = []

    def _ts(dt):
        if dt and hasattr(dt, 'isoformat'):
            return dt.isoformat()
        return None

    for record in records:
        sessions = (
            db.query(AttendanceSessionModel)
            .filter(AttendanceSessionModel.attendance_id == record.id)
            .order_by(AttendanceSessionModel.session_number.asc())
            .all()
        )

        session_points: List[Dict[str, Any]] = []
        for ses in sessions:
            if ses.punch_in_lat is not None and ses.punch_in_lng is not None:
                session_points.append(
                    {
                        'id': f'{ses.id}_session_in',
                        'type': 'punch_in',
                        'latitude': float(ses.punch_in_lat),
                        'longitude': float(ses.punch_in_lng),
                        'time': ses.punch_in,
                        'timestamp': _ts(getattr(ses, 'created_at', None)),
                        'date': record.date,
                        'session_number': ses.session_number,
                    }
                )
            if ses.punch_out_lat is not None and ses.punch_out_lng is not None and ses.punch_out:
                session_points.append(
                    {
                        'id': f'{ses.id}_session_out',
                        'type': 'punch_out',
                        'latitude': float(ses.punch_out_lat),
                        'longitude': float(ses.punch_out_lng),
                        'time': ses.punch_out,
                        'timestamp': _ts(getattr(ses, 'updated_at', None) or getattr(ses, 'created_at', None)),
                        'date': record.date,
                        'session_number': ses.session_number,
                    }
                )

        if session_points:
            locations.extend(session_points)
        else:
            if record.punch_in_lat is not None and record.punch_in_lng is not None:
                locations.append(
                    {
                        'id': f'{record.id}_punch_in',
                        'type': 'punch_in',
                        'latitude': float(record.punch_in_lat),
                        'longitude': float(record.punch_in_lng),
                        'time': record.punch_in,
                        'timestamp': _ts(record.created_at),
                        'date': record.date,
                    }
                )
            if record.punch_out_lat is not None and record.punch_out_lng is not None and record.punch_out:
                locations.append(
                    {
                        'id': f'{record.id}_punch_out',
                        'type': 'punch_out',
                        'latitude': float(record.punch_out_lat),
                        'longitude': float(record.punch_out_lng),
                        'time': record.punch_out,
                        'timestamp': _ts(record.created_at),
                        'date': record.date,
                    }
                )

    track_logs = (
        db.query(EmployeeLocationLogModel)
        .filter(
            EmployeeLocationLogModel.employee_id == employee_id,
            EmployeeLocationLogModel.date == effective_date,
        )
        .order_by(EmployeeLocationLogModel.recorded_at.asc())
        .all()
    )
    for log in track_logs:
        rec_at = log.recorded_at
        time_str = rec_at.strftime('%H:%M:%S') if rec_at and hasattr(rec_at, 'strftime') else None
        locations.append(
            {
                'id': log.id,
                'type': 'track',
                'latitude': float(log.latitude),
                'longitude': float(log.longitude),
                'time': time_str,
                'timestamp': _ts(rec_at),
                'date': log.date,
                'accuracy': log.accuracy,
            }
        )

    def _sort_key(loc: Dict[str, Any]) -> str:
        ts = loc.get('timestamp')
        if ts:
            return str(ts)
        t = loc.get('time') or '00:00:00'
        return f"{effective_date}T{t}"

    locations.sort(key=_sort_key)

    punch_events = [loc for loc in locations if loc.get('type') != 'track']
    track_points = [loc for loc in locations if loc.get('type') == 'track']
    track_count = len(track_points)
    punch_count = len(punch_events)

    is_today = effective_date == attendance_local_date_str()
    is_live = is_today and _employee_is_punched_in(db, employee_id)

    current_location = None
    if locations:
        latest = dict(locations[-1])
        latest['label'] = 'Live now' if is_live else 'Last recorded'
        current_location = latest

    first_punch_in = next((p for p in punch_events if p.get('type') == 'punch_in'), None)
    last_punch_out = next((p for p in reversed(punch_events) if p.get('type') == 'punch_out'), None)

    emp_row = db.query(EmployeeModel).filter(EmployeeModel.employee_id == employee_id).first()
    employee_name = emp_row.name if emp_row else None

    return {
        'employee_id': employee_id,
        'employee_name': employee_name,
        'date': effective_date,
        'locations': locations,
        'punch_events': punch_events,
        'track_records': track_points,
        'current_location': current_location,
        'is_live': is_live,
        'total_locations': len(locations),
        'track_points': track_count,
        'punch_points': punch_count,
        'summary': {
            'punch_in_time': first_punch_in.get('time') if first_punch_in else None,
            'punch_out_time': last_punch_out.get('time') if last_punch_out else None,
            'first_track_time': track_points[0].get('time') if track_points else None,
            'last_track_time': track_points[-1].get('time') if track_points else None,
        },
    }


def _serialize_late_punch_in_request(r: LatePunchInRequestModel) -> dict:
    """Plain dict so employee_reason is always present in JSON for approval screens."""
    ra = r.requested_at
    aa = r.approved_at
    return {
        'id': r.id,
        'attendance_id': r.attendance_id,
        'employee_id': r.employee_id,
        'employee_name': r.employee_name or '',
        'punch_in_time': r.punch_in_time,
        'minutes_late': r.minutes_late if r.minutes_late is not None else 0,
        'status': r.status,
        'employee_reason': (getattr(r, 'employee_reason', None) or '').strip() or None,
        'approver_id': r.approver_id,
        'approver_name': r.approver_name,
        'approval_reason': r.approval_reason,
        'punch_in_date': r.punch_in_date,
        'requested_at': ra.isoformat() if hasattr(ra, 'isoformat') else ra,
        'approved_at': aa.isoformat() if aa and hasattr(aa, 'isoformat') else aa,
    }


def _serialize_late_punch_out_request(r: LatePunchOutRequestModel) -> dict:
    ra = r.requested_at
    aa = r.approved_at
    return {
        'id': r.id,
        'attendance_id': r.attendance_id,
        'employee_id': r.employee_id,
        'employee_name': r.employee_name or '',
        'punch_out_time': r.punch_out_time,
        'minutes_late': r.minutes_late if r.minutes_late is not None else 0,
        'status': r.status,
        'employee_reason': (getattr(r, 'employee_reason', None) or '').strip() or None,
        'approver_id': r.approver_id,
        'approver_name': r.approver_name,
        'approval_reason': r.approval_reason,
        'punch_out_date': r.punch_out_date,
        'requested_at': ra.isoformat() if hasattr(ra, 'isoformat') else ra,
        'approved_at': aa.isoformat() if aa and hasattr(aa, 'isoformat') else aa,
    }


@api_router.get('/attendance/late-punch-in-requests')
def get_late_punch_in_requests(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
    status: str = 'Pending'
):
    """Get late punch-in requests (default pending). Admin and HR."""
    if current_user.role not in ('Admin', 'HR'):
        raise HTTPException(status_code=403, detail='Only Admin or HR can view late punch-in requests')
    
    requests = db.query(LatePunchInRequestModel).filter(
        LatePunchInRequestModel.status == status
    ).order_by(LatePunchInRequestModel.requested_at.desc()).all()
    
    return [_serialize_late_punch_in_request(r) for r in requests]


@api_router.post('/attendance/late-punch-in-approve')
def approve_late_punch_in(
    body: LatePunchInApproveAction,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Approve or reject a late punch-in request. Admin and HR."""
    if current_user.role not in ('Admin', 'HR'):
        raise HTTPException(status_code=403, detail='Only Admin or HR can approve late punch-in requests')
    
    request_id = body.request_id
    status = body.status  # 'Approved' or 'Rejected'
    reason = body.reason or ''
    
    late_request = db.query(LatePunchInRequestModel).filter(
        LatePunchInRequestModel.id == request_id
    ).first()
    
    if not late_request:
        raise HTTPException(status_code=404, detail='Late punch-in request not found')
    
    if late_request.status != 'Pending':
        raise HTTPException(status_code=400, detail='Request already processed')
    
    # Update the request
    late_request.status = status
    late_request.approver_id = current_user.id
    late_request.approver_name = current_user.name
    late_request.approval_reason = reason
    late_request.approved_at = datetime.now(timezone.utc)
    
    # Update the attendance record
    attendance = db.query(AttendanceModel).filter(
        AttendanceModel.id == late_request.attendance_id
    ).first()
    
    if not attendance:
        raise HTTPException(status_code=404, detail='Attendance record not found')
    
    if status == 'Approved':
        attendance.status = 'Present'
        message = 'Late punch-in approved. Employee marked as Present.'
    else:
        attendance.status = 'Absent'
        message = 'Late punch-in rejected. Employee marked as Absent.'
    
    db.commit()
    
    return {
        'message': message,
        'request_id': request_id,
        'attendance_id': attendance.id,
        'new_status': attendance.status
    }


@api_router.get('/attendance/late-punch-out-requests')
def get_late_punch_out_requests(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
    status: str = 'Pending'
):
    """Get late punch-out requests (default pending). Admin and HR."""
    if current_user.role not in ('Admin', 'HR'):
        raise HTTPException(status_code=403, detail='Only Admin or HR can view late punch-out requests')
    
    requests = db.query(LatePunchOutRequestModel).filter(
        LatePunchOutRequestModel.status == status
    ).order_by(LatePunchOutRequestModel.requested_at.desc()).all()
    
    return [_serialize_late_punch_out_request(r) for r in requests]


@api_router.post('/attendance/late-punch-out-approve')
def approve_late_punch_out(
    body: LatePunchInApproveAction,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Approve or reject a late punch-out request. Admin and HR."""
    if current_user.role not in ('Admin', 'HR'):
        raise HTTPException(status_code=403, detail='Only Admin or HR can approve late punch-out requests')
    
    request_id = body.request_id
    status = body.status  # 'Approved' or 'Rejected'
    reason = body.reason or ''
    
    late_request = db.query(LatePunchOutRequestModel).filter(
        LatePunchOutRequestModel.id == request_id
    ).first()
    
    if not late_request:
        raise HTTPException(status_code=404, detail='Late punch-out request not found')
    
    if late_request.status != 'Pending':
        raise HTTPException(status_code=400, detail='Request already processed')
    
    # Update the request
    late_request.status = status
    late_request.approver_id = current_user.id
    late_request.approver_name = current_user.name
    late_request.approval_reason = reason
    late_request.approved_at = datetime.now(timezone.utc)
    
    # Update the attendance record
    attendance = db.query(AttendanceModel).filter(
        AttendanceModel.id == late_request.attendance_id
    ).first()
    
    if not attendance:
        raise HTTPException(status_code=404, detail='Attendance record not found')
    
    if status == 'Approved':
        had_half_day_in = db.query(HalfDayPunchInRequestModel).filter(
            HalfDayPunchInRequestModel.attendance_id == attendance.id,
            HalfDayPunchInRequestModel.status == 'Approved',
        ).first() is not None or attendance.status == 'Half Day'
        attendance.status = 'Half Day' if had_half_day_in else 'Present'
        message = 'Late punch-out approved.'
    else:
        attendance.status = 'Absent'
        message = 'Late punch-out rejected. Employee marked as Absent.'
    
    db.commit()
    
    return {
        'message': message,
        'request_id': request_id,
        'attendance_id': attendance.id,
        'new_status': attendance.status
    }


def _serialize_half_day_punch_in_request(r: HalfDayPunchInRequestModel) -> dict:
    ra = r.requested_at
    aa = r.approved_at
    return {
        'id': r.id,
        'attendance_id': r.attendance_id,
        'employee_id': r.employee_id,
        'employee_name': r.employee_name or '',
        'punch_in_time': r.punch_in_time,
        'minutes_after_threshold': r.minutes_after_threshold if r.minutes_after_threshold is not None else 0,
        'status': r.status,
        'employee_reason': (getattr(r, 'employee_reason', None) or '').strip() or None,
        'approver_id': r.approver_id,
        'approver_name': r.approver_name,
        'approval_reason': r.approval_reason,
        'punch_in_date': r.punch_in_date,
        'requested_at': ra.isoformat() if hasattr(ra, 'isoformat') else ra,
        'approved_at': aa.isoformat() if aa and hasattr(aa, 'isoformat') else aa,
    }


def _serialize_early_punch_out_request(r: EarlyPunchOutRequestModel) -> dict:
    ra = r.requested_at
    aa = r.approved_at
    return {
        'id': r.id,
        'attendance_id': r.attendance_id,
        'employee_id': r.employee_id,
        'employee_name': r.employee_name or '',
        'punch_out_time': r.punch_out_time,
        'minutes_early': r.minutes_early if r.minutes_early is not None else 0,
        'status': r.status,
        'employee_reason': (getattr(r, 'employee_reason', None) or '').strip() or None,
        'approver_id': r.approver_id,
        'approver_name': r.approver_name,
        'approval_reason': r.approval_reason,
        'punch_out_date': r.punch_out_date,
        'requested_at': ra.isoformat() if hasattr(ra, 'isoformat') else ra,
        'approved_at': aa.isoformat() if aa and hasattr(aa, 'isoformat') else aa,
    }


@api_router.get('/attendance/half-day-punch-in-requests')
def get_half_day_punch_in_requests(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
    status: str = 'Pending'
):
    if current_user.role not in ('Admin', 'HR'):
        raise HTTPException(status_code=403, detail='Only Admin or HR can view half-day punch-in requests')
    requests = db.query(HalfDayPunchInRequestModel).filter(
        HalfDayPunchInRequestModel.status == status
    ).order_by(HalfDayPunchInRequestModel.requested_at.desc()).all()
    return [_serialize_half_day_punch_in_request(r) for r in requests]


@api_router.post('/attendance/half-day-punch-in-approve')
def approve_half_day_punch_in(
    body: LatePunchInApproveAction,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    if current_user.role not in ('Admin', 'HR'):
        raise HTTPException(status_code=403, detail='Only Admin or HR can approve half-day punch-in requests')
    request_id = body.request_id
    status = body.status
    reason = body.reason or ''
    half_request = db.query(HalfDayPunchInRequestModel).filter(
        HalfDayPunchInRequestModel.id == request_id
    ).first()
    if not half_request:
        raise HTTPException(status_code=404, detail='Half-day punch-in request not found')
    if half_request.status != 'Pending':
        raise HTTPException(status_code=400, detail='Request already processed')
    half_request.status = status
    half_request.approver_id = current_user.id
    half_request.approver_name = current_user.name
    half_request.approval_reason = reason
    half_request.approved_at = datetime.now(timezone.utc)
    attendance = db.query(AttendanceModel).filter(
        AttendanceModel.id == half_request.attendance_id
    ).first()
    if not attendance:
        raise HTTPException(status_code=404, detail='Attendance record not found')
    if status == 'Approved':
        attendance.status = 'Half Day'
        message = 'Half-day punch-in approved. Employee marked as Half Day.'
    else:
        attendance.status = 'Absent'
        message = 'Half-day punch-in rejected. Employee marked as Absent.'
    db.commit()
    return {
        'message': message,
        'request_id': request_id,
        'attendance_id': attendance.id,
        'new_status': attendance.status
    }


@api_router.get('/attendance/early-punch-out-requests')
def get_early_punch_out_requests(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
    status: str = 'Pending'
):
    if current_user.role not in ('Admin', 'HR'):
        raise HTTPException(status_code=403, detail='Only Admin or HR can view early punch-out requests')
    requests = db.query(EarlyPunchOutRequestModel).filter(
        EarlyPunchOutRequestModel.status == status
    ).order_by(EarlyPunchOutRequestModel.requested_at.desc()).all()
    return [_serialize_early_punch_out_request(r) for r in requests]


@api_router.post('/attendance/early-punch-out-approve')
def approve_early_punch_out(
    body: LatePunchInApproveAction,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    if current_user.role not in ('Admin', 'HR'):
        raise HTTPException(status_code=403, detail='Only Admin or HR can approve early punch-out requests')
    request_id = body.request_id
    status = body.status
    reason = body.reason or ''
    early_request = db.query(EarlyPunchOutRequestModel).filter(
        EarlyPunchOutRequestModel.id == request_id
    ).first()
    if not early_request:
        raise HTTPException(status_code=404, detail='Early punch-out request not found')
    if early_request.status != 'Pending':
        raise HTTPException(status_code=400, detail='Request already processed')
    early_request.status = status
    early_request.approver_id = current_user.id
    early_request.approver_name = current_user.name
    early_request.approval_reason = reason
    early_request.approved_at = datetime.now(timezone.utc)
    attendance = db.query(AttendanceModel).filter(
        AttendanceModel.id == early_request.attendance_id
    ).first()
    if not attendance:
        raise HTTPException(status_code=404, detail='Attendance record not found')
    if status == 'Approved':
        had_half_day_in = db.query(HalfDayPunchInRequestModel).filter(
            HalfDayPunchInRequestModel.attendance_id == attendance.id,
            HalfDayPunchInRequestModel.status == 'Approved',
        ).first() is not None or attendance.status == 'Half Day'
        attendance.status = 'Half Day' if had_half_day_in else 'Present'
        message = 'Early punch-out approved.'
    else:
        attendance.status = 'Absent'
        message = 'Early punch-out rejected. Employee marked as Absent.'
    db.commit()
    return {
        'message': message,
        'request_id': request_id,
        'attendance_id': attendance.id,
        'new_status': attendance.status
    }


@api_router.post('/attendance/regularize')
def regularize_attendance(
    body: RegularizeAttendanceRequest,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Regularize attendance for an employee on a specific date. Admin only."""
    if current_user.role != 'Admin':
        raise HTTPException(status_code=403, detail='Only Admin can regularize attendance')
    
    employee_id = body.employee_id
    date = body.date
    action = (body.action or 'present').lower()
    
    if not employee_id or not date:
        raise HTTPException(status_code=400, detail='Employee ID and date are required')
    if action not in ['present', 'absent']:
        raise HTTPException(status_code=400, detail='Invalid action. Use present or absent')
    
    employee = db.query(EmployeeModel).filter(EmployeeModel.employee_id == employee_id).first()
    if not employee:
        raise HTTPException(status_code=404, detail='Employee not found')
    
    # Check if already exists
    existing = db.query(AttendanceModel).filter(
        AttendanceModel.employee_id == employee_id,
        AttendanceModel.date == date
    ).first()
    
    if existing:
        # Update existing record
        if action == 'present':
            existing.punch_in = '09:15:00'
            existing.punch_out = '19:00:00'
            existing.status = 'Present'
            existing.work_hours = 9.0
            existing.total_work_hours = 9.0
        else:
            existing.punch_in = None
            existing.punch_out = None
            existing.status = 'Absent'
            existing.work_hours = 0.0
            existing.total_work_hours = 0.0
        existing.is_active_session = 0
        existing.is_tour = 0
        existing.tour_approval_status = None
        existing.employee_name = employee.name
        db.commit()
        return {'message': f'Attendance marked {action} successfully', 'attendance_id': existing.id}
    else:
        # Create new record
        if action == 'present':
            punch_in = '09:15:00'
            punch_out = '19:00:00'
            status = 'Present'
            work_hours = 9.0
            total_work_hours = 9.0
        else:
            punch_in = None
            punch_out = None
            status = 'Absent'
            work_hours = 0.0
            total_work_hours = 0.0
        new_record = AttendanceModel(
            id=str(uuid.uuid4()),
            employee_id=employee_id,
            employee_name=employee.name,
            date=date,
            punch_in=punch_in,
            punch_out=punch_out,
            status=status,
            work_hours=work_hours,
            total_work_hours=total_work_hours,
            is_active_session=0,
            is_tour=0
        )
        db.add(new_record)
        db.commit()
        return {'message': f'Attendance marked {action} successfully', 'attendance_id': new_record.id}


@api_router.get('/attendance', response_model=List[Attendance])
def get_attendance(
    month: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    finalize_stale_attendance_without_punch_out(db)
    query = db.query(AttendanceModel)
    if current_user.role == 'Employee':
        if not current_user.employee_id:
            raise HTTPException(status_code=403, detail='Employee ID not linked to your account')
        query = query.filter(AttendanceModel.employee_id == current_user.employee_id)
    if month:
        query = query.filter(AttendanceModel.date.like(f'{month}%'))
    if start_date:
        query = query.filter(AttendanceModel.date >= start_date)
    if end_date:
        query = query.filter(AttendanceModel.date <= end_date)
    
    records = query.order_by(AttendanceModel.date.desc()).all()
    
    # Ensure all records have employee_name populated
    for record in records:
        if not record.employee_name:
            emp = db.query(EmployeeModel).filter(EmployeeModel.employee_id == record.employee_id).first()
            if emp:
                record.employee_name = emp.name
    
    # Get approved leaves and add them to records if not already present
    leave_query = db.query(LeaveModel).filter(LeaveModel.status == 'Approved')
    if current_user.role == 'Employee' and current_user.employee_id:
        leave_query = leave_query.filter(LeaveModel.employee_id == current_user.employee_id)
    if month:
        # Filter leaves that overlap with the month
        year, month_num = [int(part) for part in month.split('-')]
        month_start = f'{year}-{month_num:02d}-01'
        month_end = f'{year}-{month_num:02d}-{monthrange(year, month_num)[1]:02d}'
        leave_query = leave_query.filter(
            LeaveModel.start_date <= month_end,
            LeaveModel.end_date >= month_start
        )
    
    if start_date:
        leave_query = leave_query.filter(LeaveModel.end_date >= start_date)
    if end_date:
        leave_query = leave_query.filter(LeaveModel.start_date <= end_date)
    
    approved_leaves = leave_query.all()
    
    # Create a set of (employee_id, date) tuples for existing records
    existing_records = set((r.employee_id, r.date) for r in records)
    
    # For each approved leave, add attendance records with status='Leave' for dates without records
    for leave in approved_leaves:
        current = datetime.strptime(leave.start_date, '%Y-%m-%d').date()
        end = datetime.strptime(leave.end_date, '%Y-%m-%d').date()
        
        while current <= end:
            date_str = current.isoformat()
            
            # Only add if this (employee_id, date) doesn't already have a record
            if (leave.employee_id, date_str) not in existing_records:
                # Create a virtual attendance record for the leave
                leave_record = AttendanceModel(
                    id=str(uuid.uuid4()),
                    employee_id=leave.employee_id,
                    employee_name=leave.employee_name,
                    date=date_str,
                    punch_in=None,
                    punch_out=None,
                    status=_leave_attendance_status(leave),
                    work_hours=0.0,
                    total_work_hours=0.0,
                    is_tour=0,
                    is_active_session=0,
                    created_at=datetime.now(timezone.utc)
                )
                records.append(leave_record)
                existing_records.add((leave.employee_id, date_str))
            
            current += timedelta(days=1)
    
    return sorted(records, key=lambda x: x.date, reverse=True)


def _present_day_credit(record_status: Optional[str], *, is_tour_approved: bool = False) -> float:
    """Credit toward present/worked days: full day = 1.0, half day = 0.5."""
    if is_tour_approved:
        return 1.0
    st = (record_status or '').strip()
    if st in ('Present', 'Leave'):
        return 1.0
    if st == 'Half Day':
        return 0.5
    return 0.0


@api_router.get('/attendance/monthly-report')
def get_attendance_monthly_report(
    month: str,
    employee_id: Optional[str] = None,
    current_user: UserModel = Depends(require_permission('monthly-report')),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """
    Monthly attendance for every calendar day. Each day has ``status`` of Present, Absent, Half Day, or Holiday
    (Sundays, government holidays, and future dates in the month count as Holiday; missing punch on a working
    day is Absent; approved half-day leave is Half Day). Punch times use first in / last out from sessions.
    Requires ``monthly-report`` permission. Admin and Accountant may pass ``employee_id`` (business employee id)
    to view any employee's report. Other roles always see their own linked ``employee_id`` only.
    """
    finalize_stale_attendance_without_punch_out(db)
    try:
        parts = month.split('-')
        if len(parts) != 2:
            raise ValueError('bad')
        year, month_num = int(parts[0]), int(parts[1])
        if month_num < 1 or month_num > 12:
            raise ValueError('bad')
    except (ValueError, IndexError):
        raise HTTPException(status_code=400, detail='Invalid month; use YYYY-MM')

    requested = (employee_id or '').strip()
    role_name = (current_user.role or '').strip().lower()
    if role_name in ('admin', 'accountant'):
        if requested:
            emp_row = db.query(EmployeeModel).filter(EmployeeModel.employee_id == requested).first()
            if not emp_row:
                raise HTTPException(status_code=404, detail='Employee not found')
            emp_id = requested
        elif current_user.employee_id:
            emp_id = current_user.employee_id
        else:
            raise HTTPException(
                status_code=400,
                detail='Select an employee (pass employee_id), or link an employee profile to your admin account.',
            )
    else:
        if not current_user.employee_id:
            raise HTTPException(status_code=403, detail='Employee profile not linked to your account')
        if requested and requested != current_user.employee_id:
            raise HTTPException(status_code=403, detail='You can only view your own monthly report')
        emp_id = current_user.employee_id
    query = db.query(AttendanceModel).filter(
        AttendanceModel.employee_id == emp_id,
        AttendanceModel.date.like(f'{month}%'),
    )
    records = query.order_by(AttendanceModel.date.asc()).all()

    for record in records:
        if not record.employee_name:
            emp = db.query(EmployeeModel).filter(EmployeeModel.employee_id == record.employee_id).first()
            if emp:
                record.employee_name = emp.name

    leave_query = db.query(LeaveModel).filter(
        LeaveModel.status == 'Approved',
        LeaveModel.employee_id == emp_id,
    )
    month_start = f'{year}-{month_num:02d}-01'
    month_end = f'{year}-{month_num:02d}-{monthrange(year, month_num)[1]:02d}'
    leave_query = leave_query.filter(
        LeaveModel.start_date <= month_end,
        LeaveModel.end_date >= month_start,
    )
    approved_leaves = leave_query.all()
    existing_records = set((r.employee_id, r.date) for r in records)
    for leave in approved_leaves:
        current = datetime.strptime(leave.start_date, '%Y-%m-%d').date()
        end = datetime.strptime(leave.end_date, '%Y-%m-%d').date()
        while current <= end:
            date_str = current.isoformat()
            if (leave.employee_id, date_str) not in existing_records:
                leave_record = AttendanceModel(
                    id=str(uuid.uuid4()),
                    employee_id=leave.employee_id,
                    employee_name=leave.employee_name,
                    date=date_str,
                    punch_in=None,
                    punch_out=None,
                    status=_leave_attendance_status(leave),
                    work_hours=0.0,
                    total_work_hours=0.0,
                    is_tour=0,
                    is_active_session=0,
                    created_at=datetime.now(timezone.utc),
                )
                records.append(leave_record)
                existing_records.add((leave.employee_id, date_str))
            current += timedelta(days=1)

    records = sorted(records, key=lambda x: x.date)
    attendance_ids = [r.id for r in records if getattr(r, 'id', None)]
    session_map: Dict[str, List[AttendanceSessionModel]] = defaultdict(list)
    if attendance_ids:
        sess_rows = (
            db.query(AttendanceSessionModel)
            .filter(AttendanceSessionModel.attendance_id.in_(attendance_ids))
            .order_by(AttendanceSessionModel.session_number.asc())
            .all()
        )
        for s in sess_rows:
            session_map[s.attendance_id].append(s)

    holiday_dates = set(
        row.date
        for row in db.query(GovernmentHolidayModel)
        .filter(
            GovernmentHolidayModel.date >= month_start,
            GovernmentHolidayModel.date <= month_end,
        )
        .all()
    )
    record_by_date: Dict[str, Any] = {r.date: r for r in records}
    half_day_session_by_date: Dict[str, str] = {}
    for leave in approved_leaves:
        if _is_half_day_leave(getattr(leave, 'leave_type', None)):
            session = (getattr(leave, 'half_day_session', None) or '').strip()
            if session:
                half_day_session_by_date[leave.start_date] = session
    last_calendar_day = monthrange(year, month_num)[1]
    today_local = attendance_local_now().date()

    days_out: List[Dict[str, Any]] = []
    total_work_sum = 0.0
    worked_days = 0
    half_day_days = 0

    for day_num in range(1, last_calendar_day + 1):
        date_str = f'{year}-{month_num:02d}-{day_num:02d}'
        d = date(year, month_num, day_num)
        record = record_by_date.get(date_str)
        if record is None:
            if d > today_local or d.weekday() == 6 or date_str in holiday_dates:
                syn_status = 'Holiday'
            else:
                syn_status = 'Absent'
            days_out.append(
                {
                    'date': date_str,
                    'first_punch_in': None,
                    'last_punch_out': None,
                    'total_work_hours': 0.0,
                    'status': syn_status,
                }
            )
            continue

        sessions = session_map.get(record.id, [])
        first_punch_in = None
        last_punch_out = None
        if sessions:
            first_punch_in = sessions[0].punch_in
            for s in reversed(sessions):
                if s.punch_out:
                    last_punch_out = s.punch_out
                    break
            if last_punch_out is None:
                last_punch_out = record.punch_out
        else:
            first_punch_in = record.punch_in
            last_punch_out = record.punch_out

        has_tour = (record.is_tour or 0) == 1 or any((s.is_tour or 0) == 1 for s in sessions)
        tour_approved = False
        if (record.is_tour or 0) == 1 and (record.tour_approval_status or '') == 'approved':
            tour_approved = True
        if not tour_approved:
            tour_approved = any(
                (s.is_tour or 0) == 1 and (s.tour_approval_status or '') == 'approved' for s in sessions
            )
        tw_raw = float(record.total_work_hours or 0.0)
        wh = float(record.work_hours or 0.0)
        st = (record.status or '').strip()
        day_credit = _present_day_credit(st, is_tour_approved=has_tour and tour_approved)
        counts_as_worked_day = (st == 'Present') or (has_tour and tour_approved)
        # Regularized Present rows historically could have work_hours set but total_work_hours still 0.
        if tw_raw > 0:
            hours_for_day = tw_raw
        elif counts_as_worked_day:
            hours_for_day = wh
        else:
            hours_for_day = tw_raw
        total_work_sum += hours_for_day

        if day_credit > 0:
            worked_days += day_credit

        if st == 'Half Day':
            grid_status = 'Half Day'
            half_day_days += 1
        elif st == 'Leave':
            grid_status = 'Present'
        elif counts_as_worked_day or hours_for_day > 0 or st in ('Present', 'Late'):
            grid_status = 'Present'
        elif d.weekday() == 6 or date_str in holiday_dates:
            grid_status = 'Holiday'
        elif st == 'Absent':
            grid_status = 'Absent'
        else:
            grid_status = 'Absent'

        days_out.append(
            {
                'date': record.date,
                'first_punch_in': first_punch_in,
                'last_punch_out': last_punch_out,
                'total_work_hours': hours_for_day,
                'status': grid_status,
                'half_day_session': half_day_session_by_date.get(record.date) if grid_status == 'Half Day' else None,
            }
        )

    avg_hours = round(total_work_sum / worked_days, 2) if worked_days else 0.0

    display_name = None
    if records:
        display_name = records[0].employee_name
    if not display_name:
        emp_lookup = db.query(EmployeeModel).filter(EmployeeModel.employee_id == emp_id).first()
        if emp_lookup:
            display_name = emp_lookup.name

    return {
        'month': month,
        'employee_id': emp_id,
        'employee_name': display_name,
        'days': days_out,
        'avg_hours_per_worked_day': avg_hours,
        'total_work_hours': round(total_work_sum, 2),
        'worked_days': round(worked_days, 1),
        'half_day_days': half_day_days,
    }


@api_router.get('/attendance/monthly-late-report')
def get_attendance_monthly_late_report(
    month: str,
    employee_id: Optional[str] = None,
    current_user: UserModel = Depends(require_permission('monthly-report')),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """
    Late punch-in and punch-out requests for the month (with employee reasons), for analytics on the monthly report.
    Same access rules as ``/attendance/monthly-report`` (Admin and Accountant can select any employee).
    """
    try:
        parts = month.split('-')
        if len(parts) != 2:
            raise ValueError('bad')
        year, month_num = int(parts[0]), int(parts[1])
        if month_num < 1 or month_num > 12:
            raise ValueError('bad')
    except (ValueError, IndexError):
        raise HTTPException(status_code=400, detail='Invalid month; use YYYY-MM')

    requested = (employee_id or '').strip()
    role_name = (current_user.role or '').strip().lower()
    if role_name in ('admin', 'accountant'):
        if requested:
            emp_row = db.query(EmployeeModel).filter(EmployeeModel.employee_id == requested).first()
            if not emp_row:
                raise HTTPException(status_code=404, detail='Employee not found')
            emp_id = requested
        elif current_user.employee_id:
            emp_id = current_user.employee_id
        else:
            raise HTTPException(
                status_code=400,
                detail='Select an employee (pass employee_id), or link an employee profile to your admin account.',
            )
    else:
        if not current_user.employee_id:
            raise HTTPException(status_code=403, detail='Employee profile not linked to your account')
        if requested and requested != current_user.employee_id:
            raise HTTPException(status_code=403, detail='You can only view your own monthly report')
        emp_id = current_user.employee_id

    month_start = f'{year}-{month_num:02d}-01'
    month_end = f'{year}-{month_num:02d}-{monthrange(year, month_num)[1]:02d}'

    late_in_rows = (
        db.query(LatePunchInRequestModel)
        .filter(
            LatePunchInRequestModel.employee_id == emp_id,
            LatePunchInRequestModel.punch_in_date >= month_start,
            LatePunchInRequestModel.punch_in_date <= month_end,
        )
        .order_by(LatePunchInRequestModel.punch_in_date.asc(), LatePunchInRequestModel.requested_at.asc())
        .all()
    )
    late_out_rows = (
        db.query(LatePunchOutRequestModel)
        .filter(
            LatePunchOutRequestModel.employee_id == emp_id,
            LatePunchOutRequestModel.punch_out_date >= month_start,
            LatePunchOutRequestModel.punch_out_date <= month_end,
        )
        .order_by(LatePunchOutRequestModel.punch_out_date.asc(), LatePunchOutRequestModel.requested_at.asc())
        .all()
    )

    late_logins = [_serialize_late_punch_in_request(r) for r in late_in_rows]
    late_logouts = [_serialize_late_punch_out_request(r) for r in late_out_rows]

    reason_counter: Counter = Counter()
    for r in late_in_rows:
        key = (getattr(r, 'employee_reason', None) or '').strip() or 'No reason given'
        reason_counter[key] += 1
    reason_breakdown = [{'name': k, 'value': v} for k, v in reason_counter.most_common(16)]

    late_in_by_date: Dict[str, int] = defaultdict(int)
    late_in_count_by_date: Dict[str, int] = defaultdict(int)
    for r in late_in_rows:
        ds = r.punch_in_date or ''
        if ds:
            late_in_by_date[ds] += int(r.minutes_late or 0)
            late_in_count_by_date[ds] += 1
    late_in_minutes_by_date = [
        {'date': ds, 'minutes': late_in_by_date[ds], 'events': late_in_count_by_date[ds]}
        for ds in sorted(late_in_by_date.keys())
    ]

    late_out_by_date: Dict[str, int] = defaultdict(int)
    late_out_count_by_date: Dict[str, int] = defaultdict(int)
    for r in late_out_rows:
        ds = r.punch_out_date or ''
        if ds:
            late_out_by_date[ds] += int(r.minutes_late or 0)
            late_out_count_by_date[ds] += 1
    late_out_minutes_by_date = [
        {'date': ds, 'minutes': late_out_by_date[ds], 'events': late_out_count_by_date[ds]}
        for ds in sorted(late_out_by_date.keys())
    ]

    display_name = None
    if late_in_rows and late_in_rows[0].employee_name:
        display_name = late_in_rows[0].employee_name
    elif late_out_rows and late_out_rows[0].employee_name:
        display_name = late_out_rows[0].employee_name
    if not display_name:
        emp_lookup = db.query(EmployeeModel).filter(EmployeeModel.employee_id == emp_id).first()
        if emp_lookup:
            display_name = emp_lookup.name

    status_in = Counter((r.status or '') for r in late_in_rows)
    status_out = Counter((r.status or '') for r in late_out_rows)

    return {
        'month': month,
        'employee_id': emp_id,
        'employee_name': display_name,
        'summary': {
            'late_login_events': len(late_in_rows),
            'late_logout_events': len(late_out_rows),
            'total_minutes_late_in': sum(int(r.minutes_late or 0) for r in late_in_rows),
            'total_minutes_late_out': sum(int(r.minutes_late or 0) for r in late_out_rows),
            'pending_late_in': int(status_in.get('Pending', 0)),
            'pending_late_out': int(status_out.get('Pending', 0)),
        },
        'late_logins': late_logins,
        'late_logouts': late_logouts,
        'reason_breakdown': reason_breakdown,
        'late_in_minutes_by_date': late_in_minutes_by_date,
        'late_out_minutes_by_date': late_out_minutes_by_date,
    }


@api_router.get('/attendance/summary', response_model=List[AttendanceSummary])
def get_attendance_summary(month: str, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    finalize_stale_attendance_without_punch_out(db)
    year, month_num = [int(part) for part in month.split('-')]
    total_days = monthrange(year, month_num)[1]
    today = attendance_local_now().date()
    if year == today.year and month_num == today.month:
        total_days = today.day

    employee_query = db.query(EmployeeModel)
    record_query = db.query(AttendanceModel).filter(
        AttendanceModel.date.like(f'{month}%')
    )

    if current_user.role == 'Employee':
        if not current_user.employee_id:
            raise HTTPException(status_code=404, detail='Employee record not found')
        employee_query = employee_query.filter(EmployeeModel.employee_id == current_user.employee_id)
        record_query = record_query.filter(AttendanceModel.employee_id == current_user.employee_id)

    employees = employee_query.all()
    records = record_query.all()

    summary_map = {
        emp.employee_id: {
            'employee_id': emp.employee_id,
            'employee_name': emp.name,
            'total_days': total_days,
            'present_days': 0,
            'absent_days': 0,
            'late_days': 0,
            'half_day_days': 0,
        }
        for emp in employees
    }

    # Government holidays and Sundays in this month: exclude from absent count
    month_start = f'{year}-{month_num:02d}-01'
    month_end = f'{year}-{month_num:02d}-{total_days:02d}'
    holiday_dates = set(
        row.date for row in db.query(GovernmentHolidayModel).filter(
            GovernmentHolidayModel.date >= month_start,
            GovernmentHolidayModel.date <= month_end
        ).all()
    )
    # Count Sundays
    sundays = 0
    for day in range(1, total_days + 1):
        dt = datetime(year, month_num, day)
        if dt.weekday() == 6:
            sundays += 1
    holiday_count = len(holiday_dates)
    working_days = max(0, total_days - holiday_count - sundays)

    for record in records:
        data = summary_map.get(record.employee_id)
        if not data:
            continue
        # Tour punches count as present only when approved
        if getattr(record, 'is_tour', 0) == 1 and getattr(record, 'tour_approval_status', None) != 'approved':
            continue  # pending or rejected tour: do not count as present
        st = record.status
        # Only fully approved / completed days count as present
        tour_ok = getattr(record, 'is_tour', 0) == 1 and getattr(record, 'tour_approval_status', None) == 'approved'
        credit = _present_day_credit(st, is_tour_approved=tour_ok)
        if credit > 0:
            data['present_days'] += credit
        if st == 'Half Day':
            data['half_day_days'] += 1
        elif st == 'Late':
            # Late punch-in pending admin approval — not counted as present until approved
            data['late_days'] += 1
        # Incomplete, Pending Approval, Absent, Leave: do not increment present

    for data in summary_map.values():
        data['absent_days'] = max(working_days - data['present_days'], 0)

    return list(summary_map.values())

@api_router.get('/attendance/employee/{employee_id}', response_model=List[Attendance])
def get_employee_attendance(employee_id: str, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    return db.query(AttendanceModel).filter(
        AttendanceModel.employee_id == employee_id
    ).order_by(AttendanceModel.date.desc()).all()


# Late login threshold: 9:15 AM (see classify_punch_in_time above)


@api_router.get('/attendance/late-details')
def get_late_login_details(
    start_date: str,
    end_date: str,
    employee_id: Optional[str] = None,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """List all late punch-ins in date range. Admin and HR only."""
    if current_user.role not in ['Admin', 'HR']:
        raise HTTPException(status_code=403, detail='Only Admin and HR can view late login details')
    query = db.query(AttendanceModel).filter(
        AttendanceModel.status == 'Late',
        AttendanceModel.date >= start_date,
        AttendanceModel.date <= end_date,
        AttendanceModel.punch_in.isnot(None)
    )
    if employee_id:
        query = query.filter(AttendanceModel.employee_id == employee_id)
    records = query.order_by(AttendanceModel.date.desc()).all()
    result = []
    for r in records:
        if not r.punch_in:
            continue
        parts = r.punch_in.split(':')
        h, m = int(parts[0]), int(parts[1]) if len(parts) > 1 else 0
        minutes_late = (h - ATTENDANCE_LATE_HOUR) * 60 + (m - ATTENDANCE_LATE_MINUTE)
        if minutes_late < 0:
            minutes_late = 0
        result.append({
            'id': r.id,
            'employee_id': r.employee_id,
            'employee_name': r.employee_name,
            'date': r.date,
            'punch_in': r.punch_in,
            'minutes_late': minutes_late,
        })
    return result


@api_router.get('/attendance/report')
def get_attendance_report(
    start_date: str,
    end_date: str,
    employee_id: Optional[str] = None,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Full attendance report: each day in range × each employee. No punch = Absent, except on government holidays = Holiday. Admin/HR see all; Employee sees self."""
    from datetime import date as date_type
    start = date_type(*[int(x) for x in start_date.split('-')])
    end = date_type(*[int(x) for x in end_date.split('-')])
    if start > end:
        raise HTTPException(status_code=400, detail='start_date must be before or equal to end_date')
    employees = db.query(EmployeeModel).filter(EmployeeModel.status == 'Active')
    if current_user.role == 'Employee':
        if not current_user.employee_id:
            raise HTTPException(status_code=404, detail='Employee record not found')
        employees = employees.filter(EmployeeModel.employee_id == current_user.employee_id)
    elif employee_id:
        employees = employees.filter(EmployeeModel.employee_id == employee_id)
    employees = employees.all()
    records_by_key = {}
    for rec in db.query(AttendanceModel).filter(
        AttendanceModel.date >= start_date,
        AttendanceModel.date <= end_date
    ).all():
        key = (rec.date, rec.employee_id)
        records_by_key[key] = rec
    # Government holidays in range: no punch on these dates = Holiday, not Absent
    holiday_dates = set(
        row.date for row in db.query(GovernmentHolidayModel).filter(
            GovernmentHolidayModel.date >= start_date,
            GovernmentHolidayModel.date <= end_date
        ).all()
    )
    report = []
    d = start
    while d <= end:
        date_str = d.strftime('%Y-%m-%d')
        is_holiday = date_str in holiday_dates
        is_sunday = d.weekday() == 6
        for emp in employees:
            key = (date_str, emp.employee_id)
            rec = records_by_key.get(key)
            if rec:
                report.append({
                    'date': date_str,
                    'employee_id': emp.employee_id,
                    'employee_name': rec.employee_name or emp.name,
                    'punch_in': rec.punch_in,
                    'punch_out': rec.punch_out,
                    'work_hours': rec.work_hours,
                    'status': rec.status,
                    'is_tour': getattr(rec, 'is_tour', 0) == 1,
                    'tour_approval_status': getattr(rec, 'tour_approval_status', None),
                })
            else:
                report.append({
                    'date': date_str,
                    'employee_id': emp.employee_id,
                    'employee_name': emp.name,
                    'punch_in': None,
                    'punch_out': None,
                    'work_hours': 0,
                    'status': 'Holiday' if (is_holiday or is_sunday) else 'Absent',
                })
        d += timedelta(days=1)
    report.sort(key=lambda x: (x['date'], x['employee_id']), reverse=True)
    return report




# ============= LEAVE ROUTES =============

def _is_half_day_leave(leave_type: Optional[str]) -> bool:
    return (leave_type or '').strip() == 'Half Day'


def _effective_leave_days(leave) -> float:
    """Half-day leave counts as 0.5 day against balance; full days use stored days."""
    if _is_half_day_leave(getattr(leave, 'leave_type', None)):
        return 0.5
    return float(getattr(leave, 'days', None) or 0)


def _leave_attendance_status(leave) -> str:
    return 'Half Day' if _is_half_day_leave(getattr(leave, 'leave_type', None)) else 'Leave'


@api_router.post('/leaves')
def create_leave(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
    employee_id: str = Form(...),
    employee_name: str = Form(...),
    leave_type: str = Form(...),
    start_date: str = Form(...),
    end_date: str = Form(...),
    days: int = Form(...),
    reason: str = Form(...),
    half_day_session: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
):
    """Create a new leave request with optional file attachment."""
    try:
        valid_types = ('Casual', 'Sick', 'Paid', 'WFH', 'Half Day')
        if leave_type not in valid_types:
            raise HTTPException(status_code=400, detail=f'leave_type must be one of: {", ".join(valid_types)}')

        if _is_half_day_leave(leave_type):
            if start_date != end_date:
                raise HTTPException(
                    status_code=400,
                    detail='Half day leave must be for a single date (from and to date must match)',
                )
            session = (half_day_session or '').strip()
            if session not in ('First Half', 'Second Half'):
                raise HTTPException(
                    status_code=400,
                    detail='Half day leave requires session: First Half or Second Half',
                )
            days_int = 1
            half_day_session_val = session
        else:
            if half_day_session:
                raise HTTPException(status_code=400, detail='half_day_session is only for Half Day leave')
            days_int = int(days) if isinstance(days, str) else days
            if days_int < 1:
                raise HTTPException(status_code=400, detail='days must be at least 1')
            half_day_session_val = None

        attachment_path = None
        
        # Handle file upload if provided
        if file and file.filename:
            try:
                file_content = file.file.read()
                file_extension = file.filename.split('.')[-1] if '.' in file.filename else 'bin'
                new_filename = f"leaves_{uuid.uuid4()}.{file_extension}"
                
                # Try to upload to S3
                attachment_path = upload_to_s3(file_content, new_filename, folder='leaves')
                
                # If S3 upload failed or not configured, save locally
                if not attachment_path:
                    upload_folder = UPLOAD_DIR / 'leaves'
                    upload_folder.mkdir(exist_ok=True)
                    file_path = upload_folder / new_filename
                    with open(file_path, 'wb') as f:
                        f.write(file_content)
                    attachment_path = f"/uploads/leaves/{new_filename}"
            except Exception as e:
                logging.error(f"File upload error: {str(e)}")
        
        new_leave = LeaveModel(
            employee_id=employee_id,
            employee_name=employee_name,
            leave_type=leave_type,
            start_date=start_date,
            end_date=end_date,
            days=days_int,
            half_day_session=half_day_session_val,
            reason=reason,
            attachment_path=attachment_path
        )
        db.add(new_leave)
        db.commit()
        db.refresh(new_leave)

        notify_result = _send_leave_telegram(db, new_leave)
        if notify_result.get('sent'):
            logging.info(
                'Leave telegram sent leave_id=%s employee_id=%s chat_id=%s',
                new_leave.id,
                employee_id,
                notify_result.get('chat_id'),
            )
        else:
            logging.warning(
                'Leave telegram NOT sent leave_id=%s employee_id=%s reason=%s',
                new_leave.id,
                employee_id,
                notify_result.get('reason'),
            )

        _notify_leave_approval(db, new_leave)

        return Leave.model_validate(new_leave)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logging.error(f"Error creating leave: {str(e)}")
        raise HTTPException(status_code=500, detail="Failed to create leave request")

@api_router.get('/leaves', response_model=List[Leave])
def get_leaves(
    status: Optional[str] = None,
    employee_id: Optional[str] = None,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    query = db.query(LeaveModel)
    if status:
        query = query.filter(LeaveModel.status == status)
    if employee_id:
        query = query.filter(LeaveModel.employee_id == employee_id)
    return query.order_by(LeaveModel.created_at.desc()).all()

@api_router.put('/leaves/{leave_id}/action')
def update_leave_status(
    leave_id: str,
    action: LeaveAction,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    if current_user.role not in ['Admin', 'HR', 'Manager']:
        raise HTTPException(status_code=403, detail='Not authorized')
    
    leave = db.query(LeaveModel).filter(LeaveModel.id == leave_id).first()
    if not leave:
        raise HTTPException(status_code=404, detail='Leave not found')
    
    leave.status = action.status
    leave.approver_id = action.approver_id
    leave.approver_name = action.approver_name
    db.commit()
    
    return leave


# --------------- Leave policy (admin) and balance ---------------
def _get_or_create_policy(db: Session):
    policy = db.query(LeavePolicyModel).first()
    if not policy:
        policy = LeavePolicyModel(paid_leaves_per_year=12)
        db.add(policy)
        db.commit()
        db.refresh(policy)
    return policy


@api_router.get('/leave-policy')
def get_leave_policy(current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    policy = _get_or_create_policy(db)
    return {"paid_leaves_per_year": policy.paid_leaves_per_year}


@api_router.put('/leave-policy')
def update_leave_policy(
    body: LeavePolicyUpdate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    if current_user.role != 'Admin':
        raise HTTPException(status_code=403, detail='Only Admin can update leave policy')
    if body.paid_leaves_per_year < 0:
        raise HTTPException(status_code=400, detail='paid_leaves_per_year must be non-negative')
    policy = _get_or_create_policy(db)
    policy.paid_leaves_per_year = body.paid_leaves_per_year
    db.commit()
    db.refresh(policy)
    return {"paid_leaves_per_year": policy.paid_leaves_per_year}


@api_router.get('/leave-balance')
def get_leave_balance(
    employee_id: Optional[str] = None,
    year: Optional[int] = None,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    from datetime import datetime as dt
    y = year or dt.now().year
    eid = employee_id or current_user.employee_id
    if not eid:
        return {"allowed": 0, "taken": 0, "pending": 0, "balance": 0}
    if eid != current_user.employee_id and current_user.role not in ('Admin', 'HR', 'Manager'):
        raise HTTPException(status_code=403, detail='Not authorized to view other employee balance')
    policy = _get_or_create_policy(db)
    allowed = policy.paid_leaves_per_year
    leaves = db.query(LeaveModel).filter(LeaveModel.employee_id == eid).all()
    def in_year(d):
        return d and (d.startswith(str(y)) if isinstance(d, str) else str(y) in str(d))
    taken = sum(_effective_leave_days(l) for l in leaves if l.status == 'Approved' and in_year(l.start_date))
    pending = sum(_effective_leave_days(l) for l in leaves if l.status == 'Pending' and in_year(l.start_date))
    balance = max(0, allowed - taken)
    return {"allowed": allowed, "taken": taken, "pending": pending, "balance": balance, "year": y}


# ============= GOVERNMENT HOLIDAYS =============
# All authenticated users can list; only Admin/HR can add or delete.

@api_router.get('/government-holidays', response_model=List[GovernmentHoliday])
def list_government_holidays(
    year: Optional[int] = None,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """List all government holidays. Optional year filter (YYYY)."""
    query = db.query(GovernmentHolidayModel).order_by(GovernmentHolidayModel.date.asc())
    if year is not None:
        query = query.filter(GovernmentHolidayModel.date >= f'{year}-01-01', GovernmentHolidayModel.date <= f'{year}-12-31')
    return query.all()


@api_router.post('/government-holidays', response_model=GovernmentHoliday)
def create_government_holiday(
    body: GovernmentHolidayCreate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Add a government holiday. Admin and HR only."""
    if current_user.role not in ('Admin', 'HR'):
        raise HTTPException(status_code=403, detail='Only Admin and HR can add government holidays')
    # Validate date format YYYY-MM-DD
    if len(body.date) != 10 or body.date[4] != '-' or body.date[7] != '-':
        raise HTTPException(status_code=400, detail='Date must be YYYY-MM-DD')
    existing = db.query(GovernmentHolidayModel).filter(GovernmentHolidayModel.date == body.date).first()
    if existing:
        raise HTTPException(status_code=400, detail=f'A holiday already exists on {body.date}')
    row = GovernmentHolidayModel(date=body.date, name=body.name.strip(), description=(body.description or '').strip() or None)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@api_router.delete('/government-holidays/{holiday_id}')
def delete_government_holiday(
    holiday_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Delete a government holiday. Admin and HR only."""
    if current_user.role not in ('Admin', 'HR'):
        raise HTTPException(status_code=403, detail='Only Admin and HR can delete government holidays')
    row = db.query(GovernmentHolidayModel).filter(GovernmentHolidayModel.id == holiday_id).first()
    if not row:
        raise HTTPException(status_code=404, detail='Holiday not found')
    db.delete(row)
    db.commit()
    return {'message': 'Holiday deleted'}


# ============= DOCUMENT ROUTES =============


# ============= STOCK MANAGEMENT =============

def require_stock_management(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if is_admin_user(current_user):
        return current_user
    perms = get_permissions_for_role(db, current_user.role)
    if 'stock-management' not in perms:
        raise HTTPException(status_code=403, detail='You do not have access to Stock Management')
    return current_user


def _stock_item_value(quantity: float, rate: float) -> float:
    try:
        return round(float(quantity or 0) * float(rate or 0), 2)
    except (TypeError, ValueError):
        return 0.0


@api_router.get('/stock-items', response_model=List[StockItem])
def list_stock_items(
    q: Optional[str] = None,
    stock_group: Optional[str] = None,
    godown: Optional[str] = None,
    current_user: UserModel = Depends(require_stock_management),
    db: Session = Depends(get_db),
):
    query = db.query(StockItemModel).filter(
        (StockItemModel.status == None) | (StockItemModel.status == 'active')  # noqa: E711
    )
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(
            (StockItemModel.name.ilike(like))
            | (StockItemModel.alias.ilike(like))
            | (StockItemModel.item_code.ilike(like))
            | (StockItemModel.hsn_code.ilike(like))
        )
    if stock_group and stock_group.strip():
        query = query.filter(StockItemModel.stock_group == stock_group.strip())
    if godown and godown.strip():
        query = query.filter(StockItemModel.godown == godown.strip())
    return query.order_by(StockItemModel.name.asc()).all()


@api_router.get('/stock-items/meta/filters')
def stock_item_filter_options(
    current_user: UserModel = Depends(require_stock_management),
    db: Session = Depends(get_db),
):
    groups = [
        r[0] for r in db.query(StockItemModel.stock_group)
        .filter(StockItemModel.stock_group.isnot(None), StockItemModel.stock_group != '')
        .distinct().order_by(StockItemModel.stock_group.asc()).all()
    ]
    godowns = [
        r[0] for r in db.query(StockItemModel.godown)
        .filter(StockItemModel.godown.isnot(None), StockItemModel.godown != '')
        .distinct().order_by(StockItemModel.godown.asc()).all()
    ]
    return {'stock_groups': groups, 'godowns': godowns}


@api_router.get('/stock-items/lookup')
def stock_item_lookup(
    q: Optional[str] = None,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Read-only picker feed for lead workflows — no Stock Management permission needed."""
    query = db.query(StockItemModel).filter(
        (StockItemModel.status == None) | (StockItemModel.status == 'active')  # noqa: E711
    )
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(
            (StockItemModel.name.ilike(like))
            | (StockItemModel.alias.ilike(like))
            | (StockItemModel.item_code.ilike(like))
        )
    rows = query.order_by(StockItemModel.name.asc()).limit(2000).all()
    return [
        {
            'id': r.id,
            'name': r.name,
            'item_code': r.item_code,
            'stock_group': r.stock_group,
            'unit': r.unit or 'Nos',
            'quantity': r.quantity or 0,
            'godown': r.godown,
        }
        for r in rows
    ]


@api_router.get('/stock-items/{item_id}', response_model=StockItem)
def get_stock_item(
    item_id: str,
    current_user: UserModel = Depends(require_stock_management),
    db: Session = Depends(get_db),
):
    row = db.query(StockItemModel).filter(StockItemModel.id == item_id).first()
    if not row:
        raise HTTPException(status_code=404, detail='Stock item not found')
    return row


@api_router.post('/stock-items', response_model=StockItem)
def create_stock_item(
    body: StockItemCreate,
    current_user: UserModel = Depends(require_stock_management),
    db: Session = Depends(get_db),
):
    from inventory import InventoryError, create_product
    try:
        row = create_product(db, body.model_dump(), current_user)
        db.commit()
        db.refresh(row)
        return row
    except InventoryError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@api_router.put('/stock-items/{item_id}', response_model=StockItem)
def update_stock_item(
    item_id: str,
    body: StockItemUpdate,
    current_user: UserModel = Depends(require_stock_management),
    db: Session = Depends(get_db),
):
    from inventory import InventoryError, update_product
    try:
        row = update_product(db, item_id, body.model_dump(exclude_unset=True), current_user)
        db.commit()
        db.refresh(row)
        return row
    except InventoryError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@api_router.delete('/stock-items/{item_id}')
def delete_stock_item(
    item_id: str,
    current_user: UserModel = Depends(require_stock_management),
    db: Session = Depends(get_db),
):
    from inventory import InventoryError, archive_or_delete_product
    try:
        result = archive_or_delete_product(db, item_id)
        db.commit()
        return result
    except InventoryError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


# ============= BUSINESS POTENTIAL =============

def require_business_potential(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if is_admin_user(current_user):
        return current_user
    perms = get_permissions_for_role(db, current_user.role)
    if 'business-potential' not in perms:
        raise HTTPException(status_code=403, detail='You do not have access to Business Potential')
    return current_user


def _user_has_any_permission(current_user: UserModel, db: Session, *keys: str) -> bool:
    if is_admin_user(current_user):
        return True
    perms = get_permissions_for_role(db, current_user.role)
    return any(key in perms for key in keys)


def require_bpo_desk(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if _user_has_any_permission(current_user, db, 'bpo-desk'):
        return current_user
    raise HTTPException(status_code=403, detail='You do not have access to the BPO desk')


def require_bpo_site_visit(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if _user_has_any_permission(current_user, db, 'bpo-site-visit'):
        return current_user
    raise HTTPException(status_code=403, detail='You do not have access to BPO site visits')


def require_bpo_workflow(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if _user_has_any_permission(current_user, db, 'bpo-desk', 'bpo-site-visit', 'business-potential'):
        return current_user
    raise HTTPException(status_code=403, detail='You do not have access to this Business Potential workflow')


def _normalize_potential_stage(stage: Optional[str]) -> str:
    value = (stage or 'Identified').strip()
    if value not in BUSINESS_POTENTIAL_STAGES:
        raise HTTPException(status_code=400, detail='Invalid business potential stage')
    return value


def _clamp_probability(value) -> int:
    try:
        n = int(value or 0)
    except (TypeError, ValueError):
        n = 0
    return max(0, min(100, n))


def _resolve_potential_customer_name(db: Session, customer_id: Optional[str], fallback: Optional[str]) -> Optional[str]:
    cid = (customer_id or '').strip() or None
    if not cid:
        return (fallback or '').strip() or None
    customer = db.query(CustomerModel).filter(CustomerModel.id == cid).first()
    if customer and getattr(customer, 'company_name', None):
        return customer.company_name
    return (fallback or '').strip() or None


@api_router.get('/business-potentials', response_model=List[BusinessPotential])
def list_business_potentials(
    q: Optional[str] = None,
    stage: Optional[str] = None,
    current_user: UserModel = Depends(require_business_potential),
    db: Session = Depends(get_db),
):
    query = db.query(BusinessPotentialModel)
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(
            (BusinessPotentialModel.account_name.ilike(like))
            | (BusinessPotentialModel.customer_name.ilike(like))
            | (BusinessPotentialModel.location.ilike(like))
            | (BusinessPotentialModel.opportunity.ilike(like))
            | (BusinessPotentialModel.assigned_to_name.ilike(like))
            | (BusinessPotentialModel.notes.ilike(like))
        )
    if stage and stage.strip():
        query = query.filter(BusinessPotentialModel.stage == stage.strip())
    return query.order_by(BusinessPotentialModel.updated_at.desc()).all()


@api_router.post('/business-potentials', response_model=BusinessPotential)
def create_business_potential(
    body: BusinessPotentialCreate,
    current_user: UserModel = Depends(require_business_potential),
    db: Session = Depends(get_db),
):
    account_name = (body.account_name or '').strip()
    if not account_name:
        raise HTTPException(status_code=400, detail='Account name is required')
    row = BusinessPotentialModel(
        account_name=account_name,
        customer_id=(body.customer_id or '').strip() or None,
        customer_name=_resolve_potential_customer_name(db, body.customer_id, body.customer_name or account_name),
        location=(body.location or '').strip() or None,
        opportunity=(body.opportunity or '').strip() or None,
        estimated_value=float(body.estimated_value or 0),
        probability=_clamp_probability(body.probability),
        stage=_normalize_potential_stage(body.stage),
        expected_date=(body.expected_date or '').strip() or None,
        assigned_to_employee_id=(body.assigned_to_employee_id or '').strip() or None,
        assigned_to_name=(body.assigned_to_name or '').strip() or None,
        notes=(body.notes or '').strip() or None,
        created_by_employee_id=current_user.employee_id,
        created_by_name=current_user.name,
        updated_by_employee_id=current_user.employee_id,
        updated_by_name=current_user.name,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@api_router.put('/business-potentials/{item_id}', response_model=BusinessPotential)
def update_business_potential(
    item_id: str,
    body: BusinessPotentialUpdate,
    current_user: UserModel = Depends(require_business_potential),
    db: Session = Depends(get_db),
):
    row = db.query(BusinessPotentialModel).filter(BusinessPotentialModel.id == item_id).first()
    if not row:
        raise HTTPException(status_code=404, detail='Business potential record not found')
    data = body.model_dump(exclude_unset=True)
    if 'account_name' in data:
        account_name = (data['account_name'] or '').strip()
        if not account_name:
            raise HTTPException(status_code=400, detail='Account name is required')
        row.account_name = account_name
    if 'customer_id' in data:
        row.customer_id = (data['customer_id'] or '').strip() or None
    if 'customer_name' in data or 'customer_id' in data:
        row.customer_name = _resolve_potential_customer_name(
            db,
            row.customer_id,
            data.get('customer_name', row.customer_name),
        )
    for field in ('location', 'opportunity', 'expected_date', 'assigned_to_employee_id', 'assigned_to_name', 'notes'):
        if field in data:
            val = data[field]
            setattr(row, field, (val or '').strip() or None if isinstance(val, str) else val)
    if 'estimated_value' in data:
        row.estimated_value = float(data['estimated_value'] or 0)
    if 'probability' in data:
        row.probability = _clamp_probability(data['probability'])
    if 'stage' in data:
        row.stage = _normalize_potential_stage(data['stage'])
    row.updated_by_employee_id = current_user.employee_id
    row.updated_by_name = current_user.name
    row.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return row


@api_router.delete('/business-potentials/{item_id}')
def delete_business_potential(
    item_id: str,
    current_user: UserModel = Depends(require_business_potential),
    db: Session = Depends(get_db),
):
    row = db.query(BusinessPotentialModel).filter(BusinessPotentialModel.id == item_id).first()
    if not row:
        raise HTTPException(status_code=404, detail='Business potential record not found')
    db.delete(row)
    db.commit()
    return {'message': 'Business potential record deleted'}


def _business_potential_validity_end_expr():
    return func.substr(func.trim(BusinessPotentialRecordModel.validity_end), 1, 10)


def _apply_business_potential_validity_band(query, validity_band: Optional[str] = None):
    band = (validity_band or '').strip().lower()
    if not band:
        return query
    today = date.today()
    today_s = today.isoformat()
    plus90 = (today + timedelta(days=90)).isoformat()
    plus365 = (today + timedelta(days=365)).isoformat()
    end = _business_potential_validity_end_expr()
    query = query.filter(
        BusinessPotentialRecordModel.validity_end.isnot(None),
        BusinessPotentialRecordModel.validity_end != '',
    )
    if band == 'expired':
        return query.filter(end < today_s)
    if band == 'd90':
        return query.filter(end >= today_s, end <= plus90)
    if band == 'd365':
        return query.filter(end > plus90, end <= plus365)
    return query


def _business_potential_record_query(
    db: Session,
    q: Optional[str] = None,
    source: Optional[str] = None,
    district: Optional[str] = None,
    status: Optional[str] = None,
    application_type: Optional[str] = None,
    validity_band: Optional[str] = None,
    bpo_status: Optional[str] = None,
):
    query = db.query(BusinessPotentialRecordModel)
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(
            (BusinessPotentialRecordModel.project_name.ilike(like))
            | (BusinessPotentialRecordModel.application_number.ilike(like))
            | (BusinessPotentialRecordModel.application_code.ilike(like))
            | (BusinessPotentialRecordModel.noc_number.ilike(like))
            | (BusinessPotentialRecordModel.district_name.ilike(like))
            | (BusinessPotentialRecordModel.village_name.ilike(like))
            | (BusinessPotentialRecordModel.category_description.ilike(like))
            | (BusinessPotentialRecordModel.proposed_address.ilike(like))
            | (BusinessPotentialRecordModel.communication_address.ilike(like))
            | (BusinessPotentialRecordModel.contact_email.ilike(like))
            | (BusinessPotentialRecordModel.contact_phone.ilike(like))
        )
    if source and source.strip():
        query = query.filter(BusinessPotentialRecordModel.source_key == source.strip())
    if district and district.strip():
        query = query.filter(BusinessPotentialRecordModel.district_name == district.strip())
    if status and status.strip():
        query = query.filter(BusinessPotentialRecordModel.application_status == status.strip())
    if application_type and application_type.strip():
        query = query.filter(BusinessPotentialRecordModel.application_type == application_type.strip())
    if bpo_status and bpo_status.strip():
        wanted = bpo_status.strip()
        if wanted == 'our_client':
            query = query.filter(
                (BusinessPotentialRecordModel.bpo_status.in_(['our_client', 'converted']))
                | (BusinessPotentialRecordModel.converted_customer_id.isnot(None))
            )
        elif wanted == 'new':
            query = query.filter(
                (BusinessPotentialRecordModel.bpo_status.is_(None))
                | (BusinessPotentialRecordModel.bpo_status == '')
                | (BusinessPotentialRecordModel.bpo_status == 'new')
            )
        else:
            query = query.filter(BusinessPotentialRecordModel.bpo_status == wanted)
    return _apply_business_potential_validity_band(query, validity_band)


def _hydrate_business_potential_record(row):
    from business_potential_data import parse_communication_contacts
    email, phone = parse_communication_contacts(getattr(row, 'communication_address', None))
    if not getattr(row, 'contact_email', None):
        row.contact_email = email
    if not getattr(row, 'contact_phone', None):
        row.contact_phone = phone
    return row


@api_router.get('/business-potential-records', response_model=BusinessPotentialRecordPage)
def list_business_potential_records(
    q: Optional[str] = None,
    source: Optional[str] = None,
    district: Optional[str] = None,
    status: Optional[str] = None,
    application_type: Optional[str] = None,
    validity_band: Optional[str] = None,
    bpo_status: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    current_user: UserModel = Depends(require_business_potential),
    db: Session = Depends(get_db),
):
    query = _business_potential_record_query(db, q, source, district, status, application_type, validity_band, bpo_status)
    total = query.count()
    rows = (
        query.order_by(
            BusinessPotentialRecordModel.district_name.asc(),
            BusinessPotentialRecordModel.project_name.asc(),
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return {
        'items': [_hydrate_business_potential_record(row) for row in rows],
        'total': total,
        'page': page,
        'page_size': page_size,
    }


@api_router.get('/business-potential-records/meta')
def business_potential_records_meta(
    current_user: UserModel = Depends(require_business_potential),
    db: Session = Depends(get_db),
):
    source_rows = (
        db.query(
            BusinessPotentialRecordModel.source_key,
            BusinessPotentialRecordModel.source_label,
            func.count(BusinessPotentialRecordModel.id),
        )
        .group_by(BusinessPotentialRecordModel.source_key, BusinessPotentialRecordModel.source_label)
        .order_by(BusinessPotentialRecordModel.source_label.asc())
        .all()
    )
    districts = [
        r[0]
        for r in db.query(BusinessPotentialRecordModel.district_name)
        .filter(BusinessPotentialRecordModel.district_name.isnot(None), BusinessPotentialRecordModel.district_name != '')
        .distinct()
        .order_by(BusinessPotentialRecordModel.district_name.asc())
        .all()
    ]
    statuses = [
        r[0]
        for r in db.query(BusinessPotentialRecordModel.application_status)
        .filter(BusinessPotentialRecordModel.application_status.isnot(None), BusinessPotentialRecordModel.application_status != '')
        .distinct()
        .order_by(BusinessPotentialRecordModel.application_status.asc())
        .all()
    ]
    types = [
        r[0]
        for r in db.query(BusinessPotentialRecordModel.application_type)
        .filter(BusinessPotentialRecordModel.application_type.isnot(None), BusinessPotentialRecordModel.application_type != '')
        .distinct()
        .order_by(BusinessPotentialRecordModel.application_type.asc())
        .all()
    ]
    open_query = _business_potential_record_query(db)
    return {
        'total': open_query.count(),
        'sources': [{'key': k, 'label': label or k, 'count': count} for k, label, count in source_rows],
        'districts': districts,
        'statuses': statuses,
        'application_types': types,
        'validity_bands': {
            'expired': _apply_business_potential_validity_band(_business_potential_record_query(db), 'expired').count(),
            'd90': _apply_business_potential_validity_band(_business_potential_record_query(db), 'd90').count(),
            'd365': _apply_business_potential_validity_band(_business_potential_record_query(db), 'd365').count(),
        },
    }


@api_router.post('/business-potential-records/import')
def import_business_potential_excel(
    replace: bool = False,
    current_user: UserModel = Depends(require_business_potential),
    db: Session = Depends(get_db),
):
    if not is_admin_user(current_user):
        raise HTTPException(status_code=403, detail='Only an administrator can import Business Potential data')
    from business_potential_data import import_business_potential_records
    return import_business_potential_records(db, BusinessPotentialRecordModel, replace=replace)


BUSINESS_POTENTIAL_EXPORT_COLUMNS = (
    ('source_label', 'Source'),
    ('source_sheet', 'Sheet'),
    ('application_code', 'Application Code'),
    ('application_number', 'Application Number'),
    ('application_status', 'Application Status'),
    ('application_type', 'Application Type'),
    ('project_name', 'Project Name'),
    ('noc_number', 'NOC Number'),
    ('category_description', 'Category'),
    ('gw_utilisation_for', 'GW Utilisation For'),
    ('msme', 'MSME'),
    ('relaxation', 'Relaxation'),
    ('geology', 'Geology'),
    ('state_name', 'State'),
    ('district_name', 'District'),
    ('sub_district_name', 'Sub-District'),
    ('village_name', 'Village'),
    ('proposed_address', 'Proposed Address'),
    ('contact_email', 'Email'),
    ('contact_phone', 'Contact'),
    ('communication_address', 'Communication Address'),
    ('net_gw_requirement', 'Net GW Requirement (m3/day)'),
    ('issued_letter_type', 'Issued Letter Type'),
    ('eligible_exemption', 'Eligible For Exemption Letter'),
    ('present_area_type', 'Present Area Type'),
    ('apply_area_type', 'Apply Area Type'),
    ('renewal_apply_area_type', 'Renewal Apply Area Type'),
    ('first_apply_area_type', 'First Apply Area Type'),
    ('latitude', 'Latitude'),
    ('longitude', 'Longitude'),
    ('validity_start', 'Validity Start Date'),
    ('validity_end', 'Validity End Date'),
    ('date_of_commencement', 'Date Of Commencement'),
    ('date_of_expansion', 'Date Of Expansion'),
    ('application_created_date', 'Application Created Date'),
    ('application_submitted_date', 'Application Submitted Date'),
    ('application_approved_date', 'Application Approved Date'),
    ('bpo_status', 'BPO Status'),
    ('last_follow_up_notes', 'BPO last follow-up'),
    ('bpo_disqualify_reason', 'Not qualified reason'),
    ('next_follow_up_date', 'Next follow-up'),
    ('converted_customer_ledger_id', 'Ledger ID'),
)


@api_router.get('/business-potential-records/export')
def export_business_potential_records(
    q: Optional[str] = None,
    source: Optional[str] = None,
    district: Optional[str] = None,
    status: Optional[str] = None,
    application_type: Optional[str] = None,
    validity_band: Optional[str] = None,
    bpo_status: Optional[str] = None,
    current_user: UserModel = Depends(require_business_potential),
    db: Session = Depends(get_db),
):
    if not is_admin_user(current_user):
        raise HTTPException(status_code=403, detail='Only an administrator can export Business Potential data')
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment

    rows = (
        _business_potential_record_query(db, q, source, district, status, application_type, validity_band, bpo_status)
        .order_by(
            BusinessPotentialRecordModel.district_name.asc(),
            BusinessPotentialRecordModel.project_name.asc(),
        )
        .all()
    )
    wb = Workbook()
    ws = wb.active
    ws.title = 'Business Potential'
    header_font = Font(bold=True, color='FFFFFF')
    header_fill = PatternFill('solid', fgColor='1E293B')
    for col_idx, (_key, label) in enumerate(BUSINESS_POTENTIAL_EXPORT_COLUMNS, start=1):
        cell = ws.cell(row=1, column=col_idx, value=label)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal='center', wrap_text=True)
    for row_idx, raw in enumerate(rows, start=2):
        item = _hydrate_business_potential_record(raw)
        for col_idx, (key, _label) in enumerate(BUSINESS_POTENTIAL_EXPORT_COLUMNS, start=1):
            ws.cell(row=row_idx, column=col_idx, value=getattr(item, key, None) or '')
    ws.auto_filter.ref = ws.dimensions
    ws.freeze_panes = 'A2'
    for col_idx in range(1, len(BUSINESS_POTENTIAL_EXPORT_COLUMNS) + 1):
        ws.column_dimensions[ws.cell(row=1, column=col_idx).column_letter].width = 22

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    filename = f"Business_Potential_{datetime.now().strftime('%Y-%m-%d')}.xlsx"
    return StreamingResponse(
        buffer,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )


BP_FOLLOW_UP_STATUS = {
    'called_interested': 'follow_up',
    'callback': 'follow_up',
    'no_answer': 'follow_up',
    'busy': 'follow_up',
    'called_not_interested': 'not_interested',
    'wrong_number': 'not_reachable',
    'converted': 'our_client',
    'our_client': 'our_client',
    'on_hold': 'on_hold',
    'site_visit': 'site_visit',
    'not_qualified': 'not_qualified',
    'visit_note': 'site_visit',
}
BP_DESK_QUEUE_STATUSES = ('new', 'follow_up', 'on_hold', '')


def _bp_actor(user: UserModel):
    return ((user.employee_id or user.id or '').strip() or None, (user.name or user.email or 'User').strip())


def _bp_status_value(row) -> str:
    return (getattr(row, 'bpo_status', None) or '').strip()


def _bp_is_our_client(row) -> bool:
    return _bp_status_value(row) in ('our_client', 'converted') or bool(getattr(row, 'converted_customer_id', None))


def _bp_is_closed(row) -> bool:
    if _bp_is_our_client(row):
        return True
    return _bp_status_value(row) == 'not_qualified'


def _bp_validity_priority_expr():
    """BPO queue color order: yellow (0–90 days), then red (expired), then blue (91–365)."""
    today_s = date.today().isoformat()
    plus90 = (date.today() + timedelta(days=90)).isoformat()
    plus365 = (date.today() + timedelta(days=365)).isoformat()
    end = _business_potential_validity_end_expr()
    has_end = and_(
        BusinessPotentialRecordModel.validity_end.isnot(None),
        BusinessPotentialRecordModel.validity_end != '',
    )
    return case(
        (and_(has_end, end >= today_s, end <= plus90), 0),
        (and_(has_end, end < today_s), 1),
        (and_(has_end, end > plus90, end <= plus365), 2),
        else_=3,
    )


def _bp_open_record_query(db: Session):
    return db.query(BusinessPotentialRecordModel).filter(
        BusinessPotentialRecordModel.converted_customer_id.is_(None),
        (
            BusinessPotentialRecordModel.bpo_status.is_(None)
            | BusinessPotentialRecordModel.bpo_status.in_(BP_DESK_QUEUE_STATUSES)
        ),
    )


def _serialize_bp_follow_up(row: BusinessPotentialFollowUpModel) -> dict:
    return {
        'id': row.id,
        'record_id': row.record_id,
        'outcome': row.outcome,
        'notes': row.notes,
        'next_follow_up_date': row.next_follow_up_date,
        'created_by_employee_id': row.created_by_employee_id,
        'created_by_name': row.created_by_name,
        'created_at': row.created_at,
    }


@api_router.get('/business-potential-records/queue')
def get_business_potential_queue(
    skip_id: Optional[str] = None,
    current_user: UserModel = Depends(require_bpo_desk),
    db: Session = Depends(get_db),
):
    actor_id, actor_name = _bp_actor(current_user)
    today_s = date.today().isoformat()
    query = _bp_open_record_query(db)
    if not is_admin_user(current_user) and actor_id:
        query = query.filter(
            (BusinessPotentialRecordModel.assigned_to_employee_id.is_(None))
            | (BusinessPotentialRecordModel.assigned_to_employee_id == '')
            | (BusinessPotentialRecordModel.assigned_to_employee_id == actor_id)
        )
    if skip_id and skip_id.strip():
        query = query.filter(BusinessPotentialRecordModel.id != skip_id.strip())
    due_rank = case(
        (BusinessPotentialRecordModel.next_follow_up_date <= today_s, 0),
        (BusinessPotentialRecordModel.next_follow_up_date.is_(None), 1),
        else_=2,
    )
    row = (
        query.order_by(
            _bp_validity_priority_expr().asc(),
            due_rank.asc(),
            _business_potential_validity_end_expr().asc(),
            BusinessPotentialRecordModel.follow_up_count.asc(),
            BusinessPotentialRecordModel.district_name.asc(),
            BusinessPotentialRecordModel.project_name.asc(),
        )
        .first()
    )
    if not row:
        return {'item': None, 'remaining': 0}
    if actor_id and not (row.assigned_to_employee_id or '').strip():
        row.assigned_to_employee_id = actor_id
        row.assigned_to_name = actor_name
        if not (row.bpo_status or '').strip():
            row.bpo_status = 'new'
        db.commit()
        db.refresh(row)
    remaining = query.count()
    return {'item': _hydrate_business_potential_record(row), 'remaining': remaining}


@api_router.get('/business-potential-records/site-visit-queue')
def get_business_potential_site_visit_queue(
    q: Optional[str] = None,
    current_user: UserModel = Depends(require_bpo_site_visit),
    db: Session = Depends(get_db),
):
    query = db.query(BusinessPotentialRecordModel).filter(
        BusinessPotentialRecordModel.bpo_status == 'site_visit'
    )
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(
            (BusinessPotentialRecordModel.project_name.ilike(like))
            | (BusinessPotentialRecordModel.application_number.ilike(like))
            | (BusinessPotentialRecordModel.noc_number.ilike(like))
            | (BusinessPotentialRecordModel.district_name.ilike(like))
            | (BusinessPotentialRecordModel.village_name.ilike(like))
            | (BusinessPotentialRecordModel.proposed_address.ilike(like))
            | (BusinessPotentialRecordModel.contact_phone.ilike(like))
        )
    total = query.count()
    rows = (
        query.order_by(
            _bp_validity_priority_expr().asc(),
            _business_potential_validity_end_expr().asc(),
            BusinessPotentialRecordModel.district_name.asc(),
            BusinessPotentialRecordModel.project_name.asc(),
        )
        .limit(200)
        .all()
    )
    return {
        'items': [_hydrate_business_potential_record(row) for row in rows],
        'total': total,
    }


@api_router.get('/business-potential-records/bpo-stats')
def get_business_potential_bpo_stats(
    target_date: Optional[str] = None,
    current_user: UserModel = Depends(require_bpo_desk),
    db: Session = Depends(get_db),
):
    day = (target_date or date.today().isoformat()).strip()[:10]
    day_start = datetime.strptime(day, '%Y-%m-%d')
    day_end = day_start + timedelta(days=1)
    actor_id, _actor_name = _bp_actor(current_user)

    def _counts_for(employee_id: Optional[str]):
        follow_q = db.query(BusinessPotentialFollowUpModel).filter(
            BusinessPotentialFollowUpModel.created_at >= day_start,
            BusinessPotentialFollowUpModel.created_at < day_end,
        )
        conv_q = db.query(BusinessPotentialRecordModel).filter(
            BusinessPotentialRecordModel.converted_at >= day_start,
            BusinessPotentialRecordModel.converted_at < day_end,
        )
        if employee_id:
            follow_q = follow_q.filter(BusinessPotentialFollowUpModel.created_by_employee_id == employee_id)
            conv_q = conv_q.filter(BusinessPotentialRecordModel.converted_by_employee_id == employee_id)
        return follow_q.count(), conv_q.count()

    my_calls, my_conversions = _counts_for(actor_id)
    my_target_row = None
    if actor_id:
        my_target_row = (
            db.query(BusinessPotentialBpoTargetModel)
            .filter(
                BusinessPotentialBpoTargetModel.employee_id == actor_id,
                BusinessPotentialBpoTargetModel.target_date == day,
            )
            .first()
        )
    agents = []
    if is_admin_user(current_user):
        target_rows = db.query(BusinessPotentialBpoTargetModel).filter(BusinessPotentialBpoTargetModel.target_date == day).all()
        seen = set()
        for row in target_rows:
            seen.add(row.employee_id)
            calls, conversions = _counts_for(row.employee_id)
            agents.append({
                'employee_id': row.employee_id,
                'employee_name': row.employee_name,
                'target_count': row.target_count,
                'calls': calls,
                'conversions': conversions,
            })
        extra_ids = {
            r[0]
            for r in db.query(BusinessPotentialFollowUpModel.created_by_employee_id)
            .filter(
                BusinessPotentialFollowUpModel.created_at >= day_start,
                BusinessPotentialFollowUpModel.created_at < day_end,
                BusinessPotentialFollowUpModel.created_by_employee_id.isnot(None),
            )
            .distinct()
            .all()
            if r[0] and r[0] not in seen
        }
        for emp_id in extra_ids:
            calls, conversions = _counts_for(emp_id)
            emp = db.query(EmployeeModel).filter(EmployeeModel.employee_id == emp_id).first()
            agents.append({
                'employee_id': emp_id,
                'employee_name': emp.name if emp else emp_id,
                'target_count': 0,
                'calls': calls,
                'conversions': conversions,
            })
        agents.sort(key=lambda a: (a.get('employee_name') or ''))
    return {
        'date': day,
        'my_target': my_target_row.target_count if my_target_row else 0,
        'my_calls': my_calls,
        'my_conversions': my_conversions,
        'open_records': _bp_open_record_query(db).count(),
        'agents': agents,
    }


@api_router.get('/business-potential-records/bpo-targets')
def list_business_potential_bpo_targets(
    target_date: Optional[str] = None,
    current_user: UserModel = Depends(require_bpo_desk),
    db: Session = Depends(get_db),
):
    if not is_admin_user(current_user):
        raise HTTPException(status_code=403, detail='Only an administrator can view BPO targets')
    day = (target_date or date.today().isoformat()).strip()[:10]
    rows = (
        db.query(BusinessPotentialBpoTargetModel)
        .filter(BusinessPotentialBpoTargetModel.target_date == day)
        .order_by(BusinessPotentialBpoTargetModel.employee_name.asc())
        .all()
    )
    return {
        'date': day,
        'items': [
            {
                'id': row.id,
                'employee_id': row.employee_id,
                'employee_name': row.employee_name,
                'target_date': row.target_date,
                'target_count': row.target_count,
            }
            for row in rows
        ],
    }


@api_router.post('/business-potential-records/bpo-targets')
def upsert_business_potential_bpo_target(
    payload: BusinessPotentialBpoTargetUpsert,
    current_user: UserModel = Depends(require_bpo_desk),
    db: Session = Depends(get_db),
):
    if not is_admin_user(current_user):
        raise HTTPException(status_code=403, detail='Only an administrator can set BPO targets')
    emp_id = (payload.employee_id or '').strip()
    if not emp_id:
        raise HTTPException(status_code=400, detail='Select an employee')
    try:
        count = max(0, int(payload.target_count))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail='Target must be a number')
    day = (payload.target_date or date.today().isoformat()).strip()[:10]
    emp = db.query(EmployeeModel).filter(EmployeeModel.employee_id == emp_id).first()
    actor_id, actor_name = _bp_actor(current_user)
    row = (
        db.query(BusinessPotentialBpoTargetModel)
        .filter(
            BusinessPotentialBpoTargetModel.employee_id == emp_id,
            BusinessPotentialBpoTargetModel.target_date == day,
        )
        .first()
    )
    if row:
        row.target_count = count
        row.employee_name = emp.name if emp else row.employee_name
    else:
        row = BusinessPotentialBpoTargetModel(
            id=str(uuid.uuid4()),
            employee_id=emp_id,
            employee_name=emp.name if emp else emp_id,
            target_date=day,
            target_count=count,
            created_by_employee_id=actor_id,
            created_by_name=actor_name,
        )
        db.add(row)
    db.commit()
    db.refresh(row)
    return {
        'id': row.id,
        'employee_id': row.employee_id,
        'employee_name': row.employee_name,
        'target_date': row.target_date,
        'target_count': row.target_count,
    }


@api_router.get('/business-potential-records/{record_id}', response_model=BusinessPotentialRecord)
def get_business_potential_record(
    record_id: str,
    current_user: UserModel = Depends(require_bpo_workflow),
    db: Session = Depends(get_db),
):
    row = db.query(BusinessPotentialRecordModel).filter(BusinessPotentialRecordModel.id == record_id).first()
    if not row:
        raise HTTPException(status_code=404, detail='Business potential record not found')
    return _hydrate_business_potential_record(row)


@api_router.get('/business-potential-records/{record_id}/follow-ups', response_model=List[BusinessPotentialFollowUp])
def list_business_potential_follow_ups(
    record_id: str,
    current_user: UserModel = Depends(require_bpo_workflow),
    db: Session = Depends(get_db),
):
    row = db.query(BusinessPotentialRecordModel).filter(BusinessPotentialRecordModel.id == record_id).first()
    if not row:
        raise HTTPException(status_code=404, detail='Business potential record not found')
    items = (
        db.query(BusinessPotentialFollowUpModel)
        .filter(BusinessPotentialFollowUpModel.record_id == record_id)
        .order_by(BusinessPotentialFollowUpModel.created_at.desc())
        .all()
    )
    return items


@api_router.post('/business-potential-records/{record_id}/follow-ups', response_model=BusinessPotentialFollowUp)
def add_business_potential_follow_up(
    record_id: str,
    payload: BusinessPotentialFollowUpCreate,
    current_user: UserModel = Depends(require_bpo_workflow),
    db: Session = Depends(get_db),
):
    row = db.query(BusinessPotentialRecordModel).filter(BusinessPotentialRecordModel.id == record_id).first()
    if not row:
        raise HTTPException(status_code=404, detail='Business potential record not found')
    if _bp_is_closed(row):
        if _bp_is_our_client(row):
            raise HTTPException(status_code=400, detail='This record is already marked Our client')
        raise HTTPException(status_code=400, detail='This record is marked not qualified')
    outcome = (payload.outcome or '').strip()
    if outcome not in BP_FOLLOW_UP_STATUS:
        raise HTTPException(status_code=400, detail='Invalid follow-up outcome')
    if outcome in ('converted', 'our_client'):
        raise HTTPException(status_code=400, detail='Use convert to mark this record as Our client')
    next_date = (payload.next_follow_up_date or '').strip() or None
    if next_date:
        try:
            date.fromisoformat(next_date[:10])
            next_date = next_date[:10]
        except ValueError:
            raise HTTPException(status_code=400, detail='Next follow-up date must be YYYY-MM-DD')
    actor_id, actor_name = _bp_actor(current_user)
    reason = (payload.reason or '').strip() or None
    note = (payload.notes or '').strip() or None
    if outcome == 'not_qualified' and not reason:
        raise HTTPException(status_code=400, detail='Select a reason for not qualified')
    if outcome == 'not_qualified':
        stored_notes = f'{reason}. {note}'.strip() if note else reason
    else:
        stored_notes = note
    if not stored_notes:
        raise HTTPException(status_code=400, detail='Add follow-up notes')
    if outcome == 'on_hold' and not next_date:
        next_date = date.today().isoformat()
    if outcome in ('site_visit', 'not_qualified'):
        next_date = None if outcome == 'not_qualified' else next_date
    item = BusinessPotentialFollowUpModel(
        id=str(uuid.uuid4()),
        record_id=record_id,
        outcome=outcome,
        notes=stored_notes,
        next_follow_up_date=next_date,
        created_by_employee_id=actor_id,
        created_by_name=actor_name,
    )
    db.add(item)
    row.bpo_status = BP_FOLLOW_UP_STATUS[outcome]
    row.next_follow_up_date = None if outcome == 'not_qualified' else next_date
    row.last_follow_up_at = datetime.now()
    row.last_follow_up_notes = stored_notes
    row.follow_up_count = int(row.follow_up_count or 0) + 1
    if outcome == 'not_qualified':
        row.bpo_disqualify_reason = reason
    if actor_id and not (row.assigned_to_employee_id or '').strip():
        row.assigned_to_employee_id = actor_id
        row.assigned_to_name = actor_name
    db.commit()
    db.refresh(item)
    return item


@api_router.post('/business-potential-records/{record_id}/convert')
def convert_business_potential_record(
    record_id: str,
    payload: BusinessPotentialConvertRequest,
    current_user: UserModel = Depends(require_bpo_workflow),
    db: Session = Depends(get_db),
):
    row = db.query(BusinessPotentialRecordModel).filter(BusinessPotentialRecordModel.id == record_id).first()
    if not row:
        raise HTTPException(status_code=404, detail='Business potential record not found')
    if _bp_is_closed(row):
        if _bp_is_our_client(row):
            raise HTTPException(status_code=400, detail='This record is already marked Our client')
        raise HTTPException(status_code=400, detail='This record is marked not qualified')
    company = _normalize_ledger_name(payload.company_name)
    contact_name = (payload.contact_person_name or '').strip()
    if not company or not contact_name:
        raise HTTPException(status_code=400, detail='Company name and contact person are required')
    _assert_unique_ledger(db, 0, company, None)
    actor_id, actor_name = _bp_actor(current_user)
    ledger_id = _next_ledger_id(db, 0)
    customer = CustomerModel(
        customer_id=ledger_id,
        company_name=company,
        contact_person_name=contact_name,
        phone=(payload.phone or '').strip() or None,
        email=(payload.email or '').strip() or None,
        address_line=(payload.address_line or '').strip() or None,
        city=(payload.city or '').strip() or None,
        state=(payload.state or '').strip() or None,
        pincode=(payload.pincode or '').strip() or None,
        country='India',
        status='Active',
        entity_type=0,
    )
    db.add(customer)
    try:
        db.commit()
        db.refresh(customer)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail='Customer already exists')
    if customer.phone or customer.email:
        db.add(CustomerContactModel(
            customer_id=customer.id,
            contact_person_name=contact_name,
            phone=customer.phone,
            email=customer.email,
            is_primary=1,
        ))
    if customer.address_line or customer.city:
        db.add(CustomerAddressModel(
            customer_id=customer.id,
            address_line=customer.address_line or '',
            city=customer.city,
            state=customer.state,
            pincode=customer.pincode,
            country='India',
            is_primary=1,
        ))
    now = datetime.now()
    note = (payload.notes or '').strip() or f'Converted from Business Potential to ledger {ledger_id}'
    db.add(BusinessPotentialFollowUpModel(
        id=str(uuid.uuid4()),
        record_id=record_id,
        outcome='our_client',
        notes=note,
        created_by_employee_id=actor_id,
        created_by_name=actor_name,
        created_at=now,
    ))
    row.bpo_status = 'our_client'
    row.last_follow_up_notes = note
    row.converted_customer_id = customer.id
    row.converted_customer_ledger_id = ledger_id
    row.converted_at = now
    row.converted_by_employee_id = actor_id
    row.converted_by_name = actor_name
    row.last_follow_up_at = now
    row.follow_up_count = int(row.follow_up_count or 0) + 1
    row.next_follow_up_date = None
    if actor_id and not (row.assigned_to_employee_id or '').strip():
        row.assigned_to_employee_id = actor_id
        row.assigned_to_name = actor_name
    db.commit()
    return {
        'record_id': record_id,
        'customer_id': customer.id,
        'customer_ledger_id': ledger_id,
        'company_name': customer.company_name,
    }


@api_router.post('/documents/upload')
def upload_document(
    employee_id: str = Form(...),
    employee_name: str = Form(...),
    document_type: str = Form(...),
    file: UploadFile = File(...),
    expiry_date: Optional[str] = Form(None),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    can_upload_any = current_user.role in ['Admin', 'HR', 'Manager']
    if not can_upload_any and str(employee_id).strip() != str(current_user.employee_id or '').strip():
        raise HTTPException(status_code=403, detail='You can only upload documents for yourself')
    
    # Read file content
    file_content = file.file.read()
    safe_name = file.filename or 'document'
    filename = f"{document_type}_{uuid.uuid4()}{Path(safe_name).suffix or '.pdf'}"
    
    # Upload to S3 (required, no local fallback)
    file_path = upload_to_s3(file_content, filename, folder='documents')
    
    if not file_path:
        raise HTTPException(
            status_code=503,
            detail='File upload service is temporarily unavailable. Please try again in a few moments.'
        )
    
    new_document = DocumentModel(
        employee_id=str(employee_id).strip(),
        employee_name=employee_name or '',
        document_type=document_type,
        file_name=safe_name,
        file_path=str(file_path),
        expiry_date=expiry_date
    )
    db.add(new_document)
    db.commit()
    db.refresh(new_document)
    return new_document

@api_router.get('/documents', response_model=List[Document])
def get_documents(employee_id: Optional[str] = None, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    query = db.query(DocumentModel)
    can_view_all = current_user.role in ['Admin', 'HR', 'Manager']
    if can_view_all:
        if employee_id:
            query = query.filter(DocumentModel.employee_id == employee_id)
    else:
        if not current_user.employee_id:
            return []
        query = query.filter(DocumentModel.employee_id == current_user.employee_id)
    return query.order_by(DocumentModel.uploaded_at.desc()).all()

@api_router.get('/documents/{document_id}/download')
def download_document(document_id: str, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    from urllib.parse import urlparse
    from fastapi.responses import Response

    document = db.query(DocumentModel).filter(DocumentModel.id == document_id).first()
    if not document:
        raise HTTPException(status_code=404, detail='Document not found')
    can_view_all = current_user.role in ['Admin', 'HR', 'Manager']
    if not can_view_all and str(document.employee_id) != str(current_user.employee_id or ''):
        raise HTTPException(status_code=403, detail='Not authorized to download this document')

    raw_path = str(document.file_path or '').strip()
    if not raw_path:
        raise HTTPException(status_code=404, detail='File not found')

    # New uploads are stored in S3 URL form; older rows may still point to local filesystem.
    if raw_path.startswith('http://') or raw_path.startswith('https://'):
        if not s3_client or not USE_S3:
            raise HTTPException(status_code=503, detail='File service is unavailable')
        if not S3_BUCKET_NAME or S3_BUCKET_NAME not in raw_path:
            raise HTTPException(status_code=400, detail='Invalid file URL')
        try:
            parsed_url = urlparse(raw_path)
            s3_key = parsed_url.path.lstrip('/')
            if not s3_key:
                raise HTTPException(status_code=404, detail='File not found')
            obj = s3_client.get_object(Bucket=S3_BUCKET_NAME, Key=s3_key)
            file_content = obj['Body'].read()
            content_type = obj.get('ContentType', 'application/octet-stream')
            filename_for_type = str(document.file_name or '').lower()
            if filename_for_type.endswith('.pdf'):
                content_type = 'application/pdf'
            return Response(
                content=file_content,
                media_type=content_type,
                headers={
                    'Content-Disposition': f'inline; filename="{document.file_name or "document"}"',
                    'Cache-Control': 'no-store',
                },
            )
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(status_code=404, detail='File not found')

    file_path = Path(raw_path)
    if not file_path.exists():
        raise HTTPException(status_code=404, detail='File not found')
    return FileResponse(file_path, filename=document.file_name)

@api_router.get('/files/stream')
def stream_file(file_url: str, current_user: UserModel = Depends(get_current_user)):
    """Stream file from S3 for preview (images, PDFs, etc.)"""
    from urllib.parse import urlparse
    from fastapi.responses import Response
    
    if not file_url:
        raise HTTPException(status_code=400, detail='file_url parameter is required')
    
    # Validate it's an S3 URL (security check)
    if S3_BUCKET_NAME not in file_url:
        raise HTTPException(status_code=400, detail='Invalid file URL - only S3 URLs are supported')
    
    try:
        # Parse the S3 URL properly
        # URL format: https://bucket-name.s3.region.amazonaws.com/key/path/file.ext
        parsed_url = urlparse(file_url)
        
        # Extract the path and remove leading slash
        s3_key = parsed_url.path.lstrip('/')
        
        if not s3_key:
            raise HTTPException(status_code=400, detail='Could not extract file key from URL')
        
        logging.info(f"Streaming S3 file: s3://{S3_BUCKET_NAME}/{s3_key}")
        
        # Check if S3 is configured
        if not s3_client or not USE_S3:
            raise HTTPException(status_code=503, detail='File service is unavailable')
        
        # Get object from S3
        response = s3_client.get_object(Bucket=S3_BUCKET_NAME, Key=s3_key)
        file_content = response['Body'].read()
        
        # Determine content type from file extension or S3 metadata
        content_type = response.get('ContentType', 'application/octet-stream')
        filename = s3_key.split('/')[-1]
        # Legacy NOC/media uploads used application/octet-stream; PDFs need application/pdf for iframe preview
        if filename.lower().endswith('.pdf'):
            content_type = 'application/pdf'

        # Return with proper headers for inline display
        return Response(
            content=file_content,
            media_type=content_type,
            headers={
                "Content-Disposition": f"inline; filename=\"{filename}\"",
                "Cache-Control": "public, max-age=3600",
            }
        )
    
    except HTTPException:
        raise
    except Exception as e:
        logging.error(f"Error streaming file from S3: {str(e)}")
        raise HTTPException(status_code=500, detail=f'Error retrieving file: {str(e)}')


def _load_attachment_bytes(file_url: str) -> tuple[bytes, str]:
    if not file_url:
        raise HTTPException(status_code=400, detail='file_url parameter is required')
    parsed = urlparse(file_url)
    filename = (parsed.path or file_url).split('/')[-1] or 'file'
    if S3_BUCKET_NAME and S3_BUCKET_NAME in file_url:
        if not s3_client or not USE_S3:
            raise HTTPException(status_code=503, detail='File service is unavailable')
        s3_key = parsed.path.lstrip('/')
        if not s3_key:
            raise HTTPException(status_code=400, detail='Could not extract file key from URL')
        response = s3_client.get_object(Bucket=S3_BUCKET_NAME, Key=s3_key)
        return response['Body'].read(), filename
    path = parsed.path if parsed.scheme else file_url
    if path.startswith('/uploads/'):
        rel = path[len('/uploads/'):]
        local = (UPLOAD_DIR / rel).resolve()
        if not str(local).startswith(str(UPLOAD_DIR.resolve())) or not local.exists():
            raise HTTPException(status_code=404, detail='File not found')
        return local.read_bytes(), local.name
    raise HTTPException(status_code=400, detail='Invalid file URL')


@api_router.get('/files/preview-email')
def preview_email_attachment(file_url: str, current_user: UserModel = Depends(get_current_user)):
    from attachment_preview import parse_email_bytes
    data, filename = _load_attachment_bytes(file_url)
    try:
        return parse_email_bytes(data, filename)
    except Exception as exc:
        logging.exception('Email preview failed')
        raise HTTPException(status_code=422, detail=f'Could not preview this Outlook email: {exc}')


@api_router.get('/files/preview-raster')
def preview_raster_attachment(file_url: str, current_user: UserModel = Depends(get_current_user)):
    from attachment_preview import psd_to_png_bytes
    from fastapi.responses import Response
    data, filename = _load_attachment_bytes(file_url)
    if not filename.lower().endswith('.psd') and not data[:4] == b'8BPS':
        raise HTTPException(status_code=400, detail='Only PSD files can be previewed as an image')
    try:
        png = psd_to_png_bytes(data)
    except Exception as exc:
        logging.exception('PSD preview failed')
        raise HTTPException(status_code=422, detail=f'Could not preview this PSD file: {exc}')
    return Response(
        content=png,
        media_type='image/png',
        headers={'Content-Disposition': 'inline; filename="preview.png"', 'Cache-Control': 'public, max-age=3600'},
    )

# ============= EXPENSE ROUTES =============

@api_router.post('/expenses', response_model=Expense)
def create_expense(expense_data: ExpenseCreate, current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    # Receipt is now compulsory, so we'll validate it through frontend
    # and require it to be uploaded in the next step
    new_expense = ExpenseModel(
        employee_id=expense_data.employee_id,
        employee_name=expense_data.employee_name,
        amount=expense_data.amount,
        category=expense_data.category,
        description=expense_data.description
    )
    db.add(new_expense)
    db.commit()
    db.refresh(new_expense)
    return new_expense

@api_router.post('/expenses/{expense_id}/receipt')
def upload_expense_receipt(
    expense_id: str,
    file: UploadFile = File(...),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    expense = db.query(ExpenseModel).filter(ExpenseModel.id == expense_id).first()
    if not expense:
        raise HTTPException(status_code=404, detail='Expense not found')
    if expense.employee_id != current_user.employee_id and current_user.role not in ['Admin', 'HR', 'Accountant']:
        raise HTTPException(status_code=403, detail='Not authorized to upload receipt for this expense')
    
    # Read file content
    file_content = file.file.read()
    filename = f"receipt_{uuid.uuid4()}{Path(file.filename).suffix or '.jpg'}"
    
    # Upload to S3 (required, no local fallback)
    receipt_path = upload_to_s3(file_content, filename, folder='expenses')
    
    if not receipt_path:
        raise HTTPException(
            status_code=503,
            detail='File upload service is temporarily unavailable. Please try again in a few moments.'
        )
    
    expense.receipt_path = receipt_path
    db.commit()
    db.refresh(expense)
    return {'receipt_path': receipt_path, 'message': 'Receipt uploaded successfully'}

@api_router.post('/expenses/{expense_id}/attachment')
def upload_expense_attachment(
    expense_id: str,
    file: UploadFile = File(...),
    attachment_index: int = Form(...),  # 1 or 2 for optional attachments
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Upload optional attachments (1 or 2) to S3 for an expense"""
    if attachment_index not in [1, 2]:
        raise HTTPException(status_code=400, detail='attachment_index must be 1 or 2')
    
    expense = db.query(ExpenseModel).filter(ExpenseModel.id == expense_id).first()
    if not expense:
        raise HTTPException(status_code=404, detail='Expense not found')
    if expense.employee_id != current_user.employee_id and current_user.role not in ['Admin', 'HR', 'Accountant']:
        raise HTTPException(status_code=403, detail='Not authorized to upload attachment for this expense')
    
    # Read file content
    file_content = file.file.read()
    filename = f"attachment_{attachment_index}_{uuid.uuid4()}{Path(file.filename).suffix or '.jpg'}"
    
    # Upload to S3
    attachment_path = upload_to_s3(file_content, filename, folder='expenses')
    
    if not attachment_path:
        raise HTTPException(
            status_code=503,
            detail='File upload service is temporarily unavailable. Please try again in a few moments.'
        )
    
    # Update the appropriate attachment field
    if attachment_index == 1:
        expense.attachment_path_1 = attachment_path
    elif attachment_index == 2:
        expense.attachment_path_2 = attachment_path
    
    db.commit()
    db.refresh(expense)
    
    return {
        f'attachment_path_{attachment_index}': attachment_path,
        'message': f'Optional attachment {attachment_index} uploaded successfully'
    }

@api_router.get('/expenses', response_model=List[Expense])
def get_expenses(
    status: Optional[str] = None,
    employee_id: Optional[str] = None,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    query = db.query(ExpenseModel)
    # Accountant can see all expenses (for approval)
    # Admin, HR, Manager can see all expenses
    # Employee can only see their own expenses
    if current_user.role not in ['Admin', 'HR', 'Manager', 'Accountant']:
        query = query.filter(ExpenseModel.employee_id == current_user.employee_id)
    elif employee_id:
        query = query.filter(ExpenseModel.employee_id == employee_id)
    if status:
        query = query.filter(ExpenseModel.status == status)
    return query.order_by(ExpenseModel.created_at.desc()).all()

@api_router.put('/expenses/{expense_id}/action', response_model=Expense)
def update_expense_status(
    expense_id: str,
    action: ExpenseAction,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    expense = db.query(ExpenseModel).filter(ExpenseModel.id == expense_id).first()
    if not expense:
        raise HTTPException(status_code=404, detail='Expense not found')
    
    # Check if expense has receipt attached
    if not expense.receipt_path:
        raise HTTPException(status_code=400, detail='Expense cannot be approved without a receipt attachment')
    
    # Handle approval based on user role and current expense status
    if action.status == 'Rejected':
        # Any approver (Accountant or Admin) can reject at any time
        if current_user.role not in ['Admin', 'Accountant']:
            raise HTTPException(status_code=403, detail='Only Admin or Accountant can reject expenses')
        expense.status = 'Rejected'
        expense.approver_id = action.approver_id
        expense.approver_name = action.approver_name
        # Store rejection reason if provided
        if action.approval_reason:
            expense.accountant_approval_reason = action.approval_reason
    
    elif action.status == 'Partially-Approved':
        # Only Accountant can partially approve from Pending
        if current_user.role != 'Accountant':
            raise HTTPException(status_code=403, detail='Only Accountant can partially approve expenses')
        if expense.status != 'Pending':
            raise HTTPException(status_code=400, detail='Expense must be in Pending status for partial approval')
        
        # Validate approved amount
        if not action.approved_amount or action.approved_amount <= 0:
            raise HTTPException(status_code=400, detail='Approved amount must be greater than 0')
        if action.approved_amount > expense.amount:
            raise HTTPException(status_code=400, detail='Approved amount cannot exceed total expense amount')
        if not action.approval_reason or action.approval_reason.strip() == '':
            raise HTTPException(status_code=400, detail='Reason is required for partial approval')
        
        expense.status = 'Partially-Approved'
        expense.accountant_approver_id = action.approver_id
        expense.accountant_approver_name = action.approver_name
        expense.accountant_approved_at = datetime.now(timezone.utc)
        expense.accountant_approved_amount = action.approved_amount
        expense.accountant_approval_reason = action.approval_reason
    
    elif action.status == 'Accountant-Approved':
        # Only Accountant can approve to Accountant-Approved from Pending
        if current_user.role != 'Accountant':
            raise HTTPException(status_code=403, detail='Only Accountant can approve expenses at first level')
        if expense.status != 'Pending':
            raise HTTPException(status_code=400, detail='Expense must be in Pending status for accountant approval')
        expense.status = 'Accountant-Approved'
        expense.accountant_approver_id = action.approver_id
        expense.accountant_approver_name = action.approver_name
        expense.accountant_approved_at = datetime.now(timezone.utc)
        expense.accountant_approved_amount = None  # Fully approved, no partial amount
    
    elif action.status == 'Approved':
        # Only Admin can approve to Approved from Accountant-Approved or Partially-Approved
        if current_user.role != 'Admin':
            raise HTTPException(status_code=403, detail='Only Admin can approve expenses at second level')
        if expense.status not in ['Accountant-Approved', 'Partially-Approved']:
            raise HTTPException(status_code=400, detail='Expense must be in Accountant-Approved or Partially-Approved status for admin approval')
        expense.status = 'Approved'
        expense.admin_approver_id = action.approver_id
        expense.admin_approver_name = action.approver_name
        expense.admin_approved_at = datetime.now(timezone.utc)
    
    else:
        raise HTTPException(status_code=400, detail='Invalid approval status')
    
    db.commit()
    db.refresh(expense)
    return expense


@api_router.get('/expenses/summary-by-employee')
def get_expenses_summary_by_employee(
    month: Optional[int] = None,
    year: Optional[int] = None,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Admin / Accountant: total approved/rejected/pending expenses per employee for salary compensation."""
    if current_user.role not in ['Admin', 'Accountant']:
        raise HTTPException(status_code=403, detail='Only Admin or Accountant can view expense summary')
    from datetime import datetime as dt
    now = dt.now()
    y = year if year is not None else now.year
    m = month if month is not None else now.month
    all_expenses = db.query(ExpenseModel).all()
    # Filter by created_at year/month
    def in_month(exp):
        if not getattr(exp, 'created_at', None):
            return True
        d = exp.created_at
        return d.year == y and d.month == m
    by_employee = {}
    for exp in all_expenses:
        if not in_month(exp):
            continue
        eid = exp.employee_id or 'unknown'
        name = exp.employee_name or 'Unknown'
        if eid not in by_employee:
            by_employee[eid] = {'employee_id': eid, 'employee_name': name, 'total_approved': 0.0, 'total_rejected': 0.0, 'total_pending': 0.0}
        amt = float(exp.amount or 0)
        
        if exp.status == 'Approved':
            # Fully approved amount
            by_employee[eid]['total_approved'] += amt
        elif exp.status == 'Partially-Approved':
            # Approved amount goes to approved
            partial_amt = float(exp.accountant_approved_amount or 0)
            by_employee[eid]['total_approved'] += partial_amt
            # Unapproved amount is counted as rejected
            by_employee[eid]['total_rejected'] += (amt - partial_amt)
        elif exp.status == 'Rejected':
            by_employee[eid]['total_rejected'] += amt
        else:
            # Pending and Accountant-Approved both count as pending
            by_employee[eid]['total_pending'] += amt
    result = list(by_employee.values())
    result.sort(key=lambda x: (x['employee_name'].lower(), x['employee_id']))
    return {'month': m, 'year': y, 'employees': result}


# ============= USERS / ROLES ROUTES =============

@api_router.get('/users', response_model=List[UserDetails])
def get_users(current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    if current_user.role != 'Admin':
        raise HTTPException(status_code=403, detail='Only Admin can access user/role management')
    users = db.query(UserModel).all()
    result = []
    for u in users:
        data = {
            'id': u.id,
            'email': u.email,
            'name': u.name,
            'role': u.role,
            'employee_id': u.employee_id,
            'created_at': u.created_at,
            'phone': None,
            'department': None,
            'job_role': None,
            'joining_date': None,
            'salary': None,
            'status': None,
            'profile_photo': None,
            'address': None,
            'emergency_contact': None
        }
        if u.employee_id:
            emp = db.query(EmployeeModel).filter(EmployeeModel.employee_id == u.employee_id).first()
            if emp:
                data.update({
                    'phone': emp.phone,
                    'department': emp.department,
                    'job_role': emp.job_role,
                    'joining_date': emp.joining_date,
                    'salary': emp.salary,
                    'status': emp.status,
                    'profile_photo': emp.profile_photo,
                    'address': emp.address,
                    'emergency_contact': emp.emergency_contact
                })
        result.append(data)
    return result

@api_router.put('/users/{user_id}/role', response_model=UserDetails)
def update_user_role(
    user_id: str,
    payload: UserRoleUpdate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    if current_user.role != 'Admin':
        raise HTTPException(status_code=403, detail='Only Admin can change user roles')
    role_row = db.query(RoleModel).filter(RoleModel.name == payload.role.strip()).first()
    if not role_row:
        raise HTTPException(status_code=400, detail='Invalid role name')
    user = db.query(UserModel).filter(UserModel.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail='User not found')
    user.role = payload.role.strip()
    db.commit()
    db.refresh(user)
    user_data = {
        'id': user.id,
        'email': user.email,
        'name': user.name,
        'role': user.role,
        'employee_id': user.employee_id,
        'created_at': user.created_at,
        'phone': None,
        'department': None,
        'job_role': None,
        'joining_date': None,
        'salary': None,
        'status': None,
        'profile_photo': None,
        'address': None,
        'emergency_contact': None
    }
    if user.employee_id:
        emp = db.query(EmployeeModel).filter(EmployeeModel.employee_id == user.employee_id).first()
        if emp:
            user_data.update({
                'phone': emp.phone,
                'department': emp.department,
                'job_role': emp.job_role,
                'joining_date': emp.joining_date,
                'salary': emp.salary,
                'status': emp.status,
                'profile_photo': emp.profile_photo,
                'address': emp.address,
                'emergency_contact': emp.emergency_contact
            })
    return user_data


@api_router.put('/users/{user_id}/email', response_model=UserDetails)
def update_user_email(
    user_id: str,
    payload: UserEmailUpdate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    if current_user.role != 'Admin':
        raise HTTPException(status_code=403, detail='Only Admin can change user email')

    user = db.query(UserModel).filter(UserModel.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail='User not found')

    new_email = str(payload.email).strip().lower()
    if not new_email:
        raise HTTPException(status_code=400, detail='Email is required')

    existing = db.query(UserModel).filter(func.lower(UserModel.email) == new_email).first()
    if existing and existing.id != user.id:
        raise HTTPException(status_code=400, detail='Email already registered')

    user.email = new_email
    if user.employee_id:
        emp = db.query(EmployeeModel).filter(EmployeeModel.employee_id == user.employee_id).first()
        if emp:
            emp.email = new_email

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail='Email already exists')

    db.refresh(user)
    user_data = {
        'id': user.id,
        'email': user.email,
        'name': user.name,
        'role': user.role,
        'employee_id': user.employee_id,
        'created_at': user.created_at,
        'phone': None,
        'department': None,
        'job_role': None,
        'joining_date': None,
        'salary': None,
        'status': None,
        'profile_photo': None,
        'address': None,
        'emergency_contact': None
    }
    if user.employee_id:
        emp = db.query(EmployeeModel).filter(EmployeeModel.employee_id == user.employee_id).first()
        if emp:
            user_data.update({
                'phone': emp.phone,
                'department': emp.department,
                'job_role': emp.job_role,
                'joining_date': emp.joining_date,
                'salary': emp.salary,
                'status': emp.status,
                'profile_photo': emp.profile_photo,
                'address': emp.address,
                'emergency_contact': emp.emergency_contact
            })
    user_data['permissions'] = get_permissions_for_role(db, user.role)
    return user_data


@api_router.post('/users/{user_id}/reset-password')
def admin_reset_user_password(
    user_id: str,
    payload: AdminPasswordResetRequest,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Admin-only: set a new password for any user (no verification flow)."""
    if current_user.role != 'Admin':
        raise HTTPException(status_code=403, detail='Only Admin can reset user passwords')

    user = db.query(UserModel).filter(UserModel.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail='User not found')

    new_password = (payload.new_password or '').strip()
    if not new_password:
        raise HTTPException(status_code=400, detail='new_password is required')

    user.password = hash_password(new_password)
    db.commit()
    return {'message': 'Password reset successfully'}


# --------------- Role CRUD (create/edit/delete roles; Admin role protected) ---------------
def get_permissions_for_role(db: Session, role_name: str) -> List[str]:
    """Get list of permissions for a given role from the database"""
    name = (role_name or '').strip()
    if not name:
        return []
    r = db.query(RoleModel).filter(RoleModel.name == name).first()
    if not r:
        from sqlalchemy import func
        r = db.query(RoleModel).filter(func.lower(RoleModel.name) == name.lower()).first()
    if not r:
        return []
    perms = []
    if r.permissions:
        try:
            perms = json.loads(r.permissions)
        except Exception:
            perms = []
    return perms


def _role_to_dict(r: RoleModel):
    perms = []
    if r.permissions:
        try:
            perms = json.loads(r.permissions)
        except Exception:
            perms = []
    return {
        "id": r.id,
        "name": r.name,
        "permissions": perms,
        "is_system": bool(r.is_system),
    }


@api_router.get('/roles')
def list_roles(current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    if current_user.role != 'Admin':
        raise HTTPException(status_code=403, detail='Only Admin can manage roles')
    roles = db.query(RoleModel).order_by(RoleModel.name).all()
    return [_role_to_dict(r) for r in roles]


@api_router.get('/roles/permission-keys')
def get_permission_keys(current_user: UserModel = Depends(get_current_user)):
    if current_user.role != 'Admin':
        raise HTTPException(status_code=403, detail='Only Admin can access')
    return {"permission_keys": DEFAULT_PERMISSION_KEYS}


@api_router.post('/roles')
def create_role(
    payload: RoleCreate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    if current_user.role != 'Admin':
        raise HTTPException(status_code=403, detail='Only Admin can create roles')
    existing = db.query(RoleModel).filter(RoleModel.name == payload.name.strip()).first()
    if existing:
        raise HTTPException(status_code=400, detail='Role name already exists')
    valid = set(DEFAULT_PERMISSION_KEYS)
    perms = [p for p in payload.permissions if p in valid]
    role = RoleModel(
        name=payload.name.strip(),
        permissions=json.dumps(perms),
        is_system=0
    )
    db.add(role)
    db.commit()
    db.refresh(role)
    return _role_to_dict(role)


@api_router.put('/roles/{role_id}')
def update_role(
    role_id: str,
    payload: RoleUpdate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    if current_user.role != 'Admin':
        raise HTTPException(status_code=403, detail='Only Admin can update roles')
    role = db.query(RoleModel).filter(RoleModel.id == role_id).first()
    if not role:
        raise HTTPException(status_code=404, detail='Role not found')
    if role.is_system or role.name == 'Admin':
        raise HTTPException(status_code=400, detail='Admin role cannot be edited')
    if payload.name is not None:
        name = payload.name.strip()
        if name != role.name:
            other = db.query(RoleModel).filter(RoleModel.name == name).first()
            if other:
                raise HTTPException(status_code=400, detail='Role name already exists')
            role.name = name
    if payload.permissions is not None:
        valid = set(DEFAULT_PERMISSION_KEYS)
        role.permissions = json.dumps([p for p in payload.permissions if p in valid])
    db.commit()
    db.refresh(role)
    return _role_to_dict(role)


@api_router.delete('/roles/{role_id}')
def delete_role(
    role_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    if current_user.role != 'Admin':
        raise HTTPException(status_code=403, detail='Only Admin can delete roles')
    role = db.query(RoleModel).filter(RoleModel.id == role_id).first()
    if not role:
        raise HTTPException(status_code=404, detail='Role not found')
    if role.is_system or role.name == 'Admin':
        raise HTTPException(status_code=400, detail='Admin role cannot be deleted')
    count = db.query(UserModel).filter(UserModel.role == role.name).count()
    if count > 0:
        raise HTTPException(status_code=400, detail=f'Cannot delete: {count} user(s) have this role. Reassign them first.')
    db.delete(role)
    db.commit()
    return {"message": "Role deleted"}


# ============= DAILY WORK LOG ROUTES =============

@api_router.post('/daily-work-logs', response_model=DailyWorkLog)
def create_daily_work_log(
    data: DailyWorkLogCreate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    if data.employee_id != current_user.employee_id and current_user.role not in ['Admin', 'HR', 'Manager']:
        raise HTTPException(status_code=403, detail='Not authorized to submit work log for another employee')
    # Pin self-submits to attendance calendar day so UTC client dates cannot block punch-out
    log_date = data.log_date
    if data.employee_id == current_user.employee_id:
        log_date = attendance_local_date_str()
    existing = db.query(DailyWorkLogModel).filter(
        DailyWorkLogModel.employee_id == data.employee_id,
        DailyWorkLogModel.log_date == log_date
    ).first()
    if existing:
        raise HTTPException(status_code=400, detail='Work log already submitted for this date')
    new_log = DailyWorkLogModel(
        employee_id=data.employee_id,
        employee_name=data.employee_name,
        log_date=log_date,
        summary=data.summary
    )
    db.add(new_log)
    db.commit()
    db.refresh(new_log)
    return new_log

@api_router.get('/daily-work-logs', response_model=List[DailyWorkLog])
def get_daily_work_logs(
    employee_id: Optional[str] = None,
    month: Optional[str] = None,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    query = db.query(DailyWorkLogModel)
    if current_user.role not in ['Admin', 'HR', 'Manager']:
        query = query.filter(DailyWorkLogModel.employee_id == current_user.employee_id)
    elif employee_id:
        query = query.filter(DailyWorkLogModel.employee_id == employee_id)
    if month:
        query = query.filter(DailyWorkLogModel.log_date.like(f'{month}%'))
    return query.order_by(DailyWorkLogModel.log_date.desc()).all()

@api_router.get('/daily-work-logs/check-today')
def check_today_work_log(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Check if user has submitted work log for today (attendance timezone calendar day)."""
    today = attendance_local_date_str()
    existing = db.query(DailyWorkLogModel).filter(
        DailyWorkLogModel.employee_id == current_user.employee_id,
        DailyWorkLogModel.log_date == today
    ).first()
    return {'has_logged_today': existing is not None, 'today': today}

# ============= LEADS ROUTES (role permission: leads) =============

def user_has_leads_access(current_user: UserModel, db: Session) -> bool:
    """Admin, legacy Manager/Sales, or any role with the leads screen permission."""
    if current_user.role == 'Admin':
        return True
    if current_user.role in ['Manager', 'Sales']:
        return True
    return 'leads' in get_permissions_for_role(db, current_user.role)


def require_leads_access(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not user_has_leads_access(current_user, db):
        raise HTTPException(status_code=403, detail='You do not have access to leads')
    return current_user


def require_admin_console(current_user: UserModel = Depends(get_current_user)):
    if current_user.role != 'Admin':
        raise HTTPException(status_code=403, detail='Only Admin can access admin console')
    return current_user


def can_edit_lead(lead: LeadModel, current_user: UserModel, db: Session) -> bool:
    """Admin: any record. Manager: any lead. Others with leads access: created by or assigned to them."""
    if can_manage_any_record(current_user):
        return True
    role = _user_role_normalized(current_user)
    if role == 'manager':
        return True
    if not user_has_leads_access(current_user, db):
        return False
    emp = str(current_user.employee_id or '')
    if not emp:
        return False
    if lead.created_by_employee_id and str(lead.created_by_employee_id) == emp:
        return True
    if lead.assigned_to_employee_id and str(lead.assigned_to_employee_id) == emp:
        return True
    return False


def _deserialize_lead_contacts(lead: LeadModel) -> None:
    """Parse contacts JSON on the ORM instance for API serialization."""
    if not getattr(lead, 'contacts', None):
        lead.contacts = None
        return
    if isinstance(lead.contacts, list):
        return
    try:
        lead.contacts = json.loads(lead.contacts)
    except Exception:
        lead.contacts = []


def _resolve_lead_vendor_name(db: Session, vendor_id: Optional[str], vendor_name: Optional[str]) -> Optional[str]:
    if vendor_name:
        return vendor_name
    if not vendor_id:
        return None
    row = db.query(CustomerModel).filter(CustomerModel.id == vendor_id).first()
    return row.company_name if row else None


def _new_vendor_selection_row() -> dict:
    return {
        'id': f'vs-{uuid.uuid4().hex[:12]}',
        'vendor_name': '',
        'date': '',
        'enquiry_sent_to_customer': '',
        'attachments': [],
        'technical_clearance_from_vendor': None,
        'technical_clearance_attachments': [],
        'techno_commercial_offer_attachments': [],
    }


def _vendor_row_complete(row: dict) -> bool:
    return bool(
        str(row.get('vendor_name') or '').strip()
        and str(row.get('date') or '').strip()
        and str(row.get('enquiry_sent_to_customer') or '').strip()
        and row.get('technical_clearance_from_vendor') is True
    )


def _purchase_row_has_vendor(row: dict) -> bool:
    return bool(str(row.get('vendor_id') or '').strip() or str(row.get('vendor_name') or '').strip())


def _purchase_quote_complete(row: dict) -> bool:
    try:
        price = float(row.get('quoted_price') or 0)
    except (TypeError, ValueError):
        return False
    return bool(
        price > 0
        and str(row.get('warranty') or '').strip()
        and (
            str(row.get('delivery_date') or '').strip()
            or str(row.get('delivery_period') or '').strip()
        )
    )


def _inquiry_for_vendor(payload: dict, vendor_id: str, vendor_name: str):
    for row in payload.get('vendor_inquiries') or []:
        if not isinstance(row, dict):
            continue
        if vendor_id and row.get('vendor_id') == vendor_id:
            return row
        if not vendor_id and str(row.get('vendor_name') or '').strip() == str(vendor_name or '').strip():
            return row
    return None


def _vendor_inquiry_quote_complete(inquiry: dict) -> bool:
    if not inquiry:
        return False
    notes = str(inquiry.get('technical_data_notes') or '').strip()
    attachments = inquiry.get('technical_data_attachments') or []
    return bool(
        str(inquiry.get('inquiry_date') or '').strip()
        and (notes or (isinstance(attachments, list) and len(attachments) > 0))
    )


def _vendor_selection_stage_complete(payload: dict) -> bool:
    """Vendor assigned, inquiry prepared, and quote captured (price, technical data, warranty/delivery)."""
    if payload.get('technical_approved') is True:
        return True
    mp = payload.get('material_product') or {}
    purchase = mp.get('purchase_items') or []
    named = [
        row for row in purchase
        if isinstance(row, dict) and str(row.get('item_name') or '').strip()
    ]
    if not named:
        return True
    if not all(_purchase_row_has_vendor(row) for row in named):
        return False
    if not all(_purchase_quote_complete(row) for row in named):
        return False
    seen = set()
    for row in named:
        key = str(row.get('vendor_id') or row.get('vendor_name') or '').strip()
        if not key or key in seen:
            continue
        seen.add(key)
        inquiry = _inquiry_for_vendor(payload, str(row.get('vendor_id') or ''), str(row.get('vendor_name') or ''))
        if not _vendor_inquiry_quote_complete(inquiry):
            return False
    return True


def _default_carry_order_workflow_payload() -> dict:
    return {
        'technical_approved': None,
        'commercial_otx_comment': '',
        'technical_attachments': [],
        'vendor_selections': [_new_vendor_selection_row()],
        'vendor_inquiries': [],
        'bom_attachments': [],
        'otx_date_from': '',
        'otx_date_to': '',
        'opportunity_assessment': {
            'business_category': '',
            'product_categories': [],
            'product_category_other': '',
            'consultancy_category': '',
            'consultancy_category_other': '',
            'renewal_cgw_noc_id': '',
            'renewal_cgw_inventory_id': '',
            'renewal_cgw_noc_no': '',
            'renewal_cgw_noc_label': '',
            'technical_datas_required': None,
            'site_visit_required': None,
            'expected_enquiry_closing_date': '',
            'site_visit_date': '',
            'site_visit_assignees': [],
            'site_visit_others': [],
            'site_visit_status': '',
            'site_visit_photos': [],
            'technical_discussions': '',
            'technical_datasheet_drawing': [],
            'existing_equipment_details': '',
            'process_parameters': '',
            'minutes_of_meeting': '',
            'customer_signature': None,
            'engineer_signature': None,
            'site_visit_follow_ups': [],
            'site_visit_assignee_employee_id': '',
            'site_visit_assignee_name': '',
            'site_visit_task_ids': {},
            'site_visit_other': {
                'name': '',
                'mobile': '',
                'email': '',
                'address': '',
                'id_proof': None,
            },
        },
        'technical_assessment': {
            'items': [],
            'follow_ups': [],
        },
        'material_product': {
            'stock_items': [],
            'purchase_items': [],
            'follow_ups': [],
        },
        'bom': {
            'materials': [],
            'install_cost': 0,
            'testing_cost': 0,
            'packaging_cost': 0,
            'transport_mode': 'AIR',
            'transport_cost': 0,
            'cost_of_ap': 0,
            'margin_amount': 0,
            'profit_margin_pct': 0,
        },
        'offers': [],
        'follow_ups': [],
        'offer_profit_margin_pct': 0,
        'offer_revisions': [],
        'lead_offer_no': '',
        'client_outcome': None,
        'agreed_revision_id': None,
        'closed_won': {
            'win_confirmation': '',
            'attachments': [],
            'order_value': None,
            'terms': '',
            'packaging_regulations': '',
            'payment_terms': '',
            'warranty_delivery': '',
        },
        'closed_lost': {
            'reasons': [],
            'notes': '',
        },
    }


PRODUCT_CATEGORY_OTHER = 'Other'
CONSULTANCY_CATEGORY_OTHER = 'other'


def _has_attachment_ref(ref) -> bool:
    if not isinstance(ref, dict):
        return False
    return bool(
        ref.get('id')
        or ref.get('attachment_id')
        or ref.get('file_url')
        or ref.get('url')
    )


def _site_visit_assignees(oa: dict) -> List[dict]:
    """Employee assignees, migrating legacy single-assignee payloads."""
    rows = oa.get('site_visit_assignees')
    normalized: List[dict] = []
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            emp_id = str(row.get('employee_id') or row.get('id') or '').strip()
            if not emp_id or emp_id.lower() == 'other':
                continue
            normalized.append({'employee_id': emp_id, 'name': str(row.get('name') or '').strip()})
    if normalized:
        return normalized

    legacy_id = str(oa.get('site_visit_assignee_employee_id') or '').strip()
    if legacy_id and legacy_id.lower() != 'other':
        return [{
            'employee_id': legacy_id,
            'name': str(oa.get('site_visit_assignee_name') or '').strip(),
        }]
    return []


def _site_visit_other_people(oa: dict) -> List[dict]:
    rows = oa.get('site_visit_others')
    normalized: List[dict] = []
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            if any(
                str(row.get(key) or '').strip()
                for key in ('name', 'mobile', 'email', 'address')
            ) or row.get('id_proof'):
                normalized.append(row)
    if normalized:
        return normalized

    legacy = oa.get('site_visit_other')
    legacy_is_other = str(oa.get('site_visit_assignee_employee_id') or '').strip().lower() == 'other'
    if legacy_is_other and isinstance(legacy, dict) and (
        str(legacy.get('name') or '').strip() or legacy.get('id_proof')
    ):
        return [legacy]
    return []


def _site_visit_other_complete(person: dict) -> bool:
    return bool(
        str(person.get('name') or '').strip()
        and str(person.get('mobile') or '').strip()
        and str(person.get('email') or '').strip()
        and str(person.get('address') or '').strip()
        and _has_attachment_ref(person.get('id_proof'))
    )


def _site_visit_done_complete(oa: dict) -> bool:
    photos = oa.get('site_visit_photos')
    datasheets = oa.get('technical_datasheet_drawing')
    return bool(
        isinstance(photos, list)
        and len(photos) > 0
        and str(oa.get('technical_discussions') or '').strip()
        and isinstance(datasheets, list)
        and len(datasheets) > 0
        and str(oa.get('existing_equipment_details') or '').strip()
        and str(oa.get('process_parameters') or '').strip()
        and str(oa.get('minutes_of_meeting') or '').strip()
        and _has_attachment_ref(oa.get('customer_signature'))
        and _has_attachment_ref(oa.get('engineer_signature'))
    )


def _technical_assessment_complete(payload: dict) -> bool:
    """Technical assessment is free-form: one answered question is the minimum."""
    ta = payload.get('technical_assessment') or {}
    items = ta.get('items') or []
    if not isinstance(items, list):
        return False
    return any(
        isinstance(row, dict)
        and str(row.get('question') or '').strip()
        and str(row.get('answer') or '').strip()
        for row in items
    )


def _material_row_started(row: dict) -> bool:
    return bool(
        str(row.get('item_name') or '').strip()
        or str(row.get('specification') or '').strip()
        or str(row.get('quantity') or '').strip()
    )


def _material_row_filled(row: dict) -> bool:
    try:
        qty = float(row.get('quantity') or 0)
    except (TypeError, ValueError):
        return False
    return bool(
        str(row.get('item_name') or '').strip()
        and qty > 0
        and str(row.get('uom') or '').strip()
    )


def _material_product_complete(payload: dict) -> bool:
    """At least one finished item, and no row left half-typed."""
    mp = payload.get('material_product') or {}
    rows = []
    for key in ('stock_items', 'purchase_items'):
        value = mp.get(key) or []
        if isinstance(value, list):
            rows.extend([r for r in value if isinstance(r, dict)])
    if not any(_material_row_filled(r) for r in rows):
        return False
    return all(_material_row_filled(r) for r in rows if _material_row_started(r))


def _named_material_rows(rows) -> List[dict]:
    if not isinstance(rows, list):
        return []
    return [
        row for row in rows
        if isinstance(row, dict) and str(row.get('item_name') or '').strip()
    ]


def _parse_money(value) -> float:
    try:
        if isinstance(value, (int, float)):
            return float(value)
        cleaned = str(value or '').replace('₹', '').replace(',', '').strip()
        return float(cleaned) if cleaned else 0.0
    except (TypeError, ValueError):
        return 0.0


def _positive_number(value) -> bool:
    return _parse_money(value) > 0


def _is_cgwb_noc_consultancy(payload: dict) -> bool:
    oa = (payload or {}).get('opportunity_assessment') or {}
    if str(oa.get('business_category') or '').strip().lower() != 'consultancy':
        return False
    return str(oa.get('consultancy_category') or '').strip() in ('new_cgwb_noc', 'renewal_cgwb_noc')


def _cgwb_required_data_complete(oa: dict) -> bool:
    data = oa.get('cgwb_required_data') or {}
    if data.get('skipped') is True:
        return True
    pan = str(data.get('pan') or '').strip()
    gst = str(data.get('gst') or '').strip()
    attachments = data.get('attachments') or []
    ready = [
        row for row in attachments
        if isinstance(row, dict)
        and str(row.get('attachment_name') or '').strip()
        and str(row.get('file_url') or row.get('file_name') or '').strip()
    ]
    return bool(pan and gst and ready)


def _liaison_costing_complete(payload: dict) -> bool:
    rows = ((payload or {}).get('bom') or {}).get('liaison_lines') or []
    started = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if (
            str(row.get('liaison_name') or '').strip()
            or str(row.get('government_body') or '').strip()
            or _positive_number(row.get('amount'))
        ):
            started.append(row)
    if not started:
        return False
    for row in started:
        body = str(row.get('government_body') or '').strip().upper()
        if body not in ('SPCB', 'CGWA'):
            return False
        if not str(row.get('liaison_name') or '').strip():
            return False
        if not _positive_number(row.get('amount')):
            return False
    return True


def _bom_costing_complete(payload: dict) -> bool:
    """Priced stock + vendor lines that are fully filled. Legacy BOM materials still allowed."""
    if _is_cgwb_noc_consultancy(payload):
        return _liaison_costing_complete(payload)
    mp = payload.get('material_product') or {}
    stock = [row for row in _named_material_rows(mp.get('stock_items')) if _material_row_filled(row)]
    purchase = [row for row in _named_material_rows(mp.get('purchase_items')) if _material_row_filled(row)]
    if stock or purchase:
        if any(not _positive_number(row.get('unit_cost')) for row in stock):
            return False
        if any(not _positive_number(row.get('quoted_price') or row.get('unit_cost')) for row in purchase):
            return False
        return True
    materials = (payload.get('bom') or {}).get('materials') or []
    return any(
        isinstance(row, dict)
        and str(row.get('material_name') or '').strip()
        and _positive_number(row.get('base_cost'))
        for row in materials
    )


def _json_bool(value):
    """True/False from JSON, including 0/1 and yes/no strings."""
    if isinstance(value, bool):
        return value
    if value in (1, '1', 'true', 'True', 'yes', 'Yes'):
        return True
    if value in (0, '0', 'false', 'False', 'no', 'No'):
        return False
    return None


def _opportunity_assessment_complete(payload: dict) -> bool:
    """Requirement Analysis gate — mirrors isOpportunityAssessmentComplete on the frontend."""
    oa = payload.get('opportunity_assessment') or {}
    cats = oa.get('product_categories') or []
    tech_flag = _json_bool(oa.get('technical_datas_required'))
    visit_flag = _json_bool(oa.get('site_visit_required'))
    consultancy = str(oa.get('business_category') or '').strip().lower() == 'consultancy'
    consultancy_cat = str(oa.get('consultancy_category') or '').strip()
    category_ok = bool(consultancy_cat) if consultancy else (isinstance(cats, list) and len(cats) > 0)
    if _is_cgwb_noc_consultancy(payload):
        if not str(oa.get('business_category') or '').strip() or not category_ok:
            return False
        if consultancy_cat == CONSULTANCY_CATEGORY_OTHER and not str(oa.get('consultancy_category_other') or '').strip():
            return False
        if consultancy_cat == 'renewal_cgwb_noc' and not str(oa.get('renewal_cgw_noc_id') or '').strip():
            return False
        return _cgwb_required_data_complete(oa)
    base_ok = bool(
        str(oa.get('business_category') or '').strip()
        and category_ok
        and tech_flag is not None
        and visit_flag is not None
        and str(oa.get('expected_enquiry_closing_date') or '').strip()
    )
    if not base_ok:
        return False
    if consultancy and consultancy_cat == CONSULTANCY_CATEGORY_OTHER and not str(oa.get('consultancy_category_other') or '').strip():
        return False
    if consultancy and consultancy_cat == 'renewal_cgwb_noc' and not str(oa.get('renewal_cgw_noc_id') or '').strip():
        return False
    if not consultancy and PRODUCT_CATEGORY_OTHER in cats and not str(oa.get('product_category_other') or '').strip():
        return False
    if visit_flag is not True:
        return True
    if not str(oa.get('site_visit_date') or '').strip():
        return False

    employees = _site_visit_assignees(oa)
    others = _site_visit_other_people(oa)
    if not employees and not others:
        return False
    if any(not _site_visit_other_complete(person) for person in others):
        return False

    status = str(oa.get('site_visit_status') or '').strip().lower()
    if not status:
        return False
    return True

# Site-visit Telegram: morning notice at 06:00, then 3 hourly reminders (07/08/09).
SITE_VISIT_TELEGRAM_SLOTS = {
    6: 'morning',
    7: 'reminder_1',
    8: 'reminder_2',
    9: 'reminder_3',
}


def _parse_workflow_payload_raw(raw) -> Optional[dict]:
    if raw is None or raw == '':
        return None
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _format_site_visit_telegram_message(lead: LeadModel, oa: dict, slot_key: str) -> str:
    visit_date = str(oa.get('site_visit_date') or '').strip()
    names = [
        a['name'] or a['employee_id']
        for a in _site_visit_assignees(oa)
    ]
    assignee = ', '.join(names) if names else 'you'
    company = (getattr(lead, 'company', None) or '').strip() or '—'
    contact = (getattr(lead, 'contact_name', None) or '').strip() or '—'
    if slot_key == 'morning':
        header = '📍 Site visit scheduled today'
    elif slot_key == 'reminder_1':
        header = '⏰ Site visit reminder (1/3)'
    elif slot_key == 'reminder_2':
        header = '⏰ Site visit reminder (2/3)'
    else:
        header = '⏰ Site visit reminder (3/3)'
    lines = [
        header,
        '',
        f'Company: {company}',
        f'Contact: {contact}',
        f'Visit date: {visit_date}',
        f'Assigned to: {assignee}',
    ]
    brief = (getattr(lead, 'brief_of_enquiry', None) or '').strip()
    if brief:
        preview = brief if len(brief) <= 400 else brief[:397] + '...'
        lines.extend(['', 'Brief of enquiry:', preview])
    lines.extend(['', 'Open the lead in Resoline CRM for details.'])
    return '\n'.join(lines)


def run_site_visit_telegram_reminders_job(force_hour: Optional[int] = None) -> Dict[str, Any]:
    """Notify company assignees on Telegram for site visits due today.

    Runs at 06:00 (initial) and 07/08/09 (three hourly reminders) in ATTENDANCE_TIMEZONE.
    Skips 'Other' assignees (external people without CRM Telegram links).
    """
    out: Dict[str, Any] = {
        'slot': None,
        'checked': 0,
        'sent': 0,
        'skipped': 0,
        'errors': 0,
        'details': [],
    }
    if not telegram_enabled():
        out['skipped_reason'] = 'telegram_disabled'
        logging.info('Site visit Telegram reminders skipped: bot token not configured')
        return out

    now = attendance_local_now()
    hour = int(force_hour) if force_hour is not None else now.hour
    slot_key = SITE_VISIT_TELEGRAM_SLOTS.get(hour)
    if not slot_key:
        out['skipped_reason'] = 'outside_notify_hours'
        return out
    out['slot'] = slot_key
    today = now.strftime('%Y-%m-%d')

    db = SessionLocal()
    try:
        leads = (
            db.query(LeadModel)
            .filter(LeadModel.workflow_payload.isnot(None))
            .filter(LeadModel.status.notin_(['Lost', 'Won']))
            .all()
        )
        for lead in leads:
            out['checked'] += 1
            payload = _parse_workflow_payload_raw(lead.workflow_payload)
            if not payload:
                continue
            oa = payload.get('opportunity_assessment') or {}
            if oa.get('site_visit_required') is not True:
                continue
            visit_date = str(oa.get('site_visit_date') or '').strip()
            if visit_date != today:
                continue
            assignees = _site_visit_assignees(oa)
            if not assignees:
                continue
            if str(oa.get('site_visit_status') or '').strip().lower() == 'done':
                continue

            notices = oa.get('site_visit_telegram_notices') or {}
            if not isinstance(notices, dict):
                notices = {}
            if str(notices.get('date') or '') != today:
                notices = {'date': today, 'sent_slots': []}
            sent_slots = notices.get('sent_slots') or []
            if not isinstance(sent_slots, list):
                sent_slots = []
            if slot_key in sent_slots:
                out['skipped'] += 1
                continue

            message = _format_site_visit_telegram_message(lead, oa, slot_key)
            delivered = 0
            for assignee in assignees:
                assignee_id = assignee['employee_id']
                chat_id = _telegram_chat_id_for_employee(db, assignee_id)
                if not chat_id:
                    out['skipped'] += 1
                    out['details'].append({
                        'lead_id': lead.id,
                        'employee_id': assignee_id,
                        'status': 'no_telegram_chat_id',
                    })
                    logging.warning(
                        'Site visit Telegram skipped: no chat_id for employee %s (lead %s)',
                        assignee_id,
                        lead.id,
                    )
                    continue

                ok, error = send_telegram_message_verbose(message, chat_id)
                if not ok:
                    out['errors'] += 1
                    out['details'].append({
                        'lead_id': lead.id,
                        'employee_id': assignee_id,
                        'status': 'send_failed',
                        'error': error,
                    })
                    logging.warning(
                        'Site visit Telegram failed for lead %s employee %s: %s',
                        lead.id,
                        assignee_id,
                        error,
                    )
                    continue

                delivered += 1
                out['sent'] += 1
                out['details'].append({
                    'lead_id': lead.id,
                    'employee_id': assignee_id,
                    'status': 'sent',
                    'slot': slot_key,
                })

            # Only mark the slot done when at least one assignee was reached,
            # so a transient failure still retries on the next slot.
            if delivered:
                sent_slots = list(sent_slots) + [slot_key]
                oa['site_visit_telegram_notices'] = {'date': today, 'sent_slots': sent_slots}
                payload['opportunity_assessment'] = oa
                lead.workflow_payload = _serialize_workflow_payload(payload)

        db.commit()
    except Exception as exc:
        db.rollback()
        out['errors'] += 1
        out['skipped_reason'] = f'job_error: {exc}'
        logging.exception('Site visit Telegram reminder job failed')
    finally:
        db.close()

    logging.info(
        'Site visit Telegram job slot=%s sent=%s skipped=%s errors=%s checked=%s',
        slot_key,
        out['sent'],
        out['skipped'],
        out['errors'],
        out['checked'],
    )
    return out


def _next_task_number_id(db: Session) -> str:
    max_task_num = db.query(
        func.max(cast(func.substr(TaskModel.task_id, 5), Integer))
    ).scalar()
    next_task_num = (max_task_num or 0) + 1
    return f'TASK{str(next_task_num).zfill(5)}'


def _ensure_site_visit_task_for_lead(
    db: Session,
    lead: LeadModel,
    payload: dict,
    current_user: UserModel,
) -> dict:
    """Create/update one Tasks-screen task per employee assigned to the site visit."""
    if not isinstance(payload, dict):
        return payload
    oa = payload.get('opportunity_assessment') or {}
    if not isinstance(oa, dict):
        return payload

    site_visit_required = oa.get('site_visit_required') is True
    visit_date = str(oa.get('site_visit_date') or '').strip()
    assignees = _site_visit_assignees(oa)

    if not site_visit_required or not visit_date or not assignees:
        return payload

    existing_task_ids = oa.get('site_visit_task_ids')
    if not isinstance(existing_task_ids, dict):
        existing_task_ids = {}
    legacy_task_id = str(oa.get('site_visit_task_id') or '').strip()

    company = (getattr(lead, 'company', None) or '').strip() or '—'
    contact = (getattr(lead, 'contact_name', None) or '').strip() or '—'
    brief = (getattr(lead, 'brief_of_enquiry', None) or '').strip()
    title = f'Site visit: {company}'
    if len(title) > 255:
        title = title[:252] + '...'

    task_ids: Dict[str, str] = {}
    resolved: List[dict] = []
    for assignee in assignees:
        assignee_id = assignee['employee_id']
        employee = db.query(EmployeeModel).filter(
            (EmployeeModel.employee_id == assignee_id) | (EmployeeModel.id == assignee_id)
        ).first()
        if not employee:
            logging.warning(
                'Site visit task skipped: employee %s not found (lead %s)',
                assignee_id,
                getattr(lead, 'id', None),
            )
            continue

        desc_parts = [
            f'Lead site visit for {company} ({contact}).',
            f'Visit date: {visit_date}',
            f'Assigned to: {employee.name}',
            f'Lead ID: {lead.id}',
        ]
        if brief:
            desc_parts.extend(['', f'Brief of enquiry: {brief[:700]}'])
        description = '\n'.join(desc_parts)
        if len(description) > 1000:
            description = description[:997] + '...'

        prior_task_id = str(
            existing_task_ids.get(employee.employee_id)
            or existing_task_ids.get(assignee_id)
            or ''
        ).strip()
        # One legacy single-assignee task can be reused by its original assignee.
        if not prior_task_id and legacy_task_id and len(assignees) == 1:
            prior_task_id = legacy_task_id

        task = None
        if prior_task_id:
            task = db.query(TaskModel).filter(TaskModel.task_id == prior_task_id).first()

        if task:
            previous_assignee_id = task.assigned_to_employee_id
            task.title = title
            task.description = description
            task.assigned_to_employee_id = employee.employee_id
            task.assigned_to_name = employee.name
            task.due_date = visit_date
            task.updated_at = datetime.now(timezone.utc)
            db.add(task)
            _notify_task_assigned_telegram(
                db,
                task,
                current_user.name or 'System',
                previous_assignee_id=previous_assignee_id,
            )
        else:
            task = TaskModel(
                task_id=_next_task_number_id(db),
                title=title,
                description=description,
                priority='High',
                assigned_to_employee_id=employee.employee_id,
                assigned_to_name=employee.name,
                created_by_employee_id=getattr(current_user, 'employee_id', None),
                created_by_name=getattr(current_user, 'name', None) or 'System',
                due_date=visit_date,
                status='Pending',
            )
            db.add(task)
            db.flush()
            _notify_task_assigned_telegram(db, task, current_user.name or 'System')

        task_ids[employee.employee_id] = task.task_id
        resolved.append({'employee_id': employee.employee_id, 'name': employee.name})

    if not resolved:
        return payload

    oa['site_visit_assignees'] = resolved
    oa['site_visit_task_ids'] = task_ids
    # Keep legacy single-assignee keys in sync for older readers.
    oa['site_visit_task_id'] = task_ids.get(resolved[0]['employee_id'], '')
    oa['site_visit_assignee_employee_id'] = resolved[0]['employee_id']
    oa['site_visit_assignee_name'] = resolved[0]['name']
    payload['opportunity_assessment'] = oa
    return payload

def _deserialize_lead_workflow(lead: LeadModel) -> None:
    raw = getattr(lead, 'workflow_payload', None)
    if raw is None or raw == '':
        lead.workflow_payload = None
        return
    if isinstance(raw, dict):
        return
    try:
        lead.workflow_payload = json.loads(raw)
    except Exception:
        lead.workflow_payload = None


def _serialize_workflow_payload(payload: Optional[dict]) -> Optional[str]:
    if payload is None:
        return None
    return json.dumps(payload)


def _is_carry_and_order_subcategory(sub_category: Optional[str]) -> bool:
    return (sub_category or '').strip().lower() == 'carry and order'


def _normalize_lead_for_response(lead: LeadModel, db: Optional[Session] = None) -> LeadModel:
    """Coerce nullable DB fields so Pydantic response validation does not fail."""
    _deserialize_lead_contacts(lead)
    _deserialize_lead_workflow(lead)
    if lead.contact_name is None:
        lead.contact_name = ''
    if lead.company is None:
        lead.company = ''
    if lead.email is None:
        lead.email = ''
    if db is not None and getattr(lead, 'vendor_id', None) and not getattr(lead, 'vendor_name', None):
        lead.vendor_name = _resolve_lead_vendor_name(db, lead.vendor_id, None)
    return lead


@api_router.get('/leads', response_model=List[Lead])
def get_leads(
    status: Optional[str] = None,
    source: Optional[str] = None,
    assigned_to_employee_id: Optional[str] = None,
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db)
):
    query = db.query(LeadModel)
    if status:
        query = query.filter(LeadModel.status == status)
    if source:
        query = query.filter(LeadModel.source == source)
    if assigned_to_employee_id:
        query = query.filter(LeadModel.assigned_to_employee_id == assigned_to_employee_id)
    leads = query.order_by(LeadModel.updated_at.desc()).all()
    return [_normalize_lead_for_response(lead, db) for lead in leads]

@api_router.get('/leads/stats', response_model=LeadStats)
def get_lead_stats(
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db)
):
    leads = db.query(LeadModel).all()
    by_status = {}
    for lead in leads:
        by_status[lead.status] = by_status.get(lead.status, 0) + 1
    return LeadStats(total=len(leads), by_status=by_status)


@api_router.get('/leads/dashboard-report')
def get_leads_dashboard_report(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Lead report for dashboard: by status, monthly trend, by assignee. Admin, HR, Manager only."""
    if current_user.role not in ['Admin', 'HR', 'Manager']:
        return {
            'total': 0,
            'by_status': {},
            'monthly': [],
            'by_assignee': [],
            'total_value_won': 0,
        }
    leads = db.query(LeadModel).all()
    by_status = {}
    for lead in leads:
        by_status[lead.status] = by_status.get(lead.status, 0) + 1
    # Last 6 months count (newest first)
    from datetime import date as date_type
    today = date_type.today()
    monthly = []
    for i in range(6):
        # i=0 -> current month, i=1 -> last month, ...
        m = today.month - i
        y = today.year
        while m <= 0:
            m += 12
            y -= 1
        month_str = f'{y}-{m:02d}'
        count = sum(1 for lead in leads if lead.created_at and lead.created_at.strftime('%Y-%m') == month_str)
        monthly.append({'month': month_str, 'count': count})
    monthly.reverse()
    # By assignee (assigned_to_employee_id / assigned_to_name)
    assignee_map = {}
    for lead in leads:
        key = (lead.assigned_to_employee_id or 'Unassigned', lead.assigned_to_name or 'Unassigned')
        if key not in assignee_map:
            assignee_map[key] = {'total': 0, 'Won': 0, 'Lost': 0, 'pipeline': 0}
        assignee_map[key]['total'] += 1
        if lead.status == 'Won':
            assignee_map[key]['Won'] += 1
        elif lead.status == 'Lost':
            assignee_map[key]['Lost'] += 1
        else:
            assignee_map[key]['pipeline'] += 1
    by_assignee = [
        {
            'employee_id': eid,
            'employee_name': name,
            'total': data['total'],
            'won': data['Won'],
            'lost': data['Lost'],
            'pipeline': data['pipeline'],
        }
        for (eid, name), data in assignee_map.items()
    ]
    by_assignee.sort(key=lambda x: -x['total'])
    total_value_won = sum((lead.value or 0) for lead in leads if lead.status == 'Won')
    return {
        'total': len(leads),
        'by_status': by_status,
        'monthly': monthly,
        'by_assignee': by_assignee,
        'total_value_won': round(total_value_won, 2),
    }


@api_router.post('/leads', response_model=Lead)
def create_lead(
    data: LeadCreate,
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db)
):
    new_lead = LeadModel(
        contact_name=data.contact_name,
        company=data.company,
        email=data.email,
        phone=data.phone,
        source=data.source,
        status=data.status,
        value=data.value,
        brief_of_enquiry=data.brief_of_enquiry,
        assigned_to_employee_id=data.assigned_to_employee_id,
        assigned_to_name=data.assigned_to_name,
        created_by_employee_id=current_user.employee_id,
        created_by_name=current_user.name,
        category=getattr(data, 'category', None),
        sub_category=getattr(data, 'sub_category', None),
        customer_id=getattr(data, 'customer_id', None),
        vendor_id=getattr(data, 'vendor_id', None),
        vendor_name=_resolve_lead_vendor_name(db, getattr(data, 'vendor_id', None), getattr(data, 'vendor_name', None)),
        enquiry_date=getattr(data, 'enquiry_date', None),
        contacts=json.dumps(data.contacts) if getattr(data, 'contacts', None) is not None else None
    )
    new_lead.workflow_stage = 'enquiry_logged'
    wf = _default_carry_order_workflow_payload()
    otx_from = (getattr(data, 'otx_date_from', None) or '').strip() or (getattr(data, 'enquiry_date', None) or '').strip()
    otx_to = (getattr(data, 'otx_date_to', None) or '').strip()
    if otx_from:
        wf['otx_date_from'] = otx_from
    if otx_to:
        wf['otx_date_to'] = otx_to
    new_lead.workflow_payload = json.dumps(wf)
    db.add(new_lead)
    db.commit()
    db.refresh(new_lead)
    return _normalize_lead_for_response(new_lead, db)


class CarryOrderWorkflowUpdate(BaseModel):
    workflow_stage: str
    workflow_payload: dict
    status_change_comment: Optional[str] = None


class VendorInquirySendRequest(BaseModel):
    vendor_id: Optional[str] = None
    vendor_name: Optional[str] = None
    to_email: Optional[str] = None
    subject: Optional[str] = None
    remarks: Optional[str] = None
    items: Optional[List[dict]] = None


class VendorInquirySendResponse(BaseModel):
    message: str
    to_email: str
    from_name: str
    from_email: str
    workflow_payload: dict


class AllocateOfferNumberResponse(BaseModel):
    offer_base: str


RTB_OFFER_PREFIX = 'RTB/OFFER/'
RTB_OFFER_SEQUENCE_START = 3700
SETTING_RTB_OFFER_NEXT = 'rtb_offer_next_number'


def _strip_offer_revision_suffix(offer_no: str) -> str:
    s = (offer_no or '').strip()
    m = re.match(r'^(.+)-R\d+$', s, re.IGNORECASE)
    return m.group(1) if m else s


def _parse_rtb_offer_sequence(offer_no: str) -> Optional[int]:
    base = _strip_offer_revision_suffix(offer_no)
    m = re.match(r'^RTB/OFFER/(\d+)$', base, re.IGNORECASE)
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


def _format_rtb_offer_base(seq: int) -> str:
    return f'{RTB_OFFER_PREFIX}{seq}'


def _resolve_offer_base_from_workflow_payload(payload: dict) -> str:
    if not isinstance(payload, dict):
        return ''
    direct = (payload.get('lead_offer_no') or '').strip()
    if direct:
        return _strip_offer_revision_suffix(direct)
    for rev in payload.get('offer_revisions') or []:
        if not isinstance(rev, dict):
            continue
        base = (rev.get('lead_offer_base') or '').strip()
        if base:
            return _strip_offer_revision_suffix(base)
        parsed = _parse_rtb_offer_sequence(rev.get('offer_no') or '')
        if parsed is not None:
            return _format_rtb_offer_base(parsed)
        stripped = _strip_offer_revision_suffix(rev.get('offer_no') or '')
        if stripped.upper().startswith('RTB/OFFER/'):
            return stripped
    return ''


def _max_rtb_offer_sequence_in_db(db: Session) -> int:
    max_seq = 0
    rows = db.query(LeadModel.workflow_payload).filter(LeadModel.workflow_payload.isnot(None)).all()
    for (raw,) in rows:
        if not raw:
            continue
        try:
            payload = json.loads(raw) if isinstance(raw, str) else raw
        except Exception:
            continue
        if not isinstance(payload, dict):
            continue
        base = _resolve_offer_base_from_workflow_payload(payload)
        n = _parse_rtb_offer_sequence(base)
        if n is not None:
            max_seq = max(max_seq, n)
    return max_seq


def _allocate_rtb_offer_base(db: Session, lead: LeadModel) -> str:
    payload = lead.workflow_payload
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except Exception:
            payload = {}
    if not isinstance(payload, dict):
        payload = {}
    existing = _resolve_offer_base_from_workflow_payload(payload)
    if existing:
        return existing

    row = (
        db.query(AppSettingModel)
        .filter(AppSettingModel.key == SETTING_RTB_OFFER_NEXT)
        .with_for_update()
        .first()
    )
    if row and (row.value or '').strip().isdigit():
        next_num = int(row.value.strip())
    else:
        max_in_leads = _max_rtb_offer_sequence_in_db(db)
        next_num = max(RTB_OFFER_SEQUENCE_START, max_in_leads + 1)

    offer_base = _format_rtb_offer_base(next_num)
    now = datetime.now(timezone.utc)
    if row:
        row.value = str(next_num + 1)
        row.updated_at = now
    else:
        db.add(
            AppSettingModel(
                key=SETTING_RTB_OFFER_NEXT,
                value=str(next_num + 1),
                updated_at=now,
            )
        )
    return offer_base


CARRY_ORDER_STAGES = [
    'enquiry_logged',
    'opportunity_assessment',
    'technical_assessment',
    'material_product',
    'technical_clearance',
    'bom_costing',
    'offer_revision',
    'follow_up',
    'closed_won',
    'closed_lost',
]


def _workflow_stage_index(stage: str) -> int:
    try:
        return CARRY_ORDER_STAGES.index(stage)
    except ValueError:
        return -1


def _coalesce_workflow_section(stored_sec, incoming_sec) -> dict:
    stored_sec = stored_sec if isinstance(stored_sec, dict) else {}
    incoming_sec = incoming_sec if isinstance(incoming_sec, dict) else {}
    merged = {**stored_sec, **incoming_sec}
    for key, stored_val in stored_sec.items():
        incoming_val = incoming_sec.get(key, None)
        empty_incoming = incoming_val in (None, '', [], {})
        kept_stored = stored_val not in (None, '', [], {})
        if empty_incoming and kept_stored:
            merged[key] = stored_val
    return merged


def _merge_workflow_payloads(stored, incoming) -> dict:
    """Keep previously saved sections (Requirement Analysis, etc.) if the client sends blanks."""
    stored = stored if isinstance(stored, dict) else {}
    incoming = incoming if isinstance(incoming, dict) else {}
    merged = {**stored, **incoming}
    for key in (
        'opportunity_assessment',
        'technical_assessment',
        'material_product',
        'bom',
        'closed_won',
        'closed_lost',
    ):
        merged[key] = _coalesce_workflow_section(stored.get(key), incoming.get(key))
    if not merged.get('vendor_inquiries') and stored.get('vendor_inquiries'):
        merged['vendor_inquiries'] = stored.get('vendor_inquiries')
    if not merged.get('vendor_selections') and stored.get('vendor_selections'):
        merged['vendor_selections'] = stored.get('vendor_selections')
    return merged


def _validate_lead_workflow_transition(
    lead: LeadModel, old_stage: str, new_stage: str, payload: dict
) -> None:
    if new_stage not in CARRY_ORDER_STAGES:
        raise HTTPException(status_code=400, detail='Invalid workflow stage')
    old_stage = old_stage or 'enquiry_logged'
    old_idx = _workflow_stage_index(old_stage)
    new_idx = _workflow_stage_index(new_stage)
    cgwb_noc = _is_cgwb_noc_consultancy(payload)

    # Draft save at the same stage — allow without re-running forward gates
    if new_idx == old_idx:
        return

    if old_idx >= 0 and new_idx > old_idx + 1:
        terminal_from_follow_up = old_stage == 'follow_up' and new_stage in ('closed_won', 'closed_lost')
        cgwb_jump = (
            cgwb_noc
            and new_stage == 'bom_costing'
            and old_stage in (
                'opportunity_assessment',
                'technical_assessment',
                'material_product',
                'technical_clearance',
            )
        )
        if not terminal_from_follow_up and not cgwb_jump:
            raise HTTPException(
                status_code=400,
                detail='Complete each workflow step in order before continuing',
            )

    if (
        not cgwb_noc
        and _is_carry_and_order_subcategory(lead.sub_category)
        and not lead.vendor_id
        and new_stage not in (
            'enquiry_logged',
            'opportunity_assessment',
            'technical_assessment',
            'material_product',
            'technical_clearance',
        )
        and not _vendor_selection_stage_complete(payload)
    ):
        raise HTTPException(
            status_code=400,
            detail='Assign a vendor to every item that needs to be purchased before continuing',
        )
    if (
        old_stage in ('enquiry_logged', 'opportunity_assessment')
        and new_idx > _workflow_stage_index('opportunity_assessment')
        and not _opportunity_assessment_complete(payload)
    ):
        raise HTTPException(
            status_code=400,
            detail='Complete Requirement Analysis before proceeding',
        )
    if (
        not cgwb_noc
        and old_stage in ('enquiry_logged', 'opportunity_assessment', 'technical_assessment')
        and new_idx > _workflow_stage_index('technical_assessment')
        and not _technical_assessment_complete(payload)
    ):
        raise HTTPException(
            status_code=400,
            detail='Add at least one technical question with its answer before proceeding',
        )
    if (
        not cgwb_noc
        and old_stage in (
            'enquiry_logged',
            'opportunity_assessment',
            'technical_assessment',
            'material_product',
        )
        and new_idx > _workflow_stage_index('material_product')
        and not _material_product_complete(payload)
    ):
        raise HTTPException(
            status_code=400,
            detail='Add at least one material/product item with quantity and UOM before proceeding',
        )
    if not cgwb_noc and new_stage in ('bom_costing', 'offer_revision', 'follow_up', 'closed_won', 'closed_lost'):
        if not _vendor_selection_stage_complete(payload):
            raise HTTPException(
                status_code=400,
                detail='Assign a vendor to every item that needs to be purchased before proceeding',
            )
    if new_stage in ('offer_revision', 'follow_up', 'closed_won', 'closed_lost') and not _bom_costing_complete(payload):
        raise HTTPException(
            status_code=400,
            detail=(
                'Enter a liaisoning name, government body and amount before the offer stage'
                if cgwb_noc else
                'Enter a unit price for every stock item (vendor prices come from quotes) before offer stage'
            ),
        )
    # Won/Lost detail fields are filled on the terminal step after client decision routing.
    if payload.get('pipeline_terminal_confirmed'):
        if new_stage == 'closed_won':
            cw = payload.get('closed_won') or {}
            confirmation = str(cw.get('win_confirmation') or '').strip()
            allowed = {'loi', 'po_copy', 'mail_whatsapp', 'verbal'}
            if confirmation not in allowed:
                raise HTTPException(status_code=400, detail='Select order win confirmation')
            if confirmation != 'verbal' and not (cw.get('attachments') or []):
                raise HTTPException(
                    status_code=400,
                    detail='Attach the LOI, PO, or confirmation message',
                )
        if new_stage == 'closed_lost':
            cl = payload.get('closed_lost') or {}
            reasons = cl.get('reasons') or []
            if not reasons:
                raise HTTPException(status_code=400, detail='Select at least one reason for loss')
            if 'other' in reasons and not (cl.get('notes') or '').strip():
                raise HTTPException(status_code=400, detail='Loss explanation notes required when Other is selected')


def _ensure_lead_workflow_initialized(lead: LeadModel, db: Session) -> None:
    changed = False
    if not lead.workflow_stage:
        lead.workflow_stage = 'enquiry_logged'
        changed = True
    if not lead.workflow_payload:
        lead.workflow_payload = json.dumps(_default_carry_order_workflow_payload())
        changed = True
    if changed:
        db.commit()
        db.refresh(lead)


@api_router.post('/leads/{lead_id}/allocate-offer-number', response_model=AllocateOfferNumberResponse)
def allocate_lead_offer_number(
    lead_id: str,
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db),
):
    """Assign RTB/OFFER/#### for this enquiry (once); revisions use -R0, -R1, …"""
    lead = db.query(LeadModel).filter(LeadModel.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail='Lead not found')
    if not can_edit_lead(lead, current_user, db):
        raise HTTPException(status_code=403, detail='You can only edit leads created by you')
    _ensure_lead_workflow_initialized(lead, db)
    try:
        offer_base = _allocate_rtb_offer_base(db, lead)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return AllocateOfferNumberResponse(offer_base=offer_base)


@api_router.get('/leads/{lead_id}/carry-order-workflow', response_model=Lead)
@api_router.get('/leads/{lead_id}/workflow', response_model=Lead)
def get_lead_workflow(
    lead_id: str,
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db),
):
    lead = db.query(LeadModel).filter(LeadModel.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail='Lead not found')
    _ensure_lead_workflow_initialized(lead, db)
    return _normalize_lead_for_response(lead, db)


@api_router.put('/leads/{lead_id}/carry-order-workflow', response_model=Lead)
@api_router.put('/leads/{lead_id}/workflow', response_model=Lead)
def update_lead_workflow(
    lead_id: str,
    data: CarryOrderWorkflowUpdate,
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db),
):
    lead = db.query(LeadModel).filter(LeadModel.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail='Lead not found')
    if not can_edit_lead(lead, current_user, db):
        raise HTTPException(status_code=403, detail='You can only edit leads created by you')
    _ensure_lead_workflow_initialized(lead, db)
    old_stage = lead.workflow_stage or 'enquiry_logged'
    new_stage = data.workflow_stage
    stored_payload = _parse_workflow_payload_raw(lead.workflow_payload) or {}
    incoming_payload = data.workflow_payload if isinstance(data.workflow_payload, dict) else {}
    workflow_payload = _merge_workflow_payloads(stored_payload, incoming_payload)
    _validate_lead_workflow_transition(lead, old_stage, new_stage, workflow_payload)
    lead.workflow_stage = new_stage
    workflow_payload = _ensure_site_visit_task_for_lead(db, lead, workflow_payload, current_user)
    lead.workflow_payload = _serialize_workflow_payload(workflow_payload)
    if new_stage == 'closed_won':
        lead.status = 'Won'
        ow = data.workflow_payload.get('closed_won') or {}
        if ow.get('order_value') is not None:
            lead.value = float(ow['order_value'])
    elif new_stage == 'closed_lost':
        lead.status = 'Lost'
    elif new_stage in ('bom_costing', 'offer_revision', 'follow_up'):
        lead.status = 'Negotiation'
    elif new_stage in ('technical_assessment', 'material_product', 'technical_clearance'):
        lead.status = 'Qualified'
    elif new_stage == 'opportunity_assessment':
        lead.status = 'Contacted'
    lead.updated_at = datetime.now(timezone.utc)
    if new_stage != old_stage:
        comment = data.status_change_comment or f'Workflow: {old_stage} → {new_stage}'
        db.add(LeadStatusHistoryModel(
            lead_id=lead_id,
            old_status=old_stage,
            new_status=new_stage,
            changed_by_employee_id=current_user.employee_id,
            changed_by_name=current_user.name,
            change_comment=comment,
        ))
    db.commit()
    db.refresh(lead)
    if new_stage == 'closed_won':
        try:
            from operations import ensure_operation_for_won_lead
            ensure_operation_for_won_lead(db, lead, current_user)
        except Exception as exc:
            logging.exception('Auto-create operation from closed_won failed: %s', exc)
    return _normalize_lead_for_response(lead, db)


def _customer_best_email(db: Session, customer_id: Optional[str], fallback: Optional[str] = None) -> str:
    fallback_email = str(fallback or '').strip()
    if fallback_email and '@' in fallback_email:
        return fallback_email
    if not customer_id:
        return fallback_email
    row = db.query(CustomerModel).filter(CustomerModel.id == customer_id).first()
    if row and str(row.email or '').strip():
        return str(row.email).strip()
    contacts = db.query(CustomerContactModel).filter(CustomerContactModel.customer_id == customer_id).all()
    primary = next((c for c in contacts if c.is_primary and str(c.email or '').strip()), None)
    if primary:
        return str(primary.email).strip()
    for contact in contacts:
        if str(contact.email or '').strip():
            return str(contact.email).strip()
    return fallback_email


def _lead_sender_identity(db: Session, lead: LeadModel, current_user: UserModel) -> Tuple[str, str]:
    """Person working this lead — current user, then assigned employee."""
    name = str(current_user.name or '').strip() or 'Resoline'
    email = str(current_user.email or '').strip()
    if not email and current_user.employee_id:
        emp = db.query(EmployeeModel).filter(
            (EmployeeModel.employee_id == current_user.employee_id)
            | (EmployeeModel.id == current_user.employee_id)
        ).first()
        if emp and str(emp.email or '').strip():
            email = str(emp.email).strip()
            name = str(emp.name or name).strip()
    if not email and lead.assigned_to_employee_id:
        emp = db.query(EmployeeModel).filter(
            (EmployeeModel.employee_id == lead.assigned_to_employee_id)
            | (EmployeeModel.id == lead.assigned_to_employee_id)
        ).first()
        if emp and str(emp.email or '').strip():
            email = str(emp.email).strip()
            name = str(emp.name or lead.assigned_to_name or name).strip()
        elif str(lead.assigned_to_name or '').strip():
            name = str(lead.assigned_to_name).strip()
    return name, email


def _vendor_inquiry_items_for(payload: dict, vendor_id: Optional[str], vendor_name: Optional[str]) -> List[dict]:
    mp = payload.get('material_product') or {}
    rows = mp.get('purchase_items') or []
    vendor_id = str(vendor_id or '').strip()
    vendor_name = str(vendor_name or '').strip().lower()
    items = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if not str(row.get('item_name') or '').strip():
            continue
        row_vid = str(row.get('vendor_id') or '').strip()
        row_vname = str(row.get('vendor_name') or '').strip().lower()
        if vendor_id and row_vid == vendor_id:
            items.append(row)
        elif not vendor_id and vendor_name and row_vname == vendor_name:
            items.append(row)
    return items


def _build_vendor_inquiry_email_html(
    lead: LeadModel,
    vendor_name: str,
    sender_name: str,
    sender_email: str,
    remarks: str,
    items: List[dict],
) -> str:
    company = html.escape(str(lead.company or '').strip() or '—')
    contact = html.escape(str(lead.contact_name or '').strip() or '—')
    vendor = html.escape(vendor_name or 'Vendor')
    sender = html.escape(sender_name or '')
    sender_mail = html.escape(sender_email or '')
    note = html.escape((remarks or '').strip())
    rows_html = []
    for i, item in enumerate(items, 1):
        rows_html.append(
            '<tr>'
            f'<td style="padding:8px;border:1px solid #d1d5db;">{i}</td>'
            f'<td style="padding:8px;border:1px solid #d1d5db;">{html.escape(str(item.get("item_name") or ""))}</td>'
            f'<td style="padding:8px;border:1px solid #d1d5db;">{html.escape(str(item.get("specification") or "—"))}</td>'
            f'<td style="padding:8px;border:1px solid #d1d5db;">{html.escape(str(item.get("quantity") or ""))}</td>'
            f'<td style="padding:8px;border:1px solid #d1d5db;">{html.escape(str(item.get("uom") or ""))}</td>'
            '</tr>'
        )
    remarks_block = (
        f'<p style="white-space:pre-wrap;">{note}</p>'
        if note else
        '<p>Please quote for the items listed below.</p>'
    )
    return f'''<!DOCTYPE html>
<html>
<body style="font-family:Arial,sans-serif;color:#111827;font-size:14px;line-height:1.5;">
  <p>Dear {vendor} team,</p>
  <p>
    We are writing from Resoline regarding an enquiry for
    <strong>{company}</strong> (contact: {contact}).
  </p>
  {remarks_block}
  <p>Kindly share <strong>price</strong>, <strong>technical data</strong>, <strong>warranty</strong> and
  <strong>delivery time / date</strong> for the following items:</p>
  <table style="border-collapse:collapse;width:100%;font-size:13px;">
    <thead>
      <tr style="background:#f3f4f6;">
        <th style="padding:8px;border:1px solid #d1d5db;text-align:left;">Sl</th>
        <th style="padding:8px;border:1px solid #d1d5db;text-align:left;">Item name</th>
        <th style="padding:8px;border:1px solid #d1d5db;text-align:left;">Specification / description</th>
        <th style="padding:8px;border:1px solid #d1d5db;text-align:left;">Qty</th>
        <th style="padding:8px;border:1px solid #d1d5db;text-align:left;">UOM</th>
      </tr>
    </thead>
    <tbody>
      {''.join(rows_html)}
    </tbody>
  </table>
  <p>Please reply to this email so the quote reaches <strong>{sender}</strong>
  ({sender_mail or 'our team'}).</p>
  <p>Regards,<br>{sender}<br>Resoline</p>
</body>
</html>'''


@api_router.post('/leads/{lead_id}/vendor-inquiry-email', response_model=VendorInquirySendResponse)
def send_vendor_inquiry_email(
    lead_id: str,
    data: VendorInquirySendRequest,
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db),
):
    lead = db.query(LeadModel).filter(LeadModel.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail='Lead not found')
    if not can_edit_lead(lead, current_user, db):
        raise HTTPException(status_code=403, detail='You can only send vendor inquiries for leads you work on')

    payload = _parse_workflow_payload_raw(lead.workflow_payload) or {}
    items = []
    for row in data.items or []:
        if isinstance(row, dict) and str(row.get('item_name') or '').strip():
            items.append(row)
    if not items:
        items = _vendor_inquiry_items_for(payload, data.vendor_id, data.vendor_name)
    if not items:
        raise HTTPException(status_code=400, detail='No purchase items are assigned to this vendor')

    inquiry_rows = payload.get('vendor_inquiries') if isinstance(payload.get('vendor_inquiries'), list) else []
    inquiry = None
    vendor_id = str(data.vendor_id or '').strip()
    vendor_name = str(data.vendor_name or '').strip()
    for row in inquiry_rows:
        if not isinstance(row, dict):
            continue
        if vendor_id and str(row.get('vendor_id') or '') == vendor_id:
            inquiry = row
            break
        if not vendor_id and str(row.get('vendor_name') or '').strip().lower() == vendor_name.lower():
            inquiry = row
            break
    if not vendor_name:
        vendor_name = str((inquiry or {}).get('vendor_name') or items[0].get('vendor_name') or 'Vendor').strip()

    to_email = _customer_best_email(
        db,
        vendor_id or (inquiry or {}).get('vendor_id'),
        data.to_email or (inquiry or {}).get('vendor_email'),
    )
    if not to_email or '@' not in to_email:
        raise HTTPException(
            status_code=400,
            detail='Vendor email is missing — add it on the Vendors screen or type it in the popup',
        )

    sender_name, sender_email = _lead_sender_identity(db, lead, current_user)
    if not sender_email or '@' not in sender_email:
        raise HTTPException(
            status_code=400,
            detail='Your user / employee record has no email — add it so the vendor can reply to you',
        )

    remarks = str(data.remarks if data.remarks is not None else (inquiry or {}).get('remarks') or '').strip()
    company = str(lead.company or '').strip() or str(lead.contact_name or '').strip() or 'enquiry'
    subject = str(data.subject or '').strip() or f'Inquiry for supply — {company} — {len(items)} item(s)'
    body = _build_vendor_inquiry_email_html(lead, vendor_name, sender_name, sender_email, remarks, items)

    ok, err = send_email(
        to_email,
        subject,
        body,
        is_html=True,
        reply_to=sender_email,
        cc=[sender_email],
        from_name=sender_name,
    )
    if not ok:
        raise HTTPException(
            status_code=503,
            detail=err or 'Could not send the email. Check SMTP settings on the server.',
        )

    now = datetime.now(timezone.utc).isoformat()
    today = datetime.now().strftime('%Y-%m-%d')
    next_inquiry = dict(inquiry or {})
    next_inquiry.update({
        'id': next_inquiry.get('id') or f'vi-{uuid.uuid4().hex[:12]}',
        'vendor_id': vendor_id or next_inquiry.get('vendor_id') or '',
        'vendor_name': vendor_name,
        'vendor_email': to_email,
        'remarks': remarks,
        'inquiry_date': next_inquiry.get('inquiry_date') or today,
        'inquiry_status': 'sent',
        'inquiry_sent_at': now,
        'inquiry_subject': subject,
        'inquiry_sent_by_name': sender_name,
        'inquiry_sent_by_email': sender_email,
        'technical_data_notes': next_inquiry.get('technical_data_notes') or '',
        'technical_data_attachments': next_inquiry.get('technical_data_attachments') or [],
        'quote_received_date': next_inquiry.get('quote_received_date') or '',
    })
    replaced = False
    next_rows = []
    for row in inquiry_rows:
        if not isinstance(row, dict):
            continue
        match = (
            (vendor_id and str(row.get('vendor_id') or '') == vendor_id)
            or ((not vendor_id) and str(row.get('vendor_name') or '').strip().lower() == vendor_name.lower())
        )
        if match and not replaced:
            next_rows.append(next_inquiry)
            replaced = True
        else:
            next_rows.append(row)
    if not replaced:
        next_rows.append(next_inquiry)
    payload['vendor_inquiries'] = next_rows
    lead.workflow_payload = _serialize_workflow_payload(payload)
    lead.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(lead)
    saved = _parse_workflow_payload_raw(lead.workflow_payload) or payload
    return VendorInquirySendResponse(
        message=f'Inquiry emailed to {to_email}',
        to_email=to_email,
        from_name=sender_name,
        from_email=sender_email,
        workflow_payload=saved,
    )


@api_router.get('/leads/{lead_id}', response_model=Lead)
def get_lead(
    lead_id: str,
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db)
):
    lead = db.query(LeadModel).filter(LeadModel.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail='Lead not found')
    return _normalize_lead_for_response(lead, db)

@api_router.put('/leads/{lead_id}', response_model=Lead)
def update_lead(
    lead_id: str,
    data: LeadUpdate,
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db)
):
    lead = db.query(LeadModel).filter(LeadModel.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail='Lead not found')
    if not can_edit_lead(lead, current_user, db):
        raise HTTPException(status_code=403, detail='You can only edit leads created by you')
    
    update_data = data.model_dump(exclude_unset=True)
    
    # Track if status is being changed
    old_status = lead.status
    new_status = update_data.get('status')
    status_changed = new_status is not None and new_status != old_status
    
    # Require comment if status is being changed
    if status_changed and not update_data.get('status_change_comment'):
        raise HTTPException(status_code=400, detail='Status change comment is required')
    
    # Handle contacts as JSON string
    if 'contacts' in update_data:
        update_data['contacts'] = json.dumps(update_data['contacts']) if update_data['contacts'] is not None else None
    
    # Remove status_change_comment from update_data (it's not a column on LeadModel)
    status_comment = update_data.pop('status_change_comment', None)

    if 'vendor_id' in update_data or 'vendor_name' in update_data:
        vid = update_data.get('vendor_id', lead.vendor_id)
        vname = update_data.get('vendor_name', lead.vendor_name)
        update_data['vendor_name'] = _resolve_lead_vendor_name(db, vid, vname)
    
    for key, value in update_data.items():
        setattr(lead, key, value)
    lead.updated_at = datetime.now(timezone.utc)
    
    # Create status history record if status changed
    if status_changed:
        history = LeadStatusHistoryModel(
            lead_id=lead_id,
            old_status=old_status,
            new_status=new_status,
            changed_by_employee_id=current_user.employee_id,
            changed_by_name=current_user.name,
            change_comment=status_comment
        )
        db.add(history)
    
    db.commit()
    db.refresh(lead)
    if status_changed and new_status == 'Won':
        try:
            from operations import ensure_operation_for_won_lead
            ensure_operation_for_won_lead(db, lead, current_user)
        except Exception as exc:
            logging.exception('Auto-create operation from Won lead failed: %s', exc)
    return _normalize_lead_for_response(lead, db)

@api_router.delete('/leads/{lead_id}')
def delete_lead(
    lead_id: str,
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db)
):
    lead = db.query(LeadModel).filter(LeadModel.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail='Lead not found')
    if not can_edit_lead(lead, current_user, db):
        raise HTTPException(status_code=403, detail='You can only delete leads created by you')
    db.query(LeadActivityModel).filter(LeadActivityModel.lead_id == lead_id).delete()
    db.delete(lead)
    db.commit()
    return {'message': 'Lead deleted'}

@api_router.get('/leads/{lead_id}/activities', response_model=List[LeadActivity])
def get_lead_activities(
    lead_id: str,
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db)
):
    return db.query(LeadActivityModel).filter(LeadActivityModel.lead_id == lead_id).order_by(LeadActivityModel.created_at.desc()).all()

@api_router.post('/leads/{lead_id}/activities', response_model=LeadActivity)
def add_lead_activity(
    lead_id: str,
    data: LeadActivityCreate,
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db)
):
    lead = db.query(LeadModel).filter(LeadModel.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail='Lead not found')
    if not can_edit_lead(lead, current_user, db):
        raise HTTPException(status_code=403, detail='You can only add comments/activities to leads created by you')
    activity = LeadActivityModel(
        lead_id=lead_id,
        activity_type=data.activity_type,
        summary=data.summary,
        created_by_id=current_user.id,
        created_by_name=current_user.name
    )
    db.add(activity)
    db.commit()
    db.refresh(activity)
    return activity

@api_router.get('/leads/{lead_id}/status-history', response_model=List[LeadStatusHistory])
def get_lead_status_history(
    lead_id: str,
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db)
):
    """Get all status change history for a lead, ordered by most recent first."""
    return db.query(LeadStatusHistoryModel).filter(
        LeadStatusHistoryModel.lead_id == lead_id
    ).order_by(LeadStatusHistoryModel.changed_at.desc()).all()

@api_router.get('/leads/{lead_id}/attachments', response_model=List[LeadAttachment])
def get_lead_attachments(
    lead_id: str,
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db),
):
    lead = db.query(LeadModel).filter(LeadModel.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail='Lead not found')
    rows = (
        db.query(LeadAttachmentModel)
        .filter(LeadAttachmentModel.lead_id == lead_id)
        .order_by(LeadAttachmentModel.uploaded_at.desc())
        .all()
    )
    return [LeadAttachment.model_validate(r) for r in rows]


@api_router.post('/leads/{lead_id}/attachments', response_model=LeadAttachment)
def add_lead_attachment(
    lead_id: str,
    file: UploadFile = File(...),
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db),
):
    lead = db.query(LeadModel).filter(LeadModel.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail='Lead not found')
    if not can_edit_lead(lead, current_user, db):
        raise HTTPException(status_code=403, detail='You can only upload attachments for leads you can edit')
    try:
        file_content = file.file.read()
        filename = file.filename or 'attachment'
        attachment_url = upload_to_s3(file_content, filename, folder='lead_attachments')
        if not attachment_url:
            raise HTTPException(
                status_code=503,
                detail='File upload service is temporarily unavailable. Please try again in a few moments.',
            )
        file_ext = filename.split('.')[-1].lower() if '.' in filename else 'unknown'
        row = LeadAttachmentModel(
            lead_id=lead_id,
            file_name=filename,
            file_url=attachment_url,
            file_size=len(file_content),
            file_type=file_ext,
            uploaded_by_id=current_user.id,
            uploaded_by_name=current_user.name,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return LeadAttachment.model_validate(row)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@api_router.get('/leads/{lead_id}/reminders', response_model=List[LeadReminder])
def get_lead_reminders(
    lead_id: str,
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db)
):
    """Get all reminders for a lead, ordered by reminder date."""
    return db.query(LeadReminderModel).filter(LeadReminderModel.lead_id == lead_id).order_by(LeadReminderModel.reminder_datetime.asc()).all()

@api_router.post('/leads/{lead_id}/reminders', response_model=LeadReminder)
def add_lead_reminder(
    lead_id: str,
    data: LeadReminderCreate,
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db)
):
    """Create a reminder for a lead."""
    lead = db.query(LeadModel).filter(LeadModel.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail='Lead not found')
    if not can_edit_lead(lead, current_user, db):
        raise HTTPException(status_code=403, detail='You can only add reminders to leads created by you')
    
    reminder = LeadReminderModel(
        lead_id=lead_id,
        reminder_datetime=data.reminder_datetime,
        description=data.description,
        is_completed='False',
        created_by_id=current_user.id,
        created_by_name=current_user.name
    )
    db.add(reminder)
    db.commit()
    db.refresh(reminder)
    return reminder

@api_router.delete('/leads/{lead_id}/reminders/{reminder_id}')
def delete_lead_reminder(
    lead_id: str,
    reminder_id: str,
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db)
):
    """Delete a reminder for a lead."""
    lead = db.query(LeadModel).filter(LeadModel.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail='Lead not found')
    if not can_edit_lead(lead, current_user, db):
        raise HTTPException(status_code=403, detail='You can only delete reminders from leads created by you')
    
    reminder = db.query(LeadReminderModel).filter(
        LeadReminderModel.id == reminder_id,
        LeadReminderModel.lead_id == lead_id
    ).first()
    if not reminder:
        raise HTTPException(status_code=404, detail='Reminder not found')
    
    db.delete(reminder)
    db.commit()
    return {'message': 'Reminder deleted'}


# ============= LEAD CATEGORIES (Admin Console / New Lead form) =============

class LeadSubCategoryOut(BaseModel):
    id: str
    name: str
    sort_order: int = 0


class LeadCategoryOut(BaseModel):
    id: str
    name: str
    sort_order: int = 0
    subcategories: List[LeadSubCategoryOut] = []


class LeadCategoryCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=150)


class LeadSubCategoryCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=150)


def _serialize_lead_category(cat: LeadCategoryModel, subs: List[LeadSubCategoryModel]) -> dict:
    return {
        'id': cat.id,
        'name': cat.name,
        'sort_order': cat.sort_order or 0,
        'subcategories': [
            {'id': s.id, 'name': s.name, 'sort_order': s.sort_order or 0}
            for s in sorted(subs, key=lambda x: (x.sort_order or 0, x.name.lower()))
        ],
    }


@api_router.get(
    '/lead-categories',
    response_model=List[LeadCategoryOut],
    tags=['Lead Categories'],
    summary='List lead categories',
)
def list_lead_categories(
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db),
):
    """Return all lead categories with nested subcategories. Requires leads screen access."""
    categories = db.query(LeadCategoryModel).order_by(LeadCategoryModel.sort_order, LeadCategoryModel.name).all()
    if not categories:
        return []
    cat_ids = [c.id for c in categories]
    subs = db.query(LeadSubCategoryModel).filter(LeadSubCategoryModel.category_id.in_(cat_ids)).all()
    subs_by_cat = {}
    for sub in subs:
        subs_by_cat.setdefault(sub.category_id, []).append(sub)
    return [_serialize_lead_category(c, subs_by_cat.get(c.id, [])) for c in categories]


@api_router.post(
    '/lead-categories',
    response_model=LeadCategoryOut,
    tags=['Lead Categories'],
    summary='Create lead category',
)
def create_lead_category(
    body: LeadCategoryCreate,
    current_user: UserModel = Depends(require_admin_console),
    db: Session = Depends(get_db),
):
    """Create a new lead category. Admin only."""
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail='Category name is required')
    existing = db.query(LeadCategoryModel).filter(LeadCategoryModel.name == name).first()
    if existing:
        raise HTTPException(status_code=400, detail='Category already exists')
    max_sort = db.query(func.max(LeadCategoryModel.sort_order)).scalar() or 0
    cat = LeadCategoryModel(id=str(uuid.uuid4()), name=name, sort_order=int(max_sort) + 1)
    db.add(cat)
    db.commit()
    db.refresh(cat)
    return _serialize_lead_category(cat, [])


@api_router.put(
    '/lead-categories/{category_id}',
    response_model=LeadCategoryOut,
    tags=['Lead Categories'],
    summary='Update lead category',
)
def update_lead_category(
    category_id: str,
    body: LeadCategoryCreate,
    current_user: UserModel = Depends(require_admin_console),
    db: Session = Depends(get_db),
):
    """Rename a lead category. Updates existing leads using the old category name. Admin only."""
    cat = db.query(LeadCategoryModel).filter(LeadCategoryModel.id == category_id).first()
    if not cat:
        raise HTTPException(status_code=404, detail='Category not found')
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail='Category name is required')
    if name != cat.name:
        duplicate = db.query(LeadCategoryModel).filter(
            LeadCategoryModel.name == name,
            LeadCategoryModel.id != category_id,
        ).first()
        if duplicate:
            raise HTTPException(status_code=400, detail='Category already exists')
        old_name = cat.name
        cat.name = name
        db.query(LeadModel).filter(LeadModel.category == old_name).update(
            {LeadModel.category: name}, synchronize_session=False
        )
    db.commit()
    db.refresh(cat)
    subs = db.query(LeadSubCategoryModel).filter(LeadSubCategoryModel.category_id == category_id).all()
    return _serialize_lead_category(cat, subs)


@api_router.delete(
    '/lead-categories/{category_id}',
    tags=['Lead Categories'],
    summary='Delete lead category',
)
def delete_lead_category(
    category_id: str,
    current_user: UserModel = Depends(require_admin_console),
    db: Session = Depends(get_db),
):
    """Delete a lead category and all of its subcategories. Admin only."""
    cat = db.query(LeadCategoryModel).filter(LeadCategoryModel.id == category_id).first()
    if not cat:
        raise HTTPException(status_code=404, detail='Category not found')
    db.query(LeadSubCategoryModel).filter(LeadSubCategoryModel.category_id == category_id).delete()
    db.delete(cat)
    db.commit()
    return {'message': 'Category deleted'}


@api_router.post(
    '/lead-categories/{category_id}/subcategories',
    response_model=LeadSubCategoryOut,
    tags=['Lead Categories'],
    summary='Create lead subcategory',
)
def create_lead_subcategory(
    category_id: str,
    body: LeadSubCategoryCreate,
    current_user: UserModel = Depends(require_admin_console),
    db: Session = Depends(get_db),
):
    """Add a subcategory under a lead category. Admin only."""
    cat = db.query(LeadCategoryModel).filter(LeadCategoryModel.id == category_id).first()
    if not cat:
        raise HTTPException(status_code=404, detail='Category not found')
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail='Subcategory name is required')
    existing = db.query(LeadSubCategoryModel).filter(
        LeadSubCategoryModel.category_id == category_id,
        LeadSubCategoryModel.name == name,
    ).first()
    if existing:
        raise HTTPException(status_code=400, detail='Subcategory already exists for this category')
    max_sort = db.query(func.max(LeadSubCategoryModel.sort_order)).filter(
        LeadSubCategoryModel.category_id == category_id
    ).scalar() or 0
    sub = LeadSubCategoryModel(
        id=str(uuid.uuid4()),
        category_id=category_id,
        name=name,
        sort_order=int(max_sort) + 1,
    )
    db.add(sub)
    db.commit()
    db.refresh(sub)
    return {'id': sub.id, 'name': sub.name, 'sort_order': sub.sort_order or 0}


@api_router.put(
    '/lead-categories/{category_id}/subcategories/{subcategory_id}',
    response_model=LeadSubCategoryOut,
    tags=['Lead Categories'],
    summary='Update lead subcategory',
)
def update_lead_subcategory(
    category_id: str,
    subcategory_id: str,
    body: LeadSubCategoryCreate,
    current_user: UserModel = Depends(require_admin_console),
    db: Session = Depends(get_db),
):
    """Rename a lead subcategory. Updates existing leads under the parent category. Admin only."""
    cat = db.query(LeadCategoryModel).filter(LeadCategoryModel.id == category_id).first()
    if not cat:
        raise HTTPException(status_code=404, detail='Category not found')
    sub = db.query(LeadSubCategoryModel).filter(
        LeadSubCategoryModel.id == subcategory_id,
        LeadSubCategoryModel.category_id == category_id,
    ).first()
    if not sub:
        raise HTTPException(status_code=404, detail='Subcategory not found')
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail='Subcategory name is required')
    if name != sub.name:
        duplicate = db.query(LeadSubCategoryModel).filter(
            LeadSubCategoryModel.category_id == category_id,
            LeadSubCategoryModel.name == name,
            LeadSubCategoryModel.id != subcategory_id,
        ).first()
        if duplicate:
            raise HTTPException(status_code=400, detail='Subcategory already exists in this category')
        old_name = sub.name
        sub.name = name
        db.query(LeadModel).filter(
            LeadModel.category == cat.name,
            LeadModel.sub_category == old_name,
        ).update({LeadModel.sub_category: name}, synchronize_session=False)
    db.commit()
    db.refresh(sub)
    return {'id': sub.id, 'name': sub.name, 'sort_order': sub.sort_order or 0}


@api_router.delete(
    '/lead-categories/{category_id}/subcategories/{subcategory_id}',
    tags=['Lead Categories'],
    summary='Delete lead subcategory',
)
def delete_lead_subcategory(
    category_id: str,
    subcategory_id: str,
    current_user: UserModel = Depends(require_admin_console),
    db: Session = Depends(get_db),
):
    """Delete a subcategory from a lead category. Admin only."""
    sub = db.query(LeadSubCategoryModel).filter(
        LeadSubCategoryModel.id == subcategory_id,
        LeadSubCategoryModel.category_id == category_id,
    ).first()
    if not sub:
        raise HTTPException(status_code=404, detail='Subcategory not found')
    db.delete(sub)
    db.commit()
    return {'message': 'Subcategory deleted'}


# ============= EMAIL HELPER FUNCTIONS =============

def smtp_env_status() -> Tuple[bool, List[str]]:
    """Return (all_required_set, list_of_missing_env_names)."""
    checks = [
        ('SMTP_SERVER', os.environ.get('SMTP_SERVER', '').strip()),
        ('SMTP_USERNAME', os.environ.get('SMTP_USERNAME', '').strip()),
        ('SMTP_PASSWORD', os.environ.get('SMTP_PASSWORD', '').strip()),
        ('SENDER_EMAIL', os.environ.get('SENDER_EMAIL', '').strip()),
    ]
    missing = [name for name, val in checks if not val]
    return (len(missing) == 0, missing)


def send_email(
    to_email: str,
    subject: str,
    body: str,
    is_html: bool = False,
    reply_to: Optional[str] = None,
    cc: Optional[List[str]] = None,
    from_name: Optional[str] = None,
) -> Tuple[bool, Optional[str]]:
    """Send an email using SMTP configuration from environment variables.

    Returns (success, error_message). On success error_message is None.
    reply_to / cc let a user's mailbox own the thread even when SMTP authenticates
    as the shared SENDER_EMAIL account.
    """
    try:
        smtp_ready, missing = smtp_env_status()
        if not smtp_ready:
            error_msg = f'Missing or empty env: {", ".join(missing)}'
            logging.warning('Email not sent — %s', error_msg)
            return False, error_msg

        smtp_server = os.environ.get('SMTP_SERVER', '').strip()
        smtp_port = int(os.environ.get('SMTP_PORT', 587))
        smtp_username = os.environ.get('SMTP_USERNAME', '').strip()
        smtp_password = os.environ.get('SMTP_PASSWORD', '').strip()
        sender_email = os.environ.get('SENDER_EMAIL', '').strip()
        sender_name = (from_name or os.environ.get('SENDER_NAME', 'CRM Application') or 'CRM Application').strip()

        cc_list = []
        for addr in (cc or []):
            val = str(addr or '').strip()
            if val and val.lower() not in {to_email.lower(), *(a.lower() for a in cc_list)}:
                cc_list.append(val)

        msg = MIMEMultipart('alternative')
        msg['From'] = formataddr((sender_name, sender_email))
        msg['To'] = to_email
        if cc_list:
            msg['Cc'] = ', '.join(cc_list)
        if reply_to and str(reply_to).strip():
            msg['Reply-To'] = str(reply_to).strip()
        msg['Subject'] = subject

        if is_html:
            part = MIMEText(body, 'html')
        else:
            part = MIMEText(body, 'plain')
        msg.attach(part)

        recipients = [to_email] + cc_list
        with smtplib.SMTP(smtp_server, smtp_port) as server:
            server.starttls()
            server.login(smtp_username, smtp_password)
            server.send_message(msg, from_addr=smtp_username, to_addrs=recipients)

        logging.info('Email sent successfully to %s (cc=%s)', to_email, cc_list)
        return True, None
    except smtplib.SMTPAuthenticationError as e:
        err = f'SMTP authentication failed: {e}'
        logging.error('SMTP Authentication Failed: %s', err)
        return False, err
    except smtplib.SMTPException as e:
        err = f'SMTP error: {e}'
        logging.error('SMTP error to %s: %s', to_email, err)
        return False, err
    except Exception as e:
        err = f'{type(e).__name__}: {e}'
        logging.error('Failed to send email to %s: %s', to_email, err)
        return False, err


def run_cgw_renewal_digest_job(
    require_enabled: bool = True,
    send_empty_digest: bool = False,
) -> Dict[str, Any]:
    """Send one email listing CGW rows whose renewal date is before today (attendance timezone).

    Scheduled job: require_enabled=True, send_empty_digest=False (no email if nothing past-due).
    Manual "Send digest now": require_enabled=False, send_empty_digest=True (still need recipient;
    sends a short note if there are zero past-due rows so you can verify SMTP).
    """
    out: Dict[str, Any] = {
        'email_sent': False,
        'past_due_count': 0,
        'recipient': None,
        'skipped_reason': None,
        'smtp_ready': False,
        'missing_smtp_env': [],
        'send_error': None,
        'message': '',
    }
    db = SessionLocal()
    try:
        smtp_ok, missing = smtp_env_status()
        out['smtp_ready'] = smtp_ok
        out['missing_smtp_env'] = missing
        if not smtp_ok:
            out['skipped_reason'] = 'smtp_not_configured'
            out['message'] = (
                'No email was sent because SMTP is not configured on the server. '
                f'Set these in the backend .env: {", ".join(missing)}.'
            )
            logging.warning('CGW digest: %s', out['message'])
            return out

        enabled_raw = (app_setting_get(db, SETTING_CGW_DIGEST_ENABLED) or '').strip().lower()
        enabled = enabled_raw in ('1', 'true', 'yes', 'on')
        to_email = (app_setting_get(db, SETTING_CGW_DIGEST_EMAIL) or '').strip()
        out['recipient'] = to_email or None

        if require_enabled and not enabled:
            out['skipped_reason'] = 'digest_disabled'
            out['message'] = (
                'Daily digest is disabled in CGW settings, so the scheduled job will not send. '
                'Turn on "Enable daily digest" or use "Send digest now" (which does not require that toggle).'
            )
            logging.info('CGW digest skipped: digest_disabled (cron)')
            return out

        if not to_email:
            out['skipped_reason'] = 'no_recipient'
            out['message'] = (
                'No notification email is configured. Save a recipient address under '
                '"Notification email (digest recipient)" on the CGW Flow Metre page.'
            )
            logging.info('CGW digest skipped: no_recipient')
            return out

        today = attendance_local_now().date()
        rows = db.query(CGWFlowMetreModel).all()
        past: List[CGWFlowMetreModel] = []
        for r in rows:
            if not r.renewal_date or not str(r.renewal_date).strip():
                continue
            rd = parse_cgw_renewal_date(r.renewal_date)
            if rd and rd < today:
                past.append(r)
        out['past_due_count'] = len(past)

        if not past:
            if not send_empty_digest:
                out['skipped_reason'] = 'no_past_due_rows'
                out['message'] = (
                    f'No past-due renewals as of {today.isoformat()} ({ATTENDANCE_TZ_NAME}), so no email was sent. '
                    'Renewal must be strictly before today in that timezone.'
                )
                logging.info('CGW digest: no past-due rows')
                return out
            subject = f'[CRM] CGW renewal digest — no past-due rows — {today.isoformat()}'
            body = (
                f'There are no CGW flow metre rows with renewal date before {today.isoformat()} '
                f'({ATTENDANCE_TZ_NAME}).\n\n'
                f'This message was sent because you used "Send digest now" to verify email delivery.\n'
            )
            ok, err = send_email(to_email, subject, body, is_html=False)
            out['email_sent'] = ok
            out['send_error'] = err
            out['message'] = (
                f'Verification email sent to {to_email} (no past-due rows to list).'
                if ok else (err or 'SMTP send failed')
            )
            if ok:
                logging.info('CGW digest empty summary sent to %s', to_email)
            else:
                logging.warning('CGW digest empty send failed: %s', err)
            return out

        past.sort(key=lambda x: (parse_cgw_renewal_date(x.renewal_date) or date.min, (x.customer_name or ''), (x.inventory_id or '')))
        body_lines = [
            f'CGW Flow Metre — past-due renewals ({len(past)} line(s))',
            f'As of: {today.isoformat()} ({ATTENDANCE_TZ_NAME})',
            '',
            'Follow up with each customer using the contact details below.',
            '',
        ]
        for r in past:
            body_lines.append('---')
            body_lines.append(f'CGWA ID: {r.inventory_id or "—"}')
            body_lines.append(f'Customer: {r.customer_name or "—"}')
            body_lines.append(f'Contact person: {r.contact_person or "—"}')
            body_lines.append(f'Person mobile: {r.person_mobile_number or "—"}')
            body_lines.append(f'System mobile: {r.system_mobile_number or "—"}')
            body_lines.append(f'Email: {r.email_id or "—"}')
            body_lines.append(f'Location: {r.location or "—"}')
            body_lines.append(f'Renewal date (past due): {r.renewal_date}')
            body_lines.append(f'Equipment: {r.equipment_name or "—"}')
            body_lines.append(f'Flowmeter / details: {r.flowmeter_details or "—"}')
            body_lines.append(f'Status: {r.status or "—"}')
            body_lines.append(f'Remarks: {r.remarks or "—"}')
        body = '\n'.join(body_lines)
        subject = f'[CRM] CGW past-due renewals ({len(past)}) — {today.isoformat()}'
        ok, err = send_email(to_email, subject, body, is_html=False)
        out['email_sent'] = ok
        out['send_error'] = err
        out['message'] = (
            f'Digest sent to {to_email} with {len(past)} past-due row(s).'
            if ok else (err or 'SMTP send failed')
        )
        if ok:
            logging.info('CGW renewal digest sent to %s (%d rows)', to_email, len(past))
        else:
            logging.warning('CGW renewal digest send failed to %s: %s', to_email, err)
        return out
    except Exception as e:
        logging.exception('CGW renewal digest job failed: %s', e)
        out['send_error'] = str(e)
        out['message'] = f'Digest job error: {e}'
        return out
    finally:
        db.close()


TELEGRAM_TEXT_LIMIT = 3900


def _linked_telegram_chat_ids(db: Session) -> List[str]:
    """Unique Telegram chat IDs from CRM users and active employees who linked the bot."""
    seen = set()
    chats: List[str] = []
    for user in db.query(UserModel).filter(UserModel.telegram_chat_id.isnot(None)).all():
        cid = str(user.telegram_chat_id or '').strip()
        if cid and cid not in seen:
            seen.add(cid)
            chats.append(cid)
    for emp in db.query(EmployeeModel).filter(EmployeeModel.telegram_chat_id.isnot(None)).all():
        status = str(getattr(emp, 'status', None) or '').strip().lower()
        if status and status != 'active':
            continue
        cid = str(emp.telegram_chat_id or '').strip()
        if cid and cid not in seen:
            seen.add(cid)
            chats.append(cid)
    return chats


def _split_telegram_text(text: str, limit: int = TELEGRAM_TEXT_LIMIT) -> List[str]:
    text = (text or '').strip()
    if not text:
        return []
    if len(text) <= limit:
        return [text]
    chunks: List[str] = []
    remaining = text
    while remaining:
        if len(remaining) <= limit:
            chunks.append(remaining)
            break
        cut = remaining.rfind('\n', 0, limit)
        if cut < limit // 2:
            cut = limit
        chunks.append(remaining[:cut].rstrip())
        remaining = remaining[cut:].lstrip('\n')
    return chunks


def _cgw_effective_noc_snapshot(item: CGWFlowMetreModel) -> dict:
    records = _cgw_noc_records_from_stored(item)
    current = _cgw_pick_current_noc(records) or {}
    noc_no = (current.get('noc_no') or getattr(item, 'noc_no', None) or '').strip() or '—'
    valid_from = (current.get('valid_from') or getattr(item, 'noc_valid_from', None) or '').strip() or '—'
    valid_upto = (current.get('valid_upto') or getattr(item, 'noc_valid_upto', None) or '').strip() or '—'
    noc_type = (current.get('noc_type') or getattr(item, 'noc_type', None) or '').strip() or '—'
    return {
        'noc_no': noc_no,
        'valid_from': valid_from,
        'valid_upto': valid_upto,
        'noc_type': noc_type,
    }


def _collect_expired_noc_entries(db: Session, today: date) -> List[dict]:
    """One entry per customer whose current NOC valid-upto is before today. Drafts skipped."""
    grouped: Dict[str, dict] = {}
    rows = db.query(CGWFlowMetreModel).all()
    for item in rows:
        if _is_cgw_draft_record(item):
            continue
        snap = _cgw_effective_noc_snapshot(item)
        vu = parse_cgw_renewal_date(snap.get('valid_upto'))
        if not vu or vu >= today:
            continue
        key = str(item.customer_id or item.customer_name or item.id)
        entry = grouped.get(key)
        inv = (item.inventory_id or '').strip()
        if not entry:
            grouped[key] = {
                'customer_name': (item.customer_name or '').strip() or '—',
                'location': (item.location or '').strip() or '—',
                'contact_person': (item.contact_person or '').strip() or '—',
                'person_mobile': (item.person_mobile_number or '').strip() or '—',
                'email': (item.email_id or '').strip() or '—',
                'noc_no': snap['noc_no'],
                'noc_type': snap['noc_type'],
                'valid_from': snap['valid_from'],
                'valid_upto': snap['valid_upto'],
                'days_expired': (today - vu).days,
                'inventory_ids': [inv] if inv else [],
            }
            continue
        if inv and inv not in entry['inventory_ids']:
            entry['inventory_ids'].append(inv)
        if entry['days_expired'] < (today - vu).days:
            entry['days_expired'] = (today - vu).days
            entry['valid_from'] = snap['valid_from']
            entry['valid_upto'] = snap['valid_upto']
            entry['noc_no'] = snap['noc_no']
            entry['noc_type'] = snap['noc_type']
    entries = list(grouped.values())
    entries.sort(key=lambda e: (-int(e.get('days_expired') or 0), str(e.get('customer_name') or '')))
    return entries


def _format_expired_noc_telegram_messages(entries: List[dict], today: date) -> List[str]:
    header_lines = [
        f'Expired NOC list — {today.isoformat()} ({ATTENDANCE_TZ_NAME})',
    ]
    if not entries:
        header_lines.append('')
        header_lines.append('No expired NOCs as of today.')
        return ['\n'.join(header_lines)]

    header_lines.append('')
    header_lines.append(f'{len(entries)} customer(s) with expired NOC:')
    header = '\n'.join(header_lines)
    blocks: List[str] = []
    for idx, e in enumerate(entries, start=1):
        ids = ', '.join(e.get('inventory_ids') or []) or '—'
        ntype = e.get('noc_type') or '—'
        if ntype == 'new':
            ntype = 'New'
        elif ntype == 'renewal':
            ntype = 'Renewal'
        blocks.append(
            '\n'.join([
                '',
                f'{idx}. {e.get("customer_name") or "—"}',
                f'   CGWA: {ids}',
                f'   NOC: {e.get("noc_no") or "—"} ({ntype})',
                f'   Valid: {e.get("valid_from") or "—"} → {e.get("valid_upto") or "—"}',
                f'   Expired: {e.get("days_expired") or 0} day(s)',
                f'   Contact: {e.get("contact_person") or "—"} · {e.get("person_mobile") or "—"}',
                f'   Location: {e.get("location") or "—"}',
            ])
        )
    chunks: List[str] = []
    current = header
    for block in blocks:
        extra = block
        if len(current) + len(extra) > TELEGRAM_TEXT_LIMIT and current != header:
            chunks.append(current)
            current = header + '\n(continued)' + extra
        else:
            current += extra
    if current.strip():
        chunks.append(current)
    out: List[str] = []
    for chunk in chunks:
        out.extend(_split_telegram_text(chunk))
    return out


def run_expired_noc_telegram_digest_job() -> Dict[str, Any]:
    """Send expired-NOC details to every CRM user/employee with Telegram linked (daily 09:00)."""
    out: Dict[str, Any] = {
        'sent': False,
        'expired_count': 0,
        'recipient_count': 0,
        'delivered': 0,
        'failed': 0,
        'skipped_reason': None,
        'message': '',
    }
    if not telegram_enabled():
        out['skipped_reason'] = 'telegram_disabled'
        out['message'] = 'Telegram is not configured on the server (TELEGRAM_BOT_TOKEN).'
        logging.warning('Expired NOC Telegram digest skipped: bot token not configured')
        return out

    db = SessionLocal()
    try:
        today = attendance_local_now().date()
        entries = _collect_expired_noc_entries(db, today)
        out['expired_count'] = len(entries)
        chats = _linked_telegram_chat_ids(db)
        out['recipient_count'] = len(chats)

        if not chats:
            out['skipped_reason'] = 'no_linked_users'
            out['message'] = 'No CRM users have Telegram linked, so nothing was sent.'
            logging.info('Expired NOC Telegram digest skipped: no linked chat IDs')
            return out

        if not entries:
            out['skipped_reason'] = 'no_expired_nocs'
            out['message'] = f'No expired NOCs as of {today.isoformat()} ({ATTENDANCE_TZ_NAME}), so nothing was sent.'
            logging.info('Expired NOC Telegram digest: no expired rows')
            return out

        messages = _format_expired_noc_telegram_messages(entries, today)
        delivered_chats = 0
        failed_chats = 0
        last_error = None
        for chat_id in chats:
            chat_ok = True
            for idx, text in enumerate(messages):
                ok, err = send_telegram_message_verbose(text, chat_id)
                if not ok:
                    chat_ok = False
                    last_error = err
                    logging.warning('Expired NOC Telegram failed for chat %s: %s', chat_id, err)
                    break
                if idx < len(messages) - 1:
                    time.sleep(0.05)
            if chat_ok:
                delivered_chats += 1
            else:
                failed_chats += 1
            time.sleep(0.05)

        out['delivered'] = delivered_chats
        out['failed'] = failed_chats
        out['sent'] = delivered_chats > 0
        if delivered_chats:
            out['message'] = (
                f'Sent expired NOC list ({len(entries)}) to {delivered_chats} linked Telegram user(s).'
                + (f' {failed_chats} failed.' if failed_chats else '')
            )
            logging.info(
                'Expired NOC Telegram digest sent to %s/%s chats (%s expired)',
                delivered_chats,
                len(chats),
                len(entries),
            )
        else:
            out['skipped_reason'] = 'send_failed'
            out['message'] = last_error or 'Telegram send failed for all linked users.'
        return out
    except Exception as exc:
        logging.exception('Expired NOC Telegram digest job failed: %s', exc)
        out['skipped_reason'] = 'job_error'
        out['message'] = f'Digest job error: {exc}'
        return out
    finally:
        db.close()


def calculate_subscription_status(subscription_end_date: Optional[datetime]) -> str:
    """Calculate subscription status based on end date."""
    if not subscription_end_date:
        return 'Active'
    
    today = datetime.now()
    days_until_expiry = (subscription_end_date.date() - today.date()).days
    
    if days_until_expiry <= 0:
        return 'Expired'
    elif days_until_expiry <= 60:
        return 'Expiring Soon'
    else:
        return 'Active'

# ============= EMAIL TEST ENDPOINT =============

class TestEmailRequest(BaseModel):
    recipient_email: EmailStr

@api_router.post('/test-email')
def test_email(
    request: TestEmailRequest,
    current_user: UserModel = Depends(get_current_user)
):
    """Test email configuration by sending a test email."""
    test_subject = "CRM Application - Email Configuration Test"
    test_body = f"""
Hello {current_user.name},

This is a test email from the CRM Application to verify your email configuration is working correctly.

If you received this email, your SMTP settings are configured properly!

Test Details:
- Sent by: {current_user.email}
- Recipient: {request.recipient_email}
- Timestamp: {datetime.now().isoformat()}

Best regards,
CRM Application Team
"""
    
    email_sent, send_err = send_email(request.recipient_email, test_subject, test_body, is_html=False)

    if email_sent:
        return {
            'status': 'success',
            'message': f'Test email sent successfully to {request.recipient_email}',
            'recipient': request.recipient_email
        }
    return {
        'status': 'failed',
        'message': send_err or 'Failed to send test email. Check server logs.',
        'recipient': request.recipient_email,
        'help': 'Set SMTP_SERVER, SMTP_PORT (optional, default 587), SMTP_USERNAME, SMTP_PASSWORD, and SENDER_EMAIL in the backend .env',
    }

# ============= ORDER ROUTES =============

def _enrich_order_with_lead_info(order: OrderModel, db: Session) -> dict:
    """Helper function to merge order with current lead contact information and calculate subscription status."""
    # Calculate subscription status dynamically
    subscription_status = calculate_subscription_status(order.subscription_end_date)
    
    order_dict = {
        'id': order.id,
        'order_id': order.order_id,
        'lead_id': order.lead_id,
        'customer_name': order.customer_name,
        'contact_person': order.contact_person,
        'contact_number': order.contact_number,
        'mail_id': order.mail_id,
        'offer_no': order.offer_no,
        'offer_date': order.offer_date,
        'product': order.product,
        'cust_supply_po_value': order.cust_supply_po_value,
        'cust_po_no': order.cust_po_no,
        'po_date': order.po_date,
        'order_copy_received_date': order.order_copy_received_date,
        'payment_terms': order.payment_terms,
        'advance_payment': order.advance_payment,
        'delivery_committed': order.delivery_committed,
        'vendor_po_no': order.vendor_po_no,
        'vendor_name': order.vendor_name,
        'vendor_po_date': order.vendor_po_date,
        'vendor_po_value': order.vendor_po_value,
        'resoline_tax_invoice_no': order.resoline_tax_invoice_no,
        'resoline_invoice_date': order.resoline_invoice_date,
        'invoice_amount': order.invoice_amount,
        'vendor_invoice_no': order.vendor_invoice_no,
        'vendor_dispatch_lr_no': order.vendor_dispatch_lr_no,
        'vendor_dispatch_transport': order.vendor_dispatch_transport,
        'material_check': order.material_check,
        'customer_dispatch_details': order.customer_dispatch_details,
        'material_received_by_cust': order.material_received_by_cust,
        'installation_successful': order.installation_successful,
        'installation_service_report_no': order.installation_service_report_no,
        'service_report_date': order.service_report_date,
        'service_charges': order.service_charges,
        'final_payment_due': order.final_payment_due,
        'final_payment_date': order.final_payment_date,
        'subscription_start_date': order.subscription_start_date,
        'subscription_end_date': order.subscription_end_date,
        'subscription_status': subscription_status,  # Dynamically calculated
        'renewal_reminder_sent': order.renewal_reminder_sent,
        'remarks': order.remarks,
        'order_status': order.order_status,
        'offer_copy_path': order.offer_copy_path,
        'order_copy_path': order.order_copy_path,
        'estimation': order.estimation,
        'subscription_reminder_sent_30': order.subscription_reminder_sent_30,
        'subscription_reminder_sent_7': order.subscription_reminder_sent_7,
        'subscription_reminder_sent_1': order.subscription_reminder_sent_1,
        'assigned_to_employee_id': order.assigned_to_employee_id,
        'assigned_to_name': order.assigned_to_name,
        'created_by_employee_id': order.created_by_employee_id,
        'created_by_name': order.created_by_name,
        'created_at': order.created_at,
        'updated_at': order.updated_at,
    }
    
    # Fetch current lead info and override contact fields with lead's current data
    if order.lead_id:
        lead = db.query(LeadModel).filter(LeadModel.id == order.lead_id).first()
        if lead:
            order_dict['contact_person'] = lead.contact_name
            order_dict['contact_number'] = lead.phone
            order_dict['mail_id'] = lead.email
    
    return order_dict

@api_router.get('/orders', response_model=List[Order])
def get_orders(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
    status: Optional[str] = None,
    lead_id: Optional[str] = None
):
    """Get all orders with optional filtering."""
    query = db.query(OrderModel)
    
    if status:
        query = query.filter(OrderModel.order_status == status)
    if lead_id:
        query = query.filter(OrderModel.lead_id == lead_id)
    
    orders = query.order_by(OrderModel.created_at.desc()).all()
    # Enrich each order with current lead contact information
    enriched_orders = [_enrich_order_with_lead_info(order, db) for order in orders]
    return enriched_orders

@api_router.get('/orders/search/expiring', response_model=List[Order])
def get_expiring_subscriptions(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
    days: int = 30
):
    """Get orders with subscriptions expiring within specified days."""
    from datetime import timedelta
    future_date = datetime.now() + timedelta(days=days)
    
    orders = db.query(OrderModel).filter(
        OrderModel.subscription_status != 'Expired',
        OrderModel.subscription_end_date <= future_date,
        OrderModel.subscription_end_date >= datetime.now()
    ).all()
    # Enrich each order with current lead contact information
    enriched_orders = [_enrich_order_with_lead_info(order, db) for order in orders]
    return enriched_orders

@api_router.post('/orders', response_model=Order)
def create_order(
    order_data: OrderCreate,
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db)
):
    """Create a new order from a won lead."""
    # Verify the lead exists and is won
    lead = db.query(LeadModel).filter(LeadModel.id == order_data.lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail='Lead not found')
    if lead.status != 'Won':
        raise HTTPException(status_code=400, detail='Order can only be created for Won leads')
    
    # Generate unique order ID
    order_number = f"ORD-{datetime.now().strftime('%Y%m%d')}-{str(uuid.uuid4())[:8].upper()}"
    
    # Auto-populate contact info from lead if not provided
    contact_person = order_data.contact_person or lead.contact_name
    contact_number = order_data.contact_number or lead.phone
    mail_id = order_data.mail_id or lead.email
    
    new_order = OrderModel(
        order_id=order_number,
        lead_id=order_data.lead_id,
        customer_name=order_data.customer_name,
        contact_person=contact_person,
        contact_number=contact_number,
        mail_id=mail_id,
        offer_no=order_data.offer_no,
        offer_date=order_data.offer_date,
        product=order_data.product,
        cust_supply_po_value=order_data.cust_supply_po_value,
        cust_po_no=order_data.cust_po_no,
        po_date=order_data.po_date,
        offer_copy_path=order_data.offer_copy_path,
        order_copy_path=order_data.order_copy_path,
        estimation=order_data.estimation,
        subscription_start_date=order_data.subscription_start_date,
        subscription_end_date=order_data.subscription_end_date,
        assigned_to_employee_id=order_data.assigned_to_employee_id or current_user.employee_id,
        assigned_to_name=order_data.assigned_to_name or current_user.name,
        created_by_employee_id=current_user.employee_id,
        created_by_name=current_user.name
    )
    
    # Calculate subscription status if subscription end date is provided
    if order_data.subscription_end_date:
        new_order.subscription_status = calculate_subscription_status(order_data.subscription_end_date)
    
    db.add(new_order)
    db.commit()
    db.refresh(new_order)
    
    # Create activity log
    activity = OrderActivityModel(
        order_id=new_order.id,
        activity_type='Order Creation',
        summary=f'Order {order_number} created',
        created_by_id=current_user.id,
        created_by_name=current_user.name
    )
    db.add(activity)
    db.commit()
    
    # Return enriched order with current lead contact information
    enriched_order = _enrich_order_with_lead_info(new_order, db)
    return enriched_order

@api_router.get('/orders/{order_id}', response_model=Order)
def get_order(
    order_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get a specific order by ID."""
    order = db.query(OrderModel).filter(OrderModel.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail='Order not found')
    # Enrich order with current lead contact information
    enriched_order = _enrich_order_with_lead_info(order, db)
    return enriched_order

@api_router.put('/orders/{order_id}', response_model=Order)
def update_order(
    order_id: str,
    order_data: OrderUpdate,
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db)
):
    """Update an order."""
    order = db.query(OrderModel).filter(OrderModel.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail='Order not found')
    
    # Update the fields that were provided
    update_data = order_data.dict(exclude_unset=True)
    for field, value in update_data.items():
        setattr(order, field, value)
    
    order.updated_at = datetime.now()
    
    # Check subscription status
    if order.subscription_end_date:
        today = datetime.now()
        days_until_expiry = (order.subscription_end_date.date() - today.date()).days
        
        if days_until_expiry <= 0:
            order.subscription_status = 'Expired'
        elif days_until_expiry <= 30:
            order.subscription_status = 'Expiring Soon'
        else:
            order.subscription_status = 'Active'
    
    db.commit()
    db.refresh(order)
    
    # Create activity log
    activity = OrderActivityModel(
        order_id=order.id,
        activity_type='Order Update',
        summary='Order information updated',
        created_by_id=current_user.id,
        created_by_name=current_user.name
    )
    db.add(activity)
    db.commit()
    
    # Return enriched order with current lead contact information
    enriched_order = _enrich_order_with_lead_info(order, db)
    return enriched_order

@api_router.get('/orders/{order_id}/activities', response_model=List[OrderActivity])
def get_order_activities(
    order_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get all activities for an order."""
    activities = db.query(OrderActivityModel).filter(
        OrderActivityModel.order_id == order_id
    ).order_by(OrderActivityModel.created_at.desc()).all()
    return activities

@api_router.post('/orders/{order_id}/activities', response_model=OrderActivity)
def add_order_activity(
    order_id: str,
    activity_data: OrderActivityCreate,
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db)
):
    """Add an activity to an order."""
    order = db.query(OrderModel).filter(OrderModel.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail='Order not found')
    
    new_activity = OrderActivityModel(
        order_id=order_id,
        activity_type=activity_data.activity_type,
        summary=activity_data.summary,
        details=activity_data.details,
        created_by_id=current_user.id,
        created_by_name=current_user.name
    )
    
    db.add(new_activity)
    db.commit()
    db.refresh(new_activity)
    return new_activity

@api_router.post('/orders/{order_id}/send-renewal-reminder')
def send_renewal_reminder(
    order_id: str,
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db)
):
    """Send a renewal reminder for an order subscription."""
    order = db.query(OrderModel).filter(OrderModel.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail='Order not found')
    
    if not order.subscription_end_date:
        raise HTTPException(status_code=400, detail='Order has no subscription end date')
    
    # Create activity log for renewal reminder
    activity = OrderActivityModel(
        order_id=order_id,
        activity_type='Renewal Reminder',
        summary=f'Subscription renewal reminder sent to {order.customer_name}',
        created_by_id=current_user.id,
        created_by_name=current_user.name
    )
    
    order.renewal_reminder_sent = 'True'
    
    db.add(activity)
    db.commit()
    
    return {'message': 'Renewal reminder sent successfully', 'order_id': order_id}

@api_router.post('/orders/{order_id}/send-subscription-reminder')
def send_subscription_reminder(
    order_id: str,
    reminder_data: dict,
    current_user: UserModel = Depends(require_leads_access),
    db: Session = Depends(get_db)
):
    """Send a subscription renewal reminder email with specified days before expiry."""
    order = db.query(OrderModel).filter(OrderModel.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail='Order not found')
    
    if not order.subscription_end_date:
        raise HTTPException(status_code=400, detail='Order has no subscription end date')
    
    days_before = reminder_data.get('days_before', 30)
    email = reminder_data.get('email')
    contact_name = reminder_data.get('contact_name', 'Customer')
    end_date = reminder_data.get('end_date')
    
    if not email:
        raise HTTPException(status_code=400, detail='Email is required')
    
    # Format the email body
    end_date_obj = datetime.fromisoformat(end_date.split('T')[0]) if isinstance(end_date, str) else order.subscription_end_date
    email_body = f"""
Dear {contact_name},

This is a friendly reminder that your subscription for Order {order.order_id} will expire in {days_before} days.

Subscription Details:
- Order ID: {order.order_id}
- End Date: {end_date_obj.strftime('%Y-%m-%d')}
- Customer: {order.customer_name}

Please contact our support team if you'd like to renew your subscription.

Best regards,
Sales Team
"""
    
    # Log the reminder activity
    activity = OrderActivityModel(
        order_id=order_id,
        activity_type='Subscription Reminder',
        summary=f'{days_before}-day subscription renewal reminder sent to {email}',
        details=json.dumps({
            'email': email,
            'days_before': days_before,
            'sent_at': datetime.now().isoformat()
        }),
        created_by_id=current_user.id,
        created_by_name=current_user.name
    )
    
    # Update the appropriate reminder_sent flag
    if days_before == 30:
        order.subscription_reminder_sent_30 = 'True'
    elif days_before == 7:
        order.subscription_reminder_sent_7 = 'True'
    elif days_before == 1:
        order.subscription_reminder_sent_1 = 'True'
    
    db.add(activity)
    db.commit()
    db.refresh(order)
    
    # Send the email
    subject = f"Subscription Renewal Reminder - Order {order.order_id}"
    email_sent, send_err = send_email(email, subject, email_body, is_html=False)

    if email_sent:
        return {
            'message': f'Subscription reminder email sent successfully to {email}',
            'order_id': order_id,
            'days_before': days_before,
            'email': email,
            'status': 'sent'
        }
    return {
        'message': send_err or f'Failed to send subscription reminder email to {email}.',
        'order_id': order_id,
        'days_before': days_before,
        'email': email,
        'status': 'failed'
    }


# ============= PAYROLL ROUTES =============

@api_router.get('/salary/overview')
def get_salary_overview(
    month: Optional[str] = None,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Admin/Accountant salary dashboard payload from employee + attendance + expense + fuel tables."""
    if current_user.role not in ['Admin', 'Accountant']:
        raise HTTPException(status_code=403, detail='Only Admin or Accountant can access salary overview')

    today = attendance_local_now().date()
    if month:
        parts = month.split('-')
        if len(parts) != 2:
            raise HTTPException(status_code=400, detail='Month must be in YYYY-MM format')
        try:
            year = int(parts[0])
            month_num = int(parts[1])
        except ValueError:
            raise HTTPException(status_code=400, detail='Month must be in YYYY-MM format')
        if month_num < 1 or month_num > 12:
            raise HTTPException(status_code=400, detail='Month must be in YYYY-MM format')
    else:
        year = today.year
        month_num = today.month

    month_str = f'{year}-{month_num:02d}'

    employees = db.query(EmployeeModel).filter(
        (EmployeeModel.status == 'Active') | (EmployeeModel.status.is_(None))
    ).all()

    employee_ids = [emp.employee_id for emp in employees if emp.employee_id]
    employee_id_set = set(employee_ids)

    attendance_records = []
    if employee_ids:
        attendance_records = db.query(AttendanceModel).filter(
            AttendanceModel.employee_id.in_(employee_ids),
            AttendanceModel.date.like(f'{month_str}%')
        ).all()

    month_start = f'{year}-{month_num:02d}-01'
    month_end = f'{year}-{month_num:02d}-{monthrange(year, month_num)[1]:02d}'
    holiday_dates = set(
        row.date for row in db.query(GovernmentHolidayModel).filter(
            GovernmentHolidayModel.date >= month_start,
            GovernmentHolidayModel.date <= month_end
        ).all()
    )

    records_by_employee: Dict[str, Dict[str, AttendanceModel]] = {}
    for rec in attendance_records:
        if not rec.employee_id:
            continue
        if rec.employee_id not in records_by_employee:
            records_by_employee[rec.employee_id] = {}
        records_by_employee[rec.employee_id][rec.date] = rec

    attendance_by_employee: Dict[str, Dict[str, Any]] = {}
    for emp in employees:
        emp_id = emp.employee_id
        if not emp_id:
            continue
        per_date = records_by_employee.get(emp_id, {})
        present_days = 0.0
        total_working_days = 0
        tour_days = 0
        late_days = 0
        half_day_days = 0

        for day in range(1, monthrange(year, month_num)[1] + 1):
            dt = date(year, month_num, day)
            date_str = dt.isoformat()
            is_future = dt > today
            is_sunday = dt.weekday() == 6
            is_holiday = date_str in holiday_dates

            if not is_future and not is_sunday and not is_holiday:
                total_working_days += 1
                rec = per_date.get(date_str)
                tour_ok = getattr(rec, 'is_tour', 0) == 1 and getattr(rec, 'tour_approval_status', None) == 'approved'
                credit = _present_day_credit(getattr(rec, 'status', None), is_tour_approved=tour_ok)
                if credit > 0:
                    present_days += credit
                if getattr(rec, 'status', None) == 'Half Day':
                    half_day_days += 1
                if tour_ok:
                    tour_days += 1

        for rec in per_date.values():
            if getattr(rec, 'is_tour', 0) == 1:
                continue
            punch_in = getattr(rec, 'punch_in', None)
            if not punch_in or not isinstance(punch_in, str):
                continue
            parts = punch_in.split(':')
            try:
                h = int(parts[0])
                mm = int(parts[1]) if len(parts) > 1 else 0
            except (ValueError, TypeError):
                continue
            if h * 60 + mm > (10 * 60 + 30):
                late_days += 1

        attendance_by_employee[emp_id] = {
            'employee_id': emp_id,
            'employee_name': emp.name,
            'present_days': present_days,
            'absent_days': max(total_working_days - present_days, 0),
            'working_days': total_working_days,
            'late_days': late_days,
            'half_day_days': half_day_days,
            'tour_days': tour_days
        }

    def expense_in_month(exp: ExpenseModel) -> bool:
        if not getattr(exp, 'created_at', None):
            return True
        d = exp.created_at
        return d.year == year and d.month == month_num

    expense_by_employee: Dict[str, Dict[str, Any]] = {}
    all_expenses = db.query(ExpenseModel).all()
    for exp in all_expenses:
        eid = exp.employee_id
        if not eid or eid not in employee_id_set:
            continue
        if not expense_in_month(exp):
            continue
        if eid not in expense_by_employee:
            expense_by_employee[eid] = {
                'employee_id': eid,
                'employee_name': exp.employee_name or eid,
                'total_approved': 0.0,
                'total_rejected': 0.0,
                'total_pending': 0.0
            }
        amt = float(exp.amount or 0)
        if exp.status == 'Approved':
            expense_by_employee[eid]['total_approved'] += amt
        elif exp.status == 'Partially-Approved':
            partial_amt = float(exp.accountant_approved_amount or 0)
            expense_by_employee[eid]['total_approved'] += partial_amt
            expense_by_employee[eid]['total_rejected'] += (amt - partial_amt)
        elif exp.status == 'Rejected':
            expense_by_employee[eid]['total_rejected'] += amt
        else:
            expense_by_employee[eid]['total_pending'] += amt

    vehicle_claims = []
    all_claims = db.query(FuelExpenseClaimModel).all()
    for claim in all_claims:
        eid = claim.employee_id
        if not eid or eid not in employee_id_set:
            continue
        if claim.claim_status not in ['Approved', 'Partially-Approved']:
            continue
        created_at = getattr(claim, 'created_at', None)
        if created_at and (created_at.year != year or created_at.month != month_num):
            continue
        vehicle_claims.append({
            'id': claim.id,
            'employee_id': claim.employee_id,
            'employee_name': claim.employee_name,
            'vehicle_name': claim.vehicle_name,
            'vehicle_id': claim.vehicle_id,
            'km_driven': claim.km_driven,
            'claimed_amount': claim.claimed_amount,
            'approved_amount': claim.approved_amount if claim.approved_amount is not None else (claim.claimed_amount or 0),
            'claim_status': claim.claim_status,
            'created_at': created_at.isoformat() if created_at else None
        })

    payload_employees = [
        {
            'id': emp.id,
            'employee_id': emp.employee_id,
            'name': emp.name,
            'department': emp.department,
            'job_role': emp.job_role,
            'salary': float(emp.salary or 0),
            'status': emp.status
        }
        for emp in employees
        if emp.employee_id
    ]

    payload_employees.sort(key=lambda x: ((x.get('name') or '').lower(), x.get('employee_id') or ''))
    vehicle_claims.sort(key=lambda x: ((x.get('employee_name') or '').lower(), x.get('employee_id') or ''))

    return {
        'month': month_str,
        'year': year,
        'employees': payload_employees,
        'attendance_by_employee': attendance_by_employee,
        'expense_by_employee': expense_by_employee,
        'vehicle_claims': vehicle_claims
    }

@api_router.get('/payroll/payslip/{employee_id}')
def generate_payslip(
    employee_id: str,
    month: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    # Accept both internal UUID (`employees.id`) and business code (`employees.employee_id`)
    employee = db.query(EmployeeModel).filter(
        (EmployeeModel.id == employee_id) | (EmployeeModel.employee_id == employee_id)
    ).first()
    if not employee:
        raise HTTPException(status_code=404, detail='Employee not found')
    
    parts = (month or '').split('-')
    if len(parts) != 2:
        raise HTTPException(status_code=400, detail='Month must be in YYYY-MM format')
    try:
        year = int(parts[0])
        month_num = int(parts[1])
    except ValueError:
        raise HTTPException(status_code=400, detail='Month must be in YYYY-MM format')
    if month_num < 1 or month_num > 12:
        raise HTTPException(status_code=400, detail='Month must be in YYYY-MM format')

    attendance_records = db.query(AttendanceModel).filter(
        AttendanceModel.employee_id == employee.employee_id,
        AttendanceModel.date.like(f'{month}%')
    ).all()
    records_by_date = {r.date: r for r in attendance_records}

    month_start = f'{year}-{month_num:02d}-01'
    month_end = f'{year}-{month_num:02d}-{monthrange(year, month_num)[1]:02d}'
    holiday_dates = set(
        row.date for row in db.query(GovernmentHolidayModel).filter(
            GovernmentHolidayModel.date >= month_start,
            GovernmentHolidayModel.date <= month_end
        ).all()
    )
    today = attendance_local_now().date()
    working_days = 0
    present_days = 0
    for day in range(1, monthrange(year, month_num)[1] + 1):
        dt = date(year, month_num, day)
        ds = dt.isoformat()
        if dt > today:
            continue
        if dt.weekday() == 6:
            continue
        if ds in holiday_dates:
            continue
        working_days += 1
        rec = records_by_date.get(ds)
        if not rec:
            continue
        tour_ok = getattr(rec, 'is_tour', 0) == 1 and getattr(rec, 'tour_approval_status', None) == 'approved'
        credit = _present_day_credit(getattr(rec, 'status', None), is_tour_approved=tour_ok)
        if credit > 0:
            present_days += credit

    absent_days = max(working_days - present_days, 0)
    total_hours = sum(float(rec.work_hours or 0) for rec in attendance_records)

    expenses = db.query(ExpenseModel).filter(ExpenseModel.employee_id == employee.employee_id).all()
    expense_approved = 0.0
    for exp in expenses:
        created_at = getattr(exp, 'created_at', None)
        if created_at and (created_at.year != year or created_at.month != month_num):
            continue
        amt = float(exp.amount or 0)
        if exp.status == 'Approved':
            expense_approved += amt
        elif exp.status == 'Partially-Approved':
            expense_approved += float(exp.accountant_approved_amount or 0)

    fuel_claims = db.query(FuelExpenseClaimModel).filter(
        FuelExpenseClaimModel.employee_id == employee.employee_id
    ).all()
    vehicle_approved = 0.0
    for claim in fuel_claims:
        if claim.claim_status not in ['Approved', 'Partially-Approved']:
            continue
        created_at = getattr(claim, 'created_at', None)
        if created_at and (created_at.year != year or created_at.month != month_num):
            continue
        vehicle_approved += float(
            claim.approved_amount if claim.approved_amount is not None else (claim.claimed_amount or 0)
        )

    monthly_salary = float(employee.salary or 0)
    per_day = (monthly_salary / working_days) if working_days > 0 else 0.0
    lop_deduction = per_day * absent_days
    pro_rated_salary = max(monthly_salary - lop_deduction, 0.0)
    net_salary = pro_rated_salary + expense_approved + vehicle_approved

    def money(v: float) -> str:
        return f'Rs {v:,.2f}'

    def amount_in_words(num: float) -> str:
        n = int(round(num))
        if n == 0:
            return 'Zero Rupees Only'
        ones = ['', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine',
                'Ten', 'Eleven', 'Twelve', 'Thirteen', 'Fourteen', 'Fifteen', 'Sixteen',
                'Seventeen', 'Eighteen', 'Nineteen']
        tens = ['', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy', 'Eighty', 'Ninety']

        def two_digits(x: int) -> str:
            if x < 20:
                return ones[x]
            return (tens[x // 10] + (' ' + ones[x % 10] if x % 10 else '')).strip()

        def three_digits(x: int) -> str:
            h = x // 100
            rem = x % 100
            if h and rem:
                return f"{ones[h]} Hundred {two_digits(rem)}"
            if h:
                return f"{ones[h]} Hundred"
            return two_digits(rem)

        parts_words = []
        crore = n // 10000000
        n %= 10000000
        lakh = n // 100000
        n %= 100000
        thousand = n // 1000
        n %= 1000
        hundred_part = n
        if crore:
            parts_words.append(f"{two_digits(crore)} Crore")
        if lakh:
            parts_words.append(f"{two_digits(lakh)} Lakh")
        if thousand:
            parts_words.append(f"{two_digits(thousand)} Thousand")
        if hundred_part:
            parts_words.append(three_digits(hundred_part))
        return (' '.join(parts_words) + ' Rupees Only').strip()

    buffer = io.BytesIO()
    p = canvas.Canvas(buffer, pagesize=letter)
    width, height = letter

    left = 28
    right = width - 28
    row_h = 24
    y = height - 36

    # Header
    p.setFillColor(colors.HexColor('#1f2937'))
    p.setFont('Helvetica-Bold', 16)
    p.drawString(left, y, 'RESOLINE TECHBIS')
    p.setFont('Helvetica-Bold', 10)
    p.drawRightString(right, y + 2, 'www.resoline.in')
    y -= 34
    p.setFont('Helvetica-Bold', 22)
    p.setFillColor(colors.HexColor('#0f172a'))
    month_title = datetime(year, month_num, 1).strftime('%B %Y').upper()
    p.drawCentredString(width / 2, y, f'PAYSLIP - {month_title}')
    y -= 30

    # Employee Information block
    p.setFillColor(colors.HexColor('#dbe3ec'))
    p.rect(left, y - row_h + 4, right - left, row_h, fill=1, stroke=1)
    p.setFillColor(colors.black)
    p.setFont('Helvetica-Bold', 12)
    p.drawCentredString((left + right) / 2, y - 13, 'Employee Information')
    y -= row_h
    p.setFont('Helvetica', 11)
    emp_rows = [
        (f'Employee Name: {employee.name}', f'Employee ID: {employee.employee_id}', f'Date of Joining: {employee.joining_date or "-"}'),
        (f'Designation: {employee.job_role or "-"}', f'Department: {employee.department or "-"}', 'Bank Account No: -'),
    ]
    col_w = (right - left) / 3
    for r in emp_rows:
        for i in range(3):
            p.rect(left + (i * col_w), y - row_h + 4, col_w, row_h, fill=0, stroke=1)
            p.drawString(left + (i * col_w) + 6, y - 14, r[i])
        y -= row_h
    y -= 14

    # Helper to draw earnings/deductions section rows
    def draw_section(title: str, title_fill, rows: List[Tuple[str, str, str]]):
        nonlocal y
        total_w = right - left
        col1 = total_w * 0.74
        col2 = total_w * 0.06
        col3 = total_w - col1 - col2
        p.setFillColor(title_fill)
        p.rect(left, y - row_h + 4, total_w, row_h, fill=1, stroke=1)
        p.setFillColor(colors.black)
        p.setFont('Helvetica-Bold', 13)
        p.drawString(left + 8, y - 14, title)
        y -= row_h
        p.setFont('Helvetica', 11)
        for label, sign, amt in rows:
            p.rect(left, y - row_h + 4, col1, row_h, fill=0, stroke=1)
            p.rect(left + col1, y - row_h + 4, col2, row_h, fill=0, stroke=1)
            p.rect(left + col1 + col2, y - row_h + 4, col3, row_h, fill=0, stroke=1)
            p.drawString(left + 8, y - 14, label)
            p.drawCentredString(left + col1 + (col2 / 2), y - 14, sign)
            p.drawRightString(left + col1 + col2 + col3 - 8, y - 14, amt)
            y -= row_h

    draw_section(
        'EMPLOYEE EARNINGS',
        colors.HexColor('#dbe3ec'),
        [
            ('Basic Salary (as contract)', '+', money(monthly_salary)),
            ('Monthly gross (contract)', '+', money(monthly_salary)),
            ('Pro-rated salary after attendance', '+', money(pro_rated_salary)),
            ('Expense reimbursement (approved)', '+', money(expense_approved)),
            ('Vehicle / fuel claims (approved)', '+', money(vehicle_approved)),
        ]
    )
    y -= 10
    draw_section(
        'DEDUCTIONS',
        colors.HexColor('#f1d0d0'),
        [
            (f'Unpaid working days ({absent_days} x {money(per_day)} / day)', '-', money(lop_deduction)),
            ('Tax', '-', '-'),
            ('Other', '-', '-'),
        ]
    )
    y -= 10

    # Summary
    p.setFillColor(colors.HexColor('#dbe3ec'))
    p.rect(left, y - row_h + 4, right - left, row_h, fill=1, stroke=1)
    p.setFillColor(colors.black)
    p.setFont('Helvetica-Bold', 13)
    p.drawString(left + 8, y - 14, 'SUMMARY')
    y -= row_h
    p.rect(left, y - 45 + 4, right - left, 45, fill=0, stroke=1)
    p.setFont('Helvetica-Bold', 20)
    p.drawString(left + 10, y - 26, 'Net salary payable')
    p.drawRightString(right - 10, y - 26, money(net_salary))
    y -= 45
    p.rect(left, y - row_h + 4, right - left, row_h, fill=0, stroke=1)
    p.setFont('Helvetica-Bold', 12)
    p.drawString(left + 8, y - 14, f'Net Payable in Words: {amount_in_words(net_salary)}')
    y -= row_h + 18

    p.setFont('Helvetica', 12)
    p.drawString(left + 4, y, 'Authorised Signature: ____________________')
    p.drawRightString(right, y, f'Print Date: {datetime.now().strftime("%d-%b-%Y")}')
    y -= 20
    p.setFont('Helvetica', 10)
    p.drawString(left + 4, y, 'Company Address: [A generic address]')
    p.drawRightString(right, y, f'Worked Days: {present_days}/{working_days}  |  Total Hours: {total_hours:.2f}')
    
    p.showPage()
    p.save()
    
    buffer.seek(0)
    filename = f'payslip_{employee.employee_id}_{month}.pdf'
    return StreamingResponse(
        io.BytesIO(buffer.getvalue()),
        media_type='application/pdf',
        headers={'Content-Disposition': f'attachment; filename=\"{filename}\"'}
    )

# ============= VEHICLE TRACKING ROUTES =============

# Create a new vehicle
@api_router.post('/vehicles', response_model=Vehicle)
def create_vehicle(
    data: VehicleCreate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Create a new vehicle (Admin only)"""
    # Check if registration number already exists
    existing = db.query(VehicleModel).filter(VehicleModel.registration_number == data.registration_number).first()
    if existing:
        raise HTTPException(status_code=400, detail='Vehicle with this registration number already exists')
    
    vehicle = VehicleModel(
        vehicle_name=data.vehicle_name,
        vehicle_type=data.vehicle_type,
        fuel_type=data.fuel_type,
        registration_number=data.registration_number,
        milage=data.milage,
        status=data.status
    )
    db.add(vehicle)
    db.commit()
    db.refresh(vehicle)
    return vehicle

# Get all vehicles
@api_router.get('/vehicles', response_model=List[Vehicle])
def get_vehicles(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get all vehicles"""
    vehicles = db.query(VehicleModel).all()
    return vehicles

# ============= FUEL PRICE SETTINGS =============

@api_router.get('/vehicles/fuel-price')
def get_fuel_price(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get current fuel price per liter"""
    try:
        fuel_price = db.query(SettingsModel).filter(SettingsModel.config_key == 'fuel_price_per_liter').first()
        if fuel_price:
            return {'fuel_price_per_liter': float(fuel_price.value)}
        return {'fuel_price_per_liter': 0}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f'Error fetching fuel price: {str(e)}')


class FuelPriceUpdate(BaseModel):
    fuel_price_per_liter: float


@api_router.put('/vehicles/fuel-price')
def update_fuel_price(
    body: FuelPriceUpdate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Update fuel price per liter (Admin only)"""
    try:
        if current_user.role != 'Admin':
            raise HTTPException(status_code=403, detail='Only Admin can update fuel price')
        
        fuel_price = db.query(SettingsModel).filter(SettingsModel.config_key == 'fuel_price_per_liter').first()
        if fuel_price:
            fuel_price.value = str(body.fuel_price_per_liter)
        else:
            fuel_price = SettingsModel(config_key='fuel_price_per_liter', value=str(body.fuel_price_per_liter))
            db.add(fuel_price)
        
        db.commit()
        return {
            'message': 'Fuel price updated successfully',
            'fuel_price_per_liter': body.fuel_price_per_liter
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f'Error updating fuel price: {str(e)}')

# ============= VEHICLE DETAIL ROUTES =============

# Get single vehicle
@api_router.get('/vehicles/{vehicle_id}', response_model=Vehicle)
def get_vehicle(
    vehicle_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get single vehicle details"""
    vehicle = db.query(VehicleModel).filter(VehicleModel.id == vehicle_id).first()
    if not vehicle:
        raise HTTPException(status_code=404, detail='Vehicle not found')
    return vehicle

# Update vehicle
@api_router.put('/vehicles/{vehicle_id}', response_model=Vehicle)
def update_vehicle(
    vehicle_id: str,
    data: VehicleCreate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Update vehicle details"""
    vehicle = db.query(VehicleModel).filter(VehicleModel.id == vehicle_id).first()
    if not vehicle:
        raise HTTPException(status_code=404, detail='Vehicle not found')
    
    vehicle.vehicle_name = data.vehicle_name
    vehicle.vehicle_type = data.vehicle_type
    vehicle.fuel_type = data.fuel_type
    vehicle.milage = data.milage
    vehicle.status = data.status
    
    db.commit()
    db.refresh(vehicle)
    return vehicle

# Upload vehicle photo
@api_router.post('/vehicles/{vehicle_id}/upload-photo')
def upload_vehicle_photo(
    vehicle_id: str,
    file: UploadFile = File(...),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Upload vehicle photo"""
    vehicle = db.query(VehicleModel).filter(VehicleModel.id == vehicle_id).first()
    if not vehicle:
        raise HTTPException(status_code=404, detail='Vehicle not found')
    
    try:
        file_content = file.file.read()
        logging.info('Received vehicle photo upload: vehicle_id=%s, filename=%s, size=%d', vehicle_id, file.filename, len(file_content) if file_content is not None else 0)
        filename = f"vehicle_{uuid.uuid4()}{Path(file.filename).suffix}"
        photo_path = upload_to_s3(file_content, filename, folder='vehicle_photos')
        
        if not photo_path:
            raise HTTPException(status_code=503, detail='File upload service unavailable')

        logging.info('Vehicle photo upload result: vehicle_id=%s, photo_path=%s', vehicle_id, photo_path)
        
        vehicle.photo_path = photo_path
        db.commit()
        db.refresh(vehicle)
        
        return {'photo_path': photo_path, 'message': 'Vehicle photo uploaded successfully'}
    except Exception as e:
        logging.exception('Error uploading vehicle photo for vehicle_id=%s', vehicle_id)
        # Return 500 so client sees a server error; details are in logs for debugging
        raise HTTPException(status_code=500, detail='Internal server error during file upload')

# ============= VEHICLE USAGE ROUTES =============

# Start vehicle usage
@api_router.post('/vehicle-usage', response_model=VehicleUsage)
def start_vehicle_usage(
    data: VehicleUsageCreate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Employee starts using a vehicle or own vehicle - records start meter reading"""
    # Always bind usage to the authenticated user to avoid ID mismatches that
    # later prevent fetching/completing the same active journey.
    effective_employee_id = current_user.employee_id or current_user.id
    effective_employee_name = current_user.name

    # If using own vehicle, validate own_vehicle fields
    if not data.vehicle_id:
        if not data.own_vehicle_type or not data.own_vehicle_milage:
            raise HTTPException(status_code=400, detail='For own vehicle, vehicle type and mileage are required')
        if data.own_vehicle_milage <= 0 or data.own_vehicle_milage > 100:
            raise HTTPException(status_code=400, detail='Invalid mileage. Must be between 0.1 and 100 km/liter')
    else:
        # For company vehicles, verify vehicle exists
        vehicle = db.query(VehicleModel).filter(VehicleModel.id == data.vehicle_id).first()
        if not vehicle:
            raise HTTPException(status_code=404, detail='Vehicle not found')
    
    # Validate meter reading - should be reasonable (max 1 million km for a vehicle)
    if data.start_meter_reading < 0 or data.start_meter_reading > 1000000:
        raise HTTPException(status_code=400, detail='Invalid meter reading. Must be between 0 and 1,000,000 km')
    
    usage = VehicleUsageModel(
        vehicle_id=data.vehicle_id,
        employee_id=effective_employee_id,
        employee_name=effective_employee_name,
        start_meter_reading=data.start_meter_reading,
        own_vehicle_type=data.own_vehicle_type,
        own_vehicle_milage=data.own_vehicle_milage,
        notes=data.notes
    )
    db.add(usage)
    db.commit()
    db.refresh(usage)
    return usage

# Get all vehicle usage records
@api_router.get('/vehicle-usage', response_model=List[VehicleUsage])
def get_all_vehicle_usage(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get all vehicle usage records - admins see all, others see their own. Excludes already claimed journeys."""
    if current_user.role in ['Admin', 'Manager']:
        usages = db.query(VehicleUsageModel).filter(VehicleUsageModel.is_claimed == 0).order_by(VehicleUsageModel.start_date.desc()).all()
    else:
        effective_employee_id = current_user.employee_id or current_user.id
        usages = db.query(VehicleUsageModel).filter(
            VehicleUsageModel.employee_id == effective_employee_id,
            VehicleUsageModel.is_claimed == 0
        ).order_by(VehicleUsageModel.start_date.desc()).all()
    return usages

# Get last vehicle usage for tracking
@api_router.get('/vehicle-usage/vehicle/{vehicle_id}/last')
def get_last_vehicle_usage(
    vehicle_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get last usage of a vehicle (by any employee) - useful for tracking if vehicle was properly returned"""
    # Get the most recent usage (completed or ongoing)
    last_usage = db.query(VehicleUsageModel).filter(
        VehicleUsageModel.vehicle_id == vehicle_id
    ).order_by(VehicleUsageModel.start_date.desc()).first()
    
    if not last_usage:
        return {'message': 'No previous usage found'}
    
    return {
        'id': last_usage.id,
        'employee_id': last_usage.employee_id,
        'employee_name': last_usage.employee_name,
        'start_meter_reading': last_usage.start_meter_reading,
        'end_meter_reading': last_usage.end_meter_reading,
        'start_date': last_usage.start_date.isoformat() if last_usage.start_date else None,
        'end_date': last_usage.end_date.isoformat() if last_usage.end_date else None,
        'status': last_usage.status,
        'km_driven': last_usage.km_driven,
        'notes': last_usage.notes
    }

# Upload start meter reading photo
@api_router.post('/vehicle-usage/{usage_id}/upload-start-photo')
def upload_start_reading_photo(
    usage_id: str,
    file: UploadFile = File(...),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Upload photo of meter reading at start of journey"""
    usage = db.query(VehicleUsageModel).filter(VehicleUsageModel.id == usage_id).first()
    if not usage:
        raise HTTPException(status_code=404, detail='Vehicle usage record not found')
    
    try:
        file_content = file.file.read()
        filename = f"meter_start_{uuid.uuid4()}{Path(file.filename).suffix}"
        photo_path = upload_to_s3(file_content, filename, folder='meter_readings')
        
        if not photo_path:
            raise HTTPException(status_code=503, detail='File upload service unavailable')
        
        usage.start_reading_photo_path = photo_path
        db.commit()
        db.refresh(usage)
        
        return {'photo_path': photo_path, 'message': 'Start reading photo uploaded'}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

# Complete vehicle usage
@api_router.put('/vehicle-usage/{usage_id}/complete', response_model=VehicleUsage)
def complete_vehicle_usage(
    usage_id: str,
    data: VehicleUsageUpdate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Employee completes vehicle usage - records end meter reading"""
    usage = db.query(VehicleUsageModel).filter(VehicleUsageModel.id == usage_id).first()
    if not usage:
        raise HTTPException(status_code=404, detail='Vehicle usage record not found')
    
    # Determine vehicle mileage (own vehicle or company vehicle)
    vehicle = None
    if usage.own_vehicle_milage:
        milage = usage.own_vehicle_milage
    else:
        vehicle = db.query(VehicleModel).filter(VehicleModel.id == usage.vehicle_id).first()
        if not vehicle:
            raise HTTPException(status_code=404, detail='Vehicle not found')
        milage = vehicle.milage
    
    # Validate meter reading
    if data.end_meter_reading < 0 or data.end_meter_reading > 1000000:
        raise HTTPException(status_code=400, detail='Invalid meter reading. Must be between 0 and 1,000,000 km')
    
    if data.end_meter_reading < usage.start_meter_reading:
        raise HTTPException(status_code=400, detail='End meter reading must be greater than or equal to start meter reading')
    
    # Calculate KM driven and fuel consumed
    km_driven = data.end_meter_reading - usage.start_meter_reading
    fuel_consumed = km_driven / milage
    
    usage.end_meter_reading = data.end_meter_reading
    usage.km_driven = km_driven
    usage.fuel_consumed = fuel_consumed
    usage.status = 'Completed'
    usage.end_date = datetime.now(timezone.utc)
    if data.notes:
        usage.notes = data.notes
    
    # Update vehicle's current meter reading only for company vehicles
    if vehicle:
        vehicle.current_meter_reading = data.end_meter_reading
    
    db.commit()
    db.refresh(usage)
    return usage

# Complete vehicle usage (PATCH alternative endpoint for frontend)
@api_router.patch('/vehicle-usage/{usage_id}', response_model=VehicleUsage)
def complete_vehicle_usage_patch(
    usage_id: str,
    data: VehicleUsageUpdate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Employee completes vehicle usage - records end meter reading (PATCH alternative)"""
    usage = db.query(VehicleUsageModel).filter(VehicleUsageModel.id == usage_id).first()
    if not usage:
        raise HTTPException(status_code=404, detail='Vehicle usage record not found')
    
    # Determine vehicle mileage (own vehicle or company vehicle)
    vehicle = None
    if usage.own_vehicle_milage:
        milage = usage.own_vehicle_milage
    else:
        vehicle = db.query(VehicleModel).filter(VehicleModel.id == usage.vehicle_id).first()
        if not vehicle:
            raise HTTPException(status_code=404, detail='Vehicle not found')
        milage = vehicle.milage
    
    # Validate meter reading
    if data.end_meter_reading < 0 or data.end_meter_reading > 1000000:
        raise HTTPException(status_code=400, detail='Invalid meter reading. Must be between 0 and 1,000,000 km')
    
    if data.end_meter_reading < usage.start_meter_reading:
        raise HTTPException(status_code=400, detail='End meter reading must be greater than or equal to start meter reading')
    
    # Calculate KM driven and fuel consumed
    km_driven = data.end_meter_reading - usage.start_meter_reading
    fuel_consumed = km_driven / milage
    
    usage.end_meter_reading = data.end_meter_reading
    usage.km_driven = km_driven
    usage.fuel_consumed = fuel_consumed
    usage.status = 'Completed'
    usage.end_date = datetime.now(timezone.utc)
    if data.notes:
        usage.notes = data.notes
    
    # Update vehicle's current meter reading only for company vehicles
    if vehicle:
        vehicle.current_meter_reading = data.end_meter_reading
    
    db.commit()
    db.refresh(usage)
    return usage

# Upload end meter reading photo
@api_router.post('/vehicle-usage/{usage_id}/upload-end-photo')
def upload_end_reading_photo(
    usage_id: str,
    file: UploadFile = File(...),
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Upload photo of meter reading at end of journey"""
    usage = db.query(VehicleUsageModel).filter(VehicleUsageModel.id == usage_id).first()
    if not usage:
        raise HTTPException(status_code=404, detail='Vehicle usage record not found')
    
    try:
        file_content = file.file.read()
        filename = f"meter_end_{uuid.uuid4()}{Path(file.filename).suffix}"
        photo_path = upload_to_s3(file_content, filename, folder='meter_readings')
        
        if not photo_path:
            raise HTTPException(status_code=503, detail='File upload service unavailable')
        
        usage.end_reading_photo_path = photo_path
        db.commit()
        db.refresh(usage)
        
        return {'photo_path': photo_path, 'message': 'End reading photo uploaded'}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

# Get vehicle usage by ID
@api_router.get('/vehicle-usage/{usage_id}', response_model=VehicleUsage)
def get_vehicle_usage(
    usage_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get vehicle usage details"""
    usage = db.query(VehicleUsageModel).filter(VehicleUsageModel.id == usage_id).first()
    if not usage:
        raise HTTPException(status_code=404, detail='Vehicle usage record not found')
    return usage

# Get all vehicle usage records for employee
@api_router.get('/vehicle-usage/employee/{employee_id}')
def get_employee_vehicle_usage(
    employee_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get all vehicle usage records for an employee"""
    usages = db.query(VehicleUsageModel).filter(VehicleUsageModel.employee_id == employee_id).all()
    return usages

# ============= FUEL EXPENSE CLAIM ROUTES =============

# Create fuel expense claim
@api_router.post('/fuel-expense-claims', response_model=FuelExpenseClaim)
def create_fuel_expense_claim(
    data: FuelExpenseClaimCreate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Create a fuel expense claim from vehicle usage"""
    # Get the vehicle usage record
    usage = db.query(VehicleUsageModel).filter(VehicleUsageModel.id == data.vehicle_usage_id).first()
    if not usage:
        raise HTTPException(status_code=404, detail='Vehicle usage record not found')
    
    if usage.is_claimed:
        raise HTTPException(status_code=400, detail='This journey has already been claimed')
    
    if usage.status != 'Completed':
        raise HTTPException(status_code=400, detail='Vehicle usage must be completed before claiming')
    
    # Get vehicle details (company or own vehicle)
    if usage.own_vehicle_type:
        # Own vehicle case
        vehicle_name = f"Own Vehicle - {usage.own_vehicle_type} ({usage.employee_name})"
    else:
        # Company vehicle case
        vehicle = db.query(VehicleModel).filter(VehicleModel.id == usage.vehicle_id).first()
        if not vehicle:
            raise HTTPException(status_code=404, detail='Vehicle not found')
        vehicle_name = vehicle.vehicle_name
    
    # Validate claim amount against fuel consumed
    actual_fuel_cost = usage.fuel_consumed * data.price_per_liter
    max_claimable = actual_fuel_cost * 1.05  # Allow 5% tolerance
    
    is_valid = 1
    validation_message = None
    
    if data.claimed_amount > max_claimable:
        is_valid = 0
        validation_message = f'Claimed amount (₹{data.claimed_amount}) exceeds calculated fuel cost (₹{actual_fuel_cost:.2f}). Max claimable: ₹{max_claimable:.2f}'
    
    claim = FuelExpenseClaimModel(
        vehicle_usage_id=data.vehicle_usage_id,
        employee_id=usage.employee_id,
        employee_name=usage.employee_name,
        vehicle_id=usage.vehicle_id,
        vehicle_name=vehicle_name,
        km_driven=usage.km_driven,
        fuel_consumed=usage.fuel_consumed,
        claimed_amount=data.claimed_amount,
        price_per_liter=data.price_per_liter,
        is_valid=is_valid,
        validation_message=validation_message
    )
    db.add(claim)
    
    # Mark the usage record as claimed
    usage.is_claimed = 1
    
    db.commit()
    db.refresh(claim)
    return claim

# Get fuel expense claims for employee
@api_router.get('/fuel-expense-claims/employee/{employee_id}')
def get_employee_fuel_claims(
    employee_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get all fuel expense claims for an employee"""
    claims = db.query(FuelExpenseClaimModel).filter(FuelExpenseClaimModel.employee_id == employee_id).all()
    return claims

# Get all fuel expense claims (for approval)
@api_router.get('/fuel-expense-claims')
def get_fuel_claims(
    status: Optional[str] = None,
    month: Optional[int] = None,
    year: Optional[int] = None,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get fuel expense claims - admins see all, others see their own (filter by status if provided)"""
    # Get fuel price for calculations
    fuel_price_row = db.query(SettingsModel).filter(SettingsModel.config_key == 'fuel_price_per_liter').first()
    fuel_price_per_liter = float(fuel_price_row.value) if fuel_price_row else 0
    
    query = db.query(FuelExpenseClaimModel)
    
    # Filter by employee for users without org-wide claim visibility
    if current_user.role not in ['Admin', 'Manager', 'HR', 'Accountant']:
        query = query.filter(FuelExpenseClaimModel.employee_id == current_user.employee_id)
    
    if status:
        query = query.filter(FuelExpenseClaimModel.claim_status == status)
    else:
        # If no status specified, include both Approved and Partially-Approved
        query = query.filter(FuelExpenseClaimModel.claim_status.in_(['Approved', 'Partially-Approved']))
    
    # Filter by month and year if provided
    if month and year:
        start_date = datetime(year, month, 1, 0, 0, 0)
        if month == 12:
            end_date = datetime(year + 1, 1, 1, 0, 0, 0)
        else:
            end_date = datetime(year, month + 1, 1, 0, 0, 0)
        query = query.filter(FuelExpenseClaimModel.created_at >= start_date)
        query = query.filter(FuelExpenseClaimModel.created_at < end_date)
    
    claims = query.order_by(FuelExpenseClaimModel.created_at.desc()).all()
    
    # Format with calculated fuel cost and over/under claimed indicator
    result = []
    for claim in claims:
        calculated_cost = (claim.fuel_consumed or 0) * fuel_price_per_liter
        difference = (claim.claimed_amount or 0) - calculated_cost
        claim_type = 'Over-Claimed' if difference > 0 else ('Under-Claimed' if difference < 0 else 'Exact')
        
        result.append({
            'id': claim.id,
            'employee_id': claim.employee_id,
            'employee_name': claim.employee_name,
            'vehicle_name': claim.vehicle_name,
            'vehicle_id': claim.vehicle_id,
            'km_driven': claim.km_driven,
            'fuel_consumed': claim.fuel_consumed,
            'claimed_amount': claim.claimed_amount,
            'price_per_liter': claim.price_per_liter,
            'calculated_fuel_cost': round(calculated_cost, 2),
            'difference': round(difference, 2),
            'claim_type': claim_type,
            'claim_status': claim.claim_status,
            'approved_amount': claim.approved_amount if claim.approved_amount is not None else (claim.claimed_amount if claim.claim_status in ['Approved', 'Partially-Approved'] else 0),
            'is_valid': claim.is_valid,
            'approver_name': claim.approver_name,
            'approval_notes': claim.approval_notes,
            'created_at': claim.created_at.isoformat() if claim.created_at else None,
            'approved_at': claim.approved_at.isoformat() if claim.approved_at else None
        })
    
    return result

# Get single fuel claim
@api_router.get('/fuel-expense-claims/{claim_id}', response_model=FuelExpenseClaim)
def get_fuel_claim(
    claim_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get single fuel claim details"""
    claim = db.query(FuelExpenseClaimModel).filter(FuelExpenseClaimModel.id == claim_id).first()
    if not claim:
        raise HTTPException(status_code=404, detail='Fuel claim not found')
    return claim

# Get all claims for approval grid (Admin & Accountant only)
@api_router.get('/fuel-expense-claims-approval')
def get_all_claims_for_approval(
    status: str = None,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get all claims with calculated fuel cost for approval dashboard"""
    if current_user.role not in ['Admin', 'Accountant']:
        raise HTTPException(status_code=403, detail='Only Admin and Accountant can view approval dashboard')
    
    # Get fuel price for calculations
    fuel_price_row = db.query(SettingsModel).filter(SettingsModel.config_key == 'fuel_price_per_liter').first()
    fuel_price_per_liter = float(fuel_price_row.value) if fuel_price_row else 0
    
    query = db.query(FuelExpenseClaimModel)
    
    # Filter by status if provided
    if status and status != 'All':
        query = query.filter(FuelExpenseClaimModel.claim_status == status)
    
    claims = query.all()
    
    # Sort by date (newest first)
    claims = sorted(claims, key=lambda x: x.created_at, reverse=True) if claims else []
    
    # Format with calculated fuel cost
    result = []
    for claim in claims:
        calculated_cost = (claim.fuel_consumed or 0) * fuel_price_per_liter
        difference = (claim.claimed_amount or 0) - calculated_cost
        
        result.append({
            'id': claim.id,
            'employee_id': claim.employee_id,
            'employee_name': claim.employee_name,
            'vehicle_name': claim.vehicle_name,
            'vehicle_id': claim.vehicle_id,
            'km_driven': claim.km_driven,
            'fuel_consumed': claim.fuel_consumed,
            'claimed_amount': claim.claimed_amount,
            'price_per_liter': claim.price_per_liter,
            'calculated_fuel_cost': round(calculated_cost, 2),
            'difference': round(difference, 2),
            'claim_status': claim.claim_status,
            'approved_amount': claim.approved_amount,
            'is_valid': claim.is_valid,
            'approver_name': claim.approver_name,
            'approval_notes': claim.approval_notes,
            'created_at': claim.created_at.isoformat() if claim.created_at else None,
            'approved_at': claim.approved_at.isoformat() if claim.approved_at else None
        })
    
    return result

# Approve/Reject fuel expense claim
@api_router.post('/fuel-expense-claims/{claim_id}/decide')
def decide_fuel_claim(
    claim_id: str,
    data: FuelExpenseClaimAction,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Approve, Reject, or Partially-Approve a fuel expense claim - Admin & Accountant only"""
    # Only Admin and Accountant can approve claims
    if current_user.role not in ['Admin', 'Accountant']:
        raise HTTPException(status_code=403, detail='Only Admin and Accountant can approve claims')
    
    claim = db.query(FuelExpenseClaimModel).filter(FuelExpenseClaimModel.id == claim_id).first()
    if not claim:
        raise HTTPException(status_code=404, detail='Fuel claim not found')
    
    if data.claim_status == 'Partially-Approved' and data.approved_amount is None:
        raise HTTPException(status_code=400, detail='approved_amount required for partial approval')
    
    claim.claim_status = data.claim_status
    claim.approver_id = data.approver_id
    claim.approver_name = data.approver_name
    claim.approval_notes = data.approval_notes
    claim.approved_at = datetime.now(timezone.utc)
    
    if data.claim_status == 'Approved':
        claim.approved_amount = claim.claimed_amount
    elif data.claim_status == 'Partially-Approved':
        claim.approved_amount = data.approved_amount
    
    db.commit()
    db.refresh(claim)
    return claim

# ============= VEHICLE SUMMARY & ANALYTICS ENDPOINTS =============

# Get vehicle tracking dashboard summary (for admin)
@api_router.get('/vehicles/dashboard/summary')
def get_vehicle_dashboard_summary(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get vehicle tracking summary for admin dashboard"""
    # Only Admin and Manager can access dashboard
    if current_user.role not in ['Admin', 'Manager']:
        raise HTTPException(status_code=403, detail='Only Admin and Manager can access vehicle dashboard')
    
    # Total metrics
    total_vehicles = db.query(VehicleModel).count()
    active_vehicles = db.query(VehicleModel).filter(VehicleModel.status == 'Active').count()
    total_usages = db.query(VehicleUsageModel).count()
    completed_usages = db.query(VehicleUsageModel).filter(VehicleUsageModel.status == 'Completed').count()
    
    # Fuel expenses
    all_claims = db.query(FuelExpenseClaimModel).all()
    total_claims = len(all_claims)
    approved_claims = [c for c in all_claims if c.claim_status == 'Approved']
    total_approved_amount = sum(c.approved_amount or c.claimed_amount for c in approved_claims)
    pending_claims = [c for c in all_claims if c.claim_status == 'Pending']
    total_pending_amount = sum(c.claimed_amount for c in pending_claims)
    invalid_claims = [c for c in all_claims if not c.is_valid]
    
    # Total distance and fuel
    total_km = sum(u.km_driven or 0 for u in db.query(VehicleUsageModel).all())
    total_fuel = sum(u.fuel_consumed or 0 for u in db.query(VehicleUsageModel).all())
    
    # Get fuel price
    fuel_price_row = db.query(SettingsModel).filter(SettingsModel.config_key == 'fuel_price_per_liter').first()
    fuel_price_per_liter = float(fuel_price_row.value) if fuel_price_row else 0
    
    return {
        'total_vehicles': total_vehicles,
        'active_vehicles': active_vehicles,
        'total_journeys': total_usages,
        'completed_journeys': completed_usages,
        'total_km_driven': round(total_km, 2),
        'total_fuel_used': round(total_fuel, 2),
        'total_claims': total_claims,
        'approved_claims': len(approved_claims),
        'pending_claims': len(pending_claims),
        'invalid_claims': len(invalid_claims),
        'total_approved_amount': round(total_approved_amount, 2),
        'total_pending_amount': round(total_pending_amount, 2),
        'fuel_price_per_liter': fuel_price_per_liter,
        'calculated_fuel_cost': round(total_fuel * fuel_price_per_liter, 2)
    }

# Get employee-wise vehicle usage summary
@api_router.get('/vehicles/dashboard/employee-summary')
def get_employee_vehicle_summary(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get vehicle usage and expenses by employee"""
    # Only Admin and Manager can access dashboard
    if current_user.role not in ['Admin', 'Manager']:
        raise HTTPException(status_code=403, detail='Only Admin and Manager can access vehicle dashboard')
    
    usages = db.query(VehicleUsageModel).all()
    claims = db.query(FuelExpenseClaimModel).all()
    
    # Get fuel price
    fuel_price_row = db.query(SettingsModel).filter(SettingsModel.config_key == 'fuel_price_per_liter').first()
    fuel_price_per_liter = float(fuel_price_row.value) if fuel_price_row else 0
    
    # Group by employee - initialize with usages
    employee_data = {}
    for usage in usages:
        if usage.employee_id not in employee_data:
            employee_data[usage.employee_id] = {
                'employee_name': usage.employee_name,
                'total_journeys': 0,
                'total_km': 0,
                'total_fuel': 0,
                'vehicles_used': set(),
                'total_claimed': 0,
                'total_approved': 0,
                'pending_amount': 0,
                'invalid_claims': 0
            }
        
        employee_data[usage.employee_id]['total_journeys'] += 1
        employee_data[usage.employee_id]['total_km'] += usage.km_driven or 0
        employee_data[usage.employee_id]['total_fuel'] += usage.fuel_consumed or 0
        employee_data[usage.employee_id]['vehicles_used'].add(usage.vehicle_id)
    
    # Add claim information and ensure all employees with claims are included
    for claim in claims:
        if claim.employee_id not in employee_data:
            employee_data[claim.employee_id] = {
                'employee_name': claim.employee_name,
                'total_journeys': 0,
                'total_km': 0,
                'total_fuel': 0,
                'vehicles_used': set(),
                'total_claimed': 0,
                'total_approved': 0,
                'pending_amount': 0,
                'invalid_claims': 0
            }
        
        employee_data[claim.employee_id]['total_claimed'] += claim.claimed_amount
        if claim.claim_status == 'Approved':
            employee_data[claim.employee_id]['total_approved'] += claim.approved_amount or claim.claimed_amount
        elif claim.claim_status == 'Pending':
            employee_data[claim.employee_id]['pending_amount'] += claim.claimed_amount
        if not claim.is_valid:
            employee_data[claim.employee_id]['invalid_claims'] += 1
    
    # Convert to list and format
    result = []
    for emp_id, data in employee_data.items():
        total_fuel = data['total_fuel']
        calculated_fuel_cost = total_fuel * fuel_price_per_liter
        result.append({
            'employee_id': emp_id,
            'employee_name': data['employee_name'],
            'total_journeys': data['total_journeys'],
            'total_km': round(data['total_km'], 2),
            'total_fuel': round(data['total_fuel'], 2),
            'vehicles_used_count': len(data['vehicles_used']),
            'total_claimed_amount': round(data['total_claimed'], 2),
            'total_approved_amount': round(data['total_approved'], 2),
            'pending_amount': round(data['pending_amount'], 2),
            'invalid_claims_count': data['invalid_claims'],
            'calculated_fuel_cost': round(calculated_fuel_cost, 2),
            'fuel_price_per_liter': fuel_price_per_liter
        })
    
    return sorted(result, key=lambda x: x['total_km'], reverse=True)

# Get vehicle-wise usage summary
@api_router.get('/vehicles/dashboard/vehicle-summary')
def get_vehicle_usage_summary(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get vehicle usage statistics"""
    # Only Admin and Manager can access dashboard
    if current_user.role not in ['Admin', 'Manager']:
        raise HTTPException(status_code=403, detail='Only Admin and Manager can access vehicle dashboard')
    
    vehicles = db.query(VehicleModel).all()
    usages = db.query(VehicleUsageModel).all()
    
    # Get fuel price
    fuel_price_row = db.query(SettingsModel).filter(SettingsModel.config_key == 'fuel_price_per_liter').first()
    fuel_price_per_liter = float(fuel_price_row.value) if fuel_price_row else 0
    
    vehicle_data = {}
    for vehicle in vehicles:
        vehicle_data[vehicle.id] = {
            'vehicle_name': vehicle.vehicle_name,
            'vehicle_type': vehicle.vehicle_type,
            'fuel_type': vehicle.fuel_type,
            'registration_number': vehicle.registration_number,
            'milage': vehicle.milage,
            'total_journeys': 0,
            'total_km': 0,
            'total_fuel_used': 0,
            'employees_used': set(),
            'current_meter_reading': vehicle.current_meter_reading or 0,
            'status': vehicle.status
        }
    
    for usage in usages:
        if usage.vehicle_id in vehicle_data:
            vehicle_data[usage.vehicle_id]['total_journeys'] += 1
            vehicle_data[usage.vehicle_id]['total_km'] += usage.km_driven or 0
            vehicle_data[usage.vehicle_id]['total_fuel_used'] += usage.fuel_consumed or 0
            vehicle_data[usage.vehicle_id]['employees_used'].add(usage.employee_id)
    
    result = []
    for v_id, data in vehicle_data.items():
        total_fuel = data['total_fuel_used']
        calculated_fuel_cost = total_fuel * fuel_price_per_liter
        result.append({
            'vehicle_id': v_id,
            'vehicle_name': data['vehicle_name'],
            'vehicle_type': data['vehicle_type'],
            'fuel_type': data['fuel_type'],
            'registration_number': data['registration_number'],
            'milage': data['milage'],
            'total_journeys': data['total_journeys'],
            'total_km': round(data['total_km'], 2),
            'total_fuel_used': round(data['total_fuel_used'], 2),
            'calculated_fuel_cost': round(calculated_fuel_cost, 2),
            'fuel_price_per_liter': fuel_price_per_liter,
            'employees_used_count': len(data['employees_used']),
            'current_meter_reading': round(data['current_meter_reading'], 1),
            'status': data['status']
        })
    
    return sorted(result, key=lambda x: x['total_journeys'], reverse=True)

# Get claim status overview
@api_router.get('/vehicles/dashboard/claim-status')
def get_claim_status_overview(
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get claims grouped by status"""
    # Only Admin and Manager can access dashboard
    if current_user.role not in ['Admin', 'Manager']:
        raise HTTPException(status_code=403, detail='Only Admin and Manager can access vehicle dashboard')
    
    claims = db.query(FuelExpenseClaimModel).all()
    
    status_summary = {
        'Pending': {'count': 0, 'total_amount': 0},
        'Approved': {'count': 0, 'total_amount': 0},
        'Rejected': {'count': 0, 'total_amount': 0},
        'Partially-Approved': {'count': 0, 'total_amount': 0}
    }
    
    for claim in claims:
        status = claim.claim_status
        if status in status_summary:
            status_summary[status]['count'] += 1
            status_summary[status]['total_amount'] += claim.approved_amount or claim.claimed_amount
    
    return status_summary

# ============= DASHBOARD ROUTES =============

@api_router.get('/dashboard/stats', response_model=DashboardStats)
def get_dashboard_stats(current_user: UserModel = Depends(get_current_user), db: Session = Depends(get_db)):
    today = attendance_local_date_str()
    
    total_employees = db.query(EmployeeModel).filter(EmployeeModel.status == 'Active').count()
    present_today = db.query(AttendanceModel).filter(
        AttendanceModel.date == today,
        AttendanceModel.status != 'Absent',
    ).count()
    pending_leaves = db.query(LeaveModel).filter(LeaveModel.status == 'Pending').count()
    
    employees = db.query(EmployeeModel).all()
    departments = set(emp.department for emp in employees)
    
    return DashboardStats(
        total_employees=total_employees,
        present_today=present_today,
        absent_today=max(0, total_employees - present_today),
        pending_leaves=pending_leaves,
        total_departments=len(departments)
    )

# ============= MIDDLEWARE & CONFIG =============

from operations import mount_operation_routes  # noqa: E402
mount_operation_routes(api_router)
from inventory import (  # noqa: E402
    backfill_opening_balances,
    ensure_inventory_schema,
    mount_inventory_routes,
    setup as setup_inventory,
)
setup_inventory(Base, StockItemModel)
mount_inventory_routes(api_router)
import service_maintenance  # noqa: E402
from service_routes import mount_service_routes  # noqa: E402
service_maintenance.setup(Base)  # svc_* tables are created by create_all below


def create_task_for_service_assignment(db: Session, svc, actor) -> Optional[TaskModel]:
    """Give the assigned technician a task for the ticket and tell them on Telegram.

    The task keeps the ticket id, so the task screen can open that ticket. One open task
    per ticket and technician: assigning the same person again only moves the due date.
    """
    employee_id = (svc.assigned_employee_id or '').strip()
    if not employee_id:
        return None
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)

    def _valid_date(value):
        try:
            return value if value and datetime.strptime(value, '%Y-%m-%d') >= today else None
        except (TypeError, ValueError):
            return None

    due_date = _valid_date(svc.planned_date) or _valid_date(svc.expected_visit_date) or today.strftime('%Y-%m-%d')

    open_task = db.query(TaskModel).filter(
        TaskModel.service_request_id == svc.id,
        TaskModel.assigned_to_employee_id == employee_id,
        TaskModel.status != 'Completed',
    ).first()
    if open_task:
        if open_task.due_date != due_date:
            open_task.due_date = due_date
            db.commit()
        return open_task

    employee = db.query(EmployeeModel).filter(EmployeeModel.employee_id == employee_id).first()
    max_task_num = db.query(func.max(cast(func.substr(TaskModel.task_id, 5), Integer))).scalar()
    task_id = f'TASK{str((max_task_num or 0) + 1).zfill(5)}'

    details = [
        f'Service request {svc.service_code} ({svc.service_type or "type not set"})',
        f'Customer: {svc.customer_name or "-"}' + (f', {svc.contact_person}' if svc.contact_person else ''),
    ]
    if svc.mobile:
        details.append(f'Phone: {svc.mobile}')
    site = ', '.join(part for part in (svc.site_address, svc.city) if part)
    if site:
        details.append(f'Site: {site}')
    if svc.product_name:
        details.append(f'Product: {svc.product_name}' + (f' {svc.product_model}' if svc.product_model else ''))
    if svc.problem_description:
        details.append(f'Problem: {svc.problem_description}')
    title = f'Service {svc.service_code}: {svc.customer_name or svc.service_type or "service request"}'

    task = TaskModel(
        task_id=task_id,
        title=title[:255],
        description='\n'.join(details)[:1000],
        assigned_to_employee_id=employee_id,
        assigned_to_name=(employee.name if employee else None) or svc.assigned_name or employee_id,
        created_by_employee_id=getattr(actor, 'employee_id', None),
        created_by_name=getattr(actor, 'name', None),
        due_date=due_date,
        status='Pending',
        service_request_id=svc.id,
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    _notify_task_assigned_telegram(db, task, getattr(actor, 'name', None) or 'Service coordinator')
    return task


service_maintenance.ASSIGNMENT_HOOKS.append(create_task_for_service_assignment)
mount_service_routes(api_router)
try:
    Base.metadata.create_all(bind=engine)
    ensure_inventory_schema(engine)
    backfill_opening_balances(SessionLocal)
except Exception as e:
    print(f'Inventory setup skipped: {e}')

@app.middleware('http')
async def serve_customers_without_api_prefix(request: Request, call_next):
    """`/customers` on the API host is the same resource as `/api/customers`.

    Calls that omit the `/api` prefix otherwise miss every route and return
    FastAPI's bare 404 `{"detail":"Not Found"}`.
    """
    path = request.scope.get('path') or ''
    if path == '/customers' or path.startswith('/customers/'):
        rewritten = '/api' + path
        request.scope['path'] = rewritten
        if request.scope.get('raw_path') is not None:
            request.scope['raw_path'] = rewritten.encode('utf-8')
    return await call_next(request)


app.include_router(api_router)

# Mount static files for uploads
if UPLOAD_DIR.exists():
    app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

_cgw_digest_scheduler = None


def _attendance_scheduler_tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(ATTENDANCE_TZ_NAME)
    except Exception:
        return timezone(timedelta(hours=5, minutes=30))


def _start_cgw_renewal_digest_scheduler():
    """Fire CGW digest at 09:00 and site-visit Telegram reminders at 06-09 hourly."""
    global _cgw_digest_scheduler
    if _cgw_digest_scheduler is not None:
        return
    try:
        from apscheduler.schedulers.background import BackgroundScheduler
        from apscheduler.triggers.cron import CronTrigger
    except ImportError:
        logger.warning('APScheduler is not installed; CGW / site-visit schedulers are disabled')
        return
    sched_tz = _attendance_scheduler_tz()
    _cgw_digest_scheduler = BackgroundScheduler(timezone=sched_tz)
    _cgw_digest_scheduler.add_job(
        run_cgw_renewal_digest_job,
        CronTrigger(hour=9, minute=0, timezone=sched_tz),
        id='cgw_renewal_digest_daily',
        replace_existing=True,
    )
    _cgw_digest_scheduler.add_job(
        run_expired_noc_telegram_digest_job,
        CronTrigger(hour=9, minute=0, timezone=sched_tz),
        id='cgw_expired_noc_telegram_daily',
        replace_existing=True,
    )
    _cgw_digest_scheduler.add_job(
        run_site_visit_telegram_reminders_job,
        CronTrigger(hour='6-9', minute=0, timezone=sched_tz),
        id='site_visit_telegram_reminders',
        replace_existing=True,
    )
    _cgw_digest_scheduler.start()
    logger.info('CGW past-due renewal digest scheduled daily at 09:00 (%s)', ATTENDANCE_TZ_NAME)
    logger.info('Expired NOC Telegram digest scheduled daily at 09:00 (%s)', ATTENDANCE_TZ_NAME)
    logger.info(
        'Site visit Telegram reminders scheduled at 06:00 + hourly reminders 07/08/09 (%s)',
        ATTENDANCE_TZ_NAME,
    )


@app.on_event('startup')
def _cgw_digest_scheduler_startup():
    _start_cgw_renewal_digest_scheduler()
    _start_telegram_poller()


@app.on_event('shutdown')
def _cgw_digest_scheduler_shutdown():
    global _cgw_digest_scheduler
    _stop_telegram_poller()
    if _cgw_digest_scheduler is not None:
        _cgw_digest_scheduler.shutdown(wait=False)
        _cgw_digest_scheduler = None
