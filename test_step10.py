import csv
import io
from collections import Counter
from datetime import datetime, timedelta

import pytest

import main
from conftest import SEED

STAGES = ["New Lead", "Assigned", "Contact Attempted", "Contacted", "Interested",
          "Follow-up Required", "Negotiation/Documentation", "Converted", "Lost"]
ADMIN_GETS = ["/admin/dashboard", "/admin/reports/sources", "/admin/reports/campaigns",
              "/admin/reports/rm-performance", "/admin/reports/funnel",
              "/admin/reports/timeline", "/admin/leads/export"]


def expected(leads):
    by = Counter(s["status"] for s in leads)
    total, conv = len(leads), by["Converted"]
    return {
        "total_leads": total, "new": by["New Lead"], "assigned": by["Assigned"],
        "contacted": by["Contacted"], "interested": by["Interested"], "converted": conv,
        "lost": by["Lost"], "deals_closed": conv,
        "total_deal_value": float(sum(s["deal_value"] or 0 for s in leads if s["status"] == "Converted")),
        "conversion_rate": round(conv * 100 / total, 2) if total else 0.0,
    }


def pick(d, keys):
    return {k: d[k] for k in keys}


def grouped(leads, key):
    out = {}
    for s in leads:
        g = out.setdefault(s[key] or "(none)", [0, 0, 0, 0.0])
        g[0] += 1
        if s["status"] == "Converted":
            g[1] += 1
            g[3] += s["deal_value"] or 0
        elif s["status"] == "Lost":
            g[2] += 1
    return {n: (g[0], g[1], g[2], float(g[3]), round(g[1] * 100 / g[0], 2)) for n, g in out.items()}


def rows_to_dict(rows):
    return {r["name"]: (r["leads"], r["converted"], r["lost"], r["deal_value"], r["conversion_rate"]) for r in rows}


def minutes_to_contact(s):
    return (s["contacted_at"] - s["created_at"]).total_seconds() / 60


# conftest moves created_at for leads 10 and 11 (date-boundary tests) after their
# contacted_at was set, so those two gaps are not the usual 60 minutes.
OVERRIDDEN = {10, 11}

def get_json(client, h, path, **params):
    r = client.get(path, params=params, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def set_followup_db(lead_id, when):
    db = main.SessionLocal()
    try:
        db.get(main.Lead, lead_id).next_followup = when
        db.commit()
    finally:
        db.close()


def codes(rows):
    return {i["lead_code"] for i in rows}


# ---------- access ----------
@pytest.mark.parametrize("path", ADMIN_GETS + ["/dashboard"])
def test_login_required(client, path):
    assert client.get(path).status_code == 401


@pytest.mark.parametrize("path", ADMIN_GETS)
def test_rm_cannot_open_admin_reports(client, rm1, path):
    assert client.get(path, headers=rm1).status_code == 403


# ---------- dashboards ----------
def test_admin_dashboard_matches_the_data(client, admin):
    d = get_json(client, admin, "/admin/dashboard")
    exp = expected(SEED)
    assert pick(d, exp) == exp
    assert d["by_status"] == {s: sum(1 for x in SEED if x["status"] == s) for s in STAGES}
    assert sum(d["by_status"].values()) == d["total_leads"] == 37
    assert rows_to_dict(d["by_source"]) == grouped(SEED, "source")
    assert [r["rm_id"] for r in d["by_rm"]] == [2, 3, 4]
    for r in d["by_rm"]:
        e = expected([s for s in SEED if s["owner_id"] == r["rm_id"]])
        assert (r["leads"], r["converted"], r["lost"], r["deal_value"], r["conversion_rate"]) == (
            e["total_leads"], e["converted"], e["lost"], e["total_deal_value"], e["conversion_rate"])
    assert d["by_rm"] == get_json(client, admin, "/admin/reports/rm-performance")


def test_rm_dashboard_shows_only_own_numbers(client, admin, rm1, rm2, rm3):
    total = 0
    for h, uid in ((rm1, 2), (rm2, 3), (rm3, 4)):
        d = get_json(client, h, "/dashboard")
        exp = expected([s for s in SEED if s["owner_id"] == uid])
        assert pick(d, exp) == exp and d["total_leads"] == 12
        total += d["total_leads"]
    assert total + 1 == get_json(client, admin, "/dashboard")["total_leads"]   # +1 unassigned lead


def test_dashboard_equals_lead_list_for_every_stage(client, admin, rm1, rm2, rm3):
    for h, path in ((admin, "/admin/dashboard"), (rm1, "/dashboard"), (rm2, "/dashboard"), (rm3, "/dashboard")):
        d = get_json(client, h, path)
        for stage in STAGES:
            assert get_json(client, h, "/leads", status=stage, limit=1)["total"] == d["by_status"][stage]
        assert get_json(client, h, "/leads", limit=1)["total"] == d["total_leads"]


def test_numbers_follow_the_data(client, admin, rm1):          # assignment Test 7
    before, mine = get_json(client, admin, "/dashboard"), get_json(client, rm1, "/dashboard")
    r = client.patch("/leads/1/status", json={"status": "Converted", "deal_value": 250000}, headers=rm1)
    assert r.status_code == 200, r.text
    after, mine2 = get_json(client, admin, "/dashboard"), get_json(client, rm1, "/dashboard")
    assert after["converted"] == before["converted"] + 1 and after["assigned"] == before["assigned"] - 1
    assert after["deals_closed"] == before["deals_closed"] + 1
    assert after["total_deal_value"] == before["total_deal_value"] + 250000.0
    assert after["conversion_rate"] == round(after["converted"] * 100 / 37, 2)
    assert mine2["converted"] == mine["converted"] + 1 and mine2["total_deal_value"] == mine["total_deal_value"] + 250000.0
    # reassigning moves the numbers between RMs
    assert client.patch("/leads/2/assign", json={"owner_id": 4}, headers=admin).status_code == 200
    rows = {r["rm_id"]: r for r in get_json(client, admin, "/admin/reports/rm-performance")}
    assert (rows[3]["leads"], rows[4]["leads"]) == (11, 13)


def test_followup_buckets(client, admin, rm1, rm2, rm3):
    now = datetime.utcnow()
    tomorrow = datetime.combine(now.date() + timedelta(days=1), datetime.min.time())
    contacted_ids = [s["id"] for s in SEED if s["status"] == "Contacted"]
    for i in contacted_ids:                                    # independent of today's date
        set_followup_db(i, now - timedelta(days=2))
    set_followup_db(1, tomorrow - timedelta(seconds=2))        # today
    set_followup_db(5, tomorrow + timedelta(hours=3))          # upcoming
    set_followup_db(9, now - timedelta(hours=1))               # missed
    set_followup_db(3, tomorrow + timedelta(days=2))           # Converted lead: must not count
    owner = {s["id"]: s["owner_id"] for s in SEED}
    want = {"missed": set(contacted_ids) | {9}, "today": {1}, "upcoming": {5}}
    for h, uid in ((admin, None), (rm1, 2), (rm2, 3), (rm3, 4)):
        d = get_json(client, h, "/dashboard")["followups"]
        for bucket, ids in want.items():
            mine = {i for i in ids if uid is None or owner[i] == uid}
            assert d[bucket] == len(mine), (uid, bucket)
            listed = get_json(client, h, "/leads", followup=bucket, limit=100)
            assert codes(listed["items"]) == {f"LD-{i:04d}" for i in mine} and listed["total"] == len(mine)
        assert d["pending"] == d["missed"] + d["today"] + d["upcoming"]
    assert client.get("/leads", params={"followup": "soon"}, headers=admin).status_code == 422


def test_empty_rm_gives_zeros_not_errors(client, admin, rm1):
    for s in SEED:
        if s["owner_id"] == 2:
            assert client.delete(f"/leads/{s['id']}", headers=admin).status_code == 200
    d = get_json(client, rm1, "/dashboard")
    assert d["total_leads"] == 0 and d["conversion_rate"] == 0.0 and d["total_deal_value"] == 0.0
    assert d["followups"] == {"missed": 0, "today": 0, "upcoming": 0, "pending": 0}
    row = next(r for r in get_json(client, admin, "/admin/reports/rm-performance") if r["rm_id"] == 2)
    assert row["leads"] == 0 and row["conversion_rate"] == 0.0 and row["avg_minutes_to_contact"] is None


# ---------- reports ----------
def test_source_and_campaign_reports(client, admin):
    for path, key in (("/admin/reports/sources", "source"), ("/admin/reports/campaigns", "campaign")):
        rows = get_json(client, admin, path)
        assert rows_to_dict(rows) == grouped(SEED, key)
        assert sum(r["leads"] for r in rows) == 37


def test_rm_performance_and_speed_to_contact(client, admin):
    rows = get_json(client, admin, "/admin/reports/rm-performance")
    assert [r["rm_id"] for r in rows] == [2, 3, 4]
    for r in rows:
        mine = [s for s in SEED if s["owner_id"] == r["rm_id"]]
        e = expected(mine)
        assert (r["leads"], r["converted"], r["lost"], r["deal_value"], r["conversion_rate"]) == (
            e["total_leads"], e["converted"], e["lost"], e["total_deal_value"], e["conversion_rate"])
        assert r["not_contacted"] == sum(1 for s in mine if s["contacted_at"] is None)
        gaps = [minutes_to_contact(s) for s in mine if s["contacted_at"] is not None]
        normal = [minutes_to_contact(s) for s in mine
                  if s["contacted_at"] is not None and s["id"] not in OVERRIDDEN]
        assert all(g == 60.0 for g in normal)          # seed contacts each lead after 1 hour
        assert r["avg_minutes_to_contact"] == round(sum(gaps) / len(gaps), 2)
    assert next(r for r in rows if r["rm_id"] == 4)["avg_minutes_to_contact"] == 60.0
    # make one contact slower (3 hours) and check the average moves
    n = sum(1 for s in SEED if s["owner_id"] == 3 and s["contacted_at"] is not None)
    db = main.SessionLocal()
    try:
        lead = db.get(main.Lead, 2)
        lead.contacted_at = lead.created_at + timedelta(hours=3)
        db.commit()
    finally:
        db.close()
    gaps = [180.0 if s["id"] == 2 else minutes_to_contact(s)
            for s in SEED if s["owner_id"] == 3 and s["contacted_at"] is not None]
    row = next(r for r in get_json(client, admin, "/admin/reports/rm-performance") if r["rm_id"] == 3)
    assert row["avg_minutes_to_contact"] == round(sum(gaps) / n, 2)


def test_funnel_follows_the_stage_order(client, admin):
    rows = get_json(client, admin, "/admin/reports/funnel")
    assert [r["stage"] for r in rows] == STAGES
    assert {r["stage"]: r["count"] for r in rows} == {s: sum(1 for x in SEED if x["status"] == s) for s in STAGES}


@pytest.mark.parametrize("group,fmt", [("day", "%Y-%m-%d"), ("week", "%Y-W%W"), ("month", "%Y-%m")])
def test_timeline(client, admin, group, fmt):
    rows = get_json(client, admin, "/admin/reports/timeline", group=group)
    leads = Counter(s["created_at"].strftime(fmt) for s in SEED)
    conv = Counter(s["created_at"].strftime(fmt) for s in SEED if s["status"] == "Converted")
    assert [r["period"] for r in rows] == sorted(leads)
    assert {r["period"]: (r["leads"], r["converted"]) for r in rows} == {k: (leads[k], conv.get(k, 0)) for k in leads}
    assert sum(r["leads"] for r in rows) == 37


def test_timeline_default_and_invalid_group(client, admin):
    assert get_json(client, admin, "/admin/reports/timeline") == get_json(client, admin, "/admin/reports/timeline", group="day")
    assert client.get("/admin/reports/timeline", params={"group": "year"}, headers=admin).status_code == 422


# ---------- CSV export ----------
HEADER = ["Lead ID", "Name", "Mobile", "Email", "Source", "Campaign", "Status", "Assigned RM",
          "Deal Value", "Lost Reason", "Next Follow-up", "Contacted At", "Converted At", "Created At"]


def export(client, h, **params):
    r = client.get("/admin/leads/export", params=params, headers=h)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0] == HEADER
    return rows[1:]


def test_export_has_every_lead_with_correct_columns(client, admin):
    rows = export(client, admin)
    assert len(rows) == 37 and all(len(r) == 14 for r in rows)
    by_code = {r[0]: r for r in rows}
    assert set(by_code) == {s["lead_code"] for s in SEED}
    assert by_code["LD-0005"][1] == "Neha Desai" and by_code["LD-0005"][7] == "RM Two"
    assert by_code["LD-0003"][6] == "Converted" and by_code["LD-0003"][8] == "103000.0"
    assert by_code["LD-0037"][7] == "" and by_code["LD-0037"][8] == ""      # unassigned, no deal value


def test_export_respects_filters(client, admin):
    assert len(export(client, admin, status="Converted")) == sum(1 for s in SEED if s["status"] == "Converted")
    assert len(export(client, admin, search="Neha")) == 2
    want = sum(1 for s in SEED if s["source"] == "Website" and s["owner_id"] == 2)
    assert len(export(client, admin, source="Website", owner_id=2)) == want
    assert client.get("/admin/leads/export", params={"date_from": "2026-11-30", "date_to": "2026-11-01"},
                      headers=admin).status_code == 400


def test_export_neutralises_spreadsheet_formulas(client, admin):
    body = {"name": "=1+1", "mobile": "9555555555", "email": "formula@example.com", "source": "Manual"}
    assert client.post("/leads", json=body, headers=admin).status_code == 201
    rows = export(client, admin, search="9555555555")
    assert len(rows) == 1 and rows[0][1] == "'=1+1"
