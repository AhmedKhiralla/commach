"""The demo plant loads into a company that already has its own site, asset, templates and tasks (pilot preparation)."""
from conftest import sign_in_first_time

PW = "Own#Admin2026x"


def test_demo_loads_next_to_own_records(server, platform):
    status, body, _ = platform.post("/api/platform/tenants", {"code": "OWNWORK", "name": "Own Work Pharma",
                                                              "admin": {"email": "admin@ownwork.test", "full_name": "Own Admin"}})
    assert status == 200, body
    a = sign_in_first_time(server, "admin@ownwork.test", body["temporary_password"], PW)
    _, me, _ = a.get("/api/auth/me")
    status, site, _ = a.post("/api/sites", {"code": "MAIN", "name": "Main plant"})
    assert status == 200, site
    _, classes, _ = a.get("/api/asset-classes")
    cls = {c["code"]: c["id"] for c in classes["items"]}
    status, asset, _ = a.post("/api/assets", {"site_id": site["id"], "code": "ASSET_001", "name_en": "Test balance",
                                              "class_id": cls["BALANCE"], "status": "in_service"})
    assert status == 200, asset
    # the company's own templates with the demo's codes, and its own numbered tasks
    for kind, code in (("calibration", "CAL-BAL-ANA"), ("pm", "PM-TP")):
        st, tpl, _ = a.post("/api/templates", {"kind": kind, "code": code, "title": "Own " + code})
        assert st == 200, tpl
    st, sch, _ = a.post("/api/schedules", {"asset_ids": [asset["id"]], "kind": "calibration",
                                           "interval_value": 1, "interval_unit": "year", "basis": "floating",
                                           "performer": "internal", "last_done": "2026-01-15"})
    assert st == 200, sch
    status, out, _ = a.post("/api/sample-data", {"give_me_roles": True})
    assert status == 200, out
    assert out["assets"] > 100
    _, mine, _ = a.get("/api/tasks?kind=calibration&state=open&q=ASSET_001")
    assert mine["items"], mine
