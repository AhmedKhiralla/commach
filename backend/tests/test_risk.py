"""Instrument risk assessments: scoring rules, draft from the calibration template, AI draft, QA approval with an
electronic signature, frozen versions, review flags, roles and the printable report."""
import datetime as dt

import psycopg
import pytest

from conftest import sign_in_first_time

PW = {"admin": "Risk#Admin2026x", "eng": "Risk#Eng2026xy", "qa": "Risk#Qa2026xyz", "req": "Risk#Req2026xy"}


@pytest.fixture(scope="module")
def plant(server, platform):
    status, body, _ = platform.post("/api/platform/tenants", {"code": "RISK", "name": "Risk Pharma",
                                                              "admin": {"email": "admin@risk.test", "full_name": "Rana Admin"}})
    assert status == 200, body
    admin = sign_in_first_time(server, "admin@risk.test", body["temporary_password"], PW["admin"])
    status, out, _ = admin.post("/api/sample-data", {"give_me_roles": True})
    assert status == 200, out
    site = out["site_id"]
    users = {}
    for key, name, roles in (("eng", "Eng Supervisor", ["engineering_supervisor"]), ("qa", "QA Approver", ["qa_approver"]),
                             ("req", "Requester", ["requester"])):
        st, u, _ = admin.post("/api/users", {"email": f"{key}@risk.test", "full_name": name,
                                             "roles": [{"site_id": site, "role": r} for r in roles]})
        assert st == 200, u
        users[key] = sign_in_first_time(server, f"{key}@risk.test", u["temporary_password"], PW[key])
    _, assets, _ = admin.get("/api/assets?q=BAL-QC-01")
    bal = next(a for a in assets["items"] if a["code"] == "BAL-QC-01")
    _, assets, _ = admin.get("/api/assets?q=SC-02-RH")
    thg = next(a for a in assets["items"] if a["code"] == "SC-02-RH")
    return {"admin": admin, "site": site, "bal": bal, "thg": thg, **users}


def test_scoring_rules():
    from app import risk
    assert risk.propose("non_gmp", None, None, None)["criticality"] == "non_gmp"
    assert risk.propose("qc_release", 5, 1, 1) == {"criticality": "critical", "interval_value": 6, "interval_unit": "month",
                                                   "rpn": 5, "why": "Severity 5."}
    p = risk.propose("process_control", 4, 4, 3)               # RPN 48 -> critical, occurrence 4 halves 6 -> 3 months
    assert (p["criticality"], p["interval_value"], p["rpn"]) == ("critical", 3, 48)
    assert risk.propose("environment", 3, 2, 2)["criticality"] == "major"
    p = risk.propose("support", 2, 3, 3)                        # RPN 18 -> major
    assert (p["criticality"], p["interval_value"], p["interval_unit"]) == ("major", 12, "month")
    p = risk.propose("support", 2, 2, 2)
    assert (p["criticality"], p["interval_value"], p["interval_unit"]) == ("minor", 2, "year")
    assert risk.propose("support", 2, None, 2) is None
    assert risk.occurrence_hint(["pass", "adjusted", "pass", "fail"]) == 4
    assert risk.occurrence_hint(["fail", "adjusted"]) == 5 and risk.occurrence_hint(["pass"]) is None
    ra = {"criticality": "major", "interval_value": 1, "interval_unit": "year", "review_due": dt.date(2020, 1, 1)}
    assert risk.differs_from_proposal(ra, {"criticality": "major", "interval_value": 12, "interval_unit": "month"}) == []
    assert risk.flags(ra, "critical", {"interval_value": 6, "interval_unit": "month"}, ["CAL-1"], dt.date(2026, 1, 1)) == \
        ["review_due", "oot_since", "criticality_differs", "interval_differs"]
    assert risk.tolerance_text({"tol_mode": "abs", "tol_minus": 0.1, "tol_plus": 0.1, "unit": "mg"}) == "± 0.1 mg"


def test_draft_review_approve_and_version(plant, db_url):
    admin, eng, qa, req, bal = plant["admin"], plant["eng"], plant["qa"], plant["req"], plant["bal"]
    status, lst, _ = admin.get("/api/risk")
    assert status == 200 and lst["counts"]["total"] > 20 and lst["can_author"]
    row = next(r for r in lst["items"] if r["code"] == "BAL-QC-01")
    assert row["state"] in ("none", "approved", "review")
    # the demo already has an approved assessment for some instruments; take a fresh one from the 'none' list
    fresh = next(r for r in lst["items"] if r["state"] == "none" and r["code"].startswith("BAL"))
    aid = fresh["asset_id"]
    # who may write: not a requester, not QA alone
    assert req.post(f"/api/assets/{aid}/risk", {})[0] == 403
    assert qa.post(f"/api/assets/{aid}/risk", {})[0] == 403
    status, ra, _ = eng.post(f"/api/assets/{aid}/risk", {})
    assert status == 200, ra
    assert ra["number"].startswith("RA-") and ra["version"] == 1 and ra["status"] == "draft" and ra["can_edit"] and not ra["can_approve"]
    # the draft starts from the register and the calibration template
    assert ra["criticality"] == fresh["gmp_criticality"] and ra["interval_value"]
    assert ra["parameters"] and ra["parameters"][0]["points"] and ra["parameters"][0]["tolerance"]
    assert ra["context"]["template_points"] and ra["proposal"] is None
    assert eng.post(f"/api/assets/{aid}/risk", {})[0] == 409            # one draft per asset
    # QA cannot approve an incomplete assessment
    sign = {"email": "qa@risk.test", "password": PW["qa"]}
    status, err, _ = qa.post(f"/api/risk/{ra['id']}/approve", sign)
    assert status == 422 and {"use_area", "severity", "failure_effect", "products"} <= set(err["error"]["problems"])
    # the engineer scores it; the proposal follows the rules
    status, ra, _ = eng.patch(f"/api/risk/{ra['id']}", {
        "use_area": "qc_release", "products": "Assay and content uniformity weighings of all tablet products.",
        "failure_effect": "Wrong assay results; out-of-specification batches could be released.",
        "controls": "Daily check with a 100 g check weight before use.",
        "severity": 5, "occurrence": 2, "detectability": 2, "severity_reason": "Release testing."})
    assert status == 200, ra
    assert ra["rpn"] == 20 and ra["proposal"]["criticality"] == "critical" and ra["proposal"]["interval_value"] == 6
    # choosing a longer interval than proposed needs a rationale
    status, ra, _ = eng.patch(f"/api/risk/{ra['id']}", {"criticality": "critical", "interval_value": 12, "interval_unit": "month"})
    assert ra["differs"] == ["interval"]
    status, err, _ = qa.post(f"/api/risk/{ra['id']}/approve", sign)
    assert status == 422 and err["error"]["problems"] == ["rationale"]
    assert eng.patch(f"/api/risk/{ra['id']}", {"interval_value": 12})[0] == 422          # value without unit
    status, ra, _ = eng.patch(f"/api/risk/{ra['id']}", {"rationale": "Daily check weights catch drift the same day; vendor history stable."})
    # the engineer cannot sign approval; a wrong password signs nothing
    assert eng.post(f"/api/risk/{ra['id']}/approve", {"email": "eng@risk.test", "password": PW["eng"]})[0] == 403
    assert qa.post(f"/api/risk/{ra['id']}/approve", {"email": "qa@risk.test", "password": "wrong"})[0] == 403
    status, ok, _ = qa.post(f"/api/risk/{ra['id']}/approve", {**sign, "reason": "Reviewed with QC"})
    assert status == 200, ok
    assert ok["status"] == "approved" and ok["signature"]["user_email"] == "qa@risk.test" and len(ok["signature"]["record_hash"]) == 64
    assert dt.date.fromisoformat(ok["review_due"]) > dt.date.today() + dt.timedelta(days=1000)
    _, asset, _ = admin.get(f"/api/assets/{aid}")
    assert asset["gmp_criticality"] == "critical"
    # the schedule is every 12 months as chosen: no interval flag; the approved record is frozen
    assert "interval_differs" not in ok["flags"] or fresh["sch_value"] != 12
    assert eng.patch(f"/api/risk/{ra['id']}", {"products": "x"})[0] == 403
    with psycopg.connect(db_url) as conn:
        with pytest.raises(psycopg.Error, match="cannot be changed"):
            conn.execute("UPDATE risk_assessments SET severity = 1 WHERE id = %s", (ok["id"],))
    # a revision copies the approved version and needs a reason
    assert eng.post(f"/api/assets/{aid}/risk", {})[0] == 422
    status, v2, _ = eng.post(f"/api/assets/{aid}/risk", {"change_reason": "New product range added"})
    assert status == 200 and v2["version"] == 2 and v2["number"] == ok["number"] and v2["severity"] == 5 and v2["status"] == "draft"
    status, v2, _ = eng.patch(f"/api/risk/{v2['id']}", {"occurrence": 4, "interval_value": 3, "interval_unit": "month",
                                                       "rationale": "Two drifts at the 200 g point."})
    assert v2["proposal"]["interval_value"] == 3 and v2["differs"] == []
    status, v2, _ = qa.post(f"/api/risk/{v2['id']}/approve", sign)
    assert status == 200 and v2["status"] == "approved"
    status, prev, _ = admin.get(f"/api/risk/{ok['id']}")
    assert prev["status"] == "superseded" and [v["version"] for v in v2["versions"]] == [2, 1]
    status, mine, _ = admin.get(f"/api/assets/{aid}/risk")
    assert status == 200 and mine["current"]["version"] == 2 and mine["draft"] is None and mine["can_create"]
    # printable report for the inspector
    status, pdf, h = admin.get(f"/api/risk/{v2['id']}/pdf", raw=True)
    assert status == 200 and pdf[:4] == b"%PDF" and h["Content-Type"] == "application/pdf"
    # a draft can be discarded, an approved version cannot
    status, v3, _ = eng.post(f"/api/assets/{aid}/risk", {"change_reason": "Try"})
    assert eng.call("DELETE", f"/api/risk/{v3['id']}")[0] == 200
    assert eng.call("DELETE", f"/api/risk/{v2['id']}")[0] == 403
    # the requester can read but not change
    assert req.get(f"/api/risk/{v2['id']}")[0] == 200 and not req.get(f"/api/risk/{v2['id']}")[1]["can_edit"]


def test_ai_draft_and_review_flags(plant, fake_ai):
    admin, eng, thg = plant["admin"], plant["eng"], plant["thg"]
    _, mine, _ = admin.get(f"/api/assets/{thg['id']}/risk")
    if mine["draft"]:
        rid = mine["draft"]["id"]
    elif mine["current"]:
        rid = eng.post(f"/api/assets/{thg['id']}/risk", {"change_reason": "AI test"})[1]["id"]
    else:
        rid = eng.post(f"/api/assets/{thg['id']}/risk", {})[1]["id"]
    status, ai, _ = eng.post(f"/api/risk/{rid}/ai-draft")
    assert status == 200, ai
    prompt = fake_ai.requests[-1]["body"]["messages"][0]["content"]
    assert "instrument risk assessment" in prompt and "SC-02-RH" in prompt and "Do not invent product names" in prompt
    f = ai["fields"]
    assert f["use_area"] == "environment" and f["severity"] == 3 and f["parameters"][0]["parameter"] == "Temperature"
    # SC-02-RH had an out-of-tolerance result: occurrence is raised to what the history supports
    assert f["occurrence"] >= 4 and ai["proposal"]["criticality"] == f["criticality"] and ai["reviewer_notes"]
    status, ra, _ = eng.patch(f"/api/risk/{rid}", {**{k: f[k] for k in ("measures", "use_area", "products", "failure_effect",
                                                                         "severity", "occurrence", "detectability", "parameters",
                                                                         "criticality", "interval_value", "interval_unit")},
                                                   "products": "Warehouse storage of finished goods", "ai_suggestion_id": ai["suggestion"]["id"]})
    assert status == 200 and ra["ai"]["status"] == "accepted" and "products" in ra["ai"]["changed_fields"]
    # an approved assessment older than an out-of-tolerance result is flagged for review
    status, lst, _ = admin.get("/api/risk?state=review")
    assert status == 200 and all(r["flags"] for r in lst["items"])
    by = {r["code"]: r for r in lst["items"]}
    assert "oot_since" in by["PH-01"]["flags"] and by["PH-01"]["oot_since"]          # demo: failed after it was approved
    assert "review_due" in by["DPG-104"]["flags"]                                     # demo: approved 38 months ago
    _, ok, _ = admin.get("/api/risk?state=approved")
    assert "THG-110" in {r["code"] for r in ok["items"]}


def test_impact_ai_uses_risk_assessment(plant, fake_ai):
    admin = plant["admin"]
    _, lst, _ = admin.get("/api/impacts")
    ia = next(i for i in lst["items"] if i["asset_code"] == "PH-01" and i["status"] == "draft")
    status, i, _ = admin.get(f"/api/impacts/{ia['id']}")
    assert i["risk_assessment"]["number"].startswith("RA-") and i["deviation"]["number"].startswith("DEV-")   # demo links
    status, d, _ = admin.post(f"/api/impacts/{ia['id']}/ai-draft")
    assert status == 200 and d["risk_assessment"]["number"] == i["risk_assessment"]["number"]
    prompt = fake_ai.requests[-1]["body"]["messages"][0]["content"]
    assert "Approved risk assessment RA-" in prompt and "pH of purified water" in prompt and "process needs" in prompt
