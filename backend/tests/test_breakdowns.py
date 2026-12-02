"""Breakdown work orders and the spare parts store: report by anyone, start with the asset taken out of service under
signature, repair record, completion signed with parts issued from stock, four-eyes verification returning the asset to
service, the recalibration gate, send-back without double issue, GMP impact deviation, ledger, stock count, low-stock
alert and the PM parts forecast."""
import datetime as dt

import pytest

from conftest import sign_in_first_time

PW = "Brk#Admin2026xy"


@pytest.fixture(scope="module")
def plant(server, platform):
    status, body, _ = platform.post("/api/platform/tenants", {"code": "BRK", "name": "Breakdown Pharma",
                                                              "admin": {"email": "admin@brk.test", "full_name": "Bassem Admin"}})
    assert status == 200, body
    admin = sign_in_first_time(server, "admin@brk.test", body["temporary_password"], PW)
    status, out, _ = admin.post("/api/sample-data", {"give_me_roles": True, "qualification": False})
    assert status == 200, out
    site = out["site_id"]
    users = {}
    for email, name, role, pw in (("op@brk.test", "Omar Operator", "requester", "Brk#Operator2026x"),
                                  ("qa@brk.test", "Qamar QA", "qa_approver", "Brk#QaUser2026xx")):
        st, u, _ = admin.post("/api/users", {"email": email, "full_name": name, "roles": [{"site_id": site, "role": role}]})
        assert st == 200, u
        users[role] = sign_in_first_time(server, email, u["temporary_password"], pw)
    return {"admin": admin, "op": users["requester"], "qa": users["qa_approver"], "site": site,
            "sig": {"email": "admin@brk.test", "password": PW}, "qa_sig": {"email": "qa@brk.test", "password": "Brk#QaUser2026xx"}}


def test_breakdown_and_store(plant):
    admin, op, qa, site = plant["admin"], plant["op"], plant["qa"], plant["site"]
    _, assets, _ = admin.get("/api/assets?q=TP-01")
    tp = next(a for a in assets["items"] if a["code"] == "TP-01")

    # the store: a part with opening stock, a receipt, a part matching the tablet-press PM checklist
    status, seal, _ = admin.post("/api/spare-parts", {"site_id": site, "code": "SP-T001", "name_en": "Feeder seal kit",
                                                      "part_no": "P1200-FS-01", "unit": "set", "min_qty": 2, "critical": True,
                                                      "asset_ids": [tp["id"]], "opening_qty": 3})
    assert status == 200, seal
    assert seal["on_hand"] == 3 and seal["movements"][0]["kind"] == "adjust"
    status, seal, _ = admin.post(f"/api/spare-parts/{seal['id']}/receive", {"qty": 2, "doc_no": "GRN-551"})
    assert status == 200 and seal["on_hand"] == 5 and seal["movements"][0]["balance_after"] == 5
    assert seal["forecast"]["qty"] > 0                      # monthly tablet-press PM needs one per task
    _, lst, _ = admin.get(f"/api/spare-parts?asset_id={tp['id']}")
    assert next(x for x in lst["items"] if x["code"] == "SP-T001")["fits"] and lst["items"][0]["fits"]
    assert op.post("/api/spare-parts", {"site_id": site, "code": "X", "name_en": "X"})[0] == 403

    # an operator reports the breakdown; engineering hears of it
    status, wo, _ = op.post("/api/work-orders", {"asset_id": tp["id"], "symptom": "Upper punch guide noise, press stopped by alarm",
                                                 "priority": "urgent", "machine_down": True, "batch_ref": "PAR-500 B2611"})
    assert status == 200, wo
    assert wo["number"].startswith("WO-") and wo["status"] == "reported" and not wo["can_start"] and wo["can_cancel"]
    _, notes, _ = admin.get("/api/notifications")
    assert any(wo["number"] in n["title"] for n in notes["items"])
    assert op.post(f"/api/work-orders/{wo['id']}/start", {})[0] == 403

    # the technician starts and takes the press out of service under signature
    status, wo, _ = admin.post(f"/api/work-orders/{wo['id']}/start", {"take_out_of_service": True, **plant["sig"]})
    assert status == 200, wo
    assert wo["status"] == "in_progress" and wo["took_out_of_service"]
    assert admin.get(f"/api/assets/{tp['id']}")[1]["status"] == "out_of_service"

    # not ready to sign; then the store cannot supply 9 kits
    status, err, _ = admin.post(f"/api/work-orders/{wo['id']}/complete", plant["sig"])
    assert status == 422 and {"failure_category", "cause", "action_taken", "finished_at"} <= set(err["error"]["problems"])
    rec = {"failure_category": "mechanical", "cause": "Worn feeder seal let granules into the upper punch guide",
           "action_taken": "Cleaned the guide, replaced the feeder seal kit, ran 10 minutes empty", "labour_hours": 2.5,
           "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(),
           "gmp_impact": True, "gmp_impact_note": "Tablets made in the last 30 minutes before the stop may contain dark particles",
           "recal_needed": True, "post_checks": "Line clearance; 20 tablets checked for particles",
           "parts": [{"spare_part_id": seal["id"], "name": "Feeder seal kit", "part_no": "P1200-FS-01", "qty": 9, "unit": "set"},
                     {"name": "Cable tie", "qty": 4}]}
    status, wo, _ = admin.patch(f"/api/work-orders/{wo['id']}", rec)
    assert status == 200, wo
    status, err, _ = admin.post(f"/api/work-orders/{wo['id']}/complete", plant["sig"])
    assert status == 422 and "stock:SP-T001:5" in err["error"]["problems"]
    rec["parts"][0]["qty"] = 4
    admin.patch(f"/api/work-orders/{wo['id']}", {"parts": rec["parts"]})

    # signed: the store issues 4 kits (now below the reorder level: alert), GMP impact opens a deviation
    status, wo, _ = admin.post(f"/api/work-orders/{wo['id']}/complete", plant["sig"])
    assert status == 200, wo
    assert wo["status"] == "completed" and wo["signatures"][0]["meaning"] == "breakdown_completed"
    assert wo["deviation_created"]["number"].startswith("DEV-") and wo["deviation"]["status"] == "open"
    _, seal, _ = admin.get(f"/api/spare-parts/{seal['id']}")
    assert seal["on_hand"] == 1 and seal["state"] == "low" and seal["movements"][0]["ref_label"].startswith(wo["number"])
    _, notes, _ = admin.get("/api/notifications")
    assert any("Stock low: SP-T001" in n["title"] for n in notes["items"])
    assert admin.patch(f"/api/work-orders/{wo['id']}", {"cause": "x"})[0] == 409

    # four eyes; recalibration first
    assert admin.post(f"/api/work-orders/{wo['id']}/verify", plant["sig"])[0] == 403
    status, err, _ = qa.post(f"/api/work-orders/{wo['id']}/verify", plant["qa_sig"])
    assert status == 422 and err["error"]["problems"] == ["recalibration"]

    # sent back, corrected (no recalibration needed, 3 kits), signed again: one kit returned to the store, not issued twice
    assert qa.post(f"/api/work-orders/{wo['id']}/send-back", {"reason": "x"})[0] == 422
    status, wo, _ = qa.post(f"/api/work-orders/{wo['id']}/send-back", {"reason": "Force sensor not affected; one kit was not used"})
    assert status == 200 and wo["status"] == "in_progress"
    rec["parts"][0]["qty"] = 3
    admin.patch(f"/api/work-orders/{wo['id']}", {"recal_needed": False, "parts": rec["parts"]})
    status, wo, _ = admin.post(f"/api/work-orders/{wo['id']}/complete", plant["sig"])
    assert status == 200 and wo["issued"] == {seal["id"]: 3}
    _, seal, _ = admin.get(f"/api/spare-parts/{seal['id']}")
    assert seal["on_hand"] == 2 and seal["movements"][0]["kind"] == "return"

    # QA verifies and returns the press to service under the same signature
    status, wo, _ = qa.post(f"/api/work-orders/{wo['id']}/verify", {**plant["qa_sig"], "note": "Checked after line clearance"})
    assert status == 200, wo
    assert wo["status"] == "closed" and wo["returned_to_service"] and wo["downtime_h"] is not None and wo["repair_h"] is not None
    assert admin.get(f"/api/assets/{tp['id']}")[1]["status"] == "in_service"
    assert [s["meaning"] for s in wo["signatures"]][-1] == "breakdown_verified"
    assert admin.patch(f"/api/work-orders/{wo['id']}", {"cause": "x"})[0] == 409
    _, notes, _ = op.get("/api/notifications")
    assert any("repaired" in n["title"] for n in notes["items"])
    status, pdf, _ = admin.get(f"/api/work-orders/{wo['id']}/pdf", raw=True)
    assert status == 200 and pdf[:4] == b"%PDF"
    _, wl, _ = admin.get("/api/work-orders")
    assert wl["kpi"]["year"] >= 1 and wl["kpi"]["by_category"]["mechanical"] >= 1

    # a stock count books the difference with the reason; the books cannot go negative
    status, seal, _ = admin.post(f"/api/spare-parts/{seal['id']}/count", {"counted": 0, "reason": "Two kits found damaged"})
    assert status == 200 and seal["on_hand"] == 0 and seal["state"] == "out" and seal["movements"][0]["qty"] == -2
    assert admin.post(f"/api/spare-parts/{seal['id']}/count", {"counted": 0, "reason": "again"})[0] == 422

    # an operator can cancel their own report while it is only reported
    status, w2, _ = op.post("/api/work-orders", {"asset_id": tp["id"], "symptom": "Reported by mistake", "machine_down": False})
    status, w2, _ = op.post(f"/api/work-orders/{w2['id']}/cancel", {"reason": "Wrong machine"})
    assert status == 200 and w2["status"] == "cancelled"
