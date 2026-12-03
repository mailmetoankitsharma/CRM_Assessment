import pytest

import main
from conftest import SEED, PASSWORDS

KEYS = {"id", "lead_code", "name", "mobile", "email", "source", "campaign", "status",
        "owner_id", "deal_value", "lost_reason", "next_followup", "contacted_at",
        "converted_at", "created_at"}
VALID_NEW = {"name": "Brand New", "mobile": "9111111111", "email": "brand.new@example.com",
             "source": "Manual", "campaign": "Camp A"}


# ---------- helpers ----------
def listing(client, headers, **params):
    params.setdefault("limit", 100)
    r = client.get("/leads", params=params, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def codes(data):
    return {i["lead_code"] for i in data["items"]}


def expected(pred=None, owner=None):
    return {s["lead_code"] for s in SEED
            if (pred is None or pred(s)) and (owner is None or s["owner_id"] == owner)}


def one(client, headers, lead_id):
    r = client.get(f"/leads/{lead_id}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def count_rows(model):
    db = main.SessionLocal()
    try:
        return db.query(model).count()
    finally:
        db.close()


# ---------- A. auth and role guards ----------
UNAUTH = [
    ("GET", "/leads", None),
    ("GET", "/leads/1", None),
    ("POST", "/leads", VALID_NEW),
    ("PATCH", "/leads/1", {"campaign": "x"}),
    ("DELETE", "/leads/1", None),
    ("PATCH", "/leads/1/assign", {"owner_id": 3}),
]


@pytest.mark.parametrize("method,path,body", UNAUTH)
def test_no_token_is_401(client, method, path, body):
    assert client.request(method, path, json=body).status_code == 401


def test_bad_token_and_bad_logins(client):
    r = client.get("/leads", headers={"Authorization": "Bearer garbage"})
    assert r.status_code == 401
    assert client.post("/auth/login", data={"username": "admin@crm.com", "password": "wrong"}).status_code == 401
    assert client.post("/auth/login", data={"username": "nobody@crm.com", "password": "x"}).status_code == 401


def test_real_login_endpoint_for_all_users(client):
    emails = {1: "admin@crm.com", 2: "rm1@crm.com", 3: "rm2@crm.com", 4: "rm3@crm.com"}
    roles = {1: "admin", 2: "rm", 3: "rm", 4: "rm"}
    for uid, email in emails.items():
        r = client.post("/auth/login", data={"username": email, "password": PASSWORDS[uid]})
        assert r.status_code == 200, email
        me = client.get("/auth/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"})
        assert me.status_code == 200 and me.json()["role"] == roles[uid]


def test_rm_blocked_from_admin_actions_before_existence_check(client, rm1, db_lead):
    before = {i: db_lead(i) for i in (1, 2)}
    calls = [
        ("PATCH", "/leads/1", {"campaign": "x"}),
        ("PATCH", "/leads/2", {"campaign": "x"}),
        ("PATCH", "/leads/9999", {"campaign": "x"}),
        ("DELETE", "/leads/1", None),
        ("DELETE", "/leads/9999", None),
        ("PATCH", "/leads/1/assign", {"owner_id": 3}),
        ("PATCH", "/leads/9999/assign", {"owner_id": 3}),
        ("POST", "/leads", VALID_NEW),
    ]
    for method, path, body in calls:
        assert client.request(method, path, json=body, headers=rm1).status_code == 403, (method, path)
    assert {i: db_lead(i) for i in (1, 2)} == before


# ---------- B. list and pagination ----------
def test_list_shape_and_default_order(client, admin):
    r = client.get("/leads", headers=admin)
    assert r.status_code == 200
    d = r.json()
    assert set(d.keys()) == {"total", "page", "limit", "items"}
    assert d["total"] == 37 and d["page"] == 1 and d["limit"] == 10 and len(d["items"]) == 10
    assert all(set(i.keys()) == KEYS for i in d["items"])
    assert d["items"][0]["lead_code"] == "LD-0037"


def test_pagination(client, admin):
    sizes, seen = [], []
    for p in (1, 2, 3, 4):
        d = listing(client, admin, page=p, limit=10)
        assert d["total"] == 37
        sizes.append(len(d["items"]))
        seen += [i["id"] for i in d["items"]]
    assert sizes == [10, 10, 10, 7]
    assert sorted(seen) == list(range(1, 38))
    d5 = listing(client, admin, page=5, limit=10)
    assert d5["items"] == [] and d5["total"] == 37
    for bad in ({"page": 0}, {"limit": 0}, {"limit": 101}):
        assert client.get("/leads", params=bad, headers=admin).status_code == 422
    assert len(listing(client, admin, limit=100)["items"]) == 37


def test_rm_sees_only_own_leads(client, admin, rm1, rm2, rm3):
    sets = {}
    for name, hdr, uid in (("rm1", rm1, 2), ("rm2", rm2, 3), ("rm3", rm3, 4)):
        d = listing(client, hdr)
        assert d["total"] == 12
        assert all(i["owner_id"] == uid for i in d["items"])
        sets[name] = codes(d)
    assert not (sets["rm1"] & sets["rm2"]) and not (sets["rm1"] & sets["rm3"]) and not (sets["rm2"] & sets["rm3"])
    assert sets["rm1"] | sets["rm2"] | sets["rm3"] == expected() - {"LD-0037"}
    assert len(listing(client, rm1, limit=10, page=2)["items"]) == 2


# ---------- C. search ----------
@pytest.mark.parametrize("term", ["Neha", "neha", "NEHA", " Neha "])
def test_search_neha_matches_neha_and_sneha(client, admin, term):
    assert codes(listing(client, admin, search=term)) == {"LD-0005", "LD-0020"}


@pytest.mark.parametrize("term", ["9000000007", "client07@example.com", "LD-0007", "ld-0007"])
def test_search_by_mobile_email_code(client, admin, term):
    assert codes(listing(client, admin, search=term)) == {"LD-0007"}


def test_search_partial_code(client, admin):
    want = {s["lead_code"] for s in SEED if "ld-003" in s["lead_code"].lower()}
    assert codes(listing(client, admin, search="LD-003")) == want


def test_search_empty_and_no_match(client, admin):
    assert listing(client, admin, search="zzzz")["total"] == 0
    assert listing(client, admin, search="")["total"] == 37
    assert listing(client, admin, search="   ")["total"] == 37


@pytest.mark.parametrize("term", ["%", "_"])
def test_search_wildcards_are_literal(client, admin, term):
    assert listing(client, admin, search=term)["total"] == 0


def test_search_too_long(client, admin):
    assert client.get("/leads", params={"search": "a" * 101}, headers=admin).status_code == 422


def test_search_respects_rm_isolation(client, admin, rm1, rm2, rm3):
    assert listing(client, rm2, search="Neha")["total"] == 2
    assert listing(client, rm1, search="Neha")["total"] == 0
    assert listing(client, rm3, search="Neha")["total"] == 0
    assert listing(client, rm1, search="9000000005")["total"] == 0
    assert listing(client, admin, search="9000000005")["total"] == 1


# ---------- D. filters ----------
@pytest.mark.parametrize("value", ["Converted", "Converted "])
def test_filter_status(client, admin, value):
    assert codes(listing(client, admin, status=value)) == expected(lambda s: s["status"] == "Converted")


def test_filter_empty_value_is_ignored(client, admin):
    assert listing(client, admin, status="")["total"] == 37


def test_filter_source_campaign_combo(client, admin):
    assert codes(listing(client, admin, source="Google Ads")) == expected(lambda s: s["source"] == "Google Ads")
    assert codes(listing(client, admin, campaign="Camp B")) == expected(lambda s: s["campaign"] == "Camp B")
    got = listing(client, admin, status="Contacted", source="Meta Ads", owner_id=2)
    assert codes(got) == expected(lambda s: s["status"] == "Contacted" and s["source"] == "Meta Ads", owner=2)


def test_filter_owner(client, admin):
    d = listing(client, admin, owner_id=2)
    assert d["total"] == 12 and all(i["owner_id"] == 2 for i in d["items"])
    assert listing(client, admin, owner_id=9999)["total"] == 0


def test_filters_cannot_break_rm_isolation(client, rm1):
    assert listing(client, rm1, owner_id=3)["total"] == 0
    assert listing(client, rm1, owner_id=2)["total"] == 12
    assert codes(listing(client, rm1, status="Converted")) == expected(lambda s: s["status"] == "Converted", owner=2)


@pytest.mark.parametrize("params,want", [
    ({"date_from": "2026-10-10", "date_to": "2026-10-10"}, {"LD-0010", "LD-0011"}),
    ({"date_from": "2026-10-11", "date_to": "2026-10-11"}, set()),
    ({"date_from": "2026-11-05"}, {"LD-0036", "LD-0037"}),
    ({"date_to": "2026-10-02"}, {"LD-0001", "LD-0002"}),
])
def test_date_filters(client, admin, params, want):
    assert codes(listing(client, admin, **params)) == want


def test_date_errors(client, admin):
    r = client.get("/leads", params={"date_from": "2026-11-30", "date_to": "2026-11-01"}, headers=admin)
    assert r.status_code == 400
    assert client.get("/leads", params={"date_from": "abc"}, headers=admin).status_code == 422


def test_date_filter_with_rm_isolation(client, rm1, rm2, rm3):
    p = {"date_from": "2026-10-10", "date_to": "2026-10-10"}
    assert codes(listing(client, rm1, **p)) == {"LD-0010"}
    assert codes(listing(client, rm2, **p)) == {"LD-0011"}
    assert listing(client, rm3, **p)["total"] == 0


# ---------- E. sort ----------
def test_sort_name(client, admin):
    asc = [i["name"] for i in listing(client, admin, sort_by="name", order="asc")["items"]]
    desc = [i["name"] for i in listing(client, admin, sort_by="name", order="desc")["items"]]
    assert asc == sorted(s["name"] for s in SEED)
    assert desc == list(reversed(asc))


def test_sort_created_at(client, admin):
    want = [s["lead_code"] for s in sorted(SEED, key=lambda s: s["created_at"])]
    asc = [i["lead_code"] for i in listing(client, admin, sort_by="created_at", order="asc")["items"]]
    desc = [i["lead_code"] for i in listing(client, admin, sort_by="created_at", order="desc")["items"]]
    assert asc == want and asc[0] == "LD-0001" and asc[-1] == "LD-0037"
    assert desc == list(reversed(want))


def test_sort_lead_code(client, admin):
    want = sorted(s["lead_code"] for s in SEED)
    assert [i["lead_code"] for i in listing(client, admin, sort_by="lead_code", order="asc")["items"]] == want
    assert [i["lead_code"] for i in listing(client, admin, sort_by="lead_code", order="desc")["items"]] == list(reversed(want))


def test_sort_status_with_tiebreak(client, admin):
    items = listing(client, admin, sort_by="status", order="asc")["items"]
    pairs = list(zip(items, items[1:]))
    assert all(a["status"] <= b["status"] for a, b in pairs)
    assert all(a["id"] < b["id"] for a, b in pairs if a["status"] == b["status"])


def test_sort_invalid_values(client, admin):
    assert client.get("/leads", params={"sort_by": "password"}, headers=admin).status_code == 422
    assert client.get("/leads", params={"order": "up"}, headers=admin).status_code == 422


def test_filter_sort_and_page_together(client, admin):
    conv = sorted((s for s in SEED if s["status"] == "Converted"), key=lambda s: s["name"])
    d = listing(client, admin, status="Converted", sort_by="name", order="asc", limit=2, page=2)
    assert d["total"] == len(conv)
    assert [i["lead_code"] for i in d["items"]] == [s["lead_code"] for s in conv[2:4]]


def test_rm_sort_only_own(client, rm1):
    d = listing(client, rm1, sort_by="name", order="asc")
    assert [i["name"] for i in d["items"]] == sorted(s["name"] for s in SEED if s["owner_id"] == 2)


# ---------- F. edit ----------
def test_edit_single_field(client, admin, rm1, db_lead):
    old = one(client, admin, 1)
    r = client.patch("/leads/1", json={"campaign": "Diwali Offer Updated"}, headers=admin)
    assert r.status_code == 200, r.text
    assert r.json() == {**old, "campaign": "Diwali Offer Updated"}
    assert db_lead(1) == r.json()
    assert one(client, rm1, 1)["campaign"] == "Diwali Offer Updated"
    new = r.json()
    for k in ("owner_id", "status", "lead_code", "created_at"):
        assert new[k] == old[k]


def test_edit_multiple_fields_and_normalisation(client, admin):
    r = client.patch("/leads/1", headers=admin, json={
        "name": "New Name", "mobile": "+91 98765 43211", "email": " New.Email@Gmail.com ",
        "source": "Meta Ads", "campaign": "X"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert (d["name"], d["mobile"], d["email"], d["source"], d["campaign"]) == (
        "New Name", "9876543211", "new.email@gmail.com", "Meta Ads", "X")


def test_edit_can_clear_email_and_campaign(client, admin):
    assert client.patch("/leads/1", json={"email": None}, headers=admin).json()["email"] is None
    assert client.patch("/leads/1", json={"campaign": None}, headers=admin).json()["campaign"] is None


@pytest.mark.parametrize("body", [
    {"mobile": "9000000002"},
    {"mobile": "+91 90000 00002"},
    {"email": "CLIENT02@EXAMPLE.COM"},
])
def test_edit_duplicates_are_409(client, admin, db_lead, body):
    before = db_lead(1)
    r = client.patch("/leads/1", json=body, headers=admin)
    assert r.status_code == 409 and "LD-0002" in r.text
    assert db_lead(1) == before


def test_edit_own_values_is_not_a_duplicate(client, admin):
    assert client.patch("/leads/1", json={"mobile": "9000000001"}, headers=admin).status_code == 200
    assert client.patch("/leads/1", json={"email": "client01@example.com"}, headers=admin).status_code == 200


def test_edit_is_all_or_nothing(client, admin, db_lead):
    before = db_lead(1)
    r = client.patch("/leads/1", json={"name": "Valid Name", "mobile": "123"}, headers=admin)
    assert r.status_code == 422
    assert db_lead(1) == before


BAD_BODIES = [
    {"mobile": "12345"}, {"mobile": "5123456789"}, {"email": "not-an-email"},
    {"source": "TikTok"}, {"name": "   "}, {"name": None}, {"mobile": None},
    {"source": None}, {"name": 123},
]


@pytest.mark.parametrize("body", BAD_BODIES)
def test_edit_invalid_input_is_422(client, admin, db_lead, body):
    before = db_lead(1)
    assert client.patch("/leads/1", json=body, headers=admin).status_code == 422
    assert db_lead(1) == before


@pytest.mark.parametrize("field,value", [
    ("owner_id", 3), ("status", "Lost"), ("lead_code", "LD-9999"), ("id", 99),
    ("deal_value", 5.0), ("lost_reason", "Other"), ("created_at", "2020-01-01T00:00:00"),
])
def test_edit_cannot_touch_protected_fields(client, admin, db_lead, field, value):
    before = db_lead(1)
    assert client.patch("/leads/1", json={field: value}, headers=admin).status_code == 422
    assert client.patch("/leads/1", json={"campaign": "Z", field: value}, headers=admin).status_code == 422
    assert db_lead(1) == before


def test_edit_empty_missing_and_not_found(client, admin):
    assert client.patch("/leads/1", json={}, headers=admin).status_code == 400
    assert client.patch("/leads/1", headers=admin).status_code == 422
    assert client.patch("/leads/9999", json={"campaign": "x"}, headers=admin).status_code == 404
    assert client.patch("/leads/abc", json={"campaign": "x"}, headers=admin).status_code == 422


# ---------- G. reassign ----------
def test_reassign_moves_visibility(client, admin, rm1, rm2, rm3):
    old = one(client, admin, 2)                       # owner RM2 (id 3), status Contacted
    assert old["owner_id"] == 3 and old["status"] == "Contacted"
    assert client.get("/leads/2", headers=rm2).status_code == 200
    r = client.patch("/leads/2/assign", json={"owner_id": 4}, headers=admin)
    assert r.status_code == 200, r.text
    assert r.json() == {**old, "owner_id": 4}
    assert client.get("/leads/2", headers=rm2).status_code == 403
    assert client.get("/leads/2", headers=rm3).status_code == 200
    assert listing(client, rm1)["total"] == 12
    assert listing(client, rm2)["total"] == 11
    assert listing(client, rm3)["total"] == 13
    assert listing(client, admin)["total"] == 37


def test_reassign_same_rm_and_back(client, admin):
    assert client.patch("/leads/2/assign", json={"owner_id": 4}, headers=admin).status_code == 200
    assert client.patch("/leads/2/assign", json={"owner_id": 4}, headers=admin).status_code == 400
    assert client.patch("/leads/2/assign", json={"owner_id": 3}, headers=admin).status_code == 200


@pytest.mark.parametrize("body,code", [
    ({"owner_id": 1}, 404), ({"owner_id": 9999}, 404), ({"owner_id": "abc"}, 422), ({"owner_id": None}, 422),
])
def test_reassign_bad_target(client, admin, db_lead, body, code):
    before = db_lead(2)
    assert client.patch("/leads/2/assign", json=body, headers=admin).status_code == code
    assert db_lead(2) == before


def test_reassign_missing_body_and_missing_lead(client, admin):
    assert client.patch("/leads/2/assign", headers=admin).status_code == 422
    assert client.patch("/leads/9999/assign", json={"owner_id": 2}, headers=admin).status_code == 404


def test_reassign_unassigned_lead_becomes_assigned(client, admin, rm1):
    for who in (2, 3, 4):
        assert listing(client, admin, owner_id=who)["total"] == 12
    assert "LD-0037" not in codes(listing(client, rm1))
    r = client.patch("/leads/37/assign", json={"owner_id": 2}, headers=admin)
    assert r.status_code == 200
    assert r.json()["owner_id"] == 2 and r.json()["status"] == "Assigned"
    assert listing(client, rm1)["total"] == 13


def test_reassign_ignores_auto_assign_switch(client, admin):
    r = client.patch("/admin/rms/4/auto-assign", params={"enabled": "false"}, headers=admin)
    assert r.status_code == 200
    assert client.patch("/leads/1/assign", json={"owner_id": 4}, headers=admin).status_code == 200


def test_reassign_changes_only_owner(client, admin):
    before = one(client, admin, 3)                    # converted, owner id 4
    assert before["status"] == "Converted" and before["deal_value"] == 103000.0
    r = client.patch("/leads/3/assign", json={"owner_id": 2}, headers=admin)
    assert r.status_code == 200
    assert {k: v for k, v in r.json().items() if k != "owner_id"} == {k: v for k, v in before.items() if k != "owner_id"}
    assert r.json()["owner_id"] == 2


# ---------- H. delete ----------
def test_rm_cannot_delete(client, rm1, db_lead):
    assert client.delete("/leads/1", headers=rm1).status_code == 403
    assert db_lead(1) is not None


def test_admin_delete(client, admin, rm1, db_lead):
    snapshot = db_lead(5)
    r = client.delete("/leads/4", headers=admin)
    assert r.status_code == 200 and r.json() == {"message": "Lead LD-0004 deleted"}
    assert client.get("/leads/4", headers=admin).status_code == 404
    assert db_lead(4) is None
    assert listing(client, admin)["total"] == 36
    assert listing(client, rm1)["total"] == 11
    assert client.delete("/leads/4", headers=admin).status_code == 404
    assert client.delete("/leads/9999", headers=admin).status_code == 404
    assert db_lead(5) == snapshot
    assert count_rows(main.User) == 4


def test_deleted_lead_mobile_and_email_can_be_reused(client, admin):
    assert client.delete("/leads/4", headers=admin).status_code == 200
    body = {"name": "Re Add", "mobile": "9000000004", "email": "client04@example.com", "source": "Manual"}
    assert client.post("/leads", json=body, headers=admin).status_code == 201


def test_delete_unassigned_lead(client, admin):
    assert client.delete("/leads/37", headers=admin).status_code == 200


# ---------- I. regression (steps 4 to 6) ----------
def test_rm_lead_access_rules(client, rm1):
    assert client.get("/leads/1", headers=rm1).status_code == 200
    assert client.get("/leads/2", headers=rm1).status_code == 403
    assert client.get("/leads/9999", headers=rm1).status_code == 404


def test_add_lead_round_robin_duplicates_validation(client, admin, rm1):
    owners, made = [], []
    for i in (1, 2, 3):
        body = {"name": f"New {i}", "mobile": f"98000000{i:02d}", "email": f"new{i}@example.com",
                "source": "Manual", "campaign": "Camp A"}
        r = client.post("/leads", json=body, headers=admin)
        assert r.status_code == 201, r.text
        owners.append(r.json()["owner_id"]); made.append(r.json())
    assert owners == [2, 3, 4]
    assert [m["lead_code"] for m in made] == ["LD-0038", "LD-0039", "LD-0040"]
    assert all(m["status"] == "Assigned" for m in made)
    dup = {"name": "New 1", "mobile": "9800000001", "email": "other@example.com", "source": "Manual"}
    assert client.post("/leads", json=dup, headers=admin).status_code == 409
    assert client.post("/leads", json={**VALID_NEW, "mobile": "12345"}, headers=admin).status_code == 422
    assert client.post("/leads", json={**VALID_NEW, "source": "TikTok"}, headers=admin).status_code == 422
    assert client.post("/leads", json=VALID_NEW, headers=rm1).status_code == 403


def test_round_robin_skips_disabled_rm(client, admin, rm1):
    r = client.patch("/admin/rms/4/auto-assign", params={"enabled": "false"}, headers=admin)
    assert r.status_code == 200 and r.json()["auto_assign"] is False
    owners = []
    for i in range(5):
        body = {"name": f"Rr {i}", "mobile": f"97000000{i:02d}", "email": f"rr{i}@example.com", "source": "Manual"}
        resp = client.post("/leads", json=body, headers=admin)
        assert resp.status_code == 201, resp.text
        owners.append(resp.json()["owner_id"])
    assert set(owners) <= {2, 3} and 4 not in owners
    rms = client.get("/admin/rms", headers=admin).json()
    assert next(x for x in rms if x["id"] == 4)["auto_assign"] is False
    assert client.get("/admin/rms", headers=rm1).status_code == 403
    assert client.patch("/admin/rms/4/auto-assign", params={"enabled": "true"}, headers=rm1).status_code == 403


def test_lead_api_end_to_end(client, admin, rm1):
    key = {"x-api-key": main.API_KEY}
    payload = {"name": "Api Person", "mobile": "9111111119", "email": "api.person@example.com",
               "source": "Website", "campaign": "Camp A"}
    assert client.post("/api/leads", json=payload, headers=key).status_code == 201
    db = main.SessionLocal()
    try:
        lead = db.query(main.Lead).filter(main.Lead.mobile == "9111111119").one()
        assert lead.source == "Website" and lead.campaign == "Camp A" and lead.owner_id in (2, 3, 4)
    finally:
        db.close()
    assert client.post("/api/leads", json=payload, headers={"x-api-key": "wrong"}).status_code == 401
    assert client.post("/api/leads", json=payload).status_code == 401
    assert client.post("/api/leads", json=payload, headers=key).status_code == 409
    assert count_rows(main.Lead) == 38
    assert count_rows(main.FailedIntegration) == 1
    logs = client.get("/admin/api-logs", headers=admin)
    assert logs.status_code == 200 and {201, 401, 409} <= {x["status_code"] for x in logs.json()}
    assert len(client.get("/admin/failed-integrations", headers=admin).json()) == 1
    assert client.get("/admin/api-logs", headers=rm1).status_code == 403
    assert client.get("/admin/failed-integrations", headers=rm1).status_code == 403


# ---------- J. app integrity ----------
def test_routes_are_not_duplicated():
    def n(path, method):
        return sum(1 for r in main.app.routes
                   if getattr(r, "path", None) == path and method in getattr(r, "methods", set()))
    assert n("/leads", "GET") == 1
    assert n("/leads/{lead_id}", "PATCH") == 1
    assert n("/leads/{lead_id}", "DELETE") == 1
    assert n("/leads/{lead_id}/assign", "PATCH") == 1


def test_openapi_loads(client):
    assert client.get("/openapi.json").status_code == 200
