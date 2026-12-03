from datetime import datetime, timedelta, timezone

import pytest

import main
from conftest import SEED

ACTIVITY_KEYS = {"id", "lead_id", "user_id", "user_name", "type", "text", "created_at"}
LOST_REASONS = ["Not Interested", "No Response", "Investment Deferred",
                "Competitor Selected", "Not Eligible", "Other"]

OPEN_RM1 = 1        # owner RM1 (id 2), Assigned, never contacted, no follow-up
CONTACTED_RM1 = 10  # owner RM1, Contacted, has contacted_at and next_followup
LOST_RM1 = 4        # owner RM1, Lost
CONV_RM1 = 7        # owner RM1, Converted
RM2_LEAD = 2        # owner RM2 (id 3)
RM3_LEAD = 3        # owner RM3 (id 4)
UNASSIGNED = 37


# ---------- helpers ----------
def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def future(days=2):
    return (now() + timedelta(days=days)).replace(microsecond=0).isoformat()


def parse(value):
    return datetime.fromisoformat(value)


def set_status(client, headers, lead_id, status, **extra):
    return client.patch(f"/leads/{lead_id}/status", json={"status": status, **extra}, headers=headers)


def followup(client, headers, lead_id, value):
    return client.patch(f"/leads/{lead_id}/followup", json={"next_followup": value}, headers=headers)


def add_activity(client, headers, lead_id, kind="note", text="hello"):
    return client.post(f"/leads/{lead_id}/activities", json={"type": kind, "text": text}, headers=headers)


def activities(client, headers, lead_id, **params):
    r = client.get(f"/leads/{lead_id}/activities", params=params, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def get_lead(client, headers, lead_id):
    r = client.get(f"/leads/{lead_id}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def activity_rows(lead_id=None):
    db = main.SessionLocal()
    try:
        q = db.query(main.Activity)
        if lead_id is not None:
            q = q.filter(main.Activity.lead_id == lead_id)
        return q.count()
    finally:
        db.close()


def calls_for(lead_id):
    return [
        ("PATCH", f"/leads/{lead_id}/status", {"status": "Contacted"}),
        ("PATCH", f"/leads/{lead_id}/followup", {"next_followup": future()}),
        ("POST", f"/leads/{lead_id}/activities", {"type": "note", "text": "x"}),
        ("GET", f"/leads/{lead_id}/activities", None),
    ]


def test_seed_assumptions():
    by_id = {s["id"]: s for s in SEED}
    assert (by_id[1]["owner_id"], by_id[1]["status"], by_id[1]["contacted_at"], by_id[1]["next_followup"]) == (2, "Assigned", None, None)
    assert by_id[10]["owner_id"] == 2 and by_id[10]["status"] == "Contacted"
    assert by_id[10]["contacted_at"] is not None and by_id[10]["next_followup"] is not None
    assert (by_id[4]["owner_id"], by_id[4]["status"]) == (2, "Lost")
    assert (by_id[7]["owner_id"], by_id[7]["status"]) == (2, "Converted")
    assert by_id[2]["owner_id"] == 3 and by_id[3]["owner_id"] == 4
    assert by_id[37]["owner_id"] is None


# ---------- A. auth and ownership ----------
def test_no_token_is_401(client):
    for method, path, body in calls_for(1):
        assert client.request(method, path, json=body).status_code == 401, path


@pytest.mark.parametrize("lead_id", [RM2_LEAD, RM3_LEAD, UNASSIGNED])
def test_rm_cannot_touch_other_leads(client, rm1, db_lead, lead_id):
    before = db_lead(lead_id)
    for method, path, body in calls_for(lead_id):
        assert client.request(method, path, json=body, headers=rm1).status_code == 403, path
    assert db_lead(lead_id) == before
    assert activity_rows() == 0


def test_missing_lead_is_404_for_everyone(client, admin, rm1):
    for headers in (admin, rm1):
        for method, path, body in calls_for(9999):
            assert client.request(method, path, json=body, headers=headers).status_code == 404, path


def test_non_integer_lead_id_is_422(client, rm1):
    for method, path, body in calls_for("abc"):
        assert client.request(method, path, json=body, headers=rm1).status_code == 422, path


def test_rm_cannot_change_owner_or_open_admin_area(client, rm1, db_lead):
    before = db_lead(OPEN_RM1)
    assert client.patch(f"/leads/{OPEN_RM1}/assign", json={"owner_id": 3}, headers=rm1).status_code == 403
    assert client.patch(f"/leads/{OPEN_RM1}", json={"campaign": "x"}, headers=rm1).status_code == 403
    assert client.get("/admin/rms", headers=rm1).status_code == 403
    assert client.get("/admin/api-logs", headers=rm1).status_code == 403
    assert set_status(client, rm1, OPEN_RM1, "Contacted", owner_id=3).status_code == 422
    assert db_lead(OPEN_RM1)["owner_id"] == before["owner_id"] == 2


# ---------- B. status: happy paths ----------
def test_status_walk_and_contacted_at_rules(client, rm1, db_lead):
    before = db_lead(OPEN_RM1)
    r = set_status(client, rm1, OPEN_RM1, "Contact Attempted")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "Contact Attempted" and r.json()["contacted_at"] is None
    t0 = now()
    r = set_status(client, rm1, OPEN_RM1, "Contacted")
    assert r.status_code == 200, r.text
    stamp = r.json()["contacted_at"]
    assert stamp is not None
    assert t0 - timedelta(seconds=5) <= parse(stamp) <= now() + timedelta(seconds=5)
    for stage in ["Interested", "Follow-up Required", "Negotiation/Documentation"]:
        r = set_status(client, rm1, OPEN_RM1, stage)
        assert r.status_code == 200, (stage, r.text)
        assert r.json()["status"] == stage and r.json()["contacted_at"] == stamp
    final = db_lead(OPEN_RM1)
    assert final == r.json()
    for k in ("owner_id", "lead_code", "name", "mobile", "email", "source", "campaign",
              "created_at", "deal_value", "lost_reason", "converted_at"):
        assert final[k] == before[k], k


def test_jumping_straight_to_interested_marks_contact(client, rm1):
    r = set_status(client, rm1, OPEN_RM1, "Interested")
    assert r.status_code == 200 and r.json()["contacted_at"] is not None


def test_existing_contact_time_is_never_overwritten(client, rm1, db_lead):
    original = db_lead(CONTACTED_RM1)["contacted_at"]
    for stage in ("Interested", "Follow-up Required"):
        r = set_status(client, rm1, CONTACTED_RM1, stage)
        assert r.status_code == 200 and r.json()["contacted_at"] == original


def test_convert_with_deal_value_sets_date_and_admin_sees_it(client, admin, rm1, rm2):
    t0 = now()
    r = set_status(client, rm1, OPEN_RM1, "Converted", deal_value=250000)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "Converted" and d["deal_value"] == 250000.0
    assert d["lost_reason"] is None and d["next_followup"] is None
    assert d["contacted_at"] is not None
    assert t0 - timedelta(seconds=5) <= parse(d["converted_at"]) <= now() + timedelta(seconds=5)
    assert get_lead(client, admin, OPEN_RM1) == d
    listing = client.get("/leads", params={"status": "Converted", "limit": 100}, headers=admin).json()
    assert "LD-0001" in {i["lead_code"] for i in listing["items"]}
    assert client.get(f"/leads/{OPEN_RM1}", headers=rm2).status_code == 403


def test_closing_clears_followup_and_keeps_first_contact_time(client, rm1, db_lead):
    before = db_lead(CONTACTED_RM1)
    assert before["next_followup"] is not None and before["contacted_at"] is not None
    r = set_status(client, rm1, CONTACTED_RM1, "Converted", deal_value=99999.5)
    assert r.status_code == 200
    assert r.json()["next_followup"] is None
    assert r.json()["contacted_at"] == before["contacted_at"]
    assert r.json()["deal_value"] == 99999.5


@pytest.mark.parametrize("reason", LOST_REASONS)
def test_lost_with_each_allowed_reason(client, admin, rm1, reason):
    r = set_status(client, rm1, CONTACTED_RM1, "Lost", lost_reason=reason)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "Lost" and d["lost_reason"] == reason
    assert d["deal_value"] is None and d["converted_at"] is None and d["next_followup"] is None
    assert get_lead(client, admin, CONTACTED_RM1) == d


def test_lost_does_not_mark_as_contacted(client, rm1):
    r = set_status(client, rm1, OPEN_RM1, "Lost", lost_reason="No Response")
    assert r.status_code == 200 and r.json()["contacted_at"] is None


def test_admin_can_change_status_of_any_lead(client, admin, rm2):
    r = set_status(client, admin, RM2_LEAD, "Interested")
    assert r.status_code == 200 and r.json()["status"] == "Interested"
    assert get_lead(client, rm2, RM2_LEAD)["status"] == "Interested"


# ---------- C. status: validation ----------
@pytest.mark.parametrize("body", [
    {"status": "New Lead"}, {"status": "Bogus"}, {"status": ""}, {"status": None}, {"status": 123}, {},
])
def test_status_rejects_invalid_values(client, rm1, db_lead, body):
    before = db_lead(OPEN_RM1)
    assert client.patch(f"/leads/{OPEN_RM1}/status", json=body, headers=rm1).status_code == 422
    assert db_lead(OPEN_RM1) == before


def test_status_missing_body_is_422(client, rm1):
    assert client.patch(f"/leads/{OPEN_RM1}/status", headers=rm1).status_code == 422


@pytest.mark.parametrize("extra", [
    {}, {"lost_reason": "Whatever"}, {"lost_reason": ""}, {"deal_value": 5000},
    {"lost_reason": "Other", "deal_value": 5000},
])
def test_lost_requires_a_valid_reason_and_no_deal_value(client, rm1, db_lead, extra):
    before = db_lead(OPEN_RM1)
    assert set_status(client, rm1, OPEN_RM1, "Lost", **extra).status_code == 422
    assert db_lead(OPEN_RM1) == before


@pytest.mark.parametrize("extra", [
    {}, {"deal_value": None}, {"deal_value": 0}, {"deal_value": -5}, {"deal_value": "abc"},
    {"deal_value": 10**13}, {"deal_value": 5000, "lost_reason": "Other"},
])
def test_converted_requires_a_positive_deal_value(client, rm1, db_lead, extra):
    before = db_lead(OPEN_RM1)
    assert set_status(client, rm1, OPEN_RM1, "Converted", **extra).status_code == 422
    assert db_lead(OPEN_RM1) == before


@pytest.mark.parametrize("stage", ["Assigned", "Contact Attempted", "Contacted", "Interested",
                                   "Follow-up Required", "Negotiation/Documentation"])
@pytest.mark.parametrize("extra", [{"deal_value": 1000}, {"lost_reason": "Other"}])
def test_deal_value_and_lost_reason_only_with_closing_status(client, rm1, db_lead, stage, extra):
    before = db_lead(CONTACTED_RM1)
    assert set_status(client, rm1, CONTACTED_RM1, stage, **extra).status_code == 422
    assert db_lead(CONTACTED_RM1) == before


@pytest.mark.parametrize("field,value", [
    ("owner_id", 3), ("lead_code", "LD-9999"), ("id", 99), ("converted_at", "2026-01-01T00:00:00"),
    ("contacted_at", "2026-01-01T00:00:00"), ("next_followup", "2035-01-01T00:00:00"), ("name", "Hacker"),
])
def test_status_endpoint_cannot_change_other_fields(client, rm1, db_lead, field, value):
    before = db_lead(OPEN_RM1)
    assert set_status(client, rm1, OPEN_RM1, "Contacted", **{field: value}).status_code == 422
    assert db_lead(OPEN_RM1) == before


def test_same_status_is_400(client, rm1, db_lead):
    before = db_lead(CONTACTED_RM1)
    assert set_status(client, rm1, CONTACTED_RM1, "Contacted").status_code == 400
    assert db_lead(CONTACTED_RM1) == before


# ---------- C2. closed leads ----------
@pytest.mark.parametrize("lead_id", [LOST_RM1, CONV_RM1])
def test_rm_cannot_change_a_closed_lead(client, rm1, db_lead, lead_id):
    before = db_lead(lead_id)
    for body in ({"status": "Interested"}, {"status": "Lost", "lost_reason": "Other"},
                 {"status": "Converted", "deal_value": 1000}):
        assert client.patch(f"/leads/{lead_id}/status", json=body, headers=rm1).status_code == 400
    assert db_lead(lead_id) == before


def test_admin_can_reopen_a_lost_lead(client, admin, rm1):
    r = set_status(client, admin, LOST_RM1, "Interested")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "Interested" and d["lost_reason"] is None and d["deal_value"] is None
    assert set_status(client, rm1, LOST_RM1, "Follow-up Required").status_code == 200


def test_admin_can_reopen_a_converted_lead(client, admin):
    r = set_status(client, admin, CONV_RM1, "Negotiation/Documentation")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["deal_value"] is None and d["converted_at"] is None and d["lost_reason"] is None


def test_admin_can_switch_between_lost_and_converted(client, admin):
    r = set_status(client, admin, CONV_RM1, "Lost", lost_reason="Not Eligible")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["lost_reason"] == "Not Eligible" and d["deal_value"] is None and d["converted_at"] is None
    r = set_status(client, admin, CONV_RM1, "Converted", deal_value=55000)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["lost_reason"] is None and d["deal_value"] == 55000.0 and d["converted_at"] is not None


def test_admin_same_status_is_400(client, admin):
    assert set_status(client, admin, CONV_RM1, "Converted", deal_value=1000).status_code == 400


# ---------- D. follow-up ----------
def test_rm_sets_followup_and_admin_sees_it(client, admin, rm1, db_lead):
    when = future(3)
    r = followup(client, rm1, OPEN_RM1, when)
    assert r.status_code == 200, r.text
    assert r.json()["next_followup"] == when and r.json()["status"] == "Assigned"
    assert db_lead(OPEN_RM1)["next_followup"] == when
    assert get_lead(client, admin, OPEN_RM1)["next_followup"] == when


def test_followup_timezone_is_converted_to_utc(client, rm1):
    r = followup(client, rm1, OPEN_RM1, "2035-01-01T10:00:00+05:30")
    assert r.status_code == 200 and r.json()["next_followup"] == "2035-01-01T04:30:00"
    r = followup(client, rm1, OPEN_RM1, "2035-01-01T10:00:00Z")
    assert r.status_code == 200 and r.json()["next_followup"] == "2035-01-01T10:00:00"


def test_followup_can_be_cleared(client, rm1):
    r = followup(client, rm1, CONTACTED_RM1, None)
    assert r.status_code == 200 and r.json()["next_followup"] is None


@pytest.mark.parametrize("value", [(now() - timedelta(days=1)).replace(microsecond=0).isoformat(),
                                   "2020-01-01T00:00:00"])
def test_followup_in_the_past_is_422(client, rm1, db_lead, value):
    before = db_lead(OPEN_RM1)
    assert followup(client, rm1, OPEN_RM1, value).status_code == 422
    assert db_lead(OPEN_RM1) == before


@pytest.mark.parametrize("body", [
    {}, {"next_followup": "not-a-date"}, {"next_followup": []},
    {"next_followup": "2035-01-01T00:00:00", "owner_id": 3},
    {"next_followup": "2035-01-01T00:00:00", "status": "Lost"},
])
def test_followup_invalid_bodies_are_422(client, rm1, db_lead, body):
    before = db_lead(OPEN_RM1)
    assert client.patch(f"/leads/{OPEN_RM1}/followup", json=body, headers=rm1).status_code == 422
    assert db_lead(OPEN_RM1) == before


@pytest.mark.parametrize("who", ["rm1", "admin"])
@pytest.mark.parametrize("lead_id", [LOST_RM1, CONV_RM1])
def test_followup_on_closed_lead_is_400(client, request, who, lead_id):
    headers = request.getfixturevalue(who)
    assert followup(client, headers, lead_id, future()).status_code == 400
    assert followup(client, headers, lead_id, None).status_code == 400


def test_admin_can_set_followup_on_any_lead(client, admin, rm2):
    when = future(4)
    assert followup(client, admin, RM2_LEAD, when).status_code == 200
    assert get_lead(client, rm2, RM2_LEAD)["next_followup"] == when


# ---------- E. activities ----------
def test_rm_logs_note_call_and_meeting(client, rm1):
    ids = []
    for kind, text in (("note", "First note"), ("call", "Called, will decide next week"),
                       ("meeting", "  Office meeting at 4pm  ")):
        r = add_activity(client, rm1, OPEN_RM1, kind, text)
        assert r.status_code == 201, r.text
        d = r.json()
        assert set(d.keys()) == ACTIVITY_KEYS
        assert d["lead_id"] == OPEN_RM1 and d["user_id"] == 2 and d["user_name"] == "RM One"
        assert d["type"] == kind and d["text"] == text.strip()
        ids.append(d["id"])
    assert ids == sorted(ids) and len(set(ids)) == 3


def test_history_is_newest_first_and_visible_to_admin(client, admin, rm1):
    ids = [add_activity(client, rm1, OPEN_RM1, "note", f"n{i}").json()["id"] for i in range(3)]
    for headers in (rm1, admin):
        d = activities(client, headers, OPEN_RM1)
        assert set(d.keys()) == {"total", "page", "limit", "items"}
        assert d["total"] == 3 and d["page"] == 1 and d["limit"] == 10
        assert [i["id"] for i in d["items"]] == list(reversed(ids))
        assert all(set(i.keys()) == ACTIVITY_KEYS for i in d["items"])
        assert {i["user_name"] for i in d["items"]} == {"RM One"}


def test_admin_notes_appear_for_the_owning_rm(client, admin, rm1):
    r = add_activity(client, admin, OPEN_RM1, "note", "Please call today")
    assert r.status_code == 201 and r.json()["user_id"] == 1 and r.json()["user_name"] == "Admin"
    d = activities(client, rm1, OPEN_RM1)
    assert d["total"] == 1 and d["items"][0]["user_name"] == "Admin"


def test_activity_lists_are_per_lead_and_per_rm(client, admin, rm1, rm2):
    add_activity(client, rm1, OPEN_RM1, "note", "rm1 note")
    add_activity(client, rm2, RM2_LEAD, "call", "rm2 call")
    assert [i["text"] for i in activities(client, rm1, OPEN_RM1)["items"]] == ["rm1 note"]
    assert [i["text"] for i in activities(client, rm2, RM2_LEAD)["items"]] == ["rm2 call"]
    assert client.get(f"/leads/{OPEN_RM1}/activities", headers=rm2).status_code == 403
    assert client.get(f"/leads/{RM2_LEAD}/activities", headers=rm1).status_code == 403
    assert activities(client, admin, OPEN_RM1)["total"] == 1
    assert activities(client, admin, RM2_LEAD)["total"] == 1
    assert activity_rows() == 2


@pytest.mark.parametrize("body", [
    {"type": "email", "text": "x"}, {"text": "x"}, {"type": "note"}, {"type": "note", "text": ""},
    {"type": "note", "text": "   "}, {"type": "note", "text": "a" * 2001}, {"type": "note", "text": 123},
    {"type": "note", "text": "x", "user_id": 3}, {"type": "note", "text": "x", "lead_id": 2}, {},
])
def test_activity_validation(client, rm1, body):
    assert client.post(f"/leads/{OPEN_RM1}/activities", json=body, headers=rm1).status_code == 422
    assert activity_rows() == 0


def test_activity_text_limit_and_special_characters(client, rm1):
    assert add_activity(client, rm1, OPEN_RM1, "note", "a" * 2000).status_code == 201
    text = "Client wants ₹5 lakh SIP <b>urgent</b> & call 'tomorrow'"
    r = add_activity(client, rm1, OPEN_RM1, "note", text)
    assert r.status_code == 201 and r.json()["text"] == text


def test_activity_pagination(client, rm1):
    for i in range(5):
        add_activity(client, rm1, OPEN_RM1, "note", f"n{i}")
    pages = [activities(client, rm1, OPEN_RM1, limit=2, page=p) for p in (1, 2, 3)]
    assert pages[0]["total"] == 5
    assert [len(p["items"]) for p in pages] == [2, 2, 1]
    ids = [i["id"] for p in pages for i in p["items"]]
    assert len(set(ids)) == 5 and ids == sorted(ids, reverse=True)
    assert activities(client, rm1, OPEN_RM1, limit=2, page=4)["items"] == []
    for bad in ({"page": 0}, {"limit": 0}, {"limit": 101}):
        assert client.get(f"/leads/{OPEN_RM1}/activities", params=bad, headers=rm1).status_code == 422


def test_notes_are_allowed_on_closed_leads(client, rm1):
    assert add_activity(client, rm1, LOST_RM1, "note", "Client may return in March").status_code == 201


def test_deleting_a_lead_deletes_its_activities(client, admin, rm1, rm2):
    add_activity(client, rm1, OPEN_RM1, "note", "a")
    add_activity(client, rm1, OPEN_RM1, "call", "b")
    add_activity(client, rm2, RM2_LEAD, "note", "c")
    assert activity_rows() == 3
    assert client.delete(f"/leads/{OPEN_RM1}", headers=admin).status_code == 200
    assert activity_rows(OPEN_RM1) == 0 and activity_rows(RM2_LEAD) == 1
    assert client.get(f"/leads/{OPEN_RM1}/activities", headers=admin).status_code == 404


def test_history_follows_the_lead_when_reassigned(client, admin, rm1, rm3):
    add_activity(client, rm1, OPEN_RM1, "note", "history")
    assert client.patch(f"/leads/{OPEN_RM1}/assign", json={"owner_id": 4}, headers=admin).status_code == 200
    assert client.get(f"/leads/{OPEN_RM1}/activities", headers=rm1).status_code == 403
    d = activities(client, rm3, OPEN_RM1)
    assert d["total"] == 1 and d["items"][0]["text"] == "history" and d["items"][0]["user_name"] == "RM One"
    assert add_activity(client, rm1, OPEN_RM1, "note", "x").status_code == 403


def test_old_owner_loses_write_access_after_reassign(client, admin, rm1, rm3):
    assert client.patch(f"/leads/{OPEN_RM1}/assign", json={"owner_id": 4}, headers=admin).status_code == 200
    assert set_status(client, rm1, OPEN_RM1, "Contacted").status_code == 403
    assert followup(client, rm1, OPEN_RM1, future()).status_code == 403
    assert set_status(client, rm3, OPEN_RM1, "Contacted").status_code == 200


# ---------- F. the assignment's own tests ----------
def test_assignment_test_4_rm_updates_and_admin_sees(client, admin, rm1):
    assert set_status(client, rm1, OPEN_RM1, "Contacted").status_code == 200
    assert add_activity(client, rm1, OPEN_RM1, "call", "Spoke to client, wants a callback").status_code == 201
    when = future(2)
    assert followup(client, rm1, OPEN_RM1, when).status_code == 200
    lead = get_lead(client, admin, OPEN_RM1)
    assert lead["status"] == "Contacted" and lead["next_followup"] == when and lead["contacted_at"] is not None
    d = activities(client, admin, OPEN_RM1)
    assert d["total"] == 1 and d["items"][0]["type"] == "call" and d["items"][0]["user_name"] == "RM One"


def test_assignment_test_5_conversion_is_visible_to_admin(client, admin, rm1, rm2):
    base = len([s for s in SEED if s["owner_id"] == 2 and s["status"] == "Converted"])
    r = set_status(client, rm1, OPEN_RM1, "Converted", deal_value=300000)
    assert r.status_code == 200, r.text
    mine = client.get("/leads", params={"status": "Converted", "owner_id": 2, "limit": 100}, headers=admin).json()
    assert mine["total"] == base + 1
    row = next(i for i in mine["items"] if i["id"] == OPEN_RM1)
    assert row["deal_value"] == 300000.0 and row["converted_at"] is not None
    rm2_ids = {i["id"] for i in client.get("/leads", params={"limit": 100}, headers=rm2).json()["items"]}
    assert OPEN_RM1 not in rm2_ids


def test_assignment_test_6_admin_still_sees_everything(client, admin):
    assert client.get("/leads", params={"limit": 100}, headers=admin).json()["total"] == 37


# ---------- G. app integrity ----------
def test_new_routes_exist_exactly_once():
    def n(path, method):
        return sum(1 for r in main.app.routes
                   if getattr(r, "path", None) == path and method in getattr(r, "methods", set()))
    assert n("/leads/{lead_id}/status", "PATCH") == 1
    assert n("/leads/{lead_id}/followup", "PATCH") == 1
    assert n("/leads/{lead_id}/activities", "POST") == 1
    assert n("/leads/{lead_id}/activities", "GET") == 1
    assert n("/leads/{lead_id}", "DELETE") == 1
