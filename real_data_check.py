import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

SRC = Path("crm.db")
if not SRC.exists():
    sys.exit("crm.db not found. Run this from the project folder.")
TMP = Path(tempfile.mkdtemp(prefix="crm_real_")) / "copy.db"
shutil.copy2(SRC, TMP)
os.environ["DATABASE_URL"] = "sqlite:///" + TMP.as_posix()   # before importing main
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


def fetch_all(headers, **params):
    items, page, total = [], 1, None
    while True:
        r = client.get("/leads", params={**params, "page": page, "limit": 100}, headers=headers)
        if r.status_code != 200:
            return None, None
        d = r.json()
        total = d["total"]
        items += d["items"]
        if len(items) >= total or not d["items"]:
            return items, total
        page += 1


admin = login("admin@crm.com", "Admin@123")
if not admin:
    sys.exit("Admin login failed on the copy (password changed?). Cannot continue.")

db_total = con.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
items, total = fetch_all(admin)
check("admin sees every lead", items is not None and total == db_total and len(items) == db_total, f"{total}/{db_total}")

for sb in ("created_at", "name", "status", "lead_code"):
    for od in ("asc", "desc"):
        r = client.get("/leads", params={"sort_by": sb, "order": od, "limit": 100}, headers=admin)
        check(f"sort {sb} {od}", r.status_code == 200 and r.json()["total"] == db_total)

status = con.execute("SELECT status FROM leads LIMIT 1").fetchone()[0]
source = con.execute("SELECT source FROM leads LIMIT 1").fetchone()[0]
for col, val in (("status", status), ("source", source)):
    want = con.execute(f"SELECT COUNT(*) FROM leads WHERE {col}=?", (val,)).fetchone()[0]
    _, got = fetch_all(admin, **{col: val})
    check(f"filter {col}={val}", got == want, f"{got}/{want}")

code, name = con.execute("SELECT lead_code, name FROM leads WHERE name IS NOT NULL LIMIT 1").fetchone()
found, _ = fetch_all(admin, search=name)
check(f"search '{name}' finds {code}", found is not None and code in {i["lead_code"] for i in found})

pw = {"rm1@crm.com": "Rm1@12345", "rm2@crm.com": "Rm2@12345", "rm3@crm.com": "Rm3@12345"}
seen = {}
for uid, email in con.execute("SELECT id, email FROM users WHERE role='rm' ORDER BY id"):
    if email not in pw:
        print(f"SKIP  {email} (unknown password)")
        continue
    h = login(email, pw[email])
    if not h:
        print(f"SKIP  {email} (login failed)")
        continue
    want = con.execute("SELECT COUNT(*) FROM leads WHERE owner_id=?", (uid,)).fetchone()[0]
    mine, got = fetch_all(h)
    check(f"{email} sees only own leads", got == want and all(i["owner_id"] == uid for i in mine), f"{got}/{want}")
    seen[uid] = {i["id"] for i in mine}
    other = next((o for o in (r[0] for r in con.execute("SELECT id FROM users WHERE role='rm'")) if o != uid), None)
    _, leak = fetch_all(h, owner_id=other)
    check(f"{email} owner_id={other} filter leaks nothing", leak == 0)

ids = list(seen.values())
check("RM lead sets are disjoint", all(not (a & b) for n, a in enumerate(ids) for b in ids[n + 1:]))
print("\nFAILURES:", failures if failures else "none")
sys.exit(1 if failures else 0)
