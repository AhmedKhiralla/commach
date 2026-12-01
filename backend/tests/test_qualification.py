"""Utilities and cleanroom requalification: rules (ISO 14644-1 locations, grade limits, evaluation), the protocol library,
room data, the Annex 1 interval rule, the results grid, completion with a signature, and the failure chain."""
import datetime as dt

import pytest

from conftest import sign_in_first_time

PW = "Qual#Admin2026x"


def test_rules():
    from app import qual
    assert [qual.iso_locations(a) for a in (1, 2, 3, 10, 30, 32, 33, 1000, 2000)] == [1, 1, 2, 5, 8, 8, 9, 27, 54]
    assert qual.iso_locations(None) is None
    hv = next(p for p in qual.LIBRARY if p["code"] == "QP-HVAC")
    t = {x["code"]: x for x in hv["tests"]}
    room_b = {"role": "room", "grade": "B", "room": {"area_m2": 30, "design_ach": 20, "unidirectional": False, "temp_low": 18, "temp_high": 25}}
    room_a = {"role": "room", "grade": "A", "room": {"area_m2": 4, "unidirectional": True}}
    assert qual.applies(t["RM-PC-O"], room_b) and not qual.applies(t["RM-VEL"], room_b) and qual.applies(t["RM-VEL"], room_a)
    assert not qual.applies(t["RM-REC"], room_a) and not qual.applies(t["FLT-LEAK"], room_b)
    # Annex 1 Table 1: grade B in operation ≥0.5 µm 352 000, ≥5.0 µm 2 930; at rest 3 520 and not specified
    p05, p50 = t["RM-PC-O"]["parameters"]
    assert qual.limits(p05, t["RM-PC-O"], room_b) == (None, 352000) and qual.limits(p50, t["RM-PC-O"], room_b) == (None, 2930)
    assert qual.limits(t["RM-PC-R"]["parameters"][1], t["RM-PC-R"], room_b) == (None, None)
    assert qual.required_locations(t["RM-PC-R"], room_b) == (8, None)
    # evaluation: a location above the limit fails the block; too few locations is reported
    rows = [{"seq": i, "vals": {"p05": 1000, "p50": 10}} for i in range(1, 8)]
    assert qual.evaluate_block(t["RM-PC-R"], room_b, rows)["status"] == "too_few_locations"
    rows.append({"seq": 8, "vals": {"p05": 5000, "p50": 10}})
    ev = qual.evaluate_block(t["RM-PC-R"], room_b, rows)
    assert ev["status"] == "fail" and ev["rows"][7]["params"]["p05"]["status"] == "fail" and ev["rows"][7]["params"]["p50"]["status"] == "info"
    # design-based and relative criteria
    assert qual.evaluate_row(t["RM-ACH"], room_b, {"vals": {"ach": 19}})["status"] == "fail"
    assert qual.evaluate_row(t["AHU-VOL"], {"role": "system"}, {"vals": {"measured": 9100, "design": 10000}})["status"] == "pass"
    assert qual.evaluate_row(t["AHU-VOL"], {"role": "system"}, {"vals": {"measured": 8900, "design": 10000}})["status"] == "fail"
    # a smoke study needs its video
    assert qual.evaluate_row(t["RM-SMOKE"], room_a, {"outcome": "pass"})["status"] == "evidence_missing"
    assert qual.evaluate_row(t["RM-SMOKE"], room_a, {"outcome": "pass", "file_id": "x"})["status"] == "pass"
    assert qual.verdict([{"status": "pass"}, {"status": "skipped"}]) == "pass"
    assert qual.verdict([{"status": "pass"}, {"status": "missing"}]) is None and qual.verdict([{"status": "fail"}, {"status": "missing"}]) == "fail"
    assert qual.max_interval_months(["C", "B"]) == 6 and qual.max_interval_months(["CNC"]) is None


@pytest.fixture(scope="module")
def plant(server, platform):
    status, body, _ = platform.post("/api/platform/tenants", {"code": "QUAL", "name": "Qual Pharma",
                                                              "admin": {"email": "admin@qual.test", "full_name": "Qamar Admin"}})
    assert status == 200, body
    admin = sign_in_first_time(server, "admin@qual.test", body["temporary_password"], PW)
    status, out, _ = admin.post("/api/sample-data", {"give_me_roles": True})
    assert status == 200, out
    site = out["site_id"]
    st, u, _ = admin.post("/api/users", {"email": "qa@qual.test", "full_name": "QA Approver",
                                         "roles": [{"site_id": site, "role": "qa_approver"}]})
    assert st == 200, u
    qa = sign_in_first_time(server, "qa@qual.test", u["temporary_password"], "Qual#QaUser2026x")
    return {"admin": admin, "qa": qa, "site": site}


def sig(**extra):
    return {"email": "admin@qual.test", "password": PW, **extra}


def test_requalification_flow(plant):
    admin, site = plant["admin"], plant["site"]
    # library: six standard protocols, loaded as drafts with the asset classes they need
    status, lib, _ = admin.get("/api/qual/library")
    assert status == 200 and {p["code"] for p in lib["items"]} >= {"QP-HVAC", "QP-LAF", "QP-AIR", "QP-N2", "QP-PS", "QP-MAP"}
    status, out, _ = admin.post("/api/qual/library", {"codes": ["QP-HVAC", "QP-AIR"]})
    assert status == 200 and len(out["created"]) == 2
    assert admin.post("/api/qual/library", {"codes": ["QP-HVAC"]})[1]["created"] == []        # not twice
    hv = next(c for c in out["created"] if c["code"] == "QP-HVAC")
    status, proto, _ = admin.get(f"/api/templates/{hv['id']}")
    assert proto["kind"] == "qualification" and proto["system_type"] == "hvac" and len(proto["tests"]) == 13 and proto["can_approve"]
    # the protocol is editable while draft: tighten recovery to 15 minutes
    tests = proto["tests"]
    for x in tests:
        if x["code"] == "RM-REC":
            x["parameters"][0]["criteria"]["high"] = 15
    status, proto, _ = admin.put(f"/api/templates/{hv['id']}/tests", {"tests": [{k: v for k, v in x.items() if k not in ("id", "seq")} for x in tests]})
    assert status == 200, proto
    assert next(x for x in proto["tests"] if x["code"] == "RM-REC")["parameters"][0]["criteria"]["high"] == 15
    bad = [{**tests[0], "parameters": [{"key": "measured", "name": "M", "criteria": {"mode": "pct_of", "ref": "nope"}}]}]
    assert admin.put(f"/api/templates/{hv['id']}/tests", {"tests": [{k: v for k, v in x.items() if k not in ("id", "seq")} for x in bad]})[0] == 422
    status, proto, _ = admin.post(f"/api/templates/{hv['id']}/approve", sig())
    assert status == 200 and proto["status"] == "approved"
    assert admin.put(f"/api/templates/{hv['id']}/tests", {"tests": []})[0] == 403                # frozen
    # rooms served by AHU-01: R-101 grade B (30 m²), R-102 grade A unidirectional, R-103 grade D
    _, assets, _ = admin.get("/api/assets?q=AHU-01")
    ahu = next(a for a in assets["items"] if a["code"] == "AHU-01")
    _, locs, _ = admin.get(f"/api/sites/{site}/locations")
    loc = {l["code"]: l for l in locs["items"]}
    status, room, _ = admin.put(f"/api/locations/{loc['R-101']['id']}/room", {
        "grade": "B", "area_m2": 30, "design_ach": 20, "design_dp_pa": 15, "dp_reference": "Corridor", "temp_low": 18, "temp_high": 25,
        "rh_low": 30, "rh_high": 60, "served_by": ahu["id"]})
    assert status == 200, room
    assert room["iso_locations"] == 8 and room["max_interval_months"] == 6 and room["served"]["code"] == "AHU-01"
    admin.put(f"/api/locations/{loc['R-102']['id']}/room", {"grade": "A", "area_m2": 3, "unidirectional": True, "design_dp_pa": 10,
                                                            "temp_low": 18, "temp_high": 25, "rh_low": 30, "rh_high": 60, "served_by": ahu["id"]})
    admin.put(f"/api/locations/{loc['R-103']['id']}/room", {"grade": "D", "area_m2": 40, "design_ach": 10, "design_dp_pa": 10,
                                                            "temp_low": 18, "temp_high": 25, "rh_low": 30, "rh_high": 60, "served_by": ahu["id"]})
    _, rooms, _ = admin.get("/api/rooms")
    assert next(r for r in rooms["items"] if r["code"] == "R-101")["served_code"] == "AHU-01"
    # two terminal filters in R-101
    _, classes, _ = admin.get("/api/asset-classes")
    hepa = next(c for c in classes["items"] if c["code"] == "HEPA")
    for code in ("HEPA-101-1", "HEPA-101-2"):
        st, a, _ = admin.post("/api/assets", {"site_id": site, "code": code, "name_en": f"Terminal filter {code}", "class_id": hepa["id"],
                                              "location_id": loc["R-101"]["id"]})
        assert st == 200, a
    # Annex 1: a system serving grade A/B rooms is requalified at least every 6 months
    status, err, _ = admin.post("/api/schedules", {"asset_ids": [ahu["id"]], "kind": "qualification", "template_id": proto["id"],
                                                   "interval_value": 12, "interval_unit": "month"})
    assert status == 422 and err["error"]["code"] == "interval_too_long" and err["error"]["max_months"] == 6
    status, out, _ = admin.post("/api/schedules", {"asset_ids": [ahu["id"]], "kind": "qualification", "template_id": proto["id"],
                                                   "interval_value": 6, "interval_unit": "month", "first_due": str(dt.date.today())})
    assert status == 200 and out["created"][0]["task"]["number"].startswith("QL-"), out
    tid = out["created"][0]["task"]["id"]
    status, t, _ = admin.get(f"/api/tasks/{tid}")
    assert status == 200 and t["kind"] == "qualification"
    g = t["qual"]
    subj = {s["code"]: s for s in g["subjects"]}
    assert subj["AHU-01"]["role"] == "system" and subj["R-101"]["grade"] == "B" and subj["HEPA-101-1"]["role"] == "filter"
    tests = {x["code"]: x for x in g["tests"]}

    def block(code, subject):
        return next(b for b in g["blocks"] if b["test_id"] == tests[code]["id"] and b["subject"] == subj[subject]["key"])
    assert block("RM-PC-R", "R-101")["required_locations"] == 8 and block("RM-PC-R", "R-101")["limits"]["p05"]["high"] == 3520
    assert block("RM-VEL", "R-102") and not any(b["test_id"] == tests["RM-VEL"]["id"] and b["subject"] == subj["R-101"]["key"] for b in g["blocks"])
    assert not any(b["test_id"] == tests["RM-PC-O"]["id"] and b["subject"] == subj["R-103"]["key"] for b in g["blocks"])   # D in operation
    assert g["verdict_preview"] is None and g["counts"]["missing"] > 5
    # tasks are released when QA approves the year's requalification plan
    status, err, _ = admin.post(f"/api/tasks/{tid}/accept", {})
    assert status == 409 and err["error"]["code"] == "not_released" and "requalification plan" in err["error"]["message"]
    q = f"site_id={site}&kind=qualification&year={dt.date.today().year}"
    status, plan, _ = admin.get(f"/api/plans?{q}")
    assert status == 200 and plan["count"] >= 1 and plan["can_review"], plan
    pb = {"site_id": site, "kind": "qualification", "year": dt.date.today().year}
    assert admin.post("/api/plans/review", sig(**pb))[0] == 200
    assert plant["qa"].post("/api/plans/approve", {"email": "qa@qual.test", "password": "Qual#QaUser2026x", **pb})[0] == 200
    # accept, record the date, try to complete with results missing
    assert admin.post(f"/api/tasks/{tid}/accept", {})[0] == 200
    status, _, _ = admin.put(f"/api/tasks/{tid}/results", {"performed_date": str(dt.date.today()), "performed_by_name": "CleanAir Services"})
    assert status == 200
    status, err, _ = admin.post(f"/api/tasks/{tid}/complete", sig())
    assert status == 422 and "qual_missing" in err["error"]["problems"]

    # fill every block with passing values
    def rows_for(b):
        tst = next(x for x in g["tests"] if x["id"] == b["test_id"])
        n = b["required_locations"]
        if tst["result_type"] != "values":
            return [{"seq": 1, "outcome": "pass", "file_id": video}]
        vals = {}
        for p in tst["parameters"]:
            lo, hi = b["limits"][p["key"]]["low"], b["limits"][p["key"]]["high"]
            vals[p["key"]] = (lo + hi) / 2 if lo is not None and hi is not None else lo + 1 if lo is not None else hi / 2 if hi else 10
        if tst["code"] == "AHU-VOL":
            vals = {"measured": 10200, "design": 10000}
        return [{"seq": i, "location": f"L{i}", "vals": vals} for i in range(1, n + 1)]
    status, video = admin.upload("smoke-R102.mp4", b"\x00\x00\x00\x18ftypmp42" + b"0" * 2000, "attachment")
    video = video["id"] if status == 200 else None
    blocks = [{"test_id": b["test_id"], "subject": b["subject"], "rows": rows_for(b)} for b in g["blocks"]]
    status, t, _ = admin.put(f"/api/tasks/{tid}/qual-results", {"blocks": blocks})
    assert status == 200, t
    assert t["qual"]["counts"]["missing"] == 0 and t["qual"]["verdict_preview"] == "pass", [
        (b["status"], b["subject"]) for b in t["qual"]["blocks"] if b["status"] != "pass"]
    # one particle location above the grade B limit fails the requalification
    pc = block("RM-PC-R", "R-101")
    rows = rows_for(pc)
    rows[3]["vals"]["p05"] = 5200
    status, t, _ = admin.put(f"/api/tasks/{tid}/qual-results", {"blocks": [{"test_id": pc["test_id"], "subject": pc["subject"], "rows": rows}]})
    assert t["qual"]["verdict_preview"] == "fail"
    status, done, _ = admin.post(f"/api/tasks/{tid}/complete", sig())
    assert status == 200, done
    assert done["verdict"] == "fail" and done["impact_created"]["number"].startswith("IA-")
    assert done["deviation_created"]["number"].startswith("DEV-") and done["next_task"]["number"].startswith("QL-")
    assert done["signature"]["meaning"] == "qualification_completed"
    # the results are frozen
    assert admin.put(f"/api/tasks/{tid}/qual-results", {"blocks": []})[0] == 409
