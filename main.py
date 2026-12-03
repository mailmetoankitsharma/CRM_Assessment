import os
import csv
import io
from datetime import datetime, timedelta, date, timezone
import hmac
import hashlib
import json
import re
import bcrypt
import jwt
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, ValidationError
from fastapi import FastAPI, Depends, HTTPException, Query, Request, Header, Body, Response
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from sqlalchemy import (
    create_engine, Column, Integer, String, Float,
    Boolean, DateTime, ForeignKey, Text,
)
from sqlalchemy import func, or_
from sqlalchemy.orm import declarative_base, sessionmaker, Session


def load_env_file(path: str | None = None) -> None:
    """Apply KEY=VALUE lines from a local .env (no extra package needed).
    Real environment variables always win over the file, so conftest.py and a
    hosting platform's own settings can never be overridden by a stray .env."""
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    try:
        raw = open(path, encoding="utf-8").read()
    except FileNotFoundError:
        return
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


load_env_file()


def require_env(name: str, hint: str) -> str:
    """Both secrets must come from the environment. A silent default would let a
    deployment run on the published demo key, so startup fails loudly instead."""
    value = os.getenv(name, "").strip()
    if not value:
        raise SystemExit(
            f"\nStartup failed: {name} is not set. {hint}\n"
            f"  1. copy crm/.env.example to crm/.env  (copy .env.example .env)\n"
            f"  2. put a value for {name} in it, or set it in the environment\n"
            f"  3. start the server again\n"
        )
    return value


SECRET_KEY = require_env("CRM_JWT_SECRET", "It signs every login and password-reset token.")
API_KEY = require_env("CRM_API_KEY", "Websites and ad platforms must send it as X-API-Key.")

# --- Database connection (a single file called crm.db) ---
engine = create_engine(
    os.getenv("DATABASE_URL", "sqlite:///crm.db"),
    connect_args={"check_same_thread": False},
)
Base = declarative_base()

SessionLocal = sessionmaker(bind=engine)

ALGORITHM = "HS256"
TOKEN_HOURS = 8


# --- Table 1: users (Admin and RMs) ---
class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    email = Column(String, unique=True, nullable=False)    # used to log in
    password_hash = Column(String, nullable=False)         # never the real password
    role = Column(String, nullable=False)                  # "admin" or "rm"
    auto_assign = Column(Boolean, default=True)            # Admin on/off for round-robin


# --- Table 2: leads ---
class Lead(Base):
    __tablename__ = "leads"
    id = Column(Integer, primary_key=True)
    lead_code = Column(String, unique=True, nullable=False)   # unique Lead ID, e.g. LD-0001
    name = Column(String, nullable=False)
    mobile = Column(String, nullable=False, index=True)       # duplicate check
    email = Column(String, index=True)                        # duplicate check
    source = Column(String)                                   # Meta Ads, Google Ads, Website...
    campaign = Column(String)
    status = Column(String, default="New Lead")
    owner_id = Column(Integer, ForeignKey("users.id"))        # the assigned RM
    deal_value = Column(Float)
    lost_reason = Column(String)
    next_followup = Column(DateTime)
    contacted_at = Column(DateTime)                           # for "how fast RMs contact leads"
    converted_at = Column(DateTime)                           # for Test 5
    created_at = Column(DateTime, default=datetime.utcnow)


class ApiLog(Base):
    __tablename__ = "api_logs"
    id = Column(Integer, primary_key=True)
    endpoint = Column(String)
    method = Column(String)
    status_code = Column(Integer)
    ip = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)


class FailedIntegration(Base):
    __tablename__ = "failed_integrations"
    id = Column(Integer, primary_key=True)
    channel = Column(String)            # website / meta / google
    payload = Column(Text)              # what was sent
    error = Column(Text)                # why it failed
    created_at = Column(DateTime, default=datetime.utcnow)


class Activity(Base):
    __tablename__ = "activities"
    id = Column(Integer, primary_key=True)
    lead_id = Column(Integer, ForeignKey("leads.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    type = Column(String, nullable=False)          # note / call / meeting
    text = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id = Column(Integer, primary_key=True)
    lead_id = Column(Integer, index=True)               # no foreign key, so history survives a delete
    lead_code = Column(String, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))   # None = lead API / system
    action = Column(String, nullable=False)             # created / updated / assigned / deleted
    field = Column(String)
    old_value = Column(Text)
    new_value = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)


class Notification(Base):
    __tablename__ = "notifications"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)   # the recipient
    lead_id = Column(Integer)                  # no foreign key, so deleting a lead never breaks this
    message = Column(String, nullable=False)
    is_read = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


AUDIT_FIELDS = ["name", "mobile", "email", "source", "campaign", "status", "owner_id",
                "deal_value", "lost_reason", "next_followup", "contacted_at", "converted_at"]

# Create and delete describe the whole lead, so they also carry its identity and arrival time.
LIFECYCLE_FIELDS = ["lead_code"] + AUDIT_FIELDS + ["created_at"]


def _audit_str(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def snapshot(lead: Lead, fields=None) -> dict:
    return {f: _audit_str(getattr(lead, f)) for f in (fields or AUDIT_FIELDS)}


def log_lifecycle(db: Session, lead: Lead, user_id, action: str):
    """One row per field for the two events that have no 'before' to compare against:
    created = NULL -> initial value, deleted = value -> NULL. Fields that were empty are
    skipped, because an empty field says nothing about what the lead contained."""
    values = snapshot(lead, LIFECYCLE_FIELDS)
    for f in LIFECYCLE_FIELDS:
        if values[f] is None:
            continue
        is_create = action == "created"
        db.add(AuditLog(
            lead_id=lead.id, lead_code=lead.lead_code, user_id=user_id, action=action,
            field=f, old_value=None if is_create else values[f],
            new_value=values[f] if is_create else None,
        ))


def audit_diff(db: Session, lead: Lead, user_id, before: dict):
    """Adds one row per field that really changed. The caller commits, so the change
    and its log are saved together or not at all."""
    after = snapshot(lead)
    for f in AUDIT_FIELDS:
        if before[f] != after[f]:
            db.add(AuditLog(lead_id=lead.id, lead_code=lead.lead_code, user_id=user_id,
                            action="updated", field=f, old_value=before[f], new_value=after[f]))


# --- Create the tables if they don't exist ---
Base.metadata.create_all(engine)

app = FastAPI(title="CRM")


# ---------- helpers ----------
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), hashed.encode())
    except ValueError:          # bcrypt rejects passwords longer than 72 bytes
        return False


def create_token(user: User) -> str:
    payload = {
        "sub": str(user.id),
        "exp": datetime.utcnow() + timedelta(hours=TOKEN_HOURS),
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")


def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> User:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    user = db.get(User, int(payload["sub"]))
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin only")
    return user


# ---------- endpoints ----------
@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/auth/login")
def login(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    # Swagger's login box calls the email field "username"
    user = db.query(User).filter(User.email == form.username).first()
    if not user or not verify_password(form.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Wrong email or password")
    return {"access_token": create_token(user), "token_type": "bearer"}


@app.get("/auth/me")
def me(user: User = Depends(get_current_user)):
    return {"id": user.id, "name": user.name, "email": user.email, "role": user.role}


# ---------- leads ----------
def visible_leads(db: Session, user: User):
    """Every lead query goes through here. This one function enforces RM isolation."""
    q = db.query(Lead)
    if user.role != "admin":
        q = q.filter(Lead.owner_id == user.id)
    return q


def lead_to_dict(lead: Lead) -> dict:
    return {
        "id": lead.id,
        "lead_code": lead.lead_code,
        "name": lead.name,
        "mobile": lead.mobile,
        "email": lead.email,
        "source": lead.source,
        "campaign": lead.campaign,
        "status": lead.status,
        "owner_id": lead.owner_id,
        "deal_value": lead.deal_value,
        "lost_reason": lead.lost_reason,
        "next_followup": lead.next_followup,
        "contacted_at": lead.contacted_at,
        "converted_at": lead.converted_at,
        "created_at": lead.created_at,
    }


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


CLOSED_STAGES = ["Converted", "Lost"]
STAGES = ["New Lead", "Assigned", "Contact Attempted", "Contacted", "Interested",
          "Follow-up Required", "Negotiation/Documentation", "Converted", "Lost"]
FollowupFilter = Literal["missed", "today", "upcoming"]


def apply_followup(q, bucket: str, now: datetime | None = None):
    """Open leads with a next follow-up. missed = before now, today = rest of today,
    upcoming = from tomorrow. The three buckets never overlap."""
    now = now or datetime.utcnow()
    tomorrow = datetime.combine(now.date() + timedelta(days=1), datetime.min.time())
    q = q.filter(Lead.next_followup.is_not(None), Lead.status.not_in(CLOSED_STAGES))
    if bucket == "missed":
        return q.filter(Lead.next_followup < now)
    if bucket == "today":
        return q.filter(Lead.next_followup >= now, Lead.next_followup < tomorrow)
    return q.filter(Lead.next_followup >= tomorrow)


def apply_filters(q, search, status, source, campaign, owner_id, date_from, date_to, followup):
    term = _clean(search)
    if term:
        like = f"%{_escape_like(term)}%"
        q = q.filter(
            or_(
                Lead.name.ilike(like, escape="\\"),
                Lead.mobile.ilike(like, escape="\\"),
                Lead.email.ilike(like, escape="\\"),
                Lead.lead_code.ilike(like, escape="\\"),
            )
        )
    status, source, campaign = _clean(status), _clean(source), _clean(campaign)
    if status:
        q = q.filter(Lead.status == status)
    if source:
        q = q.filter(Lead.source == source)
    if campaign:
        q = q.filter(Lead.campaign == campaign)
    if owner_id is not None:
        q = q.filter(Lead.owner_id == owner_id)
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=400, detail="date_from must not be after date_to")
    if date_from:
        q = q.filter(Lead.created_at >= datetime.combine(date_from, datetime.min.time()))
    if date_to:
        q = q.filter(
            Lead.created_at < datetime.combine(date_to + timedelta(days=1), datetime.min.time())
        )
    if followup:
        q = apply_followup(q, followup)
    return q


@app.get("/leads")
def list_leads(
    page: int = Query(1, ge=1),
    limit: int = Query(10, ge=1, le=100),
    search: str | None = Query(None, max_length=100),
    status: str | None = None,
    source: str | None = None,
    campaign: str | None = None,
    owner_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    followup: FollowupFilter | None = None,
    sort_by: Literal["created_at", "name", "status", "lead_code"] = "created_at",
    order: Literal["asc", "desc"] = "desc",
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # visible_leads() limits an RM to their own leads; every filter sits on top of it.
    q = apply_filters(visible_leads(db, user), search, status, source, campaign,
                      owner_id, date_from, date_to, followup)
    column = getattr(Lead, sort_by)
    ordering = column.desc() if order == "desc" else column.asc()
    total = q.count()
    items = q.order_by(ordering, Lead.id.asc()).offset((page - 1) * limit).limit(limit).all()
    return {"total": total, "page": page, "limit": limit,
            "items": [lead_to_dict(l) for l in items]}


@app.get("/leads/{lead_id}")
def get_lead(
    lead_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lead = db.get(Lead, lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    if user.role != "admin" and lead.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Access denied")
    return lead_to_dict(lead)


# ---------- add lead (shared logic) ----------
VALID_SOURCES = ["Meta Ads", "Google Ads", "Website", "Landing Page", "Social Media", "Manual"]


class LeadIn(BaseModel):
    name: str
    mobile: str
    email: str | None = None
    source: str
    campaign: str | None = None

    @field_validator("name")
    @classmethod
    def check_name(cls, v):
        v = v.strip()
        if not v:
            raise ValueError("name is required")
        return v

    @field_validator("mobile")
    @classmethod
    def check_mobile(cls, v):
        digits = re.sub(r"\D", "", v)          # remove spaces, +, dashes
        if len(digits) in (11, 12):            # 0 or 91 in front
            digits = digits[-10:]
        if not re.fullmatch(r"[6-9]\d{9}", digits):
            raise ValueError("mobile must be a valid 10-digit number")
        return digits

    @field_validator("email")
    @classmethod
    def check_email(cls, v):
        if v is None or not v.strip():
            return None
        v = v.strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v):
            raise ValueError("invalid email")
        return v

    @field_validator("source")
    @classmethod
    def check_source(cls, v):
        if v not in VALID_SOURCES:
            raise ValueError(f"source must be one of {VALID_SOURCES}")
        return v


def next_rm(db: Session):
    """Round-robin: the next active RM after the owner of the latest lead."""
    rms = (
        db.query(User)
        .filter(User.role == "rm", User.auto_assign == True)
        .order_by(User.id)
        .all()
    )
    if not rms:
        return None
    last = (
        db.query(Lead)
        .filter(Lead.owner_id.isnot(None))
        .order_by(Lead.id.desc())
        .first()
    )
    if last:
        for rm in rms:
            if rm.id > last.owner_id:
                return rm
    return rms[0]          # wrap around to the first RM


def add_lead(db: Session, data: LeadIn, user: User | None = None) -> Lead:
    """The one function every entry point uses (Admin form now, API in Step 6)."""
    dup = db.query(Lead).filter(Lead.mobile == data.mobile).first()
    if not dup and data.email:
        dup = db.query(Lead).filter(Lead.email == data.email).first()
    if dup:
        raise HTTPException(
            status_code=409,
            detail=f"Duplicate lead: {dup.lead_code} already has this mobile or email",
        )

    rm = next_rm(db)
    last_id = db.query(func.max(Lead.id)).scalar() or 0
    lead = Lead(
        lead_code=f"LD-{last_id + 1:04d}",
        name=data.name,
        mobile=data.mobile,
        email=data.email,
        source=data.source,
        campaign=data.campaign,
        status="Assigned" if rm else "New Lead",
        owner_id=rm.id if rm else None,
    )
    db.add(lead)
    db.flush()                                          # gives the lead its id
    actor = user.id if user else None
    log_lifecycle(db, lead, actor, "created")
    if rm:
        db.add(AuditLog(lead_id=lead.id, lead_code=lead.lead_code, user_id=actor,
                        action="assigned", field="owner_id", new_value=str(rm.id)))
    for admin_user in db.query(User).filter(User.role == "admin").all():
        db.add(Notification(
            user_id=admin_user.id, lead_id=lead.id,
            message=f"New lead {lead.lead_code}: {lead.name} ({lead.source})",
        ))
    db.commit()
    db.refresh(lead)
    return lead


# ---------- endpoints ----------
@app.post("/leads", status_code=201)
def create_lead(
    data: LeadIn,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return lead_to_dict(add_lead(db, data, user))


@app.get("/admin/rms")
def list_rms(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    rms = db.query(User).filter(User.role == "rm").order_by(User.id).all()
    return [{"id": r.id, "name": r.name, "email": r.email, "auto_assign": r.auto_assign} for r in rms]


@app.patch("/admin/rms/{rm_id}/auto-assign")
def set_auto_assign(
    rm_id: int,
    enabled: bool,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    rm = db.get(User, rm_id)
    if not rm or rm.role != "rm":
        raise HTTPException(status_code=404, detail="RM not found")
    rm.auto_assign = enabled
    db.commit()
    return {"id": rm.id, "name": rm.name, "auto_assign": rm.auto_assign}


# ---------- lead intake API (websites, landing pages, Meta, Google) ----------
def write_api_log(db: Session, request: Request, status: int):
    db.add(ApiLog(
        endpoint=request.url.path,
        method=request.method,
        status_code=status,
        ip=request.client.host if request.client else None,
    ))
    db.commit()


def log_failure(db: Session, channel: str, raw, error: str):
    db.add(FailedIntegration(
        channel=channel,
        payload=json.dumps(raw, default=str)[:2000],
        error=str(error)[:500],
    ))
    db.commit()


def summarize(e: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors()
    )


# Each channel sends a different shape. These turn it into our LeadIn fields.
def map_website(raw: dict) -> dict:
    return raw


def map_meta(raw: dict) -> dict:
    value = raw["entry"][0]["changes"][0]["value"]
    fields = {f["name"]: f["values"][0] for f in value["field_data"]}
    return {
        "name": fields.get("full_name"),
        "mobile": fields.get("phone_number"),
        "email": fields.get("email"),
        "source": "Meta Ads",
        "campaign": value.get("campaign_name"),
    }


def map_google(raw: dict) -> dict:
    cols = {c["column_id"]: c["string_value"] for c in raw["user_column_data"]}
    return {
        "name": cols.get("FULL_NAME"),
        "mobile": cols.get("PHONE_NUMBER"),
        "email": cols.get("EMAIL"),
        "source": "Google Ads",
        "campaign": raw.get("campaign_name"),
    }


def process_incoming(db: Session, request: Request, channel: str, raw: dict, mapper, api_key):
    # 1. API key check
    if not api_key or not hmac.compare_digest(api_key.encode(), API_KEY.encode()):
        write_api_log(db, request, 401)
        raise HTTPException(status_code=401, detail="Invalid or missing API key")

    # 2. Read and validate the payload
    try:
        data = LeadIn(**mapper(raw))
    except ValidationError as e:
        log_failure(db, channel, raw, summarize(e))
        write_api_log(db, request, 422)
        raise HTTPException(status_code=422, detail=summarize(e))
    except Exception:
        log_failure(db, channel, raw, "Payload not in expected format")
        write_api_log(db, request, 422)
        raise HTTPException(status_code=422, detail="Payload not in expected format")

    # 3. Same add_lead() as the Admin form: duplicate check + round-robin
    try:
        lead = add_lead(db, data)
    except HTTPException as e:
        log_failure(db, channel, raw, e.detail)
        write_api_log(db, request, e.status_code)
        raise HTTPException(status_code=e.status_code, detail="Duplicate lead")

    write_api_log(db, request, 201)
    return {"status": "created", "lead_code": lead.lead_code, "assigned_to": lead.owner_id}


@app.post("/api/leads", status_code=201)
def api_create_lead(
    request: Request,
    payload: dict = Body(..., examples=[{
        "name": "Rahul Mehta", "mobile": "9876500001", "email": "rahul.api@gmail.com",
        "source": "Website", "campaign": "Contact Us Form"}]),
    x_api_key: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    return process_incoming(db, request, "website", payload, map_website, x_api_key)


@app.post("/api/webhooks/meta", status_code=201)
def meta_webhook(
    request: Request,
    payload: dict = Body(...),
    x_api_key: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    return process_incoming(db, request, "meta", payload, map_meta, x_api_key)


@app.post("/api/webhooks/google", status_code=201)
def google_webhook(
    request: Request,
    payload: dict = Body(...),
    x_api_key: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    return process_incoming(db, request, "google", payload, map_google, x_api_key)


# ---------- Admin can view the logs ----------
@app.get("/admin/api-logs")
def view_api_logs(
    limit: int = Query(50, ge=1, le=200),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    rows = db.query(ApiLog).order_by(ApiLog.id.desc()).limit(limit).all()
    return [{"id": r.id, "endpoint": r.endpoint, "method": r.method,
             "status_code": r.status_code, "ip": r.ip, "created_at": r.created_at} for r in rows]


@app.get("/admin/failed-integrations")
def view_failed_integrations(
    limit: int = Query(50, ge=1, le=200),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    rows = db.query(FailedIntegration).order_by(FailedIntegration.id.desc()).limit(limit).all()
    return [{"id": r.id, "channel": r.channel, "payload": r.payload,
             "error": r.error, "created_at": r.created_at} for r in rows]


# ---------- Admin: edit, delete, reassign ----------
class LeadUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")   # owner_id, status etc. are rejected with 422
    name: str | None = None
    mobile: str | None = None
    email: str | None = None
    source: str | None = None
    campaign: str | None = None


class AssignIn(BaseModel):
    owner_id: int


@app.patch("/leads/{lead_id}")
def update_lead(
    lead_id: int,
    data: LeadUpdate,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    lead = db.get(Lead, lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")

    changes = data.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=400, detail="Send at least one field to change")

    # Merge the changes into the current values, then run the same validation as add lead
    merged = {
        "name": lead.name,
        "mobile": lead.mobile,
        "email": lead.email,
        "source": lead.source,
        "campaign": lead.campaign,
    }
    merged.update(changes)
    try:
        valid = LeadIn(**merged)
    except ValidationError as e:
        raise HTTPException(status_code=422, detail=summarize(e))

    # Duplicate check against every OTHER lead
    dup = db.query(Lead).filter(Lead.id != lead.id, Lead.mobile == valid.mobile).first()
    if not dup and valid.email:
        dup = db.query(Lead).filter(Lead.id != lead.id, Lead.email == valid.email).first()
    if dup:
        raise HTTPException(
            status_code=409,
            detail=f"Duplicate lead: {dup.lead_code} already has this mobile or email",
        )

    before = snapshot(lead)
    lead.name = valid.name
    lead.mobile = valid.mobile
    lead.email = valid.email
    lead.source = valid.source
    lead.campaign = valid.campaign
    audit_diff(db, lead, user.id, before)
    db.commit()
    db.refresh(lead)
    return lead_to_dict(lead)


@app.delete("/leads/{lead_id}")
def delete_lead(
    lead_id: int,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    lead = db.get(Lead, lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    code = lead.lead_code
    log_lifecycle(db, lead, user.id, "deleted")        # captured before the row goes away
    db.query(Activity).filter(Activity.lead_id == lead.id).delete(synchronize_session=False)
    db.delete(lead)
    db.commit()
    return {"message": f"Lead {code} deleted"}


@app.patch("/leads/{lead_id}/assign")
def assign_lead(
    lead_id: int,
    data: AssignIn,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    lead = db.get(Lead, lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")

    rm = db.get(User, data.owner_id)
    if not rm or rm.role != "rm":
        raise HTTPException(status_code=404, detail="RM not found")
    if lead.owner_id == rm.id:
        raise HTTPException(status_code=400, detail="Lead is already assigned to this RM")

    before = snapshot(lead)
    lead.owner_id = rm.id
    if lead.status == "New Lead":        # a lead with no owner becomes Assigned
        lead.status = "Assigned"
    audit_diff(db, lead, user.id, before)
    db.commit()
    db.refresh(lead)
    return lead_to_dict(lead)


# ---------- Step 8: RM actions (status, follow-up, notes / calls / meetings) ----------
CLOSED_STATUSES = {"Converted", "Lost"}
CONTACT_STATUSES = {"Contacted", "Interested", "Follow-up Required",
                    "Negotiation/Documentation", "Converted"}

StatusName = Literal["Assigned", "Contact Attempted", "Contacted", "Interested",
                     "Follow-up Required", "Negotiation/Documentation", "Converted", "Lost"]
LostReason = Literal["Not Interested", "No Response", "Investment Deferred",
                     "Competitor Selected", "Not Eligible", "Other"]
ActivityType = Literal["note", "call", "meeting"]


def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def get_lead_for_action(db: Session, user: User, lead_id: int) -> Lead:
    """404 if missing, 403 if an RM does not own it. Admin may act on any lead."""
    lead = db.get(Lead, lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    if user.role != "admin" and lead.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Access denied")
    return lead


class StatusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: StatusName
    lost_reason: LostReason | None = None
    deal_value: float | None = Field(default=None, gt=0, le=10**12)


@app.patch("/leads/{lead_id}/status")
def update_status(
    lead_id: int,
    data: StatusIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lead = get_lead_for_action(db, user, lead_id)
    target = data.status

    # 1. rules about the request itself -> 422
    if target == "Lost":
        if data.lost_reason is None:
            raise HTTPException(status_code=422, detail="lost_reason is required when status is Lost")
        if data.deal_value is not None:
            raise HTTPException(status_code=422, detail="deal_value is only allowed when status is Converted")
    elif target == "Converted":
        if data.deal_value is None:
            raise HTTPException(status_code=422, detail="deal_value is required when status is Converted")
        if data.lost_reason is not None:
            raise HTTPException(status_code=422, detail="lost_reason is only allowed when status is Lost")
    elif data.lost_reason is not None or data.deal_value is not None:
        raise HTTPException(
            status_code=422,
            detail="lost_reason and deal_value are only allowed with Lost or Converted",
        )

    # 2. rules about the lead's current state -> 400
    if lead.status in CLOSED_STATUSES and user.role != "admin":
        raise HTTPException(status_code=400, detail="Lead is closed (Converted or Lost). Only Admin can change it")
    if target == lead.status:
        raise HTTPException(status_code=400, detail="Lead is already in this status")

    before = snapshot(lead)
    now = now_utc()
    lead.deal_value = None
    lead.converted_at = None
    lead.lost_reason = None
    if target == "Converted":
        lead.deal_value = data.deal_value
        lead.converted_at = now
    elif target == "Lost":
        lead.lost_reason = data.lost_reason
    if target in CLOSED_STATUSES:
        lead.next_followup = None
    if target in CONTACT_STATUSES and lead.contacted_at is None:
        lead.contacted_at = now
    lead.status = target
    audit_diff(db, lead, user.id, before)
    db.commit()
    db.refresh(lead)
    return lead_to_dict(lead)


class FollowupIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    next_followup: datetime | None       # required, but may be null (clears it)


@app.patch("/leads/{lead_id}/followup")
def set_followup(
    lead_id: int,
    data: FollowupIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lead = get_lead_for_action(db, user, lead_id)

    when = data.next_followup
    if when is not None:
        try:
            if when.tzinfo is not None:
                when = when.astimezone(timezone.utc).replace(tzinfo=None)
        except (OverflowError, ValueError):
            raise HTTPException(status_code=422, detail="next_followup is out of range")
        if when <= now_utc():
            raise HTTPException(status_code=422, detail="next_followup must be in the future")

    if lead.status in CLOSED_STATUSES:
        raise HTTPException(status_code=400, detail="Cannot set a follow-up on a closed lead")

    before = snapshot(lead)
    lead.next_followup = when
    audit_diff(db, lead, user.id, before)
    db.commit()
    db.refresh(lead)
    return lead_to_dict(lead)


class ActivityIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: ActivityType
    text: str

    @field_validator("text")
    @classmethod
    def check_text(cls, v):
        v = v.strip()
        if not v:
            raise ValueError("text is required")
        if len(v) > 2000:
            raise ValueError("text must be 2000 characters or less")
        return v


def activity_to_dict(a: Activity, user_name: str | None) -> dict:
    return {
        "id": a.id,
        "lead_id": a.lead_id,
        "user_id": a.user_id,
        "user_name": user_name,
        "type": a.type,
        "text": a.text,
        "created_at": a.created_at,
    }


@app.post("/leads/{lead_id}/activities", status_code=201)
def create_activity(
    lead_id: int,
    data: ActivityIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lead = get_lead_for_action(db, user, lead_id)
    activity = Activity(lead_id=lead.id, user_id=user.id, type=data.type, text=data.text)
    db.add(activity)
    db.commit()
    db.refresh(activity)
    return activity_to_dict(activity, user.name)


@app.get("/leads/{lead_id}/activities")
def list_activities(
    lead_id: int,
    page: int = Query(1, ge=1),
    limit: int = Query(10, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lead = get_lead_for_action(db, user, lead_id)
    q = (
        db.query(Activity, User.name)
        .join(User, User.id == Activity.user_id)
        .filter(Activity.lead_id == lead.id)
    )
    total = q.count()
    rows = (
        q.order_by(Activity.created_at.desc(), Activity.id.desc())
        .offset((page - 1) * limit)
        .limit(limit)
        .all()
    )
    return {
        "total": total,
        "page": page,
        "limit": limit,
        "items": [activity_to_dict(a, name) for a, name in rows],
    }


# ---------- Step 9: audit log ----------
def audit_to_dict(row: AuditLog, user_name: str | None) -> dict:
    return {
        "id": row.id, "lead_id": row.lead_id, "lead_code": row.lead_code,
        "user_id": row.user_id,
        "user_name": user_name if row.user_id is not None else "API / System",
        "action": row.action, "field": row.field,
        "old_value": row.old_value, "new_value": row.new_value,
        "created_at": row.created_at,
    }


def _audit_query(db: Session):
    return db.query(AuditLog, User.name).outerjoin(User, User.id == AuditLog.user_id)


@app.get("/leads/{lead_id}/history")
def lead_history(
    lead_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lead = get_lead_for_action(db, user, lead_id)       # Admin: any lead. RM: own leads only
    rows = (
        _audit_query(db)
        .filter(AuditLog.lead_id == lead.id)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .all()
    )
    return [audit_to_dict(r, name) for r, name in rows]


@app.get("/admin/audit-log")
def audit_log(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    q = _audit_query(db)
    total = q.count()
    rows = (
        q.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .offset((page - 1) * limit)
        .limit(limit)
        .all()
    )
    return {"total": total, "page": page, "limit": limit,
            "items": [audit_to_dict(r, name) for r, name in rows]}


# ---------- Step 10: dashboards, reports, CSV ----------
def stage_counts(q) -> dict:
    rows = q.with_entities(Lead.status, func.count(Lead.id)).group_by(Lead.status).all()
    counts = {s: 0 for s in STAGES}
    counts.update({s: c for s, c in rows})
    return counts


def summarize_leads(q) -> dict:
    """The dashboard numbers for any set of leads (all leads for Admin, own leads for an RM)."""
    now = datetime.utcnow()
    stages = stage_counts(q)
    total = sum(stages.values())
    converted = stages["Converted"]
    deal_value = (
        q.filter(Lead.status == "Converted")
        .with_entities(func.coalesce(func.sum(Lead.deal_value), 0))
        .scalar()
    )
    followups = {b: apply_followup(q, b, now).count() for b in ("missed", "today", "upcoming")}
    followups["pending"] = followups["missed"] + followups["today"] + followups["upcoming"]
    return {
        "total_leads": total,
        "new": stages["New Lead"],
        "assigned": stages["Assigned"],
        "contacted": stages["Contacted"],
        "interested": stages["Interested"],
        "converted": converted,
        "lost": stages["Lost"],
        "deals_closed": converted,
        "total_deal_value": float(deal_value or 0),
        "conversion_rate": round(converted * 100 / total, 2) if total else 0.0,
        "followups": followups,
        "by_status": stages,
    }


def group_report(db: Session, attr: str) -> list:
    """Leads, conversions and deal value grouped by a lead column (source or campaign)."""
    groups = {}
    for lead in db.query(Lead).all():
        key = getattr(lead, attr) or "(none)"
        g = groups.setdefault(key, {"name": key, "leads": 0, "converted": 0, "lost": 0, "deal_value": 0.0})
        g["leads"] += 1
        if lead.status == "Converted":
            g["converted"] += 1
            g["deal_value"] += lead.deal_value or 0
        elif lead.status == "Lost":
            g["lost"] += 1
    rows = list(groups.values())
    for g in rows:
        g["deal_value"] = float(g["deal_value"])
        g["conversion_rate"] = round(g["converted"] * 100 / g["leads"], 2)
    return sorted(rows, key=lambda g: (-g["leads"], g["name"]))


def contact_speed(db: Session, owner_id: int) -> float | None:
    rows = (
        db.query(Lead.created_at, Lead.contacted_at)
        .filter(Lead.owner_id == owner_id, Lead.contacted_at.is_not(None))
        .all()
    )
    minutes = [(c - a).total_seconds() / 60 for a, c in rows]
    return round(sum(minutes) / len(minutes), 2) if minutes else None


def rm_report(db: Session) -> list:
    out = []
    for rm in db.query(User).filter(User.role == "rm").order_by(User.id).all():
        q = db.query(Lead).filter(Lead.owner_id == rm.id)
        s = summarize_leads(q)
        out.append({
            "rm_id": rm.id,
            "rm_name": rm.name,
            "leads": s["total_leads"],
            "converted": s["converted"],
            "lost": s["lost"],
            "deal_value": s["total_deal_value"],
            "conversion_rate": s["conversion_rate"],
            "missed_followups": s["followups"]["missed"],
            "avg_minutes_to_contact": contact_speed(db, rm.id),
            "not_contacted": q.filter(Lead.contacted_at.is_(None)).count(),
        })
    return out


@app.get("/dashboard")
def dashboard(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Admin sees all leads, an RM sees only their own."""
    return summarize_leads(visible_leads(db, user))


@app.get("/admin/dashboard")
def admin_dashboard(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    data = summarize_leads(db.query(Lead))
    data["by_source"] = group_report(db, "source")
    data["by_rm"] = rm_report(db)
    return data


@app.get("/admin/reports/sources")
def report_sources(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    return group_report(db, "source")


@app.get("/admin/reports/campaigns")
def report_campaigns(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    return group_report(db, "campaign")


@app.get("/admin/reports/rm-performance")
def report_rm_performance(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    return rm_report(db)


@app.get("/admin/reports/funnel")
def report_funnel(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    return [{"stage": s, "count": c} for s, c in stage_counts(db.query(Lead)).items()]


@app.get("/admin/reports/timeline")
def report_timeline(
    group: Literal["day", "week", "month"] = "day",
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    fmt = {"day": "%Y-%m-%d", "week": "%Y-W%W", "month": "%Y-%m"}[group]
    buckets = {}
    for created, status in db.query(Lead.created_at, Lead.status).all():
        key = created.strftime(fmt)
        b = buckets.setdefault(key, {"period": key, "leads": 0, "converted": 0})
        b["leads"] += 1
        if status == "Converted":
            b["converted"] += 1
    return [buckets[k] for k in sorted(buckets)]


CSV_COLUMNS = ["Lead ID", "Name", "Mobile", "Email", "Source", "Campaign", "Status",
               "Assigned RM", "Deal Value", "Lost Reason", "Next Follow-up",
               "Contacted At", "Converted At", "Created At"]


def _cell(value) -> str:
    """Blank for None; a leading quote stops spreadsheets from running text as a formula."""
    if value is None:
        return ""
    text = value.isoformat() if isinstance(value, datetime) else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


@app.get("/admin/leads/export")
def export_leads(
    search: str | None = Query(None, max_length=100),
    status: str | None = None,
    source: str | None = None,
    campaign: str | None = None,
    owner_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    followup: FollowupFilter | None = None,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    q = apply_filters(visible_leads(db, user), search, status, source, campaign,
                      owner_id, date_from, date_to, followup)
    leads = q.order_by(Lead.created_at.desc(), Lead.id.asc()).all()
    names = {u.id: u.name for u in db.query(User).all()}
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(CSV_COLUMNS)
    for l in leads:
        writer.writerow([_cell(v) for v in (
            l.lead_code, l.name, l.mobile, l.email, l.source, l.campaign, l.status,
            names.get(l.owner_id), l.deal_value, l.lost_reason, l.next_followup,
            l.contacted_at, l.converted_at, l.created_at)])
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="leads.csv"'},
    )


# ---------- Step 11: notifications, reminders, password reset ----------
REMINDER_LIMIT = 50                                   # items shown per reminder bucket (count is always exact)
RESET_MINUTES = 30
RESET_SECRET = SECRET_KEY + "-password-reset"         # separate key: a reset token can never act as a login token
RETURN_RESET_TOKEN = os.getenv("RETURN_RESET_TOKEN", "1") == "1"   # no email server in this prototype
FORGOT_MESSAGE = "If this email is registered, a password reset link has been sent"


def notification_to_dict(n: Notification) -> dict:
    return {"id": n.id, "user_id": n.user_id, "lead_id": n.lead_id, "message": n.message,
            "is_read": bool(n.is_read), "created_at": n.created_at}


@app.get("/notifications")
def list_notifications(
    page: int = Query(1, ge=1),
    limit: int = Query(10, ge=1, le=100),
    unread_only: bool = False,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = db.query(Notification).filter(Notification.user_id == user.id)
    unread = q.filter(Notification.is_read.is_(False)).count()
    if unread_only:
        q = q.filter(Notification.is_read.is_(False))
    total = q.count()
    rows = (
        q.order_by(Notification.created_at.desc(), Notification.id.desc())
        .offset((page - 1) * limit).limit(limit).all()
    )
    return {"total": total, "unread": unread, "page": page, "limit": limit,
            "items": [notification_to_dict(n) for n in rows]}


@app.patch("/notifications/{notification_id}/read")
def mark_notification_read(
    notification_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    n = db.get(Notification, notification_id)
    if not n or n.user_id != user.id:                 # 404, so other users' ids are not revealed
        raise HTTPException(status_code=404, detail="Notification not found")
    n.is_read = True
    db.commit()
    db.refresh(n)
    return notification_to_dict(n)


@app.get("/reminders")
def reminders(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Follow-ups missed / due today / upcoming. An RM sees only their own leads."""
    now = datetime.utcnow()
    out = {}
    for bucket in ("missed", "today", "upcoming"):
        q = apply_followup(visible_leads(db, user), bucket, now)
        items = q.order_by(Lead.next_followup.asc(), Lead.id.asc()).limit(REMINDER_LIMIT).all()
        out[bucket] = {"count": q.count(), "items": [lead_to_dict(l) for l in items]}
    return out


def _fingerprint(user: User) -> str:
    return hashlib.sha256(user.password_hash.encode()).hexdigest()[:16]


def make_reset_token(user: User, minutes: int = RESET_MINUTES) -> str:
    """Signed, short-lived and tied to the current password hash, so it stops working
    the moment the password changes (single use)."""
    payload = {"uid": user.id, "purpose": "reset", "pwf": _fingerprint(user),
               "exp": datetime.utcnow() + timedelta(minutes=minutes)}
    return jwt.encode(payload, RESET_SECRET, algorithm=ALGORITHM)


class ForgotIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)


class ResetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=1, max_length=2000)
    new_password: str

    @field_validator("new_password")
    @classmethod
    def check_password(cls, v):
        if len(v) < 8:
            raise ValueError("password must be at least 8 characters")
        if len(v.encode()) > 72:
            raise ValueError("password must be at most 72 bytes")
        return v


@app.post("/auth/forgot-password")
def forgot_password(data: ForgotIn, db: Session = Depends(get_db)):
    email = data.email.strip().lower()
    user = db.query(User).filter(func.lower(User.email) == email).first()
    response = {"message": FORGOT_MESSAGE}            # same answer whether or not the email exists
    if user:
        token = make_reset_token(user)
        print(f"[password reset] token for {user.email}: {token}")     # stands in for an email
        if RETURN_RESET_TOKEN:
            response["reset_token"] = token
    return response


@app.post("/auth/reset-password")
def reset_password(data: ResetIn, db: Session = Depends(get_db)):
    invalid = HTTPException(status_code=400, detail="Invalid or expired reset token")
    try:
        payload = jwt.decode(data.token, RESET_SECRET, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        raise invalid
    uid = payload.get("uid")
    if payload.get("purpose") != "reset" or not isinstance(uid, int):
        raise invalid
    user = db.get(User, uid)
    if not user or payload.get("pwf") != _fingerprint(user):
        raise invalid
    user.password_hash = hash_password(data.new_password)
    db.commit()
    return {"message": "Password updated. You can now log in"}


# ---------- frontend (keep this LAST) ----------
from fastapi.staticfiles import StaticFiles
app.mount("/", StaticFiles(directory=os.path.join(os.path.dirname(os.path.abspath(__file__)), "static"), html=True), name="static")
