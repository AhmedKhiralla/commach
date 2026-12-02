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
    room_d = {"role": "room", "grade": "D", "room": {"dp_min": 5, "dp_max": 25, "design_dp_pa": 10}}
    assert qual.evaluate_row(t["RM-DP"], room_d, {"vals": {"dp": 7}})["status"] == "pass"     # below design, inside the accepted range
    assert qual.evaluate_row(t["RM-DP"], room_d, {"vals": {"dp": 26}})["status"] == "fail"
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
    status, out, _ = admin.post("/api/sample-data", {"give_me_roles": True, "qualification": False})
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
        "grade": "B", "area_m2": 30, "design_ach": 20, "design_dp_pa": 15, "dp_min": 10, "dp_max": 30, "dp_reference": "Corridor", "temp_low": 18, "temp_high": 25,
        "rh_low": 30, "rh_high": 60, "served_by": ahu["id"]})
    assert status == 200, room
    assert room["iso_locations"] == 8 and room["max_interval_months"] == 6 and room["served"]["code"] == "AHU-01"
    admin.put(f"/api/locations/{loc['R-102']['id']}/room", {"grade": "A", "area_m2": 3, "unidirectional": True, "design_dp_pa": 10, "dp_min": 5, "dp_max": 25,
                                                            "temp_low": 18, "temp_high": 25, "rh_low": 30, "rh_high": 60, "served_by": ahu["id"]})
    admin.put(f"/api/locations/{loc['R-103']['id']}/room", {"grade": "D", "area_m2": 40, "design_ach": 10, "design_dp_pa": 10, "dp_min": 5, "dp_max": 25,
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
    # every test has its own record and signature: nothing is signed yet
    status, err, _ = admin.post(f"/api/tasks/{tid}/complete", sig())
    assert status == 422 and any(p.startswith("qual_unsigned:") for p in err["error"]["problems"]), err
    tid_of = {x["code"]: x["id"] for x in t["qual"]["tests"]}
    status, err, _ = admin.post(f"/api/tasks/{tid}/qual-tests/{tid_of['RM-PC-R']}/sign", sig())
    assert status == 422 and "performed_date" in err["error"]["problems"]
    # one contractor visit covers most tests; temperature and humidity come from engineering a few days later
    _, vendors, _ = admin.get("/api/vendors")
    vendor = vendors["items"][0]["id"]
    status, rep = admin.upload("contractor-report.pdf", _tiny_pdf(), "certificate")
    assert status == 200, rep
    contractor = [x["test_id"] for x in t["qual"]["records"] if x["test_code"] not in ("RM-TEMP", "RM-RH")]
    visit = str(dt.date.today() - dt.timedelta(days=5))
    status, t, _ = admin.post(f"/api/tasks/{tid}/qual-tests/apply", {
        "test_ids": contractor, "fields": ["performed_date", "performer", "report_no", "report_file_id"],
        "values": {"performed_date": visit, "performer": "external", "vendor_id": vendor, "report_no": "CAS-RQ-77", "report_file_id": rep["id"]}})
    assert status == 200, t
    recs = {r["test_code"]: r for r in t["qual"]["records"]}
    assert recs["RM-PC-R"]["performed_date"] == visit and recs["RM-PC-R"]["vendor_id"] == vendor and recs["RM-PC-R"]["report_filename"]
    assert recs["RM-TEMP"]["performed_date"] is None
    for code in ("RM-TEMP", "RM-RH"):
        status, t, _ = admin.put(f"/api/tasks/{tid}/qual-tests/{tid_of[code]}", {"performed_date": str(dt.date.today()), "performer": "internal",
                                                                                "performed_by_name": "Eng. Karim (BMS)"})
        assert status == 200, t
    # signing the failed test opens the impact assessment and the deviation at once
    status, out, _ = admin.post(f"/api/tasks/{tid}/qual-tests/{tid_of['RM-PC-R']}/sign", sig())
    assert status == 200, out
    assert out["impact_created"]["number"].startswith("IA-") and out["deviation_created"]["number"].startswith("DEV-")
    rec = next(r for r in out["qual"]["records"] if r["test_code"] == "RM-PC-R")
    assert rec["status"] == "signed" and rec["verdict"] == "fail" and rec["signed_by_name"] and rec["sig_statement"].startswith("I confirm this test")
    # a signed test is frozen: its record and results do not change
    assert admin.put(f"/api/tasks/{tid}/qual-tests/{tid_of['RM-PC-R']}", {"performed_date": visit, "performer": "internal"})[0] == 409
    rows[3]["vals"]["p05"] = 100
    _, t, _ = admin.put(f"/api/tasks/{tid}/qual-results", {"blocks": [{"test_id": pc["test_id"], "subject": pc["subject"], "rows": rows}]})
    assert next(b for b in t["qual"]["blocks"] if b["test_id"] == pc["test_id"] and b["subject"] == pc["subject"])["status"] == "fail"
    # reopened with a reason, it can be corrected and is signed again; no second impact assessment
    assert admin.post(f"/api/tasks/{tid}/qual-tests/{tid_of['RM-PC-R']}/reopen", {"reason": "x"})[0] == 422
    status, t, _ = admin.post(f"/api/tasks/{tid}/qual-tests/{tid_of['RM-PC-R']}/reopen", {"reason": "Location 4 transcribed from the wrong sheet"})
    assert status == 200 and next(r for r in t["qual"]["records"] if r["test_code"] == "RM-PC-R")["status"] == "open"
    rows[3]["vals"]["p05"] = 5300
    admin.put(f"/api/tasks/{tid}/qual-results", {"blocks": [{"test_id": pc["test_id"], "subject": pc["subject"], "rows": rows}]})
    status, out, _ = admin.post(f"/api/tasks/{tid}/qual-tests/{tid_of['RM-PC-R']}/sign", sig())
    assert status == 200 and out["impact_created"] is None
    # the rest are signed one by one; then the task
    for r in out["qual"]["records"]:
        if r["status"] != "signed" and not r["state"]["empty"]:
            st_, o_, _ = admin.post(f"/api/tasks/{tid}/qual-tests/{r['test_id']}/sign", sig())
            assert st_ == 200, (r["test_code"], o_)
    status, done, _ = admin.post(f"/api/tasks/{tid}/complete", sig())
    assert status == 200, done
    assert done["verdict"] == "fail" and done["impact_created"] is None and done["deviation_created"] is None
    assert done["impact"]["number"].startswith("IA-") and done["deviation"]["number"].startswith("DEV-")
    assert done["performed_date"] == str(dt.date.today()) and done["next_task"]["number"].startswith("QL-")
    assert done["signature"]["meaning"] == "qualification_completed"
    # the results are frozen
    assert admin.put(f"/api/tasks/{tid}/qual-results", {"blocks": []})[0] == 409


def test_demo_and_add_on(plant, server, platform):
    admin = plant["admin"]
    # a demo plant loaded before qualification existed gets it added once
    status, out, _ = admin.post("/api/sample-data/qualification", {})
    assert status == 409 and out["error"]["code"] == "exists"           # this site has requalification from the flow test
    status, body, _ = platform.post("/api/platform/tenants", {"code": "QDEMO", "name": "Qual Demo",
                                                              "admin": {"email": "admin@qdemo.test", "full_name": "Demo Admin"}})
    demo = sign_in_first_time(server, "admin@qdemo.test", body["temporary_password"], PW)
    assert demo.post("/api/sample-data/qualification", {})[0] == 404       # no demo plant yet
    status, out, _ = demo.post("/api/sample-data", {"give_me_roles": True, "qualification": False})
    assert status == 200 and "qual_schedules" not in out
    status, out, _ = demo.post("/api/sample-data/qualification", {})
    assert status == 200, out
    assert out["qual_protocols"] == 6 and out["qual_schedules"] == 9 and out["qual_assets"] >= 20
    assert demo.post("/api/sample-data/qualification", {})[0] == 409
    # what the demo shows
    status, lst, _ = demo.get("/api/templates?kind=qualification")
    assert {x["code"] for x in lst["items"] if x["status"] == "approved"} >= {"QP-HVAC", "QP-LAF", "QP-AIR", "QP-N2", "QP-PS", "QP-MAP"}
    _, rooms, _ = demo.get("/api/rooms")
    r205 = next(r for r in rooms["items"] if r["code"] == "R-205")
    assert r205["grade"] == "C" and r205["served_code"] == "AHU-04" and r205["filters"] == 3 and r205["dp_min"] == 10
    status, tl, _ = demo.get("/api/tasks?kind=qualification&state=in_progress")
    ahu = next(t for t in tl["items"] if t["asset_code"] == "AHU-01")
    _, t, _ = demo.get(f"/api/tasks/{ahu['id']}")
    assert t["released"] and t["qual"]["counts"]["missing"] == 0 and t["qual"]["verdict_preview"] == "fail" and t["certificate"]
    assert t["previous"] and t["previous"][0]["verdict"] == "pass"
    fails = [b for b in t["qual"]["blocks"] if b["status"] == "fail"]
    assert len(fails) == 1 and fails[0]["subject"].startswith("r:")
    # trends over four years of requalifications: the three demo stories are flagged
    status, tr, _ = demo.get("/api/analysis/qual-trends")
    assert status == 200, tr
    flag = {(x["subject"]["code"], x["test"]["code"], x["param"]["key"]): x for x in tr["series"]}
    assert flag[("R-103", "RM-PC-R", "p05")]["status"] == "near" and len(flag[("R-103", "RM-PC-R", "p05")]["points"]) == 4
    assert flag[("R-105", "RM-DP", "dp")]["status"] == "trend" and flag[("R-105", "RM-DP", "dp")]["projected_crossing"]
    assert flag[("HEPA-205-1", "FLT-LEAK", "pen")]["status"] == "trend"
    assert tr["counts"]["fail"] == 0 and tr["counts"]["ok"] > 50
    status, one, _ = demo.get(f"/api/analysis/qual-trends?system_id={ahu['asset_id']}")
    assert status == 200 and {x["system"]["code"] for x in one["series"]} == {"AHU-01"}
    status, summ, _ = demo.get("/api/analysis/summary?kind=qualification&months=36")
    assert status == 200 and summ["completed"] >= 27
    # the demo moment: completing it opens the impact assessment and the deviation
    # the contractor's tests are signed; the failed particle test and engineering's own readings wait for a signature
    open_ = {r["test_code"]: r for r in t["qual"]["records"] if r["status"] == "open"}
    assert set(open_) == {"RM-PC-R", "RM-TEMP", "RM-RH", "AHU-ALM", "AHU-FDP"}, set(open_)
    assert open_["RM-TEMP"]["performer"] == "internal" and open_["RM-PC-R"]["report_filename"]
    signed_ = [r for r in t["qual"]["records"] if r["status"] == "signed"]
    assert signed_ and all(r["performer"] == "external" and r["source"] == "demo" for r in signed_)
    me = {"email": "admin@qdemo.test", "password": PW}
    status, out, _ = demo.post(f"/api/tasks/{ahu['id']}/qual-tests/{open_['RM-PC-R']['test_id']}/sign", me)
    assert status == 200 and out["impact_created"] and out["deviation_created"], out
    for code in ("RM-TEMP", "RM-RH", "AHU-ALM", "AHU-FDP"):
        assert demo.post(f"/api/tasks/{ahu['id']}/qual-tests/{open_[code]['test_id']}/sign", me)[0] == 200
    status, done, _ = demo.post(f"/api/tasks/{ahu['id']}/complete", me)
    assert status == 200, done
    assert done["verdict"] == "fail" and done["impact"] and done["deviation"]
    r103 = next(x for x in demo.get("/api/analysis/qual-trends")[1]["series"] if x["subject"]["code"] == "R-103" and x["param"]["key"] == "p05")
    assert r103["status"] == "fail" and r103["points"][-1]["fails"] == 1 and r103["used_pct"] > 100
    # the requalification report: signed, the failure, the impact assessment and the deviation, the contractor's report
    status, pdf, h = demo.get(f"/api/tasks/{ahu['id']}/qual-report.pdf", raw=True)
    assert status == 200 and pdf[:4] == b"%PDF" and "AHU-01" in h["content-disposition"]
    text = _pdf_text(pdf)
    for needle in ("Requalification report", "COMPLETED", "Does not meet the acceptance criteria", "R-103", "FAIL",
                   done["impact_number"] if "impact_number" in done else "Impact assessment", "Deviation", "Record SHA-256"):
        assert needle in text, needle
    # the other systems: LAF unit (equipment + its filters), compressed air (points of use), cold room mapping
    _, tl, _ = demo.get("/api/tasks?kind=qualification&state=open")
    codes = {x["asset_code"] for x in tl["items"]} | {x["asset_code"] for x in demo.get("/api/tasks?kind=qualification&state=overdue")[1]["items"]}
    assert {"LAF-01", "CA-01", "CR-01", "N2-01"} <= codes
    laf = next(x for x in tl["items"] if x["asset_code"] == "LAF-01")
    _, lt, _ = demo.get(f"/api/tasks/{laf['id']}")
    assert {s["role"] for s in lt["qual"]["subjects"]} == {"equipment", "filter"}
    status, pdf, _ = demo.get(f"/api/tasks/{laf['id']}/qual-report.pdf", raw=True)       # not done yet: a draft
    text = _pdf_text(pdf)
    assert status == 200 and "DRAFT" in text and "not valid for GMP use" in text and "Not concluded" in text
    cr = next(x for x in tl["items"] if x["asset_code"] == "CR-01")
    _, ct, _ = demo.get(f"/api/tasks/{cr['id']}")
    mt = next(b for b in ct["qual"]["blocks"] if b["limits"].get("tmin"))
    assert mt["limits"]["tmin"] == {"low": 2.0, "high": 8.0}
    # the class roles can be set on the asset-classes page
    _, cl, _ = demo.get("/api/asset-classes")
    util = next(c for c in cl["items"] if c["code"] == "UTILITY")
    status, c2, _ = demo.patch(f"/api/asset-classes/{util['id']}", {"qual_role": "system", "reason": "Utilities are qualified systems"})
    assert status == 200 and c2["qual_role"] == "system"


def test_ai_reads_contractor_report(plant, server, platform, fake_ai):
    import io
    from reportlab.pdfgen import canvas
    status, body, _ = platform.post("/api/platform/tenants", {"code": "QREP", "name": "Qual Report",
                                                              "admin": {"email": "admin@qrep.test", "full_name": "Rep Admin"}})
    demo = sign_in_first_time(server, "admin@qrep.test", body["temporary_password"], PW)
    assert demo.post("/api/sample-data", {"give_me_roles": True})[0] == 200
    _, tl, _ = demo.get("/api/tasks?kind=qualification&q=AHU-02")
    task = next(x for x in tl["items"] if x["asset_code"] == "AHU-02" and x["status"] in ("open", "in_progress"))
    assert demo.post(f"/api/tasks/{task['id']}/accept", {})[0] == 200
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for n in (1, 2):
        c.drawString(72, 720, f"Performance requalification results data sheet – page {n}")
        c.showPage()
    c.save()
    status, f = demo.upload("RQ-AHU-02.pdf", buf.getvalue(), "certificate")
    assert status == 200, f
    status, out, _ = demo.post(f"/api/tasks/{task['id']}/qual-report", {"file_ids": [f["id"]]})
    assert status == 200, out
    prompt = fake_ai.requests[-1]["body"]["messages"][0]["content"][0]["text"]
    assert "requalification report" in prompt and "RM-PC-R" in prompt and "R-105" in prompt and "never the average" in prompt
    assert "code in the contractor's report: OCT-B1-105" in prompt
    assert len(fake_ai.requests[-1]["body"]["messages"][0]["content"]) == 3            # two pages per call
    blocks = {(b["test_id"], b["subject"]): b for b in out["blocks"]}
    _, t, _ = demo.get(f"/api/tasks/{task['id']}")
    tests = {x["code"]: x["id"] for x in t["qual"]["tests"]}
    subj = {s["code"]: s["key"] for s in t["qual"]["subjects"]}
    temp = blocks[(tests["RM-TEMP"], subj["R-105"])]
    assert [r["vals"]["t"] for r in temp["rows"]] == [21.4, 21.6, 22.0, 26.1, 21.9] and temp["rows"][0]["location"] == "P1"
    assert blocks[(tests["RM-DP"], subj["R-106"])]["rows"][0]["vals"]["dp"] == 7
    # rows that match no subject or test are listed, not guessed
    assert {u["printed"] for u in out["unmatched"]} >= {"Production MGT II 01XX129", "?"}
    # the report says "Yes" for 26.1 °C, but the room range is 18–25 °C: flagged for the reviewer
    assert out["disagree"] == [{"test": "RM-TEMP", "subject": "R-105", "location": "P4", "commach": "fail", "report": "pass"}]
    assert out["report_no"] == "RQ-DEMO-01" and out["suggestion"]["id"]
    # the person applies the reading (corrects P4 after checking the report) and saves; the AI review is recorded
    temp["rows"][3]["vals"]["t"] = 24.1
    status, t, _ = demo.put(f"/api/tasks/{task['id']}/qual-results", {"blocks": out["blocks"], "source": "ai",
                                                                     "ai_suggestion_id": out["suggestion"]["id"]})
    assert status == 200, t
    b = next(x for x in t["qual"]["blocks"] if x["test_id"] == tests["RM-TEMP"] and x["subject"] == subj["R-105"])
    assert b["status"] == "pass" and all(r["source"] == "ai" for r in b["rows"])
    assert t["ai"]["status"] == "accepted" and "RM-TEMP|R-105|4|t" in t["ai"]["changed_fields"]


def test_system_map(plant):
    admin, site = plant["admin"], plant["site"]
    status, m, _ = admin.get(f"/api/qual/map?site_id={site}")
    assert status == 200 and m["can_edit"] and m["classes"]["HEPA"] and m["classes"]["POU"]
    rooms = {r["code"]: r for r in m["rooms"]}
    assets = {a["code"]: a for a in m["assets"]}
    ahu1, ca = assets["AHU-01"], assets["CA-01"]
    assert ahu1["role"] == "system" and rooms["R-101"]["served_by"] == ahu1["id"] and rooms["R-104"]["served_by"] is None
    st, pou, _ = admin.post("/api/assets", {"site_id": site, "code": "CA-01-PX", "name_en": "Air outlet", "class_id": m["classes"]["POU"]})
    assert st == 200, pou
    moves = [{"kind": "room", "id": rooms["R-104"]["id"], "to": f"a:{ahu1['id']}"},
             {"kind": "asset", "id": assets["HEPA-101-2"]["id"], "to": f"r:{rooms['R-104']['id']}"},
             {"kind": "asset", "id": pou["id"], "to": f"a:{ca['id']}"},
             {"kind": "room", "id": rooms["R-103"]["id"], "to": None}]
    assert admin.post("/api/qual/map", {"site_id": site, "moves": moves})[0] == 422            # a reason is required
    status, m2, _ = admin.post("/api/qual/map", {"site_id": site, "moves": moves, "reason": "Linked after the HVAC drawings review"})
    assert status == 200, m2
    rooms2 = {r["code"]: r for r in m2["rooms"]}
    a2 = {a["code"]: a for a in m2["assets"]}
    assert rooms2["R-104"]["served_by"] == ahu1["id"] and rooms2["R-103"]["served_by"] is None
    assert a2["HEPA-101-2"]["location_code"] == "R-104" and a2["HEPA-101-2"]["parent_id"] is None
    assert a2["CA-01-PX"]["parent_id"] == ca["id"]
    # a point of use cannot be a system's sibling of another site, equipment is not hung under a system
    bad = [{"kind": "asset", "id": ahu1["id"], "to": f"a:{ca['id']}"}]
    assert admin.post("/api/qual/map", {"site_id": site, "moves": bad, "reason": "x test"})[0] == 422
    # the grid of AHU-01 now holds R-104 and its filter, and no longer R-103
    status, sch, _ = admin.get(f"/api/assets/{ahu1['id']}/work")
    task = next(t for t in sch["tasks"] if t["kind"] == "qualification" and t["status"] not in ("completed", "cancelled"))
    _, t, _ = admin.get(f"/api/tasks/{task['id']}")
    codes = {s["code"] for s in t["qual"]["subjects"]}
    assert {"R-104", "HEPA-101-2"} <= codes and "R-103" not in codes


def _pdf_text(pdf: bytes) -> str:
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(pdf)
    return "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))


def _tiny_pdf() -> bytes:
    import io
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(72, 720, "Contractor requalification report (test)")
    c.save()
    return buf.getvalue()


def test_system_risk(server, platform):
    """A system risk assessment (FMEA): failure modes from the library linked to the protocol's tests, occurrence raised by
    the system's own trends, the proposal from the grades served, coverage blocking approval, QA approval, PDF."""
    status, body, _ = platform.post("/api/platform/tenants", {"code": "QRISK", "name": "Risk Demo",
                                                              "admin": {"email": "admin@qrisk.test", "full_name": "Risk Admin"}})
    c = sign_in_first_time(server, "admin@qrisk.test", body["temporary_password"], PW)
    assert c.post("/api/sample-data", {"give_me_roles": True})[0] == 200
    me = {"email": "admin@qrisk.test", "password": PW}
    _, lst, _ = c.get("/api/risk?kind=system")
    assert lst["kind"] == "system" and {"AHU-01", "LAF-01", "CA-01"} <= {r["code"] for r in lst["items"]}
    assert not any(r["code"] == "THG-110" for r in lst["items"])               # instruments stay in the other list
    demo_ra = next(r for r in lst["items"] if r["code"] == "AHU-01")
    assert demo_ra["id"] and demo_ra["kind"] == "system" and "adverse_trend" not in (demo_ra["flags"] or [])
    status, d1, _ = c.get(f"/api/risk/{demo_ra['id']}")
    assert d1["status"] == "approved" and "adverse_trend" in d1["flags"] and len(d1["failure_modes"]) >= 8
    ahu = next(r for r in lst["items"] if r["code"] == "AHU-02")
    status, ar, _ = c.get(f"/api/assets/{ahu['asset_id']}/risk")
    assert status == 200 and ar["kind"] == "system" and ar["can_create"]
    status, ra, _ = c.post(f"/api/assets/{ahu['asset_id']}/risk", {})
    assert status == 200 and ra["kind"] == "system", ra
    modes = {m["key"]: m for m in ra["failure_modes"]}
    assert {"dp", "leak", "part", "th"} <= set(modes) and "vel" not in modes            # no unidirectional room: no RM-VEL test
    assert modes["dp"]["tests"] == ["RM-DP"] and modes["leak"]["tests"] == ["FLT-LEAK"]
    assert modes["dp"]["occurrence"] >= 3                        # R-105 is losing pressure in the trends
    assert ra["context"]["hints"]["RM-DP"]["min"] == 3 and "D" in ra["context"]["grades"]
    p = ra["proposal"]
    assert p["criticality"] == "major" and (p["interval_value"], p["interval_unit"]) == (12, "month"), p
    assert ra["coverage"]["uncovered"] == [] and ra["coverage"]["unjustified"] == []
    assert ra["rpn"] == max(m["rpn"] for m in ra["failure_modes"])
    # a significant failure mode that no test finds blocks approval until another control is stated
    fm = [dict(m) for m in ra["failure_modes"]]
    for m in fm:
        m.pop("rpn", None)
    fm.append({"mode": "Cross-contamination through the return air", "effect": "Product residues carried between rooms",
               "tests": [], "severity": 4, "occurrence": 2, "detectability": 4})
    status, ra, _ = c.patch(f"/api/risk/{ra['id']}", {"failure_modes": fm, "products": "Film coating and packaging (R-105 to R-112)",
                                                      "controls": "BMS pressure and temperature alarms; QC environmental monitoring",
                                                      "criticality": "major", "interval_value": 12, "interval_unit": "month"})
    assert status == 200 and ra["coverage"]["uncovered"] == [len(fm) - 1], ra["coverage"]
    status, err, _ = c.post(f"/api/risk/{ra['id']}/approve", me)
    assert status == 422 and "uncovered" in err["error"]["problems"]
    fm[-1]["action"] = "100 % fresh air to the granulation suite; return air not recirculated (design)."
    status, ra, _ = c.patch(f"/api/risk/{ra['id']}", {"failure_modes": fm})
    assert ra["coverage"]["uncovered"] == []
    status, ra, _ = c.post(f"/api/risk/{ra['id']}/approve", me)
    assert status == 200 and ra["status"] == "approved" and ra["signature"]["meaning"] == "risk_approved", ra
    assert "adverse_trend" in ra["flags"]                        # R-105 pressure trend
    status, pdf, h = c.get(f"/api/risk/{ra['id']}/pdf", raw=True)
    text = _pdf_text(pdf)
    assert status == 200 and "System risk assessment" in text and "FLT-LEAK" in text and "Cross-contamination" in text
    _, lst, _ = c.get("/api/risk?kind=system")
    assert next(r for r in lst["items"] if r["code"] == "AHU-02")["id"] == ra["id"]
    _, inst, _ = c.get("/api/risk")
    assert not any(r["code"] in ("AHU-01", "AHU-02") for r in inst["items"])
    # the AI draft is for instruments
    assert c.post(f"/api/risk/{ra['id']}/ai-draft", {})[0] in (403, 422)


def _video(seconds: int = 20) -> bytes:
    import os
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "smoke.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=duration={seconds}:size=320x240:rate=10",
                        "-pix_fmt", "yuv420p", "-c:v", "libx264", p], check=True, timeout=60)
        return open(p, "rb").read()


def test_smoke_video_review(server, platform):
    """The AI reviews a smoke study video: frames sampled, timeline and checklist for the study type, ComMach's own identity
    and gauge checks, disagreement with the recorded result; the review is kept, unchangeable, with stills."""
    from app import smoke
    # ComMach's own checks: identity, gauge in mm H2O against the room's pressure limits, study type guess
    room = {"code": "R-101", "role": "room", "room": {"dp_min": 10, "dp_max": 25, "alt_code": "B1-GC", "unidirectional": False}}
    c = smoke.own_checks([{"t": 1, "kind": "room_code", "text": "ROOM B1-GC"}, {"t": 70, "kind": "gauge", "text": "0.6", "value": 0.6, "unit": "mmH2O"}], room, None)
    assert c["identity"]["status"] == "match" and c["gauges"][0]["pa"] == 5.9 and c["gauges"][0]["ok"] is False
    assert smoke.own_checks([], room, None)["identity"]["status"] == "not_shown"
    assert smoke.default_study("RM-SMOKE", room) == "room_turbulent"
    assert smoke.default_study("EQ-SMOKE", {"role": "equipment", "code": "LAF-QC1-027", "name_en": "Horizontal laminar flow cabinet"}) == "laf_horizontal"
    r = smoke.clean_review({"checklist": [{"key": "diffusers", "status": "shown_ok"}], "overall": "consistent"}, "room_turbulent", [0, 2])
    assert r["overall"] == "questions" and len(r["checklist"]) == 5 and r["checklist"][1]["status"] == "not_filmed"

    status, body, _ = platform.post("/api/platform/tenants", {"code": "QVID", "name": "Video Demo",
                                                              "admin": {"email": "admin@qvid.test", "full_name": "Video Admin"}})
    demo = sign_in_first_time(server, "admin@qvid.test", body["temporary_password"], PW)
    assert demo.post("/api/sample-data", {"give_me_roles": True})[0] == 200
    _, tl, _ = demo.get("/api/tasks?kind=qualification")
    laf = next(x for x in tl["items"] if x["asset_code"] == "LAF-01" and x["status"] != "completed")
    _, t, _ = demo.get(f"/api/tasks/{laf['id']}")
    smoke_test = next(x for x in t["qual"]["tests"] if x["code"] == "EQ-SMOKE")
    assert "steady" in smoke_test["notes"]                                    # recording guidance in the protocol
    blk = next(b for b in t["qual"]["blocks"] if b["test_id"] == smoke_test["id"])
    status, vid = demo.upload("smoke-laf01.mp4", _video(), "attachment")
    assert status == 200 and vid["mime"].startswith("video/"), vid
    status, t, _ = demo.put(f"/api/tasks/{laf['id']}/qual-results", {"blocks": [{"test_id": smoke_test["id"], "subject": blk["subject"],
                                                                               "rows": [{"seq": 1, "location": "Work zone", "outcome": "pass", "file_id": vid["id"]}]}]})
    assert status == 200, t
    # not a video; then the review
    assert demo.post(f"/api/tasks/{laf['id']}/qual-video-review", {"file_id": t["certificate"]["id"] if t.get("certificate") else vid["id"],
                                                                   "test_id": "x", "subject": blk["subject"]})[0] == 422
    status, rv, _ = demo.post(f"/api/tasks/{laf['id']}/qual-video-review", {"file_id": vid["id"], "test_id": smoke_test["id"], "subject": blk["subject"]})
    assert status == 200, rv
    assert rv["study_type"] == "laf_vertical" and rv["frames_used"] == 10 and float(rv["duration_s"]) == 20
    assert [c["key"] for c in rv["checklist"]] == [k for k, _ in smoke.CHECKLIST["laf_vertical"]]
    assert rv["segments"][0]["frame_file_id"] and rv["segments"][0]["location"] == "title"
    # the code read on camera (R-101) is not LAF-01, and none of the LAF checklist was shown: the AI's "consistent" is
    # overruled, which disagrees with the pass recorded
    assert rv["checks"]["identity"]["status"] == "mismatch" and rv["overall"] == "not_assessable"
    assert {c["status"] for c in rv["checklist"]} == {"not_filmed"}
    assert rv["recorded_outcome"] == "pass" and rv["disagreement"] is True and "steady" in rv["guidance"]
    # a horizontal unit can be chosen; the review is kept with the task and cannot be changed
    status, rv2, _ = demo.post(f"/api/tasks/{laf['id']}/qual-video-review", {"file_id": vid["id"], "test_id": smoke_test["id"],
                                                                             "subject": blk["subject"], "study_type": "laf_horizontal"})
    assert status == 200 and rv2["study_type"] == "laf_horizontal" and rv2["checklist"][0]["key"] == "face_coverage"
    _, t, _ = demo.get(f"/api/tasks/{laf['id']}")
    assert len(t["qual"]["video_reviews"]) == 2
    assert demo.get(f"/api/video-reviews/{rv['id']}")[1]["summary"]
    status, pdf, _ = demo.get(f"/api/tasks/{laf['id']}/qual-report.pdf", raw=True)
    assert "AI video review" in _pdf_text(pdf)
