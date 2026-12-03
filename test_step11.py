import hashlib
import re
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import jwt
import pytest

import backup
import main
from conftest import SEED, PASSWORDS

ROOT = Path(backup.__file__).resolve().parent
NOTE_KEYS = {"id", "user_id", "lead_id", "message", "is_read", "created_at"}


# ---------- helpers ----------
def new_lead(client, h, n, **extra):
    body = {"name": f"Notify {n}", "mobile": f"98111000{n:02d}", "email": f"notify{n}@example.com",
            "source": "Manual", "campaign": "Camp A", **extra}
    r = client.post("/leads", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def notes(client, h, **params):
    r = client.get("/notifications", params=params, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def get_json(client, h, path, **params):
    r = client.get(path, params=params, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def notification_rows():
    db = main.SessionLocal()
    try:
        return db.query(main.Notification).count()
    finally:
        db.close()


def set_followup_db(lead_id, when):
    db = main.SessionLocal()
    try:
        db.get(main.Lead, lead_id).next_followup = when
        db.commit()
    finally:
        db.close()


def forgot(client, email):
    return client.post("/auth/forgot-password", json={"email": email})


def reset(client, token, password):
    return client.post("/auth/reset-password", json={"token": token, "new_password": password})


def login(client, email, password):
    return client.post("/auth/login", data={"username": email, "password": password})


def token_for(email, minutes=30):
    db = main.SessionLocal()
    try:
        user = db.query(main.User).filter(main.User.email == email).one()
        return main.make_reset_token(user, minutes=minutes)
    finally:
        db.close()


def password_hash_of(email):
    db = main.SessionLocal()
    try:
        return db.query(main.User).filter(main.User.email == email).one().password_hash
    finally:
        db.close()


# ---------- A. new-lead notifications ----------
def test_notifications_need_login(client):
    assert client.get("/notifications").status_code == 401
    assert client.patch("/notifications/1/read").status_code == 401
    assert client.get("/reminders").status_code == 401


def test_admin_form_lead_notifies_admin_only(client, admin, rm1, rm2, rm3):
    lead = new_lead(client, admin, 1)
    d = notes(client, admin)
    assert d["total"] == 1 and d["unread"] == 1
    n = d["items"][0]
    assert set(n) == NOTE_KEYS
    assert n["user_id"] == 1 and n["lead_id"] == lead["id"] and n["is_read"] is False
    assert lead["lead_code"] in n["message"]
    for h in (rm1, rm2, rm3):
        assert notes(client, h)["total"] == 0


def test_api_lead_notifies_admin(client, admin):
    payload = {"name": "Api Notify", "mobile": "9222233333", "email": "api.notify@example.com",
               "source": "Website", "campaign": "Camp A"}
    assert client.post("/api/leads", json=payload, headers={"x-api-key": main.API_KEY}).status_code == 201
    d = notes(client, admin)
    assert d["total"] == 1 and "Website" in d["items"][0]["message"]


def test_rejected_leads_create_no_notification(client, admin, rm1):
    key = {"x-api-key": main.API_KEY}
    assert client.post("/leads", json={"name": "D", "mobile": "9000000001", "source": "Manual"}, headers=admin).status_code == 409
    assert client.post("/leads", json={"name": "D", "mobile": "123", "source": "Manual"}, headers=admin).status_code == 422
    assert client.post("/leads", json={"name": "D", "mobile": "9111111111", "source": "Manual"}, headers=rm1).status_code == 403
    assert client.post("/api/leads", json={"name": "D", "mobile": "9000000001", "source": "Website"}, headers=key).status_code == 409
    assert client.post("/api/leads", json={"name": "D", "mobile": "9111111111", "source": "Website"},
                       headers={"x-api-key": "wrong"}).status_code == 401
    assert notification_rows() == 0


def test_every_admin_gets_a_notification(client, admin):
    db = main.SessionLocal()
    try:
        db.add(main.User(name="Admin Two", email="admin2@crm.com", role="admin",
                         password_hash=main.hash_password("Admin2@123")))
        db.commit()
    finally:
        db.close()
    token = login(client, "admin2@crm.com", "Admin2@123").json()["access_token"]
    admin2 = {"Authorization": f"Bearer {token}"}
    new_lead(client, admin, 1)
    assert notes(client, admin)["total"] == 1 and notes(client, admin2)["total"] == 1
    assert notification_rows() == 2


def test_mark_read_and_unread_filter(client, admin, rm1):
    for i in (1, 2, 3):
        new_lead(client, admin, i)
    d = notes(client, admin)
    assert d["total"] == 3 and d["unread"] == 3
    newest = d["items"][0]["id"]
    r = client.patch(f"/notifications/{newest}/read", headers=admin)
    assert r.status_code == 200 and r.json()["is_read"] is True
    assert client.patch(f"/notifications/{newest}/read", headers=admin).status_code == 200    # safe to repeat
    d = notes(client, admin)
    assert d["total"] == 3 and d["unread"] == 2
    unread = notes(client, admin, unread_only=True)
    assert unread["total"] == 2 and unread["unread"] == 2 and all(not i["is_read"] for i in unread["items"])
    # other users cannot touch it; unknown ids are 404
    other = d["items"][1]["id"]
    assert client.patch(f"/notifications/{other}/read", headers=rm1).status_code == 404
    assert notes(client, admin)["unread"] == 2
    assert client.patch("/notifications/9999/read", headers=admin).status_code == 404
    assert client.patch("/notifications/abc/read", headers=admin).status_code == 422


def test_notification_list_order_and_pagination(client, admin):
    for i in range(1, 6):
        new_lead(client, admin, i)
    pages = [notes(client, admin, limit=2, page=p) for p in (1, 2, 3)]
    assert [len(p["items"]) for p in pages] == [2, 2, 1] and pages[0]["total"] == 5
    ids = [i["id"] for p in pages for i in p["items"]]
    assert len(set(ids)) == 5 and ids == sorted(ids, reverse=True)
    assert notes(client, admin, limit=2, page=4)["items"] == []
    for bad in ({"page": 0}, {"limit": 0}, {"limit": 101}):
        assert client.get("/notifications", params=bad, headers=admin).status_code == 422


def test_deleting_a_lead_keeps_its_notification(client, admin):
    lead = new_lead(client, admin, 1)
    assert client.delete(f"/leads/{lead['id']}", headers=admin).status_code == 200
    d = notes(client, admin)
    assert d["total"] == 1 and d["items"][0]["lead_id"] == lead["id"]


# ---------- B. follow-up reminders ----------
def test_reminder_buckets_and_isolation(client, admin, rm1, rm2, rm3):
    now = datetime.utcnow()
    tomorrow = datetime.combine(now.date() + timedelta(days=1), datetime.min.time())
    contacted = [s["id"] for s in SEED if s["status"] == "Contacted"]
    for i in contacted:
        set_followup_db(i, now - timedelta(days=2))
    set_followup_db(1, tomorrow - timedelta(seconds=2))        # due today
    set_followup_db(5, tomorrow + timedelta(hours=3))          # upcoming
    set_followup_db(9, now - timedelta(hours=1))               # missed
    set_followup_db(3, tomorrow + timedelta(days=2))           # Converted lead: must not appear
    owner = {s["id"]: s["owner_id"] for s in SEED}
    want = {"missed": set(contacted) | {9}, "today": {1}, "upcoming": {5}}
    for h, uid, path in ((admin, None, "/dashboard"), (rm1, 2, "/dashboard"),
                         (rm2, 3, "/dashboard"), (rm3, 4, "/dashboard")):
        d = get_json(client, h, "/reminders")
        assert set(d) == {"missed", "today", "upcoming"}
        dash = get_json(client, h, path)["followups"]
        for bucket, ids in want.items():
            mine = {i for i in ids if uid is None or owner[i] == uid}
            assert d[bucket]["count"] == len(mine) == dash[bucket]
            assert {i["id"] for i in d[bucket]["items"]} == mine
            stamps = [i["next_followup"] for i in d[bucket]["items"]]
            assert stamps == sorted(stamps)


def test_reminder_items_are_capped_but_count_is_exact(client, admin, monkeypatch):
    now = datetime.utcnow()
    contacted = [s["id"] for s in SEED if s["status"] == "Contacted"]
    for i in contacted:
        set_followup_db(i, now - timedelta(days=2))
    monkeypatch.setattr(main, "REMINDER_LIMIT", 3)
    d = get_json(client, admin, "/reminders")["missed"]
    assert d["count"] == len(contacted) and len(d["items"]) == 3


def test_reminders_empty_when_nothing_is_due(client, rm1):
    d = get_json(client, rm1, "/reminders")
    assert all(d[b]["count"] == 0 or b == "missed" for b in d)       # seed has overdue follow-ups only


# ---------- C. password reset ----------
def test_forgot_password_known_and_unknown_email(client):
    r = forgot(client, "rm1@crm.com")
    assert r.status_code == 200 and r.json()["message"] == main.FORGOT_MESSAGE and r.json()["reset_token"]
    u = forgot(client, "nobody@crm.com")
    assert u.status_code == 200 and u.json() == {"message": main.FORGOT_MESSAGE}
    assert forgot(client, "  RM1@CRM.COM ").json().get("reset_token")


@pytest.mark.parametrize("body", [{}, {"email": ""}, {"email": "a@b.com", "role": "admin"}])
def test_forgot_password_validation(client, body):
    assert client.post("/auth/forgot-password", json=body).status_code == 422


def test_token_is_not_returned_when_switched_off(client, monkeypatch):
    monkeypatch.setattr(main, "RETURN_RESET_TOKEN", False)
    assert forgot(client, "rm1@crm.com").json() == {"message": main.FORGOT_MESSAGE}


def test_full_reset_flow(client):
    token = forgot(client, "rm1@crm.com").json()["reset_token"]
    assert reset(client, token, "NewPass@456").status_code == 200
    assert login(client, "rm1@crm.com", PASSWORDS[2]).status_code == 401           # old password dead
    r = login(client, "rm1@crm.com", "NewPass@456")
    assert r.status_code == 200
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"})
    assert me.json()["role"] == "rm" and me.json()["email"] == "rm1@crm.com"
    stored = password_hash_of("rm1@crm.com")
    assert stored.startswith("$2") and "NewPass@456" not in stored
    assert login(client, "admin@crm.com", PASSWORDS[1]).status_code == 200          # others untouched
    assert login(client, "rm2@crm.com", PASSWORDS[3]).status_code == 200


def test_reset_token_works_only_once(client):
    token = forgot(client, "rm1@crm.com").json()["reset_token"]
    assert reset(client, token, "NewPass@456").status_code == 200
    assert reset(client, token, "Another@789").status_code == 400
    assert login(client, "rm1@crm.com", "NewPass@456").status_code == 200
    assert login(client, "rm1@crm.com", "Another@789").status_code == 401


def test_older_tokens_die_after_a_reset(client):
    first = forgot(client, "rm1@crm.com").json()["reset_token"]
    second = token_for("rm1@crm.com")
    assert reset(client, first, "NewPass@456").status_code == 200
    assert reset(client, second, "Other@12345").status_code == 400


def test_expired_token_is_rejected(client):
    token = token_for("rm1@crm.com", minutes=-1)
    assert reset(client, token, "NewPass@456").status_code == 400
    assert login(client, "rm1@crm.com", PASSWORDS[2]).status_code == 200


def test_forged_or_malformed_tokens_are_rejected(client):
    exp = datetime.utcnow() + timedelta(minutes=10)
    pwf = hashlib.sha256(password_hash_of("rm1@crm.com").encode()).hexdigest()[:16]
    forged = [
        "garbage",
        jwt.encode({"uid": 2, "purpose": "reset", "pwf": pwf, "exp": exp}, "some-other-key", algorithm=main.ALGORITHM),
        jwt.encode({"uid": 2, "pwf": pwf, "exp": exp}, main.RESET_SECRET, algorithm=main.ALGORITHM),               # no purpose
        jwt.encode({"uid": 2, "purpose": "reset", "pwf": "0" * 16, "exp": exp}, main.RESET_SECRET, algorithm=main.ALGORITHM),
        jwt.encode({"uid": "x", "purpose": "reset", "pwf": pwf, "exp": exp}, main.RESET_SECRET, algorithm=main.ALGORITHM),
        jwt.encode({"uid": 999, "purpose": "reset", "pwf": pwf, "exp": exp}, main.RESET_SECRET, algorithm=main.ALGORITHM),
    ]
    for token in forged:
        assert reset(client, token, "NewPass@456").status_code == 400
    assert login(client, "rm1@crm.com", PASSWORDS[2]).status_code == 200


def test_login_and_reset_tokens_are_not_interchangeable(client):
    access = login(client, "rm1@crm.com", PASSWORDS[2]).json()["access_token"]
    assert reset(client, access, "NewPass@456").status_code == 400
    reset_token = forgot(client, "rm1@crm.com").json()["reset_token"]
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {reset_token}"}).status_code == 401


def test_password_rules_and_token_survives_a_rejected_password(client):
    token = forgot(client, "rm1@crm.com").json()["reset_token"]
    for bad in ("Ab1", "x" * 7, "A1" * 37, "é" * 40):       # too short, too long, too long in bytes
        assert reset(client, token, bad).status_code == 422
    assert login(client, "rm1@crm.com", PASSWORDS[2]).status_code == 200
    assert reset(client, token, "A1" * 36).status_code == 200      # exactly 72 bytes is allowed
    assert login(client, "rm1@crm.com", "A1" * 36).status_code == 200


@pytest.mark.parametrize("body", [{}, {"token": "x"}, {"new_password": "NewPass@456"},
                                  {"token": "x", "new_password": "NewPass@456", "role": "admin"}])
def test_reset_validation(client, body):
    assert client.post("/auth/reset-password", json=body).status_code == 422


def test_very_long_login_password_is_401_not_a_crash(client):
    assert login(client, "rm1@crm.com", "a" * 100).status_code == 401


# ---------- D. database backup ----------
def make_db(path, rows=3):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    con.executemany("INSERT INTO t (v) VALUES (?)", [(f"row{i}",) for i in range(rows)])
    con.commit()
    con.close()


def md5(path):
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def test_backup_copies_the_data_and_leaves_the_source_untouched(tmp_path):
    src = tmp_path / "src.db"
    make_db(src)
    before = md5(src)
    out = backup.make_backup(src, tmp_path / "backups")
    assert out.is_file() and re.fullmatch(r"crm_backup_\d{8}_\d{6}(_\d+)?\.db", out.name)
    con = sqlite3.connect(out)
    assert con.execute("SELECT v FROM t ORDER BY id").fetchall() == [("row0",), ("row1",), ("row2",)]
    assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    con.close()
    assert md5(src) == before


def test_two_backups_in_the_same_second_do_not_overwrite(tmp_path):
    src = tmp_path / "src.db"
    make_db(src)
    a = backup.make_backup(src, tmp_path / "b")
    b = backup.make_backup(src, tmp_path / "b")
    assert a != b and a.exists() and b.exists()


def test_backup_of_the_crm_database_has_every_table(tmp_path, client):
    out = backup.make_backup(main.engine.url.database, tmp_path / "b")
    con = sqlite3.connect(out)
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"users", "leads", "activities", "audit_log", "notifications", "api_logs", "failed_integrations"} <= tables
    assert con.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 4
    assert con.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 37
    con.close()


def test_backup_of_a_missing_database_fails_cleanly(tmp_path):
    with pytest.raises(FileNotFoundError):
        backup.make_backup(tmp_path / "nope.db", tmp_path / "b")
    assert not (tmp_path / "b").exists()


def test_backup_command_line(tmp_path):
    src = tmp_path / "src.db"
    make_db(src)
    ok = subprocess.run([sys.executable, "backup.py", str(src), str(tmp_path / "out")],
                        cwd=ROOT, capture_output=True, text=True)
    assert ok.returncode == 0 and "Backup created" in ok.stdout
    assert len(list((tmp_path / "out").glob("crm_backup_*.db"))) == 1
    bad = subprocess.run([sys.executable, "backup.py", str(tmp_path / "missing.db"), str(tmp_path / "out2")],
                         cwd=ROOT, capture_output=True, text=True)
    assert bad.returncode == 1 and "Backup failed" in bad.stdout


# ---------- E. app integrity ----------
def test_new_routes_exist_once():
    def n(path, method):
        return sum(1 for r in main.app.routes
                   if getattr(r, "path", None) == path and method in getattr(r, "methods", set()))
    assert n("/notifications", "GET") == 1
    assert n("/notifications/{notification_id}/read", "PATCH") == 1
    assert n("/reminders", "GET") == 1
    assert n("/auth/forgot-password", "POST") == 1
    assert n("/auth/reset-password", "POST") == 1
