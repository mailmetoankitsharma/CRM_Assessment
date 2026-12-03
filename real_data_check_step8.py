import hashlib
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

SRC = Path("crm.db")
if not SRC.exists():
    sys.exit("crm.db not found. Run this from the project folder.")


def md5(path):
    return hashlib.md5(path.read_bytes()).hexdigest()


HASH_BEFORE = md5(SRC)
TMP_DIR = Path(tempfile.mkdtemp(prefix="crm_real8_"))
TMP = TMP_DIR / "copy.db"
shutil.copy2(SRC, TMP)
os.environ["DATABASE_URL"] = "sqlite:///" + TMP.as_posix()     # BEFORE importing main
sys.path.insert(0, str(Path.cwd()))

import main
from fastapi.testclient import TestClient

assert Path(main.engine.url.database).resolve() == TMP.resolve(), "not using the copy"
client = TestClient(main.app)
con = sqlite3.connect(TMP)
failures = []


def check(name, ok, extra=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"  {extra}" if extra else ""))
    if not ok:
        failures.append(name)


def login(email, password):
    r = client.post("/auth/login", data={"username": email, "password": password})
    return {"Authorization": "Bearer " + r.json()["access_token"]} if r.status_code == 200 else None


def future(days):
    t = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=days)
    return t.replace(microsecond=0).isoformat()


admin = login("admin@crm.com", "Admin@123")
if not admin:
    sys.exit("Admin login failed on the copy. Cannot continue.")

PASSWORDS = {"rm1@crm.com": "Rm1@12345", "rm2@crm.com": "Rm2@12345", "rm3@crm.com": "Rm3@12345"}
notes_added = 0
first_open = None

for uid, email in con.execute("SELECT id, email FROM users WHERE role='rm' ORDER BY id").fetchall():
    if email not in PASSWORDS:
        print(f"SKIP  {email} (unknown password)")
        continue
    h = login(email, PASSWORDS[email])
    if not h:
        print(f"SKIP  {email} (login failed)")
        continue
    row = con.execute(
        "SELECT id, status FROM leads WHERE owner_id=? AND status NOT IN ('Converted','Lost') ORDER BY id LIMIT 1",
        (uid,)).fetchone()
    if not row:
        print(f"SKIP  {email} (no open lead)")
        continue
    lead_id, current = row
    target = "Interested" if current != "Interested" else "Contacted"

    r = client.patch(f"/leads/{lead_id}/status", json={"status": target}, headers=h)
    check(f"{email} updates status of own lead {lead_id}", r.status_code == 200 and r.json()["status"] == target)
    check(f"{email} lead has contacted_at after {target}", r.status_code == 200 and r.json()["contacted_at"] is not None)

    r = client.post(f"/leads/{lead_id}/activities", json={"type": "note", "text": "Real-data check note"}, headers=h)
    check(f"{email} adds a note", r.status_code == 201)
    notes_added += 1 if r.status_code == 201 else 0

    when = future(3)
    r = client.patch(f"/leads/{lead_id}/followup", json={"next_followup": when}, headers=h)
    check(f"{email} sets a follow-up", r.status_code == 200 and r.json()["next_followup"] == when)

    seen = client.get(f"/leads/{lead_id}", headers=admin).json()
    check(f"admin sees {email}'s status and follow-up", seen["status"] == target and seen["next_followup"] == when)
    acts = client.get(f"/leads/{lead_id}/activities", headers=admin).json()
    check(f"admin sees {email}'s note",
          any(i["text"] == "Real-data check note" and i["user_id"] == uid for i in acts["items"]))

    other = con.execute("SELECT id FROM leads WHERE owner_id IS NOT NULL AND owner_id<>? LIMIT 1", (uid,)).fetchone()
    if other:
        oid = other[0]
        codes = [
            client.patch(f"/leads/{oid}/status", json={"status": "Contacted"}, headers=h).status_code,
            client.patch(f"/leads/{oid}/followup", json={"next_followup": future(2)}, headers=h).status_code,
            client.post(f"/leads/{oid}/activities", json={"type": "note", "text": "x"}, headers=h).status_code,
            client.get(f"/leads/{oid}/activities", headers=h).status_code,
        ]
        check(f"{email} is blocked on another RM's lead {oid}", codes == [403, 403, 403, 403], str(codes))
    if first_open is None:
        first_open = (lead_id, h, email)

if first_open:
    lead_id, h, email = first_open
    r = client.patch(f"/leads/{lead_id}/status", json={"status": "Converted", "deal_value": 123456}, headers=h)
    check(f"{email} converts lead {lead_id}", r.status_code == 200)
    seen = client.get(f"/leads/{lead_id}", headers=admin).json()
    check("admin sees status, deal value and conversion date",
          seen["status"] == "Converted" and seen["deal_value"] == 123456.0 and seen["converted_at"] is not None)
    r = client.patch(f"/leads/{lead_id}/status", json={"status": "Interested"}, headers=h)
    check("RM cannot reopen a converted lead", r.status_code == 400)

count = con.execute("SELECT COUNT(*) FROM activities").fetchone()[0]
check("activities table holds exactly the notes added", count == notes_added, f"{count}/{notes_added}")

main.engine.dispose()
con.close()
shutil.rmtree(TMP_DIR, ignore_errors=True)
check("original crm.db is byte-identical", md5(SRC) == HASH_BEFORE)
print("\nFAILURES:", failures if failures else "none")
sys.exit(1 if failures else 0)
