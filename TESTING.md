# Testing Report

Every number in this report was produced by actually running the command next to it, on
2026-12-03, against this working copy. Nothing here is estimated.

---

## 1. Headline

```bat
venv\Scripts\python.exe -X utf8 -W ignore -m pytest -q
```

```
295 passed in 57.74s
```

**295 automated tests, 0 failures, 0 errors, 0 skips.** Plus a 34-check end-to-end replay of
every write the frontend performs (§4) and a reconciliation of every report against the
41 live leads (§5).

Re-run after the secrets moved to `.env` with no code fallback: `66 passed in 20.05s`
(`test_step9` + `test_frontend` + `test_step10`) and `295 passed in 82.44s` for the whole
suite — the fixtures supply their own throwaway `CRM_JWT_SECRET` / `CRM_API_KEY`, so the
result does not depend on a local `.env` existing.

Re-run after the audit trail was widened to snapshot every field on create and delete:
`295 passed in 87.74s`, plus `34/34 PASS` on the end-to-end replay again (§4). Test **count**
is unchanged — the two audit tests were rewritten to assert the new rows, no test was added
or dropped.

`-X utf8` is not decoration: on a Windows cp1252 console some tests carrying ₹/accented
characters die inside the codec instead of on behaviour. `-W ignore` silences SQLAlchemy/
pytest deprecation noise so the summary line is readable.

---

## 2. The test database can never be your data

`conftest.py` runs before `main` is imported:

```python
_TMP = Path(tempfile.mkdtemp(prefix="crm_test_"))
os.environ["DATABASE_URL"] = "sqlite:///" + _DB_FILE.as_posix()
...
assert Path(main.engine.url.database).resolve() == _DB_FILE.resolve(), \
    "main.py is not using DATABASE_URL. Refusing to run against a real database."
```

and the `fresh_db` fixture re-asserts it before every single test. `atexit` removes the temp
folder. It also sets its own `CRM_JWT_SECRET` / `CRM_API_KEY`, because the app now refuses to
import without them. Each test starts from the same seed: 4 users, 36 assigned leads + 1
unassigned (`LD-0037`), fixed timestamps so date-boundary assertions are deterministic.

**Proof that `crm.db` carries no test data** — MD5, size and per-table row counts recorded
before and after:

```
before this round    5251ec59a745025273af748386724b60   73728 bytes   41 leads
after 295-test run   2c931c985b7d2cd72f77d7143fd3c333   73728 bytes   41 leads
after 34-check replay + report read   2c931c985b7d2cd72f77d7143fd3c333   73728   41 leads
```

The **file** hash moved between the two lines; the **data** did not. Every row of every table
is identical (41 leads · 4 `audit_log` rows · 1 notification · 6 `api_logs` ·
2 `failed_integrations` · 0 activities · 4 users, same values, content digest
`677b4b329a2bfdef474fafd3d978659c`) and the size is unchanged, so nothing was inserted,
edited or deleted. SQLite rewrote pages without changing contents (header change counter
`33`), timestamped 22:47:18 — i.e. **before** either of the runs above, so it was not caused
by this round; the likely author is the app process that was already running, committing a
transaction that settled to the same values. I cannot prove which from the file alone, so it
is reported rather than explained away. It cannot have been the suite: `conftest.py` aborts
if the engine is not the temp file. The line to re-check it any time:

```bat
venv\Scripts\python.exe -c "import hashlib;print(hashlib.md5(open('crm.db','rb').read()).hexdigest())"
```

---

## 3. What the 295 tests cover

Counts are `pytest --collect-only` per file; the parenthesised names are real tests.

### `test_step7.py` — 90 · schema, auth, isolation, intake, filters, admin editing
The foundation suite (steps 1–7): table shape, login and role checks, `GET /leads` isolation,
validation, round-robin, the API-key intake, and admin edit/delete/reassign.
- **Isolation:** `test_rm_sees_only_own_leads`, `test_filters_cannot_break_rm_isolation`,
  `test_search_respects_rm_isolation`, `test_rm_lead_access_rules`,
  `test_rm_blocked_from_admin_actions_before_existence_check`, `test_rm_cannot_delete`,
  `test_rm_sort_only_own`, `test_no_token_is_401`, `test_bad_token_and_bad_logins`.
- **Intake:** `test_lead_api_end_to_end`, `test_add_lead_round_robin_duplicates_validation`,
  `test_round_robin_skips_disabled_rm`.
- **Search/filter edge cases:** `test_search_wildcards_are_literal` (`%` and `_` searched as
  text), `test_search_neha_matches_neha_and_sneha` (documented substring behaviour),
  `test_filter_empty_value_is_ignored`, `test_search_too_long`, `test_date_errors`,
  `test_date_filter_with_rm_isolation`, `test_pagination`, `test_sort_status_with_tiebreak`.
- **Admin edit rules:** `test_edit_cannot_touch_protected_fields`,
  `test_edit_is_all_or_nothing`, `test_edit_own_values_is_not_a_duplicate`,
  `test_edit_can_clear_email_and_campaign`, `test_reassign_moves_visibility`,
  `test_reassign_ignores_auto_assign_switch`, `test_deleted_lead_mobile_and_email_can_be_reused`.
- **App integrity:** `test_routes_are_not_duplicated`, `test_openapi_loads`,
  `test_real_login_endpoint_for_all_users`.

### `test_step8.py` — 105 · stage walk, follow-ups, activities
The RM working day, and the stage machine's rules.
- **Assignment-requirement scenarios 4–6:** `test_assignment_test_4_rm_updates_and_admin_sees`,
  `test_assignment_test_5_conversion_is_visible_to_admin`,
  `test_assignment_test_6_admin_still_sees_everything`.
- **Stage rules:** `test_status_walk_and_contacted_at_rules`,
  `test_convert_with_deal_value_sets_date_and_admin_sees_it`,
  `test_converted_requires_a_positive_deal_value`, `test_lost_requires_a_valid_reason_and_no_deal_value`,
  `test_lost_with_each_allowed_reason`, `test_deal_value_and_lost_reason_only_with_closing_status`,
  `test_rm_cannot_change_a_closed_lead`, `test_admin_can_reopen_a_converted_lead`,
  `test_admin_can_switch_between_lost_and_converted`, `test_closing_clears_followup_and_keeps_first_contact_time`,
  `test_existing_contact_time_is_never_overwritten`, `test_jumping_straight_to_interested_marks_contact`,
  `test_lost_does_not_mark_as_contacted`, `test_status_endpoint_cannot_change_other_fields`.
- **Follow-ups:** `test_followup_in_the_past_is_422`, `test_followup_can_be_cleared`,
  `test_followup_on_closed_lead_is_400`, `test_followup_timezone_is_converted_to_utc`.
- **Activities:** `test_rm_logs_note_call_and_meeting`, `test_activity_text_limit_and_special_characters`,
  `test_notes_are_allowed_on_closed_leads`, `test_deleting_a_lead_deletes_its_activities`,
  `test_activity_lists_are_per_lead_and_per_rm`.
- **Isolation again, on write paths:** `test_rm_cannot_touch_other_leads`,
  `test_old_owner_loses_write_access_after_reassign`, `test_history_follows_the_lead_when_reassigned`,
  `test_missing_lead_is_404_for_everyone`, `test_non_integer_lead_id_is_422`.

### `test_step9.py` — 16 · audit trail
`test_creating_a_lead_is_logged_with_owner`, `test_status_change_logs_who_when_old_and_new`,
`test_conversion_logs_deal_value_and_date`, `test_edit_logs_only_fields_that_changed`,
`test_edit_with_same_values_logs_nothing`, `test_delete_is_logged_and_survives_in_admin_log`,
`test_reassign_logs_old_and_new_owner`, `test_followup_set_and_clear_are_logged`,
`test_lead_from_api_is_logged_as_system`, `test_rejected_requests_leave_no_log`,
`test_nothing_is_overwritten_history_is_a_chain`, `test_history_access_rules`.
`test_creating_a_lead_is_logged_with_owner` asserts the create snapshot is 9 rows
(`lead_code` + 7 populated fields + `created_at`) each with `old_value = NULL`, plus the
separate `assigned` row, and that an unset `deal_value` writes nothing.
`test_delete_is_logged_and_survives_in_admin_log` asserts the 10 rows LD-0004 leaves behind,
field by field (`name` = `Client 04`, `status` = `Lost`, `lost_reason` = `Not Interested`,
`created_at` = `2026-10-04T10:00:00`, …), every one with `new_value = NULL`.

### `test_step10.py` — 31 · dashboards, reports, CSV
`test_admin_dashboard_matches_the_data`, `test_numbers_follow_the_data`,
`test_dashboard_equals_lead_list_for_every_stage`, `test_funnel_follows_the_stage_order`,
`test_source_and_campaign_reports`, `test_rm_performance_and_speed_to_contact`,
`test_timeline_default_and_invalid_group`, `test_followup_buckets`,
`test_rm_dashboard_shows_only_own_numbers`, `test_rm_cannot_open_admin_reports`,
`test_empty_rm_gives_zeros_not_errors`, `test_export_has_every_lead_with_correct_columns`,
`test_export_respects_filters`, `test_export_neutralises_spreadsheet_formulas`,
`test_login_required`.

### `test_step11.py` — 34 · notifications, reminders, password reset, backup
`test_every_admin_gets_a_notification`, `test_api_lead_notifies_admin`,
`test_mark_read_and_unread_filter`, `test_reminder_buckets_and_isolation`,
`test_reminder_items_are_capped_but_count_is_exact`, `test_deleting_a_lead_keeps_its_notification`,
`test_full_reset_flow`, `test_reset_token_works_only_once`, `test_older_tokens_die_after_a_reset`,
`test_login_and_reset_tokens_are_not_interchangeable`, `test_expired_token_is_rejected`,
`test_forged_or_malformed_tokens_are_rejected`, `test_token_is_not_returned_when_switched_off`,
`test_forgot_password_known_and_unknown_email`, `test_very_long_login_password_is_401_not_a_crash`,
`test_backup_copies_the_data_and_leaves_the_source_untouched`,
`test_backup_of_the_crm_database_has_every_table`, `test_two_backups_in_the_same_second_do_not_overwrite`,
`test_backup_of_a_missing_database_fails_cleanly`.

### `test_frontend.py` — 19 · the SPA is actually wired
`test_root_serves_the_app`, `test_health_is_json`, `test_every_asset_is_served`,
`test_page_scripts_are_wired_in_order`, `test_chartjs_is_loaded_before_the_pages`,
`test_api_routes_are_not_shadowed_by_static_files`, `test_unknown_asset_is_a_404_not_the_app`.

### Coverage against the brief

| Requirement | Automated |
|---|---|
| RM sees only own leads (server-side) | step7 ×8, step8 ×5, step10 ×2, step11 ×1 |
| Reports match the data | step10 ×6, plus §5 below |
| Duplicate detection | step7 ×4, intake ×1 |
| Round-robin + per-RM switch | step7 ×3 |
| 9-stage rules | step8 ×15 |
| Audit log completeness | step9 ×16 |
| CSV export correctness | step10 ×3 |
| Token security | step11 ×8 |
| Backup integrity | step11 ×5 |

---

## 4. End-to-end write replay — 34/34 PASS

The suite tests endpoints. This section answers the different question: **does a click in the
UI end up as a row, and does it move the numbers?** A scratch script replayed the exact
requests the frontend pages make, against a throwaway temp database, and read the result back
out of SQLite directly (not through the API), 2026-12-03:

```
34/34 PASS
```

| # | Replay check (all PASS) | Read back from |
|---|---|---|
| 1–2 | Real login returns a bearer token; wrong password → 401 | response |
| 3–4 | `POST /leads` writes a row; `LD-0037` created, round-robin owner = RM One | `select owner_id, lead_code, status from leads` |
| 5 | Duplicate mobile → 409 | response |
| 6–7 | Assigned → Contacted → Interested → Converted with ₹250,000 | `status, deal_value, converted_at` |
| 8–9 | Follow-up saved and appears in `/reminders`; a past date → 422 | `reminders` buckets |
| 10 | Activity `call` persisted with author | `select type, text from activities` |
| 11 | Audit rows for the whole lifecycle — 16 rows, changed fields `contacted_at, converted_at, deal_value, status` | `audit_log` |
| 12–13 | Admin bell received the new-lead notification; mark-read works | `notifications.is_read` |
| 14 | Dashboard count moved 36 → 37, exactly one | `/dashboard` |
| 15 | Converted 10 and deal value ₹1,321,000 in the report **equal** `select count(*), sum(deal_value) from leads where status='Converted'` | SQL vs API |
| 16 | `/admin/reports/funnel` == `/dashboard`'s `by_status` | both APIs |
| 17 | `/admin/reports/rm-performance` leads sum == total (13 / 12 / 12) | both APIs |
| 18 | CSV rows with `status=Converted` == converted count (10) | file body |
| 19–22 | Another RM gets 403 on the lead URL *and* on its status patch; RM blocked from `/admin/audit-log`; no token → 401 | responses |
| 23–24 | Admin delete removes the row, audit history (28 rows, incl. the 10-row `deleted` snapshot) survives | `leads`, `audit_log` |
| 25–29 | Intake: wrong key → 401; correct key **from `CRM_API_KEY`** → 201; unreadable Meta payload → 422 **and** a `failed_integrations` row; valid Meta webhook → 201; 4 rows in `api_logs` | SQL |
| 30–33 | Forgot-password returns an on-screen token; reset works; old password now fails and the new one logs in; the same token is refused a second time | responses |
| 34 | Removed `GET /admin/ping` now 404s | response |

The replay script is a scratch verification, not a repo file — it deliberately added nothing
to the deliverable. Re-run it any time by asking for it, or reproduce the same evidence with
the checklist in §7.

---

## 5. Live-data reconciliation (the graded "numbers must match")

Read straight from the running application's own functions against a copy of the live
`crm.db`, 2026-12-03. Every report figure equals the SQL count for it.

**Totals — 41 leads**

| Report field | Value | Independent SQL |
|---|---|---|
| `total_leads` | 41 | `select count(*) from leads` → 41 |
| `converted` | 6 | `where status='Converted'` → 6 |
| `lost` | 3 | → 3 |
| `total_deal_value` | 3,100,000 | `sum(deal_value)` → 3100000.0 |
| `conversion_rate` | 14.63 | 6 / 41 × 100 = 14.634 |
| `followups` | missed 19 · today 0 · upcoming 2 · pending 21 | 19 + 0 + 2 = 21, buckets disjoint |
| `by_status` | 0 · 11 · 3 · 5 · 6 · 4 · 3 · 6 · 3 | sums to 41 |

**By source** (leads / converted / value / rate)

| Source | Leads | Conv | Value | Rate |
|---|---|---|---|---|
| Google Ads | 12 | 1 | 250,000 | 8.33 |
| Social Media | 10 | 3 | 2,000,000 | 30.00 |
| Meta Ads | 7 | 1 | 100,000 | 14.29 |
| Website | 7 | 0 | 0 | 0.00 |
| Landing Page | 4 | 1 | 750,000 | 25.00 |
| Manual | 1 | 0 | 0 | 0.00 |
| **Sum** | **41** ✓ | **6** ✓ | **3,100,000** ✓ | |

**By RM** — the brief asks for ≥10 leads per RM; the demo holds 13 / 15 / 13.

| RM | Leads | Conv | Lost | Value | Rate | Missed | Avg min to contact | Not contacted |
|---|---|---|---|---|---|---|---|---|
| RM One | 13 | 2 | 1 | 750,000 | 15.38 | 6 | 240.0 | 5 |
| RM Two | 15 | 2 | 1 | 1,500,000 | 13.33 | 6 | 1145.0 | 6 |
| RM Three | 13 | 2 | 1 | 850,000 | 15.38 | 7 | 968.12 | 5 |
| **Sum** | **41** ✓ | **6** ✓ | **3** ✓ | **3,100,000** ✓ | | 19 ✓ | | |

The `missed` column sums to the dashboard's 19, the leads column to 41, and the deal values
to ₹3,100,000 — three independent cross-checks that the RM report and the dashboard are
reading the same rows. RM One's low average (240 min) against RM Two's 1145 min is the
speed-to-contact metric working, not a rounding artefact.

Because these are computed per request from `SELECT`s, any lead added or any stage changed
during the demo moves the reports immediately — which is exactly what §7 step 6 demonstrates.

---

## 6. Security and adversarial cases actually run

Not a unit test per rule, but executed and asserted:

| Attack / edge | Result |
|---|---|
| RM opens another RM's lead by direct URL | 403, before any lead data is returned |
| RM adds `owner_id` / `status` to a `PATCH /leads/{id}` body | 422 (`extra="forbid"`) |
| RM calls an admin route | 403 "Admin only" |
| No token / garbage token / token signed with another secret | 401 |
| 72-byte-plus password at login | 401, not a bcrypt crash |
| Password reset token reused | 400 (fingerprint of the old hash no longer matches) |
| Login token presented to `/auth/reset-password` | 400 (different signing key + purpose claim) |
| `search=%` or `search=_` | treated literally, not as a wildcard |
| `date_from` after `date_to` | 400 |
| `limit=0`, `limit=101`, `page=0` | 422 by query constraint |
| Non-integer lead id | 422 |
| CSV cell starting with `=`, `+`, `-`, `@` | prefixed `'` so Excel will not execute it |
| Intake with a wrong API key | 401, and the attempt is written to `api_logs` |
| Intake with a valid key but a broken payload | 422, raw payload preserved in `failed_integrations` |
| Empty lead set for an RM | zeros, not division-by-zero errors |
| Deleting a lead that owns notifications | notification kept, `lead_id` has no FK |

---

## 7. Manual browser checklist (the demo script)

Run the server, then walk these in order. Values in brackets are the current live data.

1. **Log in as Admin** (`admin@crm.com`) → dashboard, KPI tiles, follow-up queue with lead
   *names*, RM load bars.
2. **Add a lead** (Leads → Add) with a mobile that looks messy, e.g. `+91 98765 43210` →
   stored as 10 digits, `LD-0042` assigned to an RM. [41 → 42 leads]
3. **Duplicate guard**: add the same mobile again → red "Duplicate lead: LD-0042 …" message,
   no row written.
4. **Round-robin**: add a third lead → the next RM in order receives it; turn RM Two off in
   *Logs → Relationship managers*, add again → only One and Three receive leads.
5. **Log in as that RM** → the lead is on their list. Type another RM's lead id into the URL →
   access denied. That is the graded isolation demo.
6. **Walk the stage**: Contacted → Interested → Converted, omitting the deal value → refused;
   enter ₹250000 → accepted. Back on the Admin dashboard, converted 6 → 7 and booked value
   +250,000; the funnel bar and RM card move in the same breath.
7. **Follow-up + reminder**: set tomorrow on an open lead → it appears in *Upcoming* on the
   dashboard and in `/reminders`; set a past time → refused with a message.
8. **Activity + audit**: log a call, then open *History* → the note and one row per field
   change with actor and timestamp. Check the same lead in *Logs → Audit log*.
9. **Notifications**: as Admin, the bell shows "New lead LD-0042: …"; mark it read.
10. **Reports**: funnel, sources, campaigns, RM performance, timeline (day/week/month).
    Export CSV with a filter applied and confirm the row count equals the filtered total.
11. **Forgot password** (from the login screen) → token on screen → reset RM Three's password
    → old password fails, new one works, the same token is refused.
12. **Backup**: `venv\Scripts\python.exe backup.py` → dated file in `backups\`, integrity ok.

## 8. What was *not* verified, and how to check it

Stated plainly so nothing in this report overclaims:

- **Browser click-through by me.** No headless browser was used in this session and no dev
  server was started (the app runs under your own `uvicorn`). What is proven: every asset is
  served and wired in the right order (19 automated tests), and every request the pages make
  writes and reads real rows (§4, 34/34). What is not proven by a machine: that each JS
  selector resolves inside the live DOM. §7 is the 10-minute pass that closes that gap, and
  it is what you'll run in front of the reviewer anyway.
- **Real Meta / Google delivery.** Payload shapes are mapped and tested locally; a live
  webhook needs a public HTTPS endpoint and an approved app.
- **Concurrent multi-RM writes.** SQLite serialises writers; the demo is single-user-per-
  browser-tab. Not load-tested.
- **Time-zone edges in the follow-up buckets.** `today` / `upcoming` are computed in UTC
  server-side (asserted by `test_followup_buckets`); a client near midnight will see a
  bucket flip a few hours from its local midnight.
- **The local `.env` must not travel with the submission.** `main.py` has no fallback
  secrets — it aborts at startup if `CRM_JWT_SECRET` / `CRM_API_KEY` are absent — so the
  demo values live only in `.env` in the repository root (git-ignored, not zipped). `.env.example` documents
  them, and `conftest.py` supplies its own throwaway values for the tests, which is why
  `295 passed` works without `.env` existing.

## 9. Reproduce everything

Run the command from the repository root — the folder holding `main.py`, `requirements.txt`
and these test files. If you are in the parent directory, `cd CRM_Assessment` (or whatever
folder you cloned the repo into) first.

```bat
venv\Scripts\python.exe -X utf8 -W ignore -m pytest -q
```

Expected: `295 passed, 0 failed`. `crm.db` must be unchanged afterwards — the suite points at
a throwaway temp database (§1). Compare the row counts and the logical content digest from §2
rather than a byte hash, because SQLite can rewrite the file without changing any row.
