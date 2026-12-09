# CRM — Sales Lead Management (Admin + 3 Relationship Managers)

A working lead-management CRM built as a hiring assessment: one **Admin** and three
**Relationship Managers (RMs)**, the full lead lifecycle across 9 stages, automatic
round-robin assignment, duplicate protection, a complete audit trail, reports/CSV
export, and a key-authenticated lead-intake API for websites and ad platforms.

Backend and frontend are **one service**: FastAPI serves the JSON API and the static
SPA from the same process, on the same port. No build step, no Node, no CORS config.

**Status:** all 12 build steps complete · **295 automated tests pass** · database holds
**41 demo leads** across 4 users · runs from a clean clone.

---

## 1. Run it

```bat
python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # macOS / Linux
pip install -r requirements.txt
copy .env.example .env
python -m uvicorn main:app --reload --port 8000
```

The `copy` step is required once: **the server refuses to start unless `CRM_JWT_SECRET` and
`CRM_API_KEY` exist** (in `.env` or the real environment) and prints what to do about it.
`.env` holds secrets, so it stays on your machine — only `.env.example` is committed.

Open **http://localhost:8000** — the login screen. Interactive API docs are at
**http://localhost:8000/docs**.

The database file (`crm.db`) is created automatically on first start. To rebuild the
demo dataset from scratch, see [DEPLOYMENT.md](DEPLOYMENT.md#5-seeding-the-demo-data).

### Log in

| Role | Email | Password |
|---|---|---|
| Admin | `admin@crm.com` | `Admin@123` |
| RM One | `rm1@crm.com` | `Rm1@12345` |
| RM Two | `rm2@crm.com` | `Rm2@12345` |
| RM Three | `rm3@crm.com` | `Rm3@12345` |

Emails are matched exactly, so type them in lower case.

---

## 2. What it does

**Lead intake**
- Add a lead from the Admin form, or through `POST /api/leads`, `POST /api/webhooks/meta`,
  `POST /api/webhooks/google`. Every path goes through the same `add_lead()` function, so
  a lead from Meta looks exactly like a hand-typed one.
- Duplicate detection on **mobile and email** → `409`, and the rejected payload is stored
  in `failed_integrations` for review.
- Mobile numbers are normalised (`+91 98765 43210` → `9876543210`) and must be a valid
  10-digit Indian mobile number; emails are lower-cased; sources are validated against a
  fixed list.
- Every intake call is written to `api_logs` (endpoint, method, status, IP) — including the
  `401`s from a wrong API key.

**Assignment**
- Round-robin across the RMs that Admin has switched on; the pointer resumes after the RM
  who received the most recent lead and wraps around.
- Admin can turn an RM off the rotation instantly (`PATCH /admin/rms/{id}/auto-assign`) and
  reassign any lead manually.

**Roles and isolation (the graded requirement)**
- RMs only ever see their own leads. This is enforced **server-side** in one place,
  `visible_leads()`, which every read, report, reminder and export is built on top of —
  so filtering by `owner_id` in a URL cannot widen an RM's view.
- Opening another RM's lead by direct URL or API returns **403**, not an empty page.
- Admin-only routes reject an RM token with **403**; a missing or expired token gives **401**.

**Working a lead**
- Stage walk across 9 stages with rules: `Converted` requires a deal value, `Lost` requires
  one of 6 reasons, closed leads are frozen for RMs (Admin can reopen), and moving to a
  contacted stage stamps `contacted_at` once.
- Follow-up date per lead, split into **missed / today / upcoming** buckets that never
  overlap, surfaced on the dashboard, in `/reminders` and as a lead filter.
- Notes, calls and meetings per lead (`activities`), newest first.

**Visibility**
- Dashboard KPIs, funnel, source/campaign/RM reports, day-week-month timeline, and a
  CSV export that respects the same filters as the screen.
- Every field change is an `audit_log` row with old value, new value, actor and timestamp;
  creating and deleting a lead log a full snapshot the same way (one row per populated field,
  including `lead_code` and `created_at`, `NULL` → value on create and value → `NULL` on
  delete). Per-lead history and a global Admin audit log. API-created leads are attributed to
  "API / System".
- Bell notifications to Admin on each new lead.

**Security**
- Passwords are bcrypt hashes, never stored or returned in plaintext.
- JWTs signed with `CRM_JWT_SECRET`, 8-hour expiry.
- Password reset uses a separate derived key, expires in 30 minutes, and is single-use
  (it embeds a hash of the current password, so it dies the moment the password changes).

---

## 3. Configuration

Both secrets come from the environment — there is no fallback baked into `main.py`, and a
missing one stops startup with a message instead of quietly running on a published key.

| Variable | Required | Local demo value (in `.env`) | Purpose |
|---|---|---|---|
| `CRM_JWT_SECRET` | yes | `crm-dev-jwt-secret-2026` | Signs login tokens and reset tokens |
| `CRM_API_KEY` | yes | `crm-demo-key-123` | Value senders must put in `X-API-Key` |
| `DATABASE_URL` | no | `sqlite:///crm.db` | Database location (defaults to the local file) |
| `RETURN_RESET_TOKEN` | no | `1` | Demo mode: return the reset token on screen instead of emailing it |

Copy `.env.example` to `.env` to set them. Real environment variables always win over
`.env`, so a hosting platform's own settings are never overridden, and the filled-in `.env`
is never committed or zipped for submission. Rotating `CRM_JWT_SECRET` logs everyone out and
invalidates outstanding reset tokens.

---

## 4. Pages

| Page | Admin | RM |
|---|---|---|
| Dashboard | KPIs, follow-up queue with lead names, RM load | Own KPIs and follow-up queue |
| Leads | All leads, search + status/source/campaign/RM/date/follow-up filters, sort, paging, CSV export, add lead, inline edit, reassign, delete | Own leads only, stage change, follow-up, activity log |
| Lead detail | Full record, stage control, activity, audit history | Same, for own leads |
| Reports | Funnel, by source, by campaign, RM performance, timeline | — |
| Logs | Team (RM cards + auto-assign toggles), audit log, API logs, failed integrations | — |

---

## 5. Tests

```bat
venv\Scripts\python.exe -X utf8 -W ignore -m pytest -q
```

`295 passed, 0 failed` (about a minute; the exact time is machine-dependent). Tests run against a throwaway temp database —
`conftest.py` sets `DATABASE_URL`, plus its own `CRM_JWT_SECRET` / `CRM_API_KEY`, before
importing the app, and hard-asserts that the engine is not pointing at `crm.db`, so no test
can ever touch real data. Details and the manual walkthrough: [TESTING.md](TESTING.md).

---

## 6. Layout

```
CRM_Assessment/        repo root, created by git clone — no crm/ subfolder inside it
  main.py              the whole backend: models, auth, endpoints, reports (35 routes)
  seed.py              4 users (1 Admin + 3 RMs)
  seed_leads.py        36 demo leads (12 per RM) — the shipped crm.db already holds 41
  backup.py            safe online backup + integrity check -> backups/
  conftest.py          temp-DB guard and shared fixtures
  test_step7..11.py    backend suites (276 tests)
  test_frontend.py     static-asset and contract tests (19)
  real_data_check*.py  one-off verification scripts run against a copy, never crm.db
  static/
    index.html         single page shell
    css/reference.css  theme tokens and shell (untouched)
    css/app.css        layout and component styling
    js/api.js          fetch wrapper, token storage, error surface
    js/ui.js           small formatters/DOM helpers
    js/app.js          hash router + nav
    js/pages/          common, dashboard, leads, lead-detail, reports, logs, notifications
  .env.example         documented config template (committed)
  .env                 your local values — NOT committed, NOT zipped
  requirements.txt     pinned direct dependencies, app + tests
  README.md · DEPLOYMENT.md · API.md · DATABASE.md · TESTING.md
```

## 7. Documentation

- [DEPLOYMENT.md](DEPLOYMENT.md) — install, seed, env vars, run, backup/restore, production notes, troubleshooting
- [API.md](API.md) — every endpoint: auth, parameters, request bodies, responses, status codes, examples
- [DATABASE.md](DATABASE.md) — 7 tables, columns, types, indexes, relationships, enum values
- [TESTING.md](TESTING.md) — what was executed, results, isolation proof, live-data reconciliation, manual checklist

## 8. Known scope limits (deliberate, not bugs)

- **Meta/Google are request-shape prototypes, not live OAuth.** Real lead-gen ads need an
  approved Meta app and a verified public HTTPS domain, which the assessment window allows
  only as a "working prototype". The webhook endpoints accept Meta's and Google's actual
  payload shapes, convert them, and are exercised by automated tests.
- **No SMTP server.** The reset token is printed to the server console and, in demo mode,
  returned on screen (`RETURN_RESET_TOKEN`). Set it to `0` for production behaviour.
- **Deleting the newest lead lets the next new lead reuse that Lead ID** (`max(id) + 1`);
  audit history for the deleted lead is kept.
- **Search is a substring match**, so "Neha" also returns "Sneha Kulkarni".
- **SQLite and bcrypt run in-process** — right size for this demo, not a multi-instance setup.
- **A failed login attempt is not rate-limited.** The API-key intake is the guarded surface;
  adding per-IP throttling to `/auth/login` is the first thing to do before a public deploy.
