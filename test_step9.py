from datetime import datetime

import main

SEED_FACTS = "lead 1: owner RM1 (id 2), Assigned, name 'Client 01', source 'Meta Ads', campaign 'Camp A'; lead 2: owner RM2 (id 3); lead 37: unassigned, New Lead"


def audit_rows():
    db = main.SessionLocal()
    try:
        return db.query(main.AuditLog).count()
    finally:
        db.close()


def history(client, h, lead_id):
    r = client.get(f"/leads/{lead_id}/history", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def by_field(items, field):
    return [i for i in items if i["field"] == field]


def status(client, h, lead_id, s, **extra):
    return client.patch(f"/leads/{lead_id}/status", json={"status": s, **extra}, headers=h)


def test_status_change_logs_who_when_old_and_new(client, admin, rm1):
    assert status(client, rm1, 1, "Contacted").status_code == 200
    items = history(client, admin, 1)
    s = by_field(items, "status")
    assert len(s) == 1
    assert (s[0]["old_value"], s[0]["new_value"]) == ("Assigned", "Contacted")
    assert s[0]["user_id"] == 2 and s[0]["user_name"] == "RM One" and s[0]["action"] == "updated"
    assert s[0]["lead_id"] == 1 and s[0]["lead_code"] == "LD-0001"
    datetime.fromisoformat(s[0]["created_at"])
    c = by_field(items, "contacted_at")
    assert len(c) == 1 and c[0]["old_value"] is None and c[0]["new_value"] is not None


def test_edit_logs_only_fields_that_changed(client, admin):
    r = client.patch("/leads/1", json={"name": "Client 01", "campaign": "Camp Z", "source": "Website"}, headers=admin)
    assert r.status_code == 200
    items = history(client, admin, 1)
    assert {i["field"] for i in items} == {"campaign", "source"}
    c = by_field(items, "campaign")[0]
    assert (c["old_value"], c["new_value"], c["user_id"], c["user_name"]) == ("Camp A", "Camp Z", 1, "Admin")
    s = by_field(items, "source")[0]
    assert (s["old_value"], s["new_value"]) == ("Meta Ads", "Website")


def test_edit_with_same_values_logs_nothing(client, admin):
    assert client.patch("/leads/1", json={"campaign": "Camp A"}, headers=admin).status_code == 200
    assert audit_rows() == 0


def test_reassign_logs_old_and_new_owner(client, admin):
    assert client.patch("/leads/2/assign", json={"owner_id": 4}, headers=admin).status_code == 200
    items = history(client, admin, 2)
    assert [(i["field"], i["old_value"], i["new_value"], i["user_id"]) for i in items] == [("owner_id", "3", "4", 1)]


def test_assigning_an_unassigned_lead_logs_owner_and_status(client, admin):
    assert client.patch("/leads/37/assign", json={"owner_id": 2}, headers=admin).status_code == 200
    items = history(client, admin, 37)
    o = by_field(items, "owner_id")[0]
    s = by_field(items, "status")[0]
    assert (o["old_value"], o["new_value"]) == (None, "2")
    assert (s["old_value"], s["new_value"]) == ("New Lead", "Assigned")


def test_followup_set_and_clear_are_logged(client, admin, rm1):
    when = "2035-01-01T10:00:00"
    assert client.patch("/leads/1/followup", json={"next_followup": when}, headers=rm1).status_code == 200
    assert client.patch("/leads/1/followup", json={"next_followup": None}, headers=rm1).status_code == 200
    rows = by_field(history(client, admin, 1), "next_followup")
    assert [(r["old_value"], r["new_value"]) for r in rows] == [(when, None), (None, when)]   # newest first


def test_conversion_logs_deal_value_and_date(client, admin, rm1):
    assert status(client, rm1, 1, "Converted", deal_value=250000).status_code == 200
    items = history(client, admin, 1)
    assert {i["field"] for i in items} == {"status", "deal_value", "converted_at", "contacted_at"}
    d = by_field(items, "deal_value")[0]
    assert d["old_value"] is None and float(d["new_value"]) == 250000.0
    assert by_field(items, "converted_at")[0]["new_value"] is not None


def test_nothing_is_overwritten_history_is_a_chain(client, admin, rm1):
    for s in ("Contacted", "Interested", "Follow-up Required"):
        assert status(client, rm1, 1, s).status_code == 200
    rows = list(reversed(by_field(history(client, admin, 1), "status")))     # oldest first
    assert [(r["old_value"], r["new_value"]) for r in rows] == [
        ("Assigned", "Contacted"), ("Contacted", "Interested"), ("Interested", "Follow-up Required")]


def test_rejected_requests_leave_no_log(client, admin, rm1):
    before = audit_rows()
    assert status(client, rm1, 1, "New Lead").status_code == 422
    assert status(client, rm1, 1, "Lost").status_code == 422
    assert status(client, rm1, 2, "Contacted").status_code == 403
    assert status(client, rm1, 9999, "Contacted").status_code == 404
    assert client.patch("/leads/1", json={"mobile": "9000000002"}, headers=admin).status_code == 409
    assert client.patch("/leads/1", json={"mobile": "123"}, headers=admin).status_code == 422
    assert client.patch("/leads/1/assign", json={"owner_id": 1}, headers=admin).status_code == 404
    assert client.patch("/leads/1/assign", json={"owner_id": 2}, headers=admin).status_code == 400
    assert client.post("/api/leads", json={"name": "X", "mobile": "9000000001", "source": "Website"},
                       headers={"x-api-key": main.API_KEY}).status_code == 409
    assert client.post("/api/leads", json={"name": "X", "mobile": "9444444444", "source": "Website"},
                       headers={"x-api-key": "wrong"}).status_code == 401
    assert audit_rows() == before


def test_creating_a_lead_is_logged_with_owner(client, admin, rm1, rm2, rm3):
    body = {"name": "Audit Person", "mobile": "9222222222", "email": "audit.person@example.com",
            "source": "Manual", "campaign": "Camp A"}
    r = client.post("/leads", json=body, headers=admin)
    assert r.status_code == 201
    lead = r.json()
    items = history(client, admin, lead["id"])
    assert {i["action"] for i in items} == {"created", "assigned"}
    code = by_field(items, "lead_code")[0]
    assert (code["old_value"], code["new_value"], code["user_id"]) == (None, lead["lead_code"], 1)
    name = by_field(items, "name")[0]
    assert (name["old_value"], name["new_value"]) == (None, "Audit Person")
    assert {i["field"] for i in items if i["action"] == "created"} == {
        "lead_code", "name", "mobile", "email", "source", "campaign", "status",
        "owner_id", "created_at"}
    assert all(i["old_value"] is None for i in items if i["action"] == "created")
    assert not by_field(items, "deal_value")          # an empty field is not logged
    assigned = next(i for i in items if i["action"] == "assigned")
    assert (assigned["field"], assigned["old_value"], assigned["new_value"]) == ("owner_id", None, str(lead["owner_id"]))
    owner = {2: rm1, 3: rm2, 4: rm3}[lead["owner_id"]]
    assert len(history(client, owner, lead["id"])) == 10        # 9 create rows + the assign row


def test_lead_from_api_is_logged_as_system(client, admin):
    payload = {"name": "Api Person", "mobile": "9333333333", "email": "api.person@example.com",
               "source": "Website", "campaign": "Camp A"}
    assert client.post("/api/leads", json=payload, headers={"x-api-key": main.API_KEY}).status_code == 201
    lead = client.get("/leads", params={"search": "9333333333"}, headers=admin).json()["items"][0]
    created = next(i for i in history(client, admin, lead["id"]) if i["action"] == "created")
    assert created["user_id"] is None and created["user_name"] == "API / System"


def test_delete_is_logged_and_survives_in_admin_log(client, admin):
    assert client.delete("/leads/4", headers=admin).status_code == 200
    assert client.get("/leads/4/history", headers=admin).status_code == 404
    items = client.get("/admin/audit-log", headers=admin).json()["items"]
    deleted = [i for i in items if i["action"] == "deleted"]
    assert all(i["lead_code"] == "LD-0004" and i["user_id"] == 1 for i in deleted)
    assert all(i["new_value"] is None for i in deleted)
    assert {i["field"]: i["old_value"] for i in deleted} == {
        "lead_code": "LD-0004", "name": "Client 04", "mobile": "9000000004",
        "email": "client04@example.com", "source": "Landing Page", "campaign": "Camp D",
        "status": "Lost", "owner_id": "2", "lost_reason": "Not Interested",
        "created_at": "2026-10-04T10:00:00"}


def test_history_access_rules(client, admin, rm1, rm2):
    assert client.get("/leads/1/history").status_code == 401
    assert client.get("/leads/1/history", headers=rm1).status_code == 200
    assert client.get("/leads/1/history", headers=rm2).status_code == 403
    assert client.get("/leads/37/history", headers=rm1).status_code == 403
    assert client.get("/leads/1/history", headers=admin).status_code == 200
    for h in (admin, rm1):
        assert client.get("/leads/9999/history", headers=h).status_code == 404


def test_reassigned_lead_history_moves_with_the_lead(client, admin, rm1, rm3):
    assert status(client, rm1, 1, "Contacted").status_code == 200
    assert client.patch("/leads/1/assign", json={"owner_id": 4}, headers=admin).status_code == 200
    assert client.get("/leads/1/history", headers=rm1).status_code == 403
    items = history(client, rm3, 1)
    assert {"status", "owner_id"} <= {i["field"] for i in items}


def test_admin_audit_log_listing(client, admin, rm1):
    assert client.get("/admin/audit-log").status_code == 401
    assert client.get("/admin/audit-log", headers=rm1).status_code == 403
    for s in ("Contacted", "Interested", "Follow-up Required"):
        assert status(client, rm1, 1, s).status_code == 200
    d = client.get("/admin/audit-log", params={"limit": 2}, headers=admin).json()
    assert set(d.keys()) == {"total", "page", "limit", "items"}
    assert d["total"] == audit_rows() and len(d["items"]) == 2 and d["limit"] == 2
    stamps = [i["created_at"] for i in client.get("/admin/audit-log", params={"limit": 100}, headers=admin).json()["items"]]
    assert stamps == sorted(stamps, reverse=True)
    assert client.get("/admin/audit-log", params={"page": 99}, headers=admin).json()["items"] == []
    assert client.get("/admin/audit-log", params={"limit": 0}, headers=admin).status_code == 422


def test_routes_exist_once():
    def n(path):
        return sum(1 for r in main.app.routes if getattr(r, "path", None) == path and "GET" in getattr(r, "methods", set()))
    assert n("/leads/{lead_id}/history") == 1
    assert n("/admin/audit-log") == 1
