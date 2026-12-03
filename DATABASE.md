# Database Structure

One SQLite file, `crm.db`, **7 tables**, created by SQLAlchemy on import
(`Base.metadata.create_all(engine)`). No migration tool is part of the demo — the schema is
declared in `main.py`, which is the single source of truth; the DDL below was read back out
of the live file.

Engine setup: `create_engine(DATABASE_URL, connect_args={"check_same_thread": False})`,
because FastAPI serves requests from a threadpool and SQLite's default binding is one thread.

Current contents (2026-12-03): 4 users · 41 leads · 4 audit rows · 1 notification ·
6 api_logs · 2 failed_integrations · 0 activities.

```
users 1───∞ leads 1───∞ activities
  │            │            │
  │            └──∞ audit_log (no FK on lead_id, by design)
  └──∞ notifications
          api_logs, failed_integrations  (standalone call logs)
```

---

## 1. `users` — Admin and RMs

```sql
CREATE TABLE users (
    id            INTEGER NOT NULL PRIMARY KEY,
    name          VARCHAR NOT NULL,
    email         VARCHAR NOT NULL UNIQUE,
    password_hash VARCHAR NOT NULL,
    role          VARCHAR NOT NULL,
    auto_assign   BOOLEAN
);
```

| Column | Type | Notes |
|---|---|---|
| `id` | INTEGER | rowid primary key, auto-assigned |
| `name` | VARCHAR | shown in the UI and in audit/activity rows |
| `email` | VARCHAR | **login identifier**, unique. Compared exactly, so stored and typed lower-case |
| `password_hash` | VARCHAR | bcrypt hash (60 chars, `$2b$` prefix). The plaintext password is never stored, logged or returned by any endpoint |
| `role` | VARCHAR | `"admin"` \| `"rm"` — checked by `require_admin` and `visible_leads` |
| `auto_assign` | BOOLEAN | in the round-robin pool? `True` for all 4 seeded users; the Admin toggles it from the Logs page |

Rows: 1 Admin (`admin@crm.com`), RM One/Two/Three (ids 2/3/4).

---

## 2. `leads` — the core table

```sql
CREATE TABLE leads (
    id            INTEGER NOT NULL PRIMARY KEY,
    lead_code     VARCHAR NOT NULL UNIQUE,
    name          VARCHAR NOT NULL,
    mobile        VARCHAR NOT NULL,
    email         VARCHAR,
    source        VARCHAR,
    campaign      VARCHAR,
    status        VARCHAR,
    owner_id      INTEGER REFERENCES users(id),
    deal_value    FLOAT,
    lost_reason   VARCHAR,
    next_followup DATETIME,
    contacted_at  DATETIME,
    converted_at  DATETIME,
    created_at    DATETIME
);
CREATE INDEX ix_leads_mobile ON leads (mobile);
CREATE INDEX ix_leads_email  ON leads (email);
```

| Column | Type | Null | Meaning |
|---|---|---|---|
| `id` | INTEGER | no | internal key used in URLs. `lead_code` is the human label |
| `lead_code` | VARCHAR | no | `LD-0001` … unique, built as `LD-{max(id)+1:04d}`, so codes stay 4-wide and gap-free for the demo |
| `name` | VARCHAR | no | trimmed on the way in |
| `mobile` | VARCHAR | no | normalised to exactly 10 digits (`[6-9]\d{9}`), indexed — this is a duplicate-check lookup |
| `email` | VARCHAR | yes | lower-cased, indexed, second duplicate check. Empty string is stored as NULL |
| `source` | VARCHAR | yes | one of the 6 validated sources |
| `campaign` | VARCHAR | yes | free text, grouped by in reports; NULL groups as `(none)` |
| `status` | VARCHAR | yes | one of the 9 stages, default `"New Lead"` |
| `owner_id` | INTEGER | yes | FK → `users.id`, the assigned RM. NULL = unassigned |
| `deal_value` | FLOAT | yes | ₹ booked, only on `Converted`; cleared if the lead moves off that stage |
| `lost_reason` | VARCHAR | yes | only on `Lost`, one of the 6 reasons |
| `next_followup` | DATETIME | yes | upcoming follow-up; cleared automatically when a lead closes |
| `contacted_at` | DATETIME | yes | first contact, stamped once on entering a contacted stage, never rewritten |
| `converted_at` | DATETIME | yes | when the lead reached `Converted` |
| `created_at` | DATETIME | yes | intake time, `datetime.utcnow` default; drives filters, sorting and the timeline report |

**Why the two indexes:** every add/edit runs `WHERE mobile = ?` then `WHERE email = ?` before
inserting. Without them the duplicate check is a full table scan on every API lead.

**Stage values** (9, in pipeline order):

```
New Lead · Assigned · Contact Attempted · Contacted · Interested ·
Follow-up Required · Negotiation/Documentation · Converted · Lost
```

Closed (terminal) stages: `Converted`, `Lost`. RMs cannot move out of one; Admin can.

**Sources** (6, validated in `LeadIn`): `Meta Ads`, `Google Ads`, `Website`,
`Landing Page`, `Social Media`, `Manual`.

**Lost reasons** (6): `Not Interested`, `No Response`, `Investment Deferred`,
`Competitor Selected`, `Not Eligible`, `Other`.

**Live distribution:**

| Status | Count | | Source | Count |
|---|---|---|---|---|
| Assigned | 11 | | Google Ads | 12 |
| Interested | 6 | | Social Media | 10 |
| Converted | 6 | | Website | 7 |
| Contacted | 5 | | Meta Ads | 7 |
| Follow-up Required | 4 | | Landing Page | 4 |
| Negotiation/Documentation | 3 | | Manual | 1 |
| Lost | 3 | | | |
| Contact Attempted | 3 | | **Per RM** | RM One 13 · RM Two 15 · RM Three 13 |
| New Lead | 0 | | **Booked** | ₹3,100,000 |

No lead sits at `New Lead` and none is unassigned: round-robin assigned everything on arrival.

---

## 3. `activities` — notes, calls, meetings

```sql
CREATE TABLE activities (
    id         INTEGER NOT NULL PRIMARY KEY,
    lead_id    INTEGER NOT NULL REFERENCES leads(id),
    user_id    INTEGER NOT NULL REFERENCES users(id),
    type       VARCHAR NOT NULL,
    text       TEXT NOT NULL,
    created_at DATETIME
);
CREATE INDEX ix_activities_lead_id ON activities (lead_id);
```

`type` ∈ `note` \| `call` \| `meeting`. `text` trimmed, non-empty, ≤ 2000 chars (hence
`TEXT`). Written by `POST /leads/{id}/activities`, read newest-first through the lead's
detail page. Deleting a lead explicitly removes its activities in the same request. The
index exists because the feed query is always `WHERE lead_id = ? ORDER BY created_at DESC`.

---

## 4. `audit_log` — every change, permanently

```sql
CREATE TABLE audit_log (
    id         INTEGER NOT NULL PRIMARY KEY,
    lead_id    INTEGER,                 -- deliberately NOT a foreign key
    lead_code  VARCHAR,
    user_id    INTEGER REFERENCES users(id),
    action     VARCHAR NOT NULL,
    field      VARCHAR,
    old_value  TEXT,
    new_value  TEXT,
    created_at DATETIME
);
CREATE INDEX ix_audit_log_lead_id   ON audit_log (lead_id);
CREATE INDEX ix_audit_log_lead_code ON audit_log (lead_code);
```

| Column | Notes |
|---|---|
| `lead_id` / `lead_code` | the lead changed. `lead_code` is copied in as well so a deleted lead's history still reads correctly to a human |
| `user_id` | who did it. NULL means the intake API did it, which the UI renders as **"API / System"** |
| `action` | `created` · `assigned` · `updated` · `deleted` |
| `field` | which column that row describes — set on every row |
| `old_value` / `new_value` | `TEXT`, because one column has to hold a date, a number, an RM id and a name alike. Datetimes are stored ISO-8601; NULL stays NULL, which is how "cleared" is distinguished from "set to blank" |

**No foreign key on `lead_id` is a deliberate design decision, not an oversight.** An audit
trail that disappears when the row it describes is deleted is not an audit trail. So a lead
can be removed and its history stays queryable by `lead_id`/`lead_code`.

**One row per field, for all three lifecycle actions:**

| Action | Rows written | old → new |
|---|---|---|
| `created` | one per field that has a value | `NULL` → initial value |
| `updated` | one per **changed** field | previous value → new value |
| `deleted` | one per field that had a value | previous value → `NULL` |

`updated` diffs the 12 editable columns (`name`, `mobile`, `email`, `source`, `campaign`,
`status`, `owner_id`, `deal_value`, `lost_reason`, `next_followup`, `contacted_at`,
`converted_at`) — `created_at` and the immutable `lead_code` never appear in a diff.
`created` and `deleted` are full snapshots, so they additionally carry `lead_code` and
`created_at` (14 fields max). A field that is still empty is not logged: a
`NULL` → `NULL` row says nothing about what the lead contained.

Writes happen inside the same transaction as the change — via `audit_diff()` for edits and
`log_lifecycle()` for create/delete — so the change and its log commit together or not at
all. Round-robin still gets its own extra `assigned` row on top of the `created` rows,
because it is a separate decision with a separate reason. A typical manual add writes
9 `created` rows + 1 `assigned`; a full Assigned → Converted walk writes ~7.

The 41 demo leads were inserted straight into the table by `seed_leads.py`, so they have no
`created` rows at all — only changes made through the app are audited. Any audit row written
before this snapshot rule still shows `field = NULL` for `created`/`deleted`.

---

## 5. `notifications` — the bell

```sql
CREATE TABLE notifications (
    id         INTEGER NOT NULL PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    lead_id    INTEGER,                 -- no foreign key, same reason as audit_log
    message    VARCHAR NOT NULL,
    is_read    BOOLEAN NOT NULL,
    created_at DATETIME
);
CREATE INDEX ix_notifications_user_id ON notifications (user_id);
```

One row per admin per new lead. `is_read` defaults to `False`; `PATCH /notifications/{id}/read`
flips it. Read path is always `WHERE user_id = ?`, hence the index. `lead_id` is a pointer
for a deep link, not a constraint — deleting a lead must not cascade into someone's inbox.

---

## 6. `api_logs` — who called the intake API

```sql
CREATE TABLE api_logs (
    id          INTEGER NOT NULL PRIMARY KEY,
    endpoint    VARCHAR,
    method      VARCHAR,
    status_code INTEGER,
    ip          VARCHAR,
    created_at  DATETIME
);
```

Written by `write_api_log()` on every intake request, **including the 401s** from a wrong
API key — that is the trail that shows someone hammering the endpoint with a bad key.
`ip` comes from `request.client.host`. No foreign keys: these rows describe HTTP calls, not
leads, so they survive every lead delete.

## 7. `failed_integrations` — the rejected payloads

```sql
CREATE TABLE failed_integrations (
    id         INTEGER NOT NULL PRIMARY KEY,
    channel    VARCHAR,      -- "website" | "meta" | "google"
    payload    TEXT,         -- raw JSON body, truncated to 2000 chars
    error      TEXT,         -- why it was refused, truncated to 500 chars
    created_at DATETIME
);
```

Only for **authorised senders whose lead could not be accepted**: field validation failures
and duplicates. A wrong-API-key call never lands here — that list is for debugging a broken
form, and unauthenticated traffic would drown it. This is what makes "the landing page
stopped sending leads" a 10-second diagnosis instead of a guess.

---

## 8. Rules that live in the schema vs in code

| Rule | Where it is enforced |
|---|---|
| Unique email per user | **database** (`UNIQUE`) |
| Unique lead code | **database** (`UNIQUE`) |
| Not-null on names, hashes, roles, messages | **database** |
| One mobile/email across all leads | **application** (`add_lead` / `update_lead` query first) — so the API can answer `409` with a readable message instead of an integrity error |
| Stage names, source list, lost reasons, deal-value range | **application** (Pydantic `Literal` + validators → `422`) |
| Closed-stage rules, follow-up in the future | **application** → `400` / `422` |
| RM may only touch own leads | **application**, in `visible_leads()` and `get_lead_for_action()` |

SQLite's foreign keys are **declared but not enforced** by default: SQLAlchemy does not send
`PRAGMA foreign_keys=ON`, so this build relies on the application checks above (and deleting
a lead explicitly cleans up its activities). Turning enforcement on is a one-line event
listener before a real deployment, together with `alembic` for migrations.

## 9. Data conventions

- **All datetimes are UTC**, naive (`datetime.utcnow()`), stored by SQLAlchemy as
  `YYYY-MM-DD HH:MM:SS.ffffff` and serialised to the client as ISO-8601 with a `T`. The
  frontend converts to the browser's local zone. The server's own time zone never matters.
- Money is a plain `FLOAT` in rupees, no currency column — one market in this assessment.
- Enum-ish columns are `VARCHAR`, not SQLite `CHECK` constraints, so adding a stage or a
  source is a Python list edit rather than a migration.
- Nothing is hard-deleted except leads and their activities; audit history and both log
  tables are append-only.
- `is_read`, `auto_assign` are BOOLEAN; SQLite stores them as 0/1.

## 10. Inspecting the data

Read-only, so a running server is never blocked:

```bat
venv\Scripts\python.exe -c "import sqlite3;c=sqlite3.connect('file:crm.db?mode=ro',uri=True);print(c.execute('select status,count(*) from leads group by status order by 2 desc').fetchall());print(c.execute('select name,email,role from users').fetchall())"
```

Or open `crm.db` in DB Browser for SQLite — choose *Read only* if the server is running.
To walk away from a demo state safely, take a backup first (§6 of
[DEPLOYMENT.md](DEPLOYMENT.md)).
