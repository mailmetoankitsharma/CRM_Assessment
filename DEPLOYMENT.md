# Deployment & Setup Guide

Everything needed to get this CRM running from a clean checkout, plus the notes for
running it somewhere other than a laptop.

All commands are Windows CMD. Run commands from the repository root — the folder containing
`main.py` and `requirements.txt`. After cloning, open a terminal in that folder. If you are
in the parent directory instead, first `cd CRM_Assessment` (or whatever folder you cloned the
repo into), then run the documented commands.

---

## 1. Requirements

| | |
|---|---|
| Python | 3.12 (built and tested on 3.12; 3.10+ works because the code uses `X | None` typing) |
| OS | Windows / Linux / macOS — nothing platform-specific beyond paths |
| Database | SQLite, one file (`crm.db`), created automatically |
| Node / build step | **Not needed.** The frontend is plain ES modules loaded by `index.html` |

### Python packages

`requirements.txt` is the authoritative list; the table below is what is installed now.

Runtime:

| Package | Version installed | Used for |
|---|---|---|
| `fastapi` | 0.165.0 | routing, validation, auto docs |
| `uvicorn` | 0.55.0 | ASGI server |
| `sqlalchemy` | 2.1.9 | ORM + SQLite driver |
| `bcrypt` | 5.0.0 | password hashing |
| `pyjwt` | 2.15.1 | login + reset tokens |
| `python-multipart` | 0.0.34 | form body of `POST /auth/login` |

Tests only: `pytest` 9.2.0, `httpx` 0.29.0 (FastAPI's `TestClient`).

Install into the project's own virtual environment, never globally:

```bat
venv\Scripts\python.exe -m pip install -r requirements.txt
```

### From a machine with no venv yet

```bat
python -m venv venv
venv\Scripts\python.exe -m pip install --upgrade pip
venv\Scripts\python.exe -m pip install -r requirements.txt
```

---

## 2. Configuration (environment variables)

**Required before the server will start** — there is no built-in fallback:

```bat
copy .env.example .env
notepad .env
```

| Variable | Required | Value in `.env.example` | Change for a real deployment? |
|---|---|---|---|
| `CRM_JWT_SECRET` | **yes** | `crm-dev-jwt-secret-2026` | **Yes, required.** Anyone holding it can mint valid login tokens |
| `CRM_API_KEY` | **yes** | `crm-demo-key-123` | **Yes, required.** It is the only gate on the public intake endpoints |
| `DATABASE_URL` | no | `sqlite:///crm.db` | Only if the database moves |
| `RETURN_RESET_TOKEN` | no | `1` | Set to `0` once a mail server exists |

If either required variable is missing or blank, `main.py` stops immediately and prints:

```
Startup failed: CRM_JWT_SECRET is not set. It signs every login and password-reset token.
  1. copy .env.example .env
  2. put a value for CRM_JWT_SECRET in it, or set it in the environment
  3. start the server again
```

That is deliberate: silently running on the published demo key is the failure mode this
guards against.

Generate a strong secret:

```bat
venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
```

How the values are resolved, in priority order:

1. A real environment variable (set in the shell, in systemd, in Docker, in the PaaS panel).
2. `.env` in the repository root, read by `load_env_file()` when `main.py` is imported.
3. Nothing — startup aborts with the message above.

`.env` needs no extra package, and **`.env` itself must never be committed or put in the
submission zip** — only `.env.example` is shareable. On non-Windows shells:

```sh
export CRM_JWT_SECRET="$(python -c 'import secrets;print(secrets.token_hex(32))')"
export CRM_API_KEY="$(python -c 'import secrets;print(secrets.token_hex(16))')"
```

> `DATABASE_URL` with a relative SQLite path is resolved from the **current working
> directory**, not from `main.py`. Always start the server from the repository root (the
> folder holding `main.py` and `requirements.txt`), or write the full path:
> `sqlite:///C:/path/to/CRM_Assessment/crm.db`.

---

## 3. Run the server

```bat
venv\Scripts\python.exe -m uvicorn main:app --reload --port 8000
```

| URL | What |
|---|---|
| http://localhost:8000 | The CRM (login screen) |
| http://localhost:8000/docs | Swagger UI — try every endpoint from the browser |
| http://localhost:8000/redoc | ReDoc |
| http://localhost:8000/openapi.json | Machine-readable API spec |
| http://localhost:8000/health | `{"status":"ok"}` — for uptime checks, no auth |

`--reload` restarts on any `.py` change; use it for development only.

---

## 4. Verify the install

```bat
venv\Scripts\python.exe -m uvicorn main:app --port 8000
```

In another terminal:

```bat
curl http://localhost:8000/health
curl -X POST http://localhost:8000/auth/login -d "username=admin@crm.com&password=Admin@123"
```

The second call must return `{"access_token":"eyJ...","token_type":"bearer"}`. If it does,
config, database, bcrypt and JWT are all working. Then run the suite:

```bat
venv\Scripts\python.exe -X utf8 -W ignore -m pytest -q
```

Expected: `295 passed`. `-X utf8` matters on Windows — without it some assertions with
₹/é characters die on the cp1252 console codec rather than on real behaviour.

---

## 5. Seeding the demo data

The current `crm.db` already holds **41 leads** (13 / 15 / 13 across the three RMs) — 36
seeded plus 5 from live walkthroughs — which is what the reports show. **Do not re-seed if
you want to keep that data.**

To build a fresh database from zero:

```bat
del crm.db
venv\Scripts\python.exe seed.py
venv\Scripts\python.exe seed_leads.py
```

- `seed.py` creates the 4 users with bcrypt-hashed passwords. Idempotent: existing emails
  are skipped.
- `seed_leads.py` inserts 36 leads, 12 per RM, and refuses to run if leads already exist.
  `random.seed(42)` makes the dataset identical every time. Statuses are spread
  (Assigned / Contact Attempted / Contacted / Interested / Follow-up Required /
  Negotiation-Documentation / Converted / Lost) with realistic `created_at`,
  `contacted_at`, `converted_at`, deal values and follow-up dates, oldest lead = `LD-0001`.
- Seeded leads start at **Assigned**, not New Lead: in the real flow round-robin assigns on
  arrival, so New Lead only appears when every RM is switched off.

Accounts after seeding:

| Role | Email | Password |
|---|---|---|
| Admin | `admin@crm.com` | `Admin@123` |
| RM One | `rm1@crm.com` | `Rm1@12345` |
| RM Two | `rm2@crm.com` | `Rm2@12345` |
| RM Three | `rm3@crm.com` | `Rm3@12345` |

Login compares the email exactly, so case matters.

## 6. Backup and restore

```bat
venv\Scripts\python.exe backup.py
```

Writes `backups\crm_backup_<YYYYmmdd_HHMMSS>.db`. It opens the live database **read-only**
and uses SQLite's online backup API, so it is safe while the server is running; it then runs
`PRAGMA integrity_check` and deletes the copy if the check fails. Two backups in the same
second never overwrite each other. Optional arguments:

```bat
venv\Scripts\python.exe backup.py crm.db D:\crm-backups
```

Restore = stop the server, copy the backup over `crm.db`, start again. List `backups\` first
and use the filename `backup.py` actually created:

```bat
dir backups
copy /Y backups\crm_backup_20261202_161454.db crm.db
```

The dated file above is from this machine's run — `backups/` is git-ignored, so **a fresh
clone contains no backups**. On a new machine, run `backup.py` once to create one before
trying to restore.

Before any destructive demo step (mass delete, re-seed), take a backup first.

---

## 7. Pointing a real lead source at it

Any website or landing page posts the same JSON the Admin form uses:

```bat
curl -X POST http://localhost:8000/api/leads -H "Content-Type: application/json" -H "X-API-Key: crm-demo-key-123" -d "{\"name\":\"Rahul Mehta\",\"mobile\":\"9876500001\",\"email\":\"rahul@example.com\",\"source\":\"Website\",\"campaign\":\"Contact Us Form\"}"
```

- `201` → `{"status":"created","lead_code":"LD-00xx","assigned_to":<rm id>}`
- `401` wrong key, `422` bad payload, `409` duplicate — the last two are also recorded in
  `failed_integrations` so a silently broken form is visible in the Logs page.
- Meta lead-gen and Google App Script payloads are accepted by `/api/webhooks/meta` and
  `/api/webhooks/google` with the same key; the app maps each shape onto the lead fields.
- For any external sender, put the service behind HTTPS — the key travels in a header.

---

## 8. Going beyond a laptop demo

Ordered by what actually blocks a real deployment:

1. **Rotate both secrets** (`CRM_JWT_SECRET`, `CRM_API_KEY`) and keep `.env` out of version
   control / out of the zip you send.
2. **HTTPS.** Put nginx/Caddy in front, proxy `/` to `127.0.0.1:8000`, and let the proxy
   terminate TLS. Ad-platform webhooks require a publicly reachable HTTPS URL.
3. **Serve static files from the proxy** (`location /static/` with caching) and keep the API
   on the app — or leave it as-is; one process is fine at this scale.
4. **Database.** SQLite with a single uvicorn worker is correct here. If you need more
   workers or machines, move to PostgreSQL (`DATABASE_URL=postgresql+psycopg://...`) and add
   `alembic` — the tables are currently created by `Base.metadata.create_all`, which is
   fine for a fixed schema but is not a migration system.
5. **Login throttling** per IP/account on `/auth/login`.
6. **SMTP** for password reset, then `RETURN_RESET_TOKEN=0`.
7. **Time zone.** Timestamps are stored in UTC (`datetime.utcnow`) and the frontend renders
   them in the browser's locale, so the server's local time zone never affects data.
8. **Process management**: `uvicorn main:app --host 127.0.0.1 --port 8000 --workers 1` under
   systemd / NSSM / Docker `CMD`.

---

## 9. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `Startup failed: CRM_JWT_SECRET is not set` (server exits at once) | No `.env` and no exported variable. `copy .env.example .env`, or set the variable in the environment — see §2 |
| `Could not bind to port 8000` / `Address already in use` | Another instance is running. Stop it, or use `--port 8010` |
| `ModuleNotFoundError: fastapi` | You are using the system Python. Call `venv\Scripts\python.exe`, not `python` |
| `unable to open database file` | Wrong working directory, or `DATABASE_URL` points at a folder that does not exist. Run from the repository root (the folder holding `main.py` and `requirements.txt`) |
| `database is locked` | Another process holds `crm.db` (DB Browser, an editor, a second server). Close it; the app itself uses short transactions |
| Login returns `401 Wrong email or password` | Typo or different case — emails are matched exactly. Re-run `seed.py` if the users were never created |
| Intake returns `401 Invalid or missing API key` | Header name must be `X-API-Key` and the value must equal `CRM_API_KEY` |
| Reset token missing from the response body | Expected when `RETURN_RESET_TOKEN=0`; the token still goes to the server console |
| Every user logged out at once | `CRM_JWT_SECRET` changed — tokens are signed with it, so this is the intended effect |
| A page is stale after editing JS | Browser cache: Ctrl+F5 |
| Tests pass but report numbers differ from your screen | You added/deleted leads after the snapshot in [TESTING.md](TESTING.md#7-live-data-reconciliation). Reports are computed live from the database, never cached |
