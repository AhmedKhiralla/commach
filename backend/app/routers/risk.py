"""Instrument risk assessments: one versioned assessment per asset, scored severity x occurrence x detectability,
with the GMP criticality, calibration interval and critical parameters it justifies. QA approves it with an
electronic signature; approval sets the asset's criticality, and ComMach flags assessments that need a review."""
from __future__ import annotations

import datetime as dt
import json
from typing import Literal

from pydantic import BaseModel, Field
from starlette.responses import Response

from .. import esign, risk, risk_system
from ..api import ApiError, Call, endpoint, not_found
from ..common import clean, patch_sql
from ..perms import is_admin, require_site, site_roles, visible_site_ids

AUTHORS = {"engineering_manager", "engineering_supervisor", "qa_calibration_officer"}
UseArea = Literal["product_contact", "process_control", "qc_release", "environment", "utility", "support", "non_gmp"]
Crit = Literal["critical", "major", "minor", "non_gmp"]
FIELDS = ("measures", "use_area", "products", "failure_effect", "controls", "severity", "occurrence", "detectability",
          "severity_reason", "occurrence_reason", "detectability_reason", "criticality", "interval_value", "interval_unit",
          "parameters", "rationale", "review_months", "failure_modes")
QUAL_ROLES = ("system", "equipment")
CLOSED = ("retired", "disposed", "transferred")


def _today(call: Call) -> dt.date:
    return call.tx.val("SELECT (now() AT TIME ZONE coalesce((SELECT timezone FROM tenants WHERE id = %s), 'UTC'))::date",
                       call.tenant_id)


def _schedule(call: Call, asset_id) -> dict | None:
    return call.tx.one("SELECT s.id, s.interval_value, s.interval_unit, s.template_id, t.code AS template_code, t.version AS"
                       " template_version, t.title AS template_title FROM schedules s LEFT JOIN templates t ON t.id = s.template_id"
                       " WHERE s.asset_id = %s AND s.kind = 'calibration' AND s.active ORDER BY s.created_at LIMIT 1", asset_id)


def _oot_since(call: Call, asset_id, since, kind: str = "calibration") -> list[str]:
    if not since:
        return []
    return [r["number"] for r in call.tx.q(
        "SELECT number FROM tasks WHERE asset_id = %s AND kind = %s AND status = 'completed'"
        " AND verdict IN ('adjusted', 'fail') AND performed_date >= %s::date ORDER BY performed_date", asset_id, kind, since)]


def _may_author(call: Call, site_id) -> bool:
    return is_admin(call) or bool(site_roles(call, str(site_id)) & AUTHORS)


# ------------------------------------------------------------------ plant list
def _is_system(a: dict) -> bool:
    """A qualification system or unit (AHU, LAF, compressed air, storage area) rather than a measuring instrument."""
    return bool(a.get("qualification_required")) and (a.get("qual_role") in QUAL_ROLES or a.get("class_code") == "AHU"
                                                        or a.get("category") == "utility") and not a.get("calibration_required")


LIST_SQL = """
SELECT a.id AS asset_id, a.code, a.name_en, a.name_ar, a.site_id, a.gmp_criticality, a.status AS asset_status,
       c.code AS class_code, c.name_en AS class_name_en, c.name_ar AS class_name_ar, st.code AS site_code,
       ra.id, ra.number, ra.version, ra.criticality, ra.severity, ra.occurrence, ra.detectability, ra.interval_value,
       ra.interval_unit, ra.review_due, ra.approved_at, ra.approved_by_name, ra.use_area,
       d.id AS draft_id, d.version AS draft_version, d.number AS draft_number,
       sc.interval_value AS sch_value, sc.interval_unit AS sch_unit, ra.kind
  FROM assets a JOIN asset_classes c ON c.id = a.class_id JOIN sites st ON st.id = a.site_id
  LEFT JOIN risk_assessments ra ON ra.asset_id = a.id AND ra.status = 'approved'
  LEFT JOIN risk_assessments d ON d.asset_id = a.id AND d.status = 'draft'
  LEFT JOIN LATERAL (SELECT interval_value, interval_unit FROM schedules s WHERE s.asset_id = a.id AND s.kind = %s
                     AND s.active ORDER BY s.created_at LIMIT 1) sc ON true
 WHERE a.status NOT IN ('retired', 'disposed', 'transferred')
"""
LIST_WHERE = {
    "instrument": " AND (a.calibration_required OR coalesce(ra.kind, d.kind) = 'instrument')",
    "system": " AND ((a.qualification_required AND NOT a.calibration_required AND (c.qual_role IN ('system', 'equipment')"
              " OR c.code = 'AHU' OR c.category = 'utility')) OR coalesce(ra.kind, d.kind) = 'system')",
}


@endpoint(auth="tenant_user")
def list_risk(call: Call):
    where, params = [], []
    sites = visible_site_ids(call)
    if sites is not None:
        where.append("a.site_id = ANY(%s::uuid[])")
        params.append(sites)
    if call.query.get("site_id"):
        where.append("a.site_id = %s::uuid")
        params.append(call.query["site_id"])
    q = (call.query.get("q") or "").strip()
    if q:
        where.append("(a.code ILIKE %s OR a.name_en ILIKE %s OR coalesce(a.name_ar, '') ILIKE %s)")
        params += [f"%{q}%"] * 3
    kind = "system" if call.query.get("kind") == "system" else "instrument"
    tkind = "qualification" if kind == "system" else "calibration"
    rows = call.tx.q(LIST_SQL + LIST_WHERE[kind] + "".join(f" AND {w}" for w in where) + " ORDER BY a.code", tkind, *params)
    t0 = _today(call)
    oot = {}
    approved = [r for r in rows if r["id"]]
    if approved:
        for r in call.tx.q(
                "SELECT t.asset_id, array_agg(t.number ORDER BY t.performed_date) AS numbers FROM tasks t"
                " JOIN risk_assessments ra ON ra.asset_id = t.asset_id AND ra.status = 'approved'"
                f" WHERE t.kind = '{tkind}' AND t.status = 'completed' AND t.verdict IN ('adjusted', 'fail')"
                " AND t.performed_date >= ra.approved_at::date AND t.asset_id = ANY(%s::uuid[]) GROUP BY t.asset_id",
                [str(r["asset_id"]) for r in approved]):
            oot[str(r["asset_id"])] = r["numbers"]
    counts = {"total": len(rows), "approved": 0, "draft": 0, "none": 0, "review": 0}
    items = []
    for r in rows:
        sch = {"interval_value": r["sch_value"], "interval_unit": r["sch_unit"]} if r["sch_value"] else None
        r["rpn"] = risk.rpn(r["severity"], r["occurrence"], r["detectability"])
        r["oot_since"] = oot.get(str(r["asset_id"]), [])
        r["flags"] = risk.flags(r if r["id"] else None, r["gmp_criticality"], sch, r["oot_since"], t0)
        r["state"] = "review" if r["flags"] else "approved" if r["id"] else "draft" if r["draft_id"] else "none"
        counts[r["state"]] += 1
        if r["draft_id"] and r["state"] != "draft":
            counts["draft"] += 1
        items.append(r)
    state = call.query.get("state")
    if state == "draft":
        items = [r for r in items if r["draft_id"]]
    elif state in ("none", "approved", "review"):
        items = [r for r in items if r["state"] == state]
    order = {"review": 0, "none": 1, "draft": 2, "approved": 3}
    if call.query.get("sort") != "code":
        items.sort(key=lambda r: (order[r["state"]], -risk.CRIT_RANK.get(r["criticality"] or r["gmp_criticality"], 0), r["code"]))
    can_author = is_admin(call) or any(site_roles(call, str(s)) & AUTHORS for s in {r["site_id"] for r in rows})
    return {"items": items, "counts": counts, "can_author": can_author, "kind": kind}


# ------------------------------------------------------------------ one assessment
def _asset(call: Call, asset_id) -> dict:
    a = call.tx.one(
        "SELECT a.*, c.code AS class_code, c.name_en AS class_name_en, c.qual_role, c.category, l.code AS location_code, l.name_en AS location_name_en,"
        " ln.code AS line_code, ln.name_en AS line_name_en, p.code AS parent_code, p.name_en AS parent_name_en, st.code AS site_code,"
        " st.name AS site_name FROM assets a JOIN asset_classes c ON c.id = a.class_id JOIN sites st ON st.id = a.site_id"
        " LEFT JOIN locations l ON l.id = a.location_id LEFT JOIN lines ln ON ln.id = a.line_id LEFT JOIN assets p ON p.id = a.parent_id"
        " WHERE a.id = %s::uuid", str(asset_id))
    if not a:
        raise not_found("Asset")
    require_site(call, str(a["site_id"]))
    return a


ASSET_KEYS = ("id", "code", "name_en", "name_ar", "status", "gmp_criticality", "class_code", "class_name_en", "manufacturer",
              "model", "serial_no", "range_min", "range_max", "unit", "resolution", "accuracy", "location_code",
              "location_name_en", "line_code", "line_name_en", "parent_code", "parent_name_en", "site_code", "site_name")


def context(call: Call, a: dict) -> dict:
    """What ComMach knows that bears on the assessment: schedule, template points, calibration history."""
    sch = _schedule(call, a["id"])
    points = call.tx.q("SELECT seq, item_type, parameter, nominal, unit, tol_mode, tol_minus, tol_plus, low_limit, high_limit"
                       " FROM template_items WHERE template_id = %s ORDER BY seq", sch["template_id"]) \
        if sch and sch["template_id"] else []
    hist = call.tx.q("SELECT id, number, performed_date, verdict FROM tasks WHERE asset_id = %s AND kind = 'calibration'"
                     " AND status = 'completed' ORDER BY performed_date DESC LIMIT 6", a["id"])
    devs = call.tx.val("SELECT count(*) FROM deviations WHERE asset_id = %s", a["id"])
    for p in points:
        p["tolerance"] = risk.tolerance_text(p)
    return {"schedule": sch, "template_points": [p for p in points if p["item_type"] == "point"], "history": hist,
            "deviations": devs, "occurrence_hint": risk.occurrence_hint([h["verdict"] for h in hist])}


def _qual_schedule(call: Call, asset_id) -> dict | None:
    return call.tx.one("SELECT s.id, s.interval_value, s.interval_unit, s.template_id, t.code AS template_code, t.version AS"
                       " template_version, t.title AS template_title, t.system_type FROM schedules s LEFT JOIN templates t"
                       " ON t.id = s.template_id WHERE s.asset_id = %s AND s.kind = 'qualification' AND s.active"
                       " ORDER BY s.created_at LIMIT 1", asset_id)


def system_context(call: Call, a: dict) -> dict:
    """What ComMach knows about the system: protocol and its tests, what it serves, requalification history and trends."""
    from .analysis import qual_trends
    from .qualification import protocol_tests, subjects
    sch = _qual_schedule(call, a["id"])
    from .. import qual
    subs = subjects(call, str(a["id"]))
    # the protocol's tests that apply to something this system has (a room grade, a unidirectional room, a filter...)
    tests = [{k: x[k] for k in ("code", "name", "level")} for x in protocol_tests(call, str(sch["template_id"]))
             if any(qual.applies(x, sj) for sj in subs)] if sch and sch["template_id"] else []
    rooms = [{"code": x["code"], "name_en": x["name_en"], "grade": x["grade"]} for x in subs if x["role"] == "room"]
    grades = [x["grade"] for x in subs if x["role"] == "room"] + (["A"] if a.get("qual_role") == "equipment" and any(
        x["role"] == "filter" for x in subs) else [])
    hist = call.tx.q(
        "SELECT t.id, t.number, t.performed_date, t.verdict, coalesce((SELECT array_agg(DISTINCT qt.code ORDER BY qt.code)"
        " FROM qual_test_records r JOIN qual_tests qt ON qt.id = r.test_id WHERE r.task_id = t.id AND r.verdict = 'fail'), '{}') AS failed_tests"
        " FROM tasks t WHERE t.asset_id = %s AND t.kind = 'qualification' AND t.status = 'completed' ORDER BY t.performed_date DESC LIMIT 6",
        a["id"])
    tr = qual_trends(call, None, str(a["id"]), _today(call))
    trends = [{"status": x["status"], "subject": x["subject"]["code"], "test": x["test"]["code"], "param": x["param"]["name"],
               "used_pct": x["used_pct"], "projected_crossing": x["projected_crossing"]} for x in tr["series"] if x["status"] != "ok"]
    return {"schedule": sch, "protocol_tests": tests, "rooms": rooms, "grades": sorted(set(g for g in grades if g and g != "none")),
            "filters": sum(1 for x in subs if x["role"] == "filter"), "points": sum(1 for x in subs if x["role"] == "point"),
            "history": hist, "trends": trends, "hints": risk_system.hints(hist, trends),
            "system_type": sch["system_type"] if sch else None, "role": a.get("qual_role") or "system"}


def _top(modes: list[dict]) -> dict:
    scored = [m for m in modes if risk_system.rpn(m)]
    return max(scored, key=risk_system.rpn) if scored else {}


def detail(call: Call, rid: str) -> dict:
    ra = call.tx.one("SELECT * FROM risk_assessments WHERE id = %s::uuid", rid)
    if not ra:
        raise not_found("Risk assessment")
    a = _asset(call, ra["asset_id"])
    ra["asset"] = {k: a[k] for k in ASSET_KEYS}
    system = ra["kind"] == "system"
    if system:
        cx = system_context(call, a)
        ra["context"] = cx
        for m in ra["failure_modes"]:
            m["rpn"] = risk_system.rpn(m)
        ra["proposal"] = risk_system.propose(ra["failure_modes"], cx["grades"], cx["role"], cx["system_type"])
        ra["coverage"] = risk_system.coverage(ra["failure_modes"], cx["protocol_tests"])
        ra["scale"] = risk_system.SCALE
    else:
        ra["context"] = context(call, a)
        ra["proposal"] = risk.propose(ra["use_area"], ra["severity"], ra["occurrence"], ra["detectability"])
    ra["rpn"] = risk.rpn(ra["severity"], ra["occurrence"], ra["detectability"])
    ra["differs"] = risk.differs_from_proposal(ra, ra["proposal"])
    ra["oot_since"] = _oot_since(call, a["id"], ra["approved_at"], "qualification" if system else "calibration") \
        if ra["status"] == "approved" else []
    ra["flags"] = risk.flags(ra, a["gmp_criticality"], ra["context"]["schedule"], ra["oot_since"], _today(call)) \
        if ra["status"] == "approved" else []
    if system and ra["status"] == "approved" and ra["context"]["trends"] and any(
            t["status"] in ("near", "trend") for t in ra["context"]["trends"]):
        ra["flags"].append("adverse_trend")
    ra["versions"] = call.tx.q("SELECT id, version, status, approved_at, approved_by_name, change_reason FROM risk_assessments"
                               " WHERE asset_id = %s ORDER BY version DESC", a["id"])
    ra["signature"] = call.tx.one("SELECT meaning, statement, reason, user_name, user_email, signed_at, record_hash FROM signatures"
                                  " WHERE id = %s", ra["approved_signature_id"]) if ra["approved_signature_id"] else None
    ra["ai"] = call.tx.one("SELECT id, model, status, changed_fields, reviewed_by_name FROM ai_suggestions WHERE id = %s",
                           ra["ai_suggestion_id"]) if ra["ai_suggestion_id"] else None
    roles = site_roles(call, str(a["site_id"]))
    draft = ra["status"] == "draft"
    ra["can_edit"] = draft and _may_author(call, a["site_id"])
    ra["can_approve"] = draft and "qa_approver" in roles
    ra["can_new_version"] = ra["status"] == "approved" and _may_author(call, a["site_id"]) and \
        not call.tx.val("SELECT 1 FROM risk_assessments WHERE asset_id = %s AND status = 'draft'", a["id"])
    if not system:
        ra["scale"] = risk.SCALE
    return ra


@endpoint(auth="tenant_user")
def get_risk(call: Call):
    return detail(call, call.path["risk_id"])


@endpoint(auth="tenant_user")
def asset_risk(call: Call):
    a = _asset(call, call.path["asset_id"])
    rows = call.tx.q("SELECT id, number, version, status, criticality, severity, occurrence, detectability, interval_value,"
                     " interval_unit, review_due, approved_at, approved_by_name FROM risk_assessments WHERE asset_id = %s"
                     " ORDER BY version DESC", a["id"])
    cur = next((r for r in rows if r["status"] == "approved"), None)
    draft = next((r for r in rows if r["status"] == "draft"), None)
    for r in (cur, draft):
        if r:
            r["rpn"] = risk.rpn(r["severity"], r["occurrence"], r["detectability"])
    system = _is_system(a) if not rows else call.tx.val("SELECT kind FROM risk_assessments WHERE id = %s", rows[0]["id"]) == "system"
    oot = _oot_since(call, a["id"], cur["approved_at"], "qualification" if system else "calibration") if cur else []
    return {"current": cur, "draft": draft, "versions": rows, "kind": "system" if system else "instrument",
            "flags": risk.flags(cur, a["gmp_criticality"], _qual_schedule(call, a["id"]) if system else _schedule(call, a["id"]), oot, _today(call)),
            "can_create": _may_author(call, a["site_id"]) and not draft}


class NewIn(BaseModel):
    change_reason: str | None = Field(default=None, max_length=500)


@endpoint(auth="tenant_user", body=NewIn)
def create_risk(call: Call):
    a = _asset(call, call.path["asset_id"])
    if a["status"] in CLOSED:
        raise ApiError(409, "closed", "This asset is no longer in use.")
    if not _may_author(call, a["site_id"]):
        raise ApiError(403, "forbidden", "Engineering or the QA calibration officer at the site writes risk assessments.")
    d = call.tx.val("SELECT id FROM risk_assessments WHERE asset_id = %s AND status = 'draft'", a["id"])
    if d:
        raise ApiError(409, "draft_exists", "A draft risk assessment of this asset already exists.", extra={"id": str(d)})
    cur = call.tx.one("SELECT * FROM risk_assessments WHERE asset_id = %s AND status = 'approved'", a["id"])
    b: NewIn = call.body
    u = call.user
    if cur:
        if not clean(b.change_reason):
            raise ApiError(422, "reason_required", "Say why the assessment is being revised.", fields={"change_reason": "required"})
        cols = ", ".join(FIELDS)
        rid = call.tx.val(
            f"INSERT INTO risk_assessments (tenant_id, site_id, asset_id, number, version, kind, {cols}, change_reason, based_on,"
            f" created_by_name) SELECT tenant_id, site_id, asset_id, number, version + 1, kind, {cols}, %s, id, %s"
            " FROM risk_assessments WHERE id = %s RETURNING id", clean(b.change_reason), u["full_name"], cur["id"])
        return detail(call, str(rid))
    if _is_system(a):
        cx = system_context(call, a)
        modes = risk_system.starter(cx["system_type"], {t["code"] for t in cx["protocol_tests"]}, cx["grades"])
        for m in modes:              # the system's own results set the floor for occurrence
            floor = max([cx["hints"].get(c, {}).get("min", 0) for c in m["tests"]] or [0])
            m["occurrence"] = max(m["occurrence"], floor)
        top = _top(modes)
        sch = cx["schedule"]
        served = ", ".join(f"{r['code']} ({r['grade']})" if r["grade"] and r["grade"] != "none" else r["code"] for r in cx["rooms"])
        measures = (f"{a['class_name_en']} {a['code']}." + (f" Serves {served}." if served else "")
                    + (f" {cx['filters']} terminal filter(s)." if cx["filters"] else "") + (f" {cx['points']} point(s) of use." if cx["points"] else ""))
        number = call.tx.val("SELECT cm_next_number(%s, 'RA', 4)", call.tenant_id)
        rid = call.tx.val(
            "INSERT INTO risk_assessments (tenant_id, site_id, asset_id, number, kind, measures, use_area, failure_modes, severity,"
            " occurrence, detectability, criticality, interval_value, interval_unit, created_by_name)"
            " VALUES (%s, %s, %s, %s, 'system', %s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            call.tenant_id, a["site_id"], a["id"], number, measures, "environment" if cx["system_type"] in ("hvac", "laf", "mapping") else "utility",
            json.dumps(modes), top.get("severity"), top.get("occurrence"), top.get("detectability"), a["gmp_criticality"],
            sch["interval_value"] if sch else None, sch["interval_unit"] if sch else None, u["full_name"])
        return detail(call, str(rid))
    sch = _schedule(call, a["id"])
    items = call.tx.q("SELECT * FROM template_items WHERE template_id = %s ORDER BY seq", sch["template_id"]) \
        if sch and sch["template_id"] else []
    rng = ""
    if a["range_min"] is not None or a["range_max"] is not None:
        rng = f" Range {a['range_min'] if a['range_min'] is not None else ''} – {a['range_max'] if a['range_max'] is not None else ''}" \
              f" {a['unit'] or ''}".rstrip() + "."
    measures = f"{a['class_name_en']}.{rng}" + (f" Resolution {a['resolution']}." if a["resolution"] else "")
    number = call.tx.val("SELECT cm_next_number(%s, 'RA', 4)", call.tenant_id)
    rid = call.tx.val(
        "INSERT INTO risk_assessments (tenant_id, site_id, asset_id, number, measures, criticality, interval_value, interval_unit,"
        " parameters, created_by_name) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s) RETURNING id",
        call.tenant_id, a["site_id"], a["id"], number, measures, a["gmp_criticality"],
        sch["interval_value"] if sch else None, sch["interval_unit"] if sch else None,
        json.dumps(risk.parameters_from_template(items), default=str), u["full_name"])
    return detail(call, str(rid))


class Param(BaseModel):
    parameter: str = Field(min_length=1, max_length=200)
    points: str | None = Field(default=None, max_length=500)
    unit: str | None = Field(default=None, max_length=40)
    tolerance: str | None = Field(default=None, max_length=200)
    requirement: str | None = Field(default=None, max_length=1000)
    rationale: str | None = Field(default=None, max_length=1000)


class FailureMode(BaseModel):
    key: str | None = Field(default=None, max_length=40)
    mode: str = Field(min_length=1, max_length=300)
    effect: str | None = Field(default=None, max_length=1000)
    cause: str | None = Field(default=None, max_length=1000)
    controls: str | None = Field(default=None, max_length=1000)
    tests: list[str] = Field(default_factory=list, max_length=20)
    severity: int | None = Field(default=None, ge=1, le=5)
    occurrence: int | None = Field(default=None, ge=1, le=5)
    detectability: int | None = Field(default=None, ge=1, le=5)
    action: str | None = Field(default=None, max_length=1000)


class RiskPatch(BaseModel):
    measures: str | None = Field(default=None, max_length=4000)
    use_area: UseArea | None = None
    products: str | None = Field(default=None, max_length=8000)
    failure_effect: str | None = Field(default=None, max_length=8000)
    controls: str | None = Field(default=None, max_length=8000)
    severity: int | None = Field(default=None, ge=1, le=5)
    occurrence: int | None = Field(default=None, ge=1, le=5)
    detectability: int | None = Field(default=None, ge=1, le=5)
    severity_reason: str | None = Field(default=None, max_length=2000)
    occurrence_reason: str | None = Field(default=None, max_length=2000)
    detectability_reason: str | None = Field(default=None, max_length=2000)
    criticality: Crit | None = None
    interval_value: int | None = Field(default=None, ge=1, le=3650)
    interval_unit: Literal["day", "week", "month", "year"] | None = None
    parameters: list[Param] | None = Field(default=None, max_length=30)
    rationale: str | None = Field(default=None, max_length=8000)
    review_months: int | None = Field(default=None, ge=6, le=120)
    failure_modes: list[FailureMode] | None = Field(default=None, max_length=40)
    ai_suggestion_id: str | None = None


@endpoint(auth="tenant_user", body=RiskPatch)
def update_risk(call: Call):
    ra = detail(call, call.path["risk_id"])
    if not ra["can_edit"]:
        raise ApiError(403, "forbidden", "This risk assessment cannot be changed by you.")
    data = call.body.model_dump(exclude_unset=True)
    sid = data.pop("ai_suggestion_id", None)
    if ("interval_value" in data) != ("interval_unit" in data):
        raise ApiError(422, "invalid", "Give the interval value and unit together.", fields={"interval_value": "required"})
    if "review_months" in data and data["review_months"] is None:
        data.pop("review_months")
    vals = {}
    for k, v in data.items():
        if k == "parameters":
            vals[k] = json.dumps([{kk: (clean(vv) if isinstance(vv, str) else vv) for kk, vv in p.items()} for p in (v or [])])
        else:
            vals[k] = clean(v) if isinstance(v, str) else v
    if "parameters" in vals:
        call.tx.x("UPDATE risk_assessments SET parameters = %s::jsonb WHERE id = %s", vals.pop("parameters"), ra["id"])
    if "failure_modes" in data:
        if ra["kind"] != "system":
            raise ApiError(422, "invalid", "Failure modes belong to system risk assessments.")
        modes = [{k: (clean(v) if isinstance(v, str) else v) for k, v in m.items()} for m in (data["failure_modes"] or [])]
        for m in modes:
            m["tests"] = [c.strip() for c in m.get("tests") or [] if c and c.strip()]
        vals.pop("failure_modes", None)
        top = _top(modes)        # the row's own scores are the highest-RPN failure mode's
        call.tx.x("UPDATE risk_assessments SET failure_modes = %s::jsonb, severity = %s, occurrence = %s, detectability = %s WHERE id = %s",
                  json.dumps(modes), top.get("severity"), top.get("occurrence"), top.get("detectability"), ra["id"])
    patch_sql(call, "risk_assessments", str(ra["id"]), vals)
    if sid:
        from ..ai_tasks import accept_suggestion
        cur = call.tx.one("SELECT * FROM risk_assessments WHERE id = %s", ra["id"])
        accept_suggestion(call, sid, "risk", str(ra["id"]), {k: cur[k] for k in FIELDS if k != "review_months"})
        call.tx.x("UPDATE risk_assessments SET ai_suggestion_id = %s::uuid WHERE id = %s", sid, ra["id"])
    return detail(call, str(ra["id"]))


@endpoint(auth="tenant_user")
def discard_risk(call: Call):
    ra = detail(call, call.path["risk_id"])
    if not ra["can_edit"]:
        raise ApiError(403, "forbidden", "Only a draft can be discarded, by its authors.")
    call.tx.reason("Draft discarded")
    call.tx.x("DELETE FROM risk_assessments WHERE id = %s AND status = 'draft'", ra["id"])
    return {"ok": True, "asset_id": str(ra["asset_id"])}


def problems(ra: dict) -> list[str]:
    """What must be filled before QA can approve."""
    if ra.get("kind") == "system":
        out = [k for k in ("measures", "criticality") if not ra.get(k)]
        if not ra.get("interval_value"):
            out.append("interval")
        modes = ra.get("failure_modes") or []
        if not modes:
            out.append("failure_modes")
        if any(not risk_system.rpn(m) for m in modes):
            out.append("mode_scores")
        if ra.get("coverage", {}).get("uncovered"):
            out.append("uncovered")
        if ra.get("differs") and not ra.get("rationale"):
            out.append("rationale")
        return out
    out = [k for k in ("measures", "use_area", "failure_effect", "severity", "occurrence", "detectability", "criticality")
           if not ra.get(k)]
    if ra.get("use_area") != "non_gmp":
        if not ra.get("products"):
            out.append("products")
        if not ra.get("interval_value"):
            out.append("interval")
        if not ra.get("parameters"):
            out.append("parameters")
    if ra.get("differs") and not ra.get("rationale"):
        out.append("rationale")
    return out


class ApproveIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)
    reason: str | None = Field(default=None, max_length=500)
    apply_criticality: bool = True


def signed_content(ra: dict) -> dict:
    return {"number": ra["number"], "version": ra["version"], "asset": ra["asset"]["code"], "kind": ra["kind"],
            **{k: ra[k] for k in FIELDS}, "rpn": ra["rpn"], "proposal": ra["proposal"]}


@endpoint(auth="tenant_user", body=ApproveIn)
def approve_risk(call: Call):
    ra = detail(call, call.path["risk_id"])
    if not ra["can_approve"]:
        raise ApiError(403, "forbidden", "A QA approver at the site approves risk assessments.")
    missing = problems(ra)
    if missing:
        raise ApiError(422, "incomplete", "Complete the assessment before approving it.", extra={"problems": missing})
    b: ApproveIn = call.body
    label = f"{ra['number']} v{ra['version']} {ra['asset']['code']}"
    signer = esign.verify_signer(call, b.email, b.password, entity="risk", record_id=str(ra["id"]), label=label,
                                 meaning="risk_approved")
    sig = esign.record(call, signer=signer, entity="risk", record_id=str(ra["id"]), label=label, meaning="risk_approved",
                       rhash=esign.record_hash(signed_content(ra)), reason=b.reason)
    call.tx.x("UPDATE risk_assessments SET status = 'superseded' WHERE asset_id = %s AND status = 'approved'", ra["asset_id"])
    call.tx.x("UPDATE risk_assessments SET status = 'approved', approved_signature_id = %s, approved_at = now(), approved_by_name = %s,"
              " review_due = %s WHERE id = %s", sig["id"], call.user["full_name"],
              _today(call) + dt.timedelta(days=round(ra["review_months"] * 30.4375)), ra["id"])
    if b.apply_criticality and ra["criticality"] != ra["asset"]["gmp_criticality"]:
        call.tx.reason(f"Risk assessment {ra['number']} v{ra['version']} approved")
        call.tx.x("UPDATE assets SET gmp_criticality = %s WHERE id = %s", ra["criticality"], ra["asset_id"])
    return detail(call, str(ra["id"]))


@endpoint(auth="tenant_user")
def risk_pdf(call: Call):
    from .risk_pdf import render, render_system
    ra = detail(call, call.path["risk_id"])
    company = call.tx.val("SELECT name FROM tenants WHERE id = %s", call.tenant_id)
    data = (render_system if ra["kind"] == "system" else render)(ra, company, _today(call))
    call.tx.event("EXPORT", "risk_assessments", str(ra["id"]), f"{ra['number']} v{ra['version']}", {"format": "pdf"})
    name = f"{ra['number']}_v{ra['version']}_{ra['asset']['code']}.pdf"
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{name}"'})
