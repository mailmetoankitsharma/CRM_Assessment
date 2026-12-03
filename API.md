# API Documentation

FastAPI service, `main.py`, **35 endpoints**. Base URL is the origin you serve it on —
locally `http://localhost:8000`. Live, executable docs: `/docs` (Swagger) and `/redoc`,
machine-readable spec at `/openapi.json`.

---

## 1. Conventions

**Two authentication schemes.**

| Scheme | Header | Applies to |
|---|---|---|
| JWT bearer | `Authorization: Bearer <access_token>` | Everything except `/health`, `/auth/login`, `/auth/forgot-password` and the intake endpoints |
| Static API key | `X-API-Key: <CRM_API_KEY>` | `POST /api/leads`, `/api/webhooks/meta`, `/api/webhooks/google` only |

Tokens are HS256 JWTs (`sub` = user id) that expire after **8 hours** (`TOKEN_HOURS`).
There is no refresh token; the user logs in again. A reset token is signed with a
*different* derived key (`CRM_JWT_SECRET + "-password-reset"`), so it can never be replayed
as a login token — and a login token can never reset a password.

**Roles.** `admin` sees every lead. `rm` sees only leads where `owner_id` is their own id.
This is applied server-side by `visible_leads()` on every read, report, reminder and export,
so no query parameter can widen an RM's scope. Attempts to reach someone else's lead return
**403 Access denied**; the response never leaks whether the lead exists.

**Errors** are FastAPI's standard body:

```json
{ "detail": "Duplicate lead: LD-0007 already has this mobile or email" }
```

| Code | Meaning here |
|---|---|
| `400` | Well-formed request the business rules refuse (empty patch body, lead already closed, already in this status, `date_from` after `date_to`, lead already with that RM) |
| `401` | Missing/invalid/expired token, wrong credentials, wrong or absent API key |
| `403` | Valid token, wrong role, or lead belongs to another RM ("Admin only" on admin routes) |
| `404` | No such lead / RM / notification (another user's notification id is deliberately a 404) |
| `409` | Duplicate mobile or email |
| `422` | Validation failed (field rules, unknown fields, bad stage/deal-value combination, unreadable webhook payload) |
| `201` | Created — `POST /leads`, the three intake routes, `POST /leads/{id}/activities` |

**Timestamps** are stored and returned in UTC, ISO-8601 (`2026-12-03T16:51:53.464787`), and
the frontend renders them in the browser's locale. **Dates** (`date_from`, `date_to`) are
`YYYY-MM-DD` and cover whole days inclusive, compared as `[date_from 00:00, date_to+1d 00:00)`.

**Pagination envelope** (`/leads`, `/admin/audit-log`, `/notifications`,
`/leads/{id}/activities`):

```json
{ "total": 41, "page": 1, "limit": 10, "items": [ ... ] }
```

`total` counts the filtered set, not the page. `page` ≥ 1, `limit` 1–100.

**Unknown body fields are rejected**, not ignored: every write model is
`extra="forbid"`. That is what stops a client from sneaking `status` or `owner_id` into
`PATCH /leads/{id}`.

---

## 2. Endpoint index

| # | Method | Path | Auth | Purpose |
|---|---|---|---|---|
| 1 | GET | `/health` | public | liveness probe |
| 2 | POST | `/auth/login` | public | email + password → bearer token |
| 3 | GET | `/auth/me` | Bearer | who the token belongs to |
| 4 | GET | `/leads` | Bearer | filtered, sorted, paged lead list |
| 5 | GET | `/leads/{id}` | Bearer | one lead |
| 6 | POST | `/leads` | Admin | add a lead (same pipeline as the API) |
| 7 | PATCH | `/leads/{id}` | Admin | edit contact fields |
| 8 | DELETE | `/leads/{id}` | Admin | delete a lead, keep the audit trail |
| 9 | PATCH | `/leads/{id}/assign` | Admin | reassign to another RM |
| 10 | PATCH | `/leads/{id}/status` | Bearer | move stage / convert / lose |
| 11 | PATCH | `/leads/{id}/followup` | Bearer | set or clear the next follow-up |
| 12 | POST | `/leads/{id}/activities` | Bearer | log a note / call / meeting |
| 13 | GET | `/leads/{id}/activities` | Bearer | paged activity feed |
| 14 | GET | `/leads/{id}/history` | Bearer | audit trail for one lead |
| 15 | GET | `/dashboard` | Bearer | KPI summary for what you may see |
| 16 | GET | `/reminders` | Bearer | missed / today / upcoming follow-ups |
| 17 | GET | `/notifications` | Bearer | own notifications + unread count |
| 18 | PATCH | `/notifications/{id}/read` | Bearer | mark one read |
| 19 | POST | `/auth/forgot-password` | public | issue a reset token |
| 20 | POST | `/auth/reset-password` | public | spend a reset token |
| 21 | GET | `/admin/rms` | Admin | RMs and their auto-assign state |
| 22 | PATCH | `/admin/rms/{rm_id}/auto-assign` | Admin | put an RM in/out of the rotation |
| 23 | GET | `/admin/dashboard` | Admin | all-lead KPIs + by source + by RM |
| 24 | GET | `/admin/reports/sources` | Admin | leads / conversions / value by source |
| 25 | GET | `/admin/reports/campaigns` | Admin | same by campaign |
| 26 | GET | `/admin/reports/rm-performance` | Admin | per-RM scoreboard |
| 27 | GET | `/admin/reports/funnel` | Admin | count per stage, in pipeline order |
| 28 | GET | `/admin/reports/timeline` | Admin | leads and conversions per day/week/month |
| 29 | GET | `/admin/leads/export` | Admin | CSV of the filtered leads |
| 30 | GET | `/admin/audit-log` | Admin | every change, newest first |
| 31 | GET | `/admin/api-logs` | Admin | intake call log |
| 32 | GET | `/admin/failed-integrations` | Admin | rejected intake payloads |
| 33 | POST | `/api/leads` | X-API-Key | generic website / landing-page intake |
| 34 | POST | `/api/webhooks/meta` | X-API-Key | Meta lead-gen ad payload |
| 35 | POST | `/api/webhooks/google` | X-API-Key | Google Ads (Sheets/App Script) payload |

---

## 3. Health and auth

### `GET /health`
No auth. `{"status": "ok"}`.

### `POST /auth/login`
`Content-Type: application/x-www-form-urlencoded` (OAuth2 password form; Swagger's Authorize
button uses this route).

```
username=admin@crm.com&password=Admin@123
```

`username` carries the **email**. Exact match, case-sensitive.

**200** → `{"access_token": "eyJhbGci...", "token_type": "bearer"}`
**401** → `{"detail": "Wrong email or password"}` — identical for an unknown email and a
wrong password, so the endpoint cannot be used to enumerate accounts.

```bat
curl -X POST http://localhost:8000/auth/login -d "username=rm1@crm.com&password=Rm1@12345"
```

### `GET /auth/me`
Bearer. → `{"id": 2, "name": "RM One", "email": "rm1@crm.com", "role": "rm"}`.
Used by the frontend on load to pick which nav to render.

### `POST /auth/forgot-password`
Public. Body `{"email": "rm1@crm.com"}` (3–254 chars, no extra fields).

Always **200** with `{"message": "If this email is registered, a password reset link has been sent"}`.
When the email exists, a token is also printed to the server console, and while
`RETURN_RESET_TOKEN=1` the response carries `"reset_token": "<jwt>"` so the demo works
without SMTP. Token lives **30 minutes** and is **single-use**.

### `POST /auth/reset-password`
Public. Body `{"token": "<jwt>", "new_password": "NewPass@2026"}`.
Password rules: at least 8 characters, at most 72 bytes (bcrypt's limit).
**200** → `{"message": "Password updated. You can now log in"}`.
**400** `Invalid or expired reset token` for a bad signature, wrong purpose, expiry, unknown
user, or a token already spent (the token embeds a SHA-256 fingerprint of the old password
hash and that hash has now changed).

---

## 4. Reading leads

### `GET /leads`
Bearer. Admin gets all leads; an RM gets only their own.

| Query | Default | Rules |
|---|---|---|
| `page` | 1 | ≥ 1 |
| `limit` | 10 | 1–100 |
| `search` | — | ≤ 100 chars, case-insensitive substring on name, mobile, email, `lead_code`; `%` and `_` are escaped so they search literally |
| `status` | — | exact stage name |
| `source` | — | exact source |
| `campaign` | — | exact campaign |
| `owner_id` | — | integer RM id (Admin filter; for an RM it can only ever confirm their own id) |
| `date_from` / `date_to` | — | `YYYY-MM-DD` on `created_at`; if `date_from > date_to` → **400** |
| `followup` | — | `missed` \| `today` \| `upcoming` — open leads only, buckets never overlap |
| `sort_by` | `created_at` | `created_at` \| `name` \| `status` \| `lead_code` |
| `order` | `desc` | `asc` \| `desc` |

Secondary sort key is `id` ascending, so paging is stable when values tie. Filters combine
with AND; multiple `status` values need multiple calls.

**Lead object** (returned by every lead endpoint — real row from the demo database):

```json
{
  "id": 12, "lead_code": "LD-0012", "name": "Bhavna Pandya", "mobile": "6126704542",
  "email": "bhavna.pandya@yahoo.com", "source": "Social Media",
  "campaign": "LinkedIn Outreach", "status": "Contacted", "owner_id": 4,
  "deal_value": null, "lost_reason": null, "next_followup": "2026-12-02T17:00:00",
  "contacted_at": "2026-10-24T09:00:13.334605", "converted_at": null,
  "created_at": "2026-10-22T09:00:13.334605"
}
```

```bat
curl "http://localhost:8000/leads?followup=missed&limit=5" -H "Authorization: Bearer <token>"
```

### `GET /leads/{lead_id}`
Bearer. → the lead object. **404** if it does not exist, **403** if an RM does not own it.
This is the route that proves server-side isolation: typing another RM's lead id straight
into the URL is refused by the API, not merely hidden by the UI.

---

## 5. Creating and editing leads

### `POST /leads` (Admin)
```json
{ "name": "Rahul Mehta", "mobile": "+91 98765 43210",
  "email": "Rahul@Example.com", "source": "Website", "campaign": "Contact Us Form" }
```

| Field | Required | Rule applied | Stored as |
|---|---|---|---|
| `name` | yes | non-empty after trim | trimmed text |
| `mobile` | yes | non-digits stripped; 11–12 digits lose a leading `0`/`91`; result must match `[6-9]\d{9}` | 10 digits |
| `email` | no | blank → `null`; otherwise trimmed, lower-cased, `x@y.z` shape | lower-case |
| `source` | yes | one of `Meta Ads`, `Google Ads`, `Website`, `Landing Page`, `Social Media`, `Manual` | as given |
| `campaign` | no | free text | as given |

Then: duplicate check on mobile, then email → **409**; round-robin picks the next active RM
and the lead is stored `status="Assigned"` with `owner_id` set (`"New Lead"` + `owner_id=null`
only when every RM is switched off); `lead_code` = `LD-<max(id)+1:04d>`; the audit trail gets
one `created` row per field that has a value (`NULL` → initial value, `lead_code` and
`created_at` included) plus an `assigned` row for the round-robin owner (actor = the admin);
every admin gets a notification.

**201** → the lead object. **422** on any rule above. **403** for an RM token.

### `PATCH /leads/{id}` (Admin)
Any subset of the five contact fields. Empty object → **400** `Send at least one field to
change`. `status`, `owner_id`, `deal_value`, `lost_reason`, timestamps are **not** accepted
here — extra fields → **422**. The patch is merged onto the current row and the *whole*
result is re-validated with the `LeadIn` rules, then duplicate-checked against every **other**
lead (**409**). Each changed field gets its own audit row. → **200** lead object.

### `DELETE /leads/{id}` (Admin)
Snapshots the lead **before** removing it: one `audit_log` row per field that had a value
(previous value → `NULL`, `lead_code` and `created_at` included), then the activities are
deleted too. → `{"message": "Lead LD-0007 deleted"}`. History survives because
`audit_log.lead_id` deliberately has no foreign key. **404** if absent.

### `PATCH /leads/{id}/assign` (Admin)
`{"owner_id": 3}` → **200** lead object. **404** if the target user is missing or is not an
RM; **400** `Lead is already assigned to this RM`. If the lead was `New Lead` it becomes
`Assigned`. Audit row on `owner_id`.

---

## 6. Working a lead (RM actions)

All four take any valid bearer token; the lead must belong to the RM (Admin may act on any).

### `PATCH /leads/{id}/status`
```json
{ "status": "Converted", "deal_value": 250000 }
```

| Target | Extra field | Rules |
|---|---|---|
| `Converted` | `deal_value` **required** | `> 0`, `≤ 1e12`; sets `converted_at = now`, clears `next_followup` |
| `Lost` | `lost_reason` **required** | one of `Not Interested`, `No Response`, `Investment Deferred`, `Competitor Selected`, `Not Eligible`, `Other`; clears `next_followup` |
| The other 6 stages | neither | `lost_reason`/`deal_value` present → **422** |

Allowed `status` values (`Literal`, so a typo is a **422**): `Assigned`, `Contact Attempted`,
`Contacted`, `Interested`, `Follow-up Required`, `Negotiation/Documentation`, `Converted`,
`Lost`. `New Lead` is not settable by hand — it only exists before assignment.

State rules: same status → **400** `Lead is already in this status`; a lead in `Converted` /
`Lost` may only be reopened by Admin (**400** for an RM). Entering any contacted stage
(`Contacted`, `Interested`, `Follow-up Required`, `Negotiation/Documentation`, `Converted`)
stamps `contacted_at` once and never rewrites it. Moving off `Converted`/`Lost` clears the
matching `deal_value`/`converted_at`/`lost_reason`. Every change is audited field by field.

### `PATCH /leads/{id}/followup`
`{"next_followup": "2026-12-06T10:30:00"}` — **required key**; send `null` to clear it.
Value must be in the future (timezone-aware input is converted to UTC) or **422**; on a
closed lead → **400** `Cannot set a follow-up on a closed lead`. → **200** lead object.

### `POST /leads/{id}/activities`
`{"type": "note" | "call" | "meeting", "text": "..."}` — text trimmed, non-empty, ≤ 2000
characters. **201** →

```json
{ "id": 3, "lead_id": 12, "user_id": 2, "user_name": "RM One", "type": "call",
  "text": "Spoke to client", "created_at": "2026-12-03T16:51:53.464787" }
```

Activities are not audited separately — the row is the record.

### `GET /leads/{id}/activities`
`page`, `limit` (1–100). → pagination envelope of the object above, newest first, joined
with the author's name.

---

## 7. Audit trail

### `GET /leads/{id}/history`
Bearer, owner-only for RMs. → flat array, newest first:

```json
{ "id": 4, "lead_id": 41, "lead_code": "LD-0041", "user_id": 1, "user_name": "Admin",
  "action": "updated", "field": "owner_id", "old_value": "4", "new_value": "3",
  "created_at": "2026-12-03T16:19:02.083355" }
```

`action` ∈ `created`, `assigned`, `updated`, `deleted`. `user_name` reads
`"API / System"` when `user_id` is null (an intake-API lead). Every row carries a `field`.
`updated` covers the 12 editable columns — `name`, `mobile`, `email`, `source`, `campaign`,
`status`, `owner_id`, `deal_value`, `lost_reason`, `next_followup`, `contacted_at`,
`converted_at`. `created` and `deleted` are full snapshots of those plus the immutable
`lead_code` and `created_at`, and skip fields that were empty.

### `GET /admin/audit-log`
Admin. `page`, `limit` (1–100, default 20) → envelope, newest first, across all leads.

---

## 8. Lead-intake API

`X-API-Key` compared with `hmac.compare_digest`; the key comes from `CRM_API_KEY`.
All three routes write a row to `api_logs` for **every** call including the 401s, and, except
for a bad key, a row to `failed_integrations` on any rejection. Payloads are accepted as
loose JSON so the app can do its own validation and still log the failure — a schema error
caught by FastAPI first would leave the log empty.

### `POST /api/leads`
```bat
curl -X POST http://localhost:8000/api/leads -H "Content-Type: application/json" -H "X-API-Key: crm-demo-key-123" -d "{\"name\":\"Rahul Mehta\",\"mobile\":\"9876500001\",\"email\":\"rahul.api@gmail.com\",\"source\":\"Website\",\"campaign\":\"Contact Us Form\"}"
```

**201** → `{"status": "created", "lead_code": "LD-0042", "assigned_to": 3}`.
**401** invalid or missing key · **422** field rules failed (`detail` lists every field) ·
**409** duplicate, and the caller is told only `"Duplicate lead"` — the existing lead's code
is kept out of the response so an outside form cannot probe the database.
Same `add_lead()` path as the Admin form: duplicate check, round-robin, audit, notification.

### `POST /api/webhooks/meta`
Expects Meta's lead-gen notification: `entry[0].changes[0].value.field_data[]` of
`{name, values[]}`, read for `full_name`, `phone_number`, `email`, plus
`value.campaign_name`. `source` is forced to `Meta Ads`.

### `POST /api/webhooks/google`
Expects a Google Ads / App Script body: `user_column_data[]` of `{column_id, string_value}`
read for `FULL_NAME`, `PHONE_NUMBER`, `EMAIL`, plus top-level `campaign_name`. `source` is
forced to `Google Ads`.

Both mappers are 6-line functions — that is the only difference from `POST /api/leads`, so
validation, duplicates, logging and assignment behave identically for every channel.

### `GET /admin/api-logs` (Admin)
`limit` 1–200, default 50 → newest first:
`{"id", "endpoint", "method", "status_code", "ip", "created_at"}`.

### `GET /admin/failed-integrations` (Admin)
`limit` 1–200, default 50 → `{"id", "channel", "payload", "error", "created_at"}`, payload
truncated to 2000 characters, error to 500. Only for authorised senders whose lead was
rejected — a wrong-key call appears in `api_logs`, never here.

---

## 9. Dashboards and reports

Reports are computed from the database on every call, so a stage change moves the numbers
immediately. There is no cache to invalidate.

### `GET /dashboard` (Bearer)
KPIs over exactly the leads that user may see — Admin all, an RM their own.

```json
{ "total_leads": 41, "new": 0, "assigned": 11, "contacted": 5, "interested": 6,
  "converted": 6, "lost": 3, "deals_closed": 6, "total_deal_value": 3100000.0,
  "conversion_rate": 14.63,
  "followups": {"missed": 19, "today": 0, "upcoming": 2, "pending": 21},
  "by_status": { "New Lead": 0, "Assigned": 11, "Contact Attempted": 3, "Contacted": 5,
    "Interested": 6, "Follow-up Required": 4, "Negotiation/Documentation": 3,
    "Converted": 6, "Lost": 3 } }
```

(Live values from the demo database on 2026-12-03, recomputed on every call.)

`by_status` always carries all 9 stages (zeros included) in pipeline order, which is what
keeps the frontend charts stable. `conversion_rate` = `converted / total × 100`, rounded to
2 dp, `0.0` when there are no leads.

### `GET /admin/dashboard` (Admin)
The same object plus:

```json
"by_source": [ {"name": "Google Ads", "leads": 12, "converted": 1, "lost": 0,
                "deal_value": 250000.0, "conversion_rate": 8.33},
               {"name": "Social Media", "leads": 10, "converted": 3, "lost": 1,
                "deal_value": 2000000.0, "conversion_rate": 30.0} ],
"by_rm": [ { "rm_id": 2, "rm_name": "RM One", "leads": 13, "converted": 2, "lost": 1,
             "deal_value": 750000.0, "conversion_rate": 15.38, "missed_followups": 6,
             "avg_minutes_to_contact": 240.0, "not_contacted": 5 },
           { "rm_id": 3, "rm_name": "RM Two", "leads": 15, "converted": 2, "lost": 1,
             "deal_value": 1500000.0, "conversion_rate": 13.33, "missed_followups": 6,
             "avg_minutes_to_contact": 1145.0, "not_contacted": 6 } ]
```

`by_rm` has one row per RM: 13 / 15 / 13 leads, and the three deal values sum to the
dashboard's `total_deal_value` of ₹3,100,000.

Rows are ordered by lead count descending, then name. A missing/null campaign or source
groups under `"(none)"`. `avg_minutes_to_contact` is the mean of
`contacted_at − created_at` over that RM's leads that were ever contacted, 2 dp, and `null`
when none has been.

### `GET /admin/reports/sources` · `GET /admin/reports/campaigns`
Just the `by_source` shape for that dimension.

### `GET /admin/reports/rm-performance`
Just the `by_rm` shape, ordered by RM id. The Logs page uses it for the RM cards, so the
auto-assign toggle and the performance numbers sit side by side.

### `GET /admin/reports/funnel`
`[{"stage": "New Lead", "count": 0}, ...]` — all 9 stages in pipeline order. Equals
`/dashboard`'s `by_status`, and the two are asserted equal in the suite.

### `GET /admin/reports/timeline`
`group` = `day` (default) | `week` | `month` → `[{"period": "2026-10-12", "leads": 3,
"converted": 1}, ...]` ascending. Period keys: `%Y-%m-%d`, `%Y-W%W`, `%Y-%m`. Bucketed on
`created_at`, so it shows intake, not stage movement.

### `GET /admin/leads/export`
Admin. Accepts the same filters as `GET /leads` (`search`, `status`, `source`, `campaign`,
`owner_id`, `date_from`, `date_to`, `followup`) but **no paging** — it exports the whole
filtered set, newest first. `text/csv`, `Content-Disposition: attachment; filename="leads.csv"`.
14 columns:

```
Lead ID, Name, Mobile, Email, Source, Campaign, Status, Assigned RM, Deal Value,
Lost Reason, Next Follow-up, Contacted At, Converted At, Created At
```

Timestamps are ISO-8601 UTC, missing values are blank, and a value starting with `=`, `+`,
`-`, `@`, tab or CR is prefixed with `'` so a spreadsheet cannot execute it as a formula.
An RM calling it receives only their own rows — same isolation, same function.

---

## 10. Notifications and reminders

### `GET /notifications` (Bearer)
`page`, `limit` (1–100), `unread_only` (default `false`). Response adds a field:

```json
{ "total": 1, "unread": 1, "page": 1, "limit": 10,
  "items": [ { "id": 1, "user_id": 1, "lead_id": 41,
               "message": "New lead LD-0041: Akash Dubey (Social Media)", "is_read": false,
               "created_at": "2026-12-03T16:18:44.867770" } ] }
```

`unread` is always the true unread count for that user, even with `unread_only=false`.
A user only ever sees their own notifications.

### `PATCH /notifications/{id}/read` (Bearer)
→ the updated object. Someone else's notification id returns **404**, not 403, so ids are
not enumerable.

### `GET /reminders` (Bearer)
`{"missed": {"count": 19, "items": [lead, ...]}, "today": {"count": 0, "items": []},
"upcoming": {"count": 2, "items": [lead, ...]}}` (Admin's view of the live data).
Items ordered by `next_followup` ascending, capped at **50** per bucket (`REMINDER_LIMIT`)
while `count` stays exact — the UI prints "+N more in the leads list" from that difference.
Only open leads with a follow-up date appear; the buckets are `before now`, `the rest of
today`, `from tomorrow`.

---

## 11. Admin team management

### `GET /admin/rms`
`[{"id": 2, "name": "RM One", "email": "rm1@crm.com", "auto_assign": true}, ...]` ordered by id.

### `PATCH /admin/rms/{rm_id}/auto-assign`
`enabled` is a plain parameter — send it as a query string (`?enabled=false`) or a JSON body,
not in a form field. → `{"id": 2, "name": "RM One", "auto_assign": false}`.
**404** if the id is not an RM. Turning an RM off stops new round-robin assignments only;
leads already held stay with them and stay visible to them.

---

## 12. Removed

`GET /admin/ping` — a throwaway route that only returned `{"message": "Hello Admin <name>"}`
to prove the role check. Not used by the frontend or any test; deleted. `require_admin` is
still exercised on 16 other routes, so the role check itself remains covered.
