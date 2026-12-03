import atexit
import os
import shutil
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

# The test database is a temp file. This must be set BEFORE importing main.
_TMP = Path(tempfile.mkdtemp(prefix="crm_test_"))
_DB_FILE = _TMP / "test.db"
os.environ["DATABASE_URL"] = "sqlite:///" + _DB_FILE.as_posix()

# main.py refuses to start without both secrets, so the suite supplies throwaway
# ones here rather than reading crm/.env (which is local and never committed).
os.environ["CRM_JWT_SECRET"] = "test-jwt-secret"
os.environ["CRM_API_KEY"] = "test-api-key"

atexit.register(lambda: shutil.rmtree(_TMP, ignore_errors=True))

import pytest
from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient

import main

assert Path(main.engine.url.database).resolve() == _DB_FILE.resolve(), \
    "main.py is not using DATABASE_URL. Refusing to run against a real database."

PASSWORDS = {1: "Admin@123", 2: "Rm1@12345", 3: "Rm2@12345", 4: "Rm3@12345"}
USER_ROWS = [
    dict(id=1, name="Admin", email="admin@crm.com", role="admin"),
    dict(id=2, name="RM One", email="rm1@crm.com", role="rm"),
    dict(id=3, name="RM Two", email="rm2@crm.com", role="rm"),
    dict(id=4, name="RM Three", email="rm3@crm.com", role="rm"),
]
for _u in USER_ROWS:
    _u["password_hash"] = main.hash_password(PASSWORDS[_u["id"]])
    _u["auto_assign"] = True

STATUSES = ["Assigned", "Contacted", "Converted", "Lost"]
SOURCES = ["Meta Ads", "Google Ads", "Website", "Landing Page", "Social Media"]
CAMPAIGNS = [f"Camp {c}" for c in "ABCDEFG"]
BASE = datetime(2026, 10, 1, 10, 0, 0)


def _build_seed():
    rows = []
    for i in range(1, 37):
        status = STATUSES[(i - 1) % 4]
        created = BASE + timedelta(days=i - 1)
        row = dict(
            id=i, lead_code=f"LD-{i:04d}", name=f"Client {i:02d}",
            mobile=f"9000000{i:03d}", email=f"client{i:02d}@example.com",
            source=SOURCES[(i - 1) % 5], campaign=CAMPAIGNS[(i - 1) % 7],
            status=status, owner_id=[2, 3, 4][(i - 1) % 3],
            deal_value=None, lost_reason=None, next_followup=None,
            contacted_at=None, converted_at=None, created_at=created,
        )
        if status == "Contacted":
            row["contacted_at"] = created + timedelta(hours=1)
            row["next_followup"] = created + timedelta(days=3)
        elif status == "Converted":
            row["deal_value"] = float(100000 + i * 1000)
            row["contacted_at"] = created + timedelta(hours=1)
            row["converted_at"] = created + timedelta(days=7)
        elif status == "Lost":
            row["lost_reason"] = "Not Interested"
        rows.append(row)

    rows[4].update(name="Neha Desai", email="neha.desai@gmail.com")          # lead 5
    rows[19].update(name="Sneha Kulkarni", email="sneha.kulkarni@gmail.com")  # lead 20
    rows[9]["created_at"] = datetime(2026, 10, 10, 0, 0, 0)                   # lead 10
    rows[10]["created_at"] = datetime(2026, 10, 10, 23, 59, 59)               # lead 11

    rows.append(dict(
        id=37, lead_code="LD-0037", name="Unassigned Person", mobile="9000000037",
        email="client37@example.com", source="Website", campaign="Camp A",
        status="New Lead", owner_id=None, deal_value=None, lost_reason=None,
        next_followup=None, contacted_at=None, converted_at=None,
        created_at=datetime(2026, 11, 6, 10, 0, 0),
    ))
    return rows


SEED = _build_seed()


@pytest.fixture(autouse=True)
def fresh_db():
    assert Path(main.engine.url.database).resolve() == _DB_FILE.resolve(), \
        "Refusing to reset a non-test database"
    main.Base.metadata.drop_all(main.engine)
    main.Base.metadata.create_all(main.engine)
    db = main.SessionLocal()
    try:
        for u in USER_ROWS:
            db.add(main.User(**u))
        db.commit()
        for row in SEED:
            db.add(main.Lead(**row))
        db.commit()
    finally:
        db.close()
    yield


def _hdr(user_id: int) -> dict:
    return {"Authorization": f"Bearer {main.create_token(main.User(id=user_id))}"}


@pytest.fixture(scope="session")
def client():
    return TestClient(main.app)


@pytest.fixture(scope="session")
def admin():
    return _hdr(1)


@pytest.fixture(scope="session")
def rm1():
    return _hdr(2)


@pytest.fixture(scope="session")
def rm2():
    return _hdr(3)


@pytest.fixture(scope="session")
def rm3():
    return _hdr(4)


@pytest.fixture
def db_lead():
    """Reads a lead straight from the database (not through the API)."""
    def get(lead_id):
        db = main.SessionLocal()
        try:
            lead = db.get(main.Lead, lead_id)
            return None if lead is None else jsonable_encoder(main.lead_to_dict(lead))
        finally:
            db.close()
    return get
