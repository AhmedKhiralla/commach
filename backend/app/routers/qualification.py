"""Qualification: room data, the standard protocol library, protocol tests, the subjects of a qualification task, the
results grid and its evaluation. Scheduling, tasks, signatures, review, escalation and deviations are shared with
calibration and PM (routers/work.py)."""
from __future__ import annotations

import datetime as dt
import json
from typing import Literal

from pydantic import BaseModel, Field

from .. import qual, work
from ..api import ApiError, Call, endpoint, not_found
from ..common import bad, clean
from ..perms import has_any, is_admin, require_site

EDITORS = {"engineering_manager", "engineering_supervisor", "qa_calibration_officer", "qa_approver"}
SYSTEM_TYPES = ("hvac", "laf", "compressed_air", "nitrogen", "gas", "pure_steam", "mapping", "other")


def _can_edit(call: Call) -> bool:
    return is_admin(call) or has_any(call, *EDITORS)


# ================================================================== room data
ROOM_FIELDS = ("iso_class_rest", "iso_class_op", "area_m2", "volume_m3", "unidirectional", "design_ach", "design_dp_pa",
               "dp_min", "dp_max", "dp_reference", "alt_code", "temp_low", "temp_high", "rh_low", "rh_high", "served_by", "notes")


def _room(call: Call, lid: str) -> dict:
    loc = call.tx.one("SELECT id, site_id, kind, code, name_en, name_ar, cleanroom_grade FROM locations WHERE id = %s::uuid", lid)
    if not loc:
        raise not_found("Room")
    require_site(call, str(loc["site_id"]))
    return loc


def room_detail(call: Call, lid: str) -> dict:
    loc = _room(call, lid)
    spec = call.tx.one("SELECT * FROM room_specs WHERE location_id = %s", loc["id"]) or {}
    served = call.tx.one("SELECT id, code, name_en FROM assets WHERE id = %s", spec.get("served_by")) if spec.get("served_by") else None
    filters = call.tx.q("SELECT a.id, a.code, a.name_en FROM assets a JOIN asset_classes c ON c.id = a.class_id"
                        " WHERE a.location_id = %s AND a.parent_id IS NULL AND c.qual_role = 'filter' AND a.status NOT IN ('retired', 'disposed', 'transferred')"
                        " ORDER BY a.code", loc["id"])
    iso = qual.iso_locations(spec.get("area_m2"))
    return {"location": loc, "spec": {k: spec.get(k) for k in ROOM_FIELDS}, "served": served, "filters": filters,
            "iso_locations": iso, "max_interval_months": qual.MAX_MONTHS.get(loc["cleanroom_grade"] or "")}


@endpoint(auth="tenant_user")
def get_room(call: Call):
    return room_detail(call, call.path["location_id"])


class RoomIn(BaseModel):
    grade: Literal["A", "B", "C", "D", "CNC", "none"] | None = None
    iso_class_rest: float | None = Field(default=None, ge=1, le=9)
    iso_class_op: float | None = Field(default=None, ge=1, le=9)
    area_m2: float | None = Field(default=None, gt=0, le=100000)
    volume_m3: float | None = Field(default=None, gt=0, le=1000000)
    unidirectional: bool = False
    design_ach: float | None = Field(default=None, gt=0, le=1000)
    design_dp_pa: float | None = Field(default=None, ge=-500, le=500)
    dp_min: float | None = Field(default=None, ge=-500, le=500)
    dp_max: float | None = Field(default=None, ge=-500, le=500)
    dp_reference: str | None = Field(default=None, max_length=100)
    alt_code: str | None = Field(default=None, max_length=60)
    temp_low: float | None = Field(default=None, ge=-80, le=200)
    temp_high: float | None = Field(default=None, ge=-80, le=200)
    rh_low: float | None = Field(default=None, ge=0, le=100)
    rh_high: float | None = Field(default=None, ge=0, le=100)
    served_by: str | None = None
    notes: str | None = Field(default=None, max_length=2000)
    reason: str | None = Field(default=None, max_length=500)


@endpoint(auth="tenant_user", body=RoomIn)
def put_room(call: Call):
    loc = _room(call, call.path["location_id"])
    if not _can_edit(call):
        raise ApiError(403, "forbidden", "Engineering or QA access is required to change room data.")
    if loc["kind"] != "room":
        raise bad("kind", "Room data is kept for locations of kind room.")
    b: RoomIn = call.body
    if b.temp_low is not None and b.temp_high is not None and b.temp_low > b.temp_high:
        raise bad("temp_high", "The upper temperature must not be below the lower one.")
    if b.dp_min is not None and b.dp_max is not None and b.dp_min > b.dp_max:
        raise bad("dp_max", "The upper pressure difference must not be below the lower one.")
    if b.rh_low is not None and b.rh_high is not None and b.rh_low > b.rh_high:
        raise bad("rh_high", "The upper humidity must not be below the lower one.")
    if b.served_by:
        a = call.tx.one("SELECT a.site_id, c.qual_role FROM assets a JOIN asset_classes c ON c.id = a.class_id WHERE a.id = %s::uuid",
                        b.served_by)
        if not a or str(a["site_id"]) != str(loc["site_id"]):
            raise bad("served_by", "Choose the air handling unit of this site.")
    if clean(b.reason):
        call.tx.reason(clean(b.reason))
    if b.grade is not None and b.grade != loc["cleanroom_grade"]:
        call.tx.x("UPDATE locations SET cleanroom_grade = %s WHERE id = %s", b.grade, loc["id"])
    vals = b.model_dump(include=set(ROOM_FIELDS))
    vals["dp_reference"], vals["notes"], vals["alt_code"] = clean(vals["dp_reference"]), clean(vals["notes"]), clean(vals["alt_code"])
    cols = ", ".join(ROOM_FIELDS)
    call.tx.x(f"INSERT INTO room_specs (location_id, tenant_id, {cols}) VALUES (%s, %s, {', '.join(['%s'] * len(ROOM_FIELDS))})"
              f" ON CONFLICT (location_id) DO UPDATE SET " + ", ".join(f"{c} = EXCLUDED.{c}" for c in ROOM_FIELDS),
              loc["id"], call.tenant_id, *[vals[c] for c in ROOM_FIELDS])
    return room_detail(call, str(loc["id"]))


@endpoint(auth="tenant_user")
def list_rooms(call: Call):
    """Rooms of the visible sites with their qualification data."""
    from ..perms import visible_site_ids
    sites = visible_site_ids(call)
    rows = call.tx.q(
        "SELECT l.id, l.code, l.name_en, l.name_ar, l.cleanroom_grade AS grade, l.site_id, s.code AS site_code, rs.area_m2,"
        " rs.unidirectional, rs.design_ach, rs.design_dp_pa, rs.dp_min, rs.dp_max, rs.alt_code, rs.temp_low, rs.temp_high, rs.rh_low, rs.rh_high, rs.served_by,"
        " a.code AS served_code, (SELECT count(*) FROM assets f JOIN asset_classes c ON c.id = f.class_id"
        "  WHERE f.location_id = l.id AND f.parent_id IS NULL AND c.qual_role = 'filter' AND f.status NOT IN ('retired', 'disposed', 'transferred')) AS filters"
        " FROM locations l JOIN sites s ON s.id = l.site_id LEFT JOIN room_specs rs ON rs.location_id = l.id"
        " LEFT JOIN assets a ON a.id = rs.served_by WHERE l.kind = 'room' AND l.active"
        + (" AND l.site_id = ANY(%s::uuid[])" if sites is not None else "") + " ORDER BY s.code, l.code",
        *([sites] if sites is not None else []))
    for r in rows:
        r["iso_locations"] = qual.iso_locations(r["area_m2"])
    systems = call.tx.q("SELECT a.id, a.code, a.name_en, a.site_id FROM assets a JOIN asset_classes c ON c.id = a.class_id"
                        " WHERE (c.qual_role = 'system' OR c.code = 'AHU') AND a.status NOT IN ('retired', 'disposed', 'transferred')"
                        + (" AND a.site_id = ANY(%s::uuid[])" if sites is not None else "") + " ORDER BY a.code",
                        *([sites] if sites is not None else []))
    return {"items": rows, "systems": systems, "can_edit": _can_edit(call)}


# ================================================================== protocols
TEST_COLS = ("seq", "code", "name", "name_ar", "level", "state", "grades", "unidirectional_only", "locations", "n_locations",
             "result_type", "parameters", "evidence", "method_ref", "required", "notes")


def protocol_tests(call: Call, tid: str) -> list[dict]:
    return call.tx.q("SELECT id, " + ", ".join(TEST_COLS) + " FROM qual_tests WHERE template_id = %s::uuid ORDER BY seq", tid)


class Criteria(BaseModel):
    mode: Literal["fixed", "grade", "room", "asset_range", "pct_of"] | None = None
    low: float | None = None
    high: float | None = None
    by_grade: dict[Literal["A", "B", "C", "D", "CNC", "none"], dict[Literal["low", "high"], float | None]] | None = None
    low_field: Literal["design_ach", "design_dp_pa", "dp_min", "temp_low", "rh_low"] | None = None
    high_field: Literal["dp_max", "temp_high", "rh_high"] | None = None
    ref: str | None = Field(default=None, max_length=20)
    minus: float | None = Field(default=None, ge=0, le=100)
    plus: float | None = Field(default=None, ge=0, le=100)


class ParamIn(BaseModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,19}$")
    name: str = Field(min_length=1, max_length=80)
    unit: str | None = Field(default=None, max_length=20)
    criteria: Criteria = Field(default_factory=Criteria)
    optional: bool = False


class TestIn(BaseModel):
    code: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,19}$")
    name: str = Field(min_length=1, max_length=200)
    name_ar: str | None = Field(default=None, max_length=200)
    level: Literal["system", "room", "filter", "equipment", "point"]
    state: Literal["at_rest", "in_operation"] | None = None
    grades: list[Literal["A", "B", "C", "D", "CNC", "none"]] = Field(default_factory=list)
    unidirectional_only: bool = False
    locations: Literal["one", "fixed", "iso14644", "free"] = "one"
    n_locations: int | None = Field(default=None, ge=1, le=500)
    result_type: Literal["values", "passfail", "visual"] = "values"
    parameters: list[ParamIn] = Field(default_factory=list, max_length=12)
    evidence: Literal["none", "optional", "required"] = "none"
    method_ref: str | None = Field(default=None, max_length=300)
    required: bool = True
    notes: str | None = Field(default=None, max_length=2000)


class TestsIn(BaseModel):
    tests: list[TestIn] = Field(max_length=200)
    system_type: Literal["hvac", "laf", "compressed_air", "nitrogen", "gas", "pure_steam", "mapping", "other"] | None = None


def _check_tests(tests: list[TestIn]) -> None:
    codes = set()
    for i, t in enumerate(tests):
        if t.code in codes:
            raise bad(f"tests.{i}.code", f"Test code {t.code} is used twice.")
        codes.add(t.code)
        if t.locations == "fixed" and not t.n_locations:
            raise bad(f"tests.{i}.n_locations", "Give the number of locations.")
        if t.locations == "iso14644" and t.level != "room":
            raise bad(f"tests.{i}.locations", "ISO 14644-1 locations are counted for rooms.")
        if t.result_type == "values" and not t.parameters:
            raise bad(f"tests.{i}.parameters", "A measured test needs at least one parameter.")
        keys = [p.key for p in t.parameters]
        if len(set(keys)) != len(keys):
            raise bad(f"tests.{i}.parameters", "Two parameters have the same key.")
        for p in t.parameters:
            c = p.criteria
            if c.mode == "pct_of" and c.ref not in keys:
                raise bad(f"tests.{i}.parameters", f"{p.name}: the reference value must be another parameter of this test.")
            if c.mode == "fixed" and c.low is not None and c.high is not None and c.low > c.high:
                raise bad(f"tests.{i}.parameters", f"{p.name}: the upper limit is below the lower one.")


def write_tests(call: Call, tid: str, tests: list[dict]) -> None:
    call.tx.x("DELETE FROM qual_tests WHERE template_id = %s::uuid", tid)
    for n, t in enumerate(tests, start=1):
        params = [{**p, "criteria": {k: v for k, v in (p.get("criteria") or {}).items() if v is not None}} for p in t.get("parameters") or []]
        call.tx.x("INSERT INTO qual_tests (tenant_id, template_id, seq, code, name, name_ar, level, state, grades, unidirectional_only,"
                  " locations, n_locations, result_type, parameters, evidence, method_ref, required, notes)"
                  " VALUES (%s, %s::uuid, %s, %s, %s, %s, %s, %s, %s::text[], %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s)",
                  call.tenant_id, tid, n, t["code"], t["name"].strip(), clean(t.get("name_ar")), t["level"], t.get("state"),
                  list(t.get("grades") or []), bool(t.get("unidirectional_only")), t.get("locations") or "one",
                  t.get("n_locations") if t.get("locations") == "fixed" else None, t.get("result_type") or "values",
                  json.dumps(params if (t.get("result_type") or "values") == "values" else []), t.get("evidence") or "none",
                  clean(t.get("method_ref")), t.get("required", True), clean(t.get("notes")))


@endpoint(auth="tenant_user", body=TestsIn)
def put_tests(call: Call):
    from .work import template_detail
    t = template_detail(call, call.path["template_id"])
    if t["kind"] != "qualification":
        raise bad("kind", "Tests belong to qualification protocols.")
    if not t["can_edit"]:
        raise ApiError(403, "forbidden", "Only a draft protocol can be changed, by engineering or QA.")
    b: TestsIn = call.body
    _check_tests(b.tests)
    write_tests(call, str(t["id"]), [x.model_dump() for x in b.tests])
    if b.system_type:
        call.tx.x("UPDATE templates SET system_type = %s WHERE id = %s", b.system_type, t["id"])
    return template_detail(call, str(t["id"]))


def ensure_classes(call: Call) -> None:
    """The asset classes qualification uses, and their role (existing classes keep their names)."""
    for code, en, ar, cat, role in qual.CLASSES:
        call.tx.x("INSERT INTO asset_classes (tenant_id, code, name_en, name_ar, category, qual_role, qualification_default,"
                  " pm_default) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (tenant_id, code) DO UPDATE SET"
                  " qual_role = coalesce(asset_classes.qual_role, EXCLUDED.qual_role),"
                  " qualification_default = asset_classes.qualification_default OR EXCLUDED.qualification_default",
                  call.tenant_id, code, en, ar, cat, role, role in ("system", "equipment"), role in ("system", "equipment"))


@endpoint(auth="tenant_user")
def library(call: Call):
    have = {r["code"] for r in call.tx.q("SELECT DISTINCT code FROM templates WHERE kind = 'qualification'")}
    return {"items": [{"code": p["code"], "title": p["title"], "title_ar": p["title_ar"], "system_type": p["system_type"],
                       "method_ref": p["method_ref"], "tests": len(p["tests"]), "exists": p["code"] in have,
                       "interval": {"value": p["interval"][0], "unit": p["interval"][1]}} for p in qual.LIBRARY],
            "can_edit": _can_edit(call)}


class LibraryIn(BaseModel):
    codes: list[str] = Field(min_length=1, max_length=20)


@endpoint(auth="tenant_user", body=LibraryIn)
def load_library(call: Call):
    if not _can_edit(call):
        raise ApiError(403, "forbidden", "Engineering or QA access is required to add protocols.")
    ensure_classes(call)
    created = []
    for p in qual.LIBRARY:
        if p["code"] not in call.body.codes or call.tx.val("SELECT 1 FROM templates WHERE code = %s", p["code"]):
            continue
        tid = str(call.tx.val(
            "INSERT INTO templates (tenant_id, kind, code, title, title_ar, method_ref, description, system_type,"
            " suggested_interval_value, suggested_interval_unit) VALUES (%s, 'qualification', %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            call.tenant_id, p["code"], p["title"], p["title_ar"], p["method_ref"], p.get("description"), p["system_type"],
            p["interval"][0], p["interval"][1]))
        write_tests(call, tid, p["tests"])
        created.append({"id": tid, "code": p["code"]})
    return {"created": created}


# ================================================================== subjects and results
def check_interval(call: Call, asset_id: str, value: int, unit: str) -> None:
    """Annex 1: rooms of grade A/B are requalified at least every 6 months, C/D every 12."""
    grades = [r["g"] for r in call.tx.q("SELECT l.cleanroom_grade AS g FROM room_specs rs JOIN locations l ON l.id = rs.location_id"
                                        " WHERE rs.served_by = %s::uuid", asset_id)]
    limit = qual.max_interval_months(grades)
    if limit and work.interval_days(value, unit) > limit * 30.4375 + 0.5:
        raise ApiError(422, "interval_too_long", f"This system serves grade {', '.join(sorted(set(grades) & set(qual.MAX_MONTHS)))}"
                       f" rooms: requalify at least every {limit} months (EU GMP Annex 1 §4.31).",
                       fields={"interval_value": "too_long"}, extra={"max_months": limit})


def subjects(call: Call, asset_id: str) -> list[dict]:
    root = call.tx.one("SELECT a.id, a.code, a.name_en, a.name_ar, a.range_min, a.range_max, a.unit, a.location_id,"
                       " coalesce(c.qual_role, 'system') AS role FROM assets a JOIN asset_classes c ON c.id = a.class_id WHERE a.id = %s",
                       asset_id)
    out = []

    def asset_subj(a, role, grade=None, room=None):
        return {"key": f"a:{a['id']}", "asset_id": str(a["id"]), "room_id": None, "role": role, "code": a["code"],
                "name_en": a["name_en"], "name_ar": a.get("name_ar"), "grade": grade, "room": room,
                "asset": {"range_min": a.get("range_min"), "range_max": a.get("range_max"), "unit": a.get("unit")}}
    root_role = root["role"] if root["role"] in ("system", "equipment") else "system"
    out.append(asset_subj(root, root_role, "A" if root_role == "equipment" else None))
    closed = "('retired', 'disposed', 'transferred')"
    for a in call.tx.q("SELECT a.id, a.code, a.name_en, a.name_ar, a.range_min, a.range_max, a.unit, a.location_id, c.qual_role"
                       " FROM assets a JOIN asset_classes c ON c.id = a.class_id WHERE a.parent_id = %s"
                       f" AND c.qual_role IN ('filter', 'point', 'equipment') AND a.status NOT IN {closed} ORDER BY a.code", root["id"]):
        out.append(asset_subj(a, a["qual_role"], "A" if root_role == "equipment" and a["qual_role"] == "filter" else None))
    rooms = call.tx.q("SELECT l.id, l.code, l.name_en, l.name_ar, l.cleanroom_grade, rs.* FROM room_specs rs"
                      " JOIN locations l ON l.id = rs.location_id WHERE rs.served_by = %s AND l.active ORDER BY l.code", root["id"])
    seen = {s["asset_id"] for s in out}
    for r in rooms:
        spec = {k: r.get(k) for k in ROOM_FIELDS}
        g = r["cleanroom_grade"] or "none"
        out.append({"key": f"r:{r['id']}", "asset_id": None, "room_id": str(r["id"]), "role": "room", "code": r["code"],
                    "name_en": r["name_en"], "name_ar": r["name_ar"], "grade": g, "room": spec, "asset": None})
        for f in call.tx.q("SELECT a.id, a.code, a.name_en, a.name_ar FROM assets a JOIN asset_classes c ON c.id = a.class_id"
                           f" WHERE a.location_id = %s AND a.parent_id IS NULL AND c.qual_role = 'filter' AND a.status NOT IN {closed} ORDER BY a.code", r["id"]):
            if str(f["id"]) not in seen:
                out.append(asset_subj(f, "filter", g, spec))
    return out


def grid(call: Call, task: dict) -> dict:
    """Every test x subject block of a qualification task, with its rows and their evaluation."""
    tests = protocol_tests(call, str(task["template_id"])) if task["template_id"] else []
    subs = subjects(call, str(task["asset_id"]))
    rows = call.tx.q("SELECT q.id, q.test_id, q.asset_id, q.room_id, q.seq, q.location, q.vals, q.outcome, q.file_id, q.notes, q.source,"
                     " f.filename, f.mime FROM qual_results q LEFT JOIN files f ON f.id = q.file_id WHERE q.task_id = %s ORDER BY q.seq",
                     task["id"])
    by = {}
    for r in rows:
        by.setdefault((str(r["test_id"]), f"a:{r['asset_id']}" if r["asset_id"] else f"r:{r['room_id']}"), []).append(r)
    blocks = []
    for s in subs:
        for t in tests:
            if not qual.applies(t, s):
                continue
            rs = by.get((str(t["id"]), s["key"]), [])
            ev = qual.evaluate_block(t, s, rs)
            blocks.append({"test_id": str(t["id"]), "subject": s["key"], "status": ev["status"],
                           "required_locations": ev["required_locations"], "warning": ev["warning"],
                           "limits": {p["key"]: dict(zip(("low", "high"), qual.limits(p, t, s))) for p in t["parameters"]},
                           "rows": [{**r, "eval": e} for r, e in zip(rs, ev["rows"])]})
    return {"tests": tests, "subjects": subs, "blocks": blocks, "verdict_preview": qual.verdict(blocks),
            "records": test_records(call, task, tests, blocks),
            "video_reviews": call.tx.q(
                "SELECT id, test_id, subject_key, subject_code, file_id, study_type, overall, disagreement, created_at, created_by_name"
                " FROM video_reviews WHERE task_id = %s ORDER BY created_at DESC", task["id"]),
            "counts": {k: sum(1 for b in blocks if b["status"] == k) for k in
                       ("pass", "fail", "missing", "too_few_locations", "evidence_missing", "skipped")}}


class RowIn(BaseModel):
    seq: int = Field(ge=1, le=500)
    location: str | None = Field(default=None, max_length=100)
    vals: dict[str, float | None] = Field(default_factory=dict)
    outcome: Literal["pass", "fail"] | None = None
    file_id: str | None = None
    notes: str | None = Field(default=None, max_length=1000)


class BlockIn(BaseModel):
    test_id: str
    subject: str = Field(pattern=r"^[ar]:[0-9a-f-]{36}$")
    rows: list[RowIn] = Field(max_length=500)


class QualResultsIn(BaseModel):
    blocks: list[BlockIn] = Field(max_length=1000)
    source: Literal["manual", "ai"] = "manual"
    ai_suggestion_id: str | None = None


def save_blocks(call: Call, task: dict, blocks: list[dict], source: str = "manual") -> None:
    tests = {str(t["id"]): t for t in protocol_tests(call, str(task["template_id"]))}
    subs = {s["key"]: s for s in subjects(call, str(task["asset_id"]))}
    signed = {str(r["test_id"]) for r in call.tx.q("SELECT test_id FROM qual_test_records WHERE task_id = %s AND status = 'signed'", task["id"])}
    for i, b in enumerate(blocks):
        if b["test_id"] in signed:
            continue                                  # a signed test is frozen; its rows are shown read-only
        t, s = tests.get(b["test_id"]), subs.get(b["subject"])
        if not t or not s or not qual.applies(t, s):
            raise bad(f"blocks.{i}", "This test does not apply to this subject.")
        keys = {p["key"] for p in t["parameters"]}
        col, sid = ("asset_id", s["asset_id"]) if s["asset_id"] else ("room_id", s["room_id"])
        call.tx.x(f"DELETE FROM qual_results WHERE task_id = %s AND test_id = %s::uuid AND {col} = %s::uuid", task["id"], t["id"], sid)
        seqs = set()
        for r in b["rows"]:
            vals = {k: v for k, v in (r.get("vals") or {}).items() if k in keys and v is not None}
            if not vals and not r.get("outcome") and not r.get("file_id") and not clean(r.get("notes")):
                continue
            if r["seq"] in seqs:
                raise bad(f"blocks.{i}.rows", "Two rows have the same number.")
            seqs.add(r["seq"])
            if r.get("file_id") and not call.tx.val("SELECT 1 FROM files WHERE id = %s::uuid", r["file_id"]):
                raise bad(f"blocks.{i}.rows", "Upload the file again.")
            call.tx.x(f"INSERT INTO qual_results (tenant_id, task_id, test_id, {col}, seq, location, vals, outcome, file_id, notes, source)"
                      " VALUES (%s, %s, %s::uuid, %s::uuid, %s, %s, %s::jsonb, %s, %s::uuid, %s, %s)",
                      call.tenant_id, task["id"], t["id"], sid, r["seq"], clean(r.get("location")), json.dumps(vals),
                      r.get("outcome") if t["result_type"] != "values" else None, r.get("file_id"), clean(r.get("notes")), source)


@endpoint(auth="tenant_user", body=QualResultsIn)
def put_qual_results(call: Call):
    from .work import _require_editable, _task, task_detail
    t = _task(call, call.path["task_id"])
    if t["kind"] != "qualification":
        raise bad("kind", "This is not a qualification task.")
    _require_editable(call, t)
    save_blocks(call, t, [b.model_dump() for b in call.body.blocks], call.body.source)
    if call.body.ai_suggestion_id:
        from ..ai_tasks import accept_suggestion
        final = {f"{r['test']}|{r['subject_code']}|{r['seq']}|{k}": v
                 for r in call.tx.q("SELECT q.seq, q.vals, t.code AS test, coalesce(a.code, l.code) AS subject_code FROM qual_results q"
                                    " JOIN qual_tests t ON t.id = q.test_id LEFT JOIN assets a ON a.id = q.asset_id"
                                    " LEFT JOIN locations l ON l.id = q.room_id WHERE q.task_id = %s", t["id"])
                 for k, v in (r["vals"] or {}).items()}
        accept_suggestion(call, call.body.ai_suggestion_id, "task", str(t["id"]), final)
        call.tx.x("UPDATE tasks SET ai_suggestion_id = %s::uuid WHERE id = %s", call.body.ai_suggestion_id, t["id"])
    return task_detail(call, str(t["id"]))


class ReportIn(BaseModel):
    file_ids: list[str] = Field(min_length=1, max_length=20)
    test_ids: list[str] | None = Field(default=None, max_length=100, description="the tests this report covers; default: all unsigned")
    first_page: int = Field(default=1, ge=1, le=500)
    last_page: int = Field(default=40, ge=1, le=500)


@endpoint(auth="tenant_user", body=ReportIn)
def read_report(call: Call):
    """AI: read the contractor's report pages into grid blocks (nothing is saved)."""
    from ..ai_tasks import run_qual_report
    from .files import read_bytes
    from .work import _require_editable, _task, task_detail
    t = _task(call, call.path["task_id"])
    if t["kind"] != "qualification":
        raise bad("kind", "This is not a qualification task.")
    _require_editable(call, t)
    b: ReportIn = call.body
    if b.last_page < b.first_page or b.last_page - b.first_page > 59:
        raise bad("last_page", "Choose up to 60 pages at a time.")
    files = [read_bytes(call, fid) for fid in b.file_ids]
    for f, _ in files:
        if not (f["mime"] == "application/pdf" or f["mime"].startswith("image/")):
            raise bad("file_ids", f"{f['filename']}: read a PDF or photos of the report.")
    task = task_detail(call, str(t["id"]))
    g = task["qual"]
    keep = {str(r["test_id"]) for r in g["records"] if r["status"] != "signed" and (not b.test_ids or str(r["test_id"]) in b.test_ids)}
    if not keep:
        raise bad("test_ids", "Choose at least one test that is not signed yet.")
    task["qual"] = {**g, "tests": [x for x in g["tests"] if str(x["id"]) in keep],
                    "blocks": [x for x in g["blocks"] if x["test_id"] in keep]}
    return run_qual_report(call, task, files, b.first_page, b.last_page)


def signed_results(call: Call, task: dict) -> list[dict]:
    return [{"test": r["code"], "subject": str(r["asset_id"] or r["room_id"]), "seq": r["seq"], "location": r["location"],
             "vals": r["vals"], "outcome": r["outcome"], "file_id": str(r["file_id"]) if r["file_id"] else None}
            for r in call.tx.q("SELECT q.*, t.code FROM qual_results q JOIN qual_tests t ON t.id = q.test_id WHERE q.task_id = %s"
                               " ORDER BY t.seq, coalesce(q.asset_id, q.room_id), q.seq", task["id"])]


# ================================================================== system map (drag and drop)
CLOSED_SQL = "('retired', 'disposed', 'transferred')"


@endpoint(auth="tenant_user")
def system_map(call: Call):
    """Everything the qualification links connect, for one site: systems, rooms, filters, points of use, equipment."""
    from ..perms import can_edit_site, visible_site_ids
    sites = visible_site_ids(call)
    site_id = call.query.get("site_id") or (sites[0] if sites else call.tx.val("SELECT id FROM sites ORDER BY code LIMIT 1"))
    return map_data(call, site_id)


def map_data(call: Call, site_id) -> dict:
    from ..perms import can_edit_site
    if not site_id:
        return {"site_id": None, "systems": [], "rooms": [], "assets": [], "can_edit": False, "classes": {}}
    require_site(call, str(site_id))
    assets = call.tx.q(
        "SELECT a.id, a.code, a.name_en, a.name_ar, a.parent_id, a.location_id, a.status, a.qualification_required,"
        " c.code AS class_code, c.qual_role, c.category, l.code AS location_code"
        " FROM assets a JOIN asset_classes c ON c.id = a.class_id LEFT JOIN locations l ON l.id = a.location_id"
        f" WHERE a.site_id = %s::uuid AND a.status NOT IN {CLOSED_SQL}"
        " AND (c.qual_role IS NOT NULL OR c.code = 'AHU' OR c.category = 'utility' OR a.qualification_required) ORDER BY a.code", str(site_id))
    for a in assets:
        a["role"] = a["qual_role"] or "system"
    rooms = call.tx.q(
        "SELECT l.id, l.code, l.name_en, l.name_ar, l.cleanroom_grade AS grade, rs.served_by, rs.area_m2, rs.unidirectional"
        " FROM locations l LEFT JOIN room_specs rs ON rs.location_id = l.id WHERE l.site_id = %s::uuid AND l.kind = 'room' AND l.active"
        " ORDER BY l.code", str(site_id))
    classes = {r["code"]: str(r["id"]) for r in call.tx.q("SELECT id, code FROM asset_classes WHERE code IN ('HEPA', 'POU', 'LAF') AND active")}
    return {"site_id": str(site_id), "assets": assets, "rooms": rooms, "classes": classes,
            "can_edit": can_edit_site(call, str(site_id)) and _can_edit(call)}


class MoveIn(BaseModel):
    kind: Literal["room", "asset"]
    id: str
    to: str | None = Field(default=None, description="room: the system serving it; asset: a room ('r:id'), a system/equipment ('a:id') or none")


class MovesIn(BaseModel):
    site_id: str
    moves: list[MoveIn] = Field(min_length=1, max_length=500)
    reason: str = Field(min_length=3, max_length=500)


@endpoint(auth="tenant_user", body=MovesIn)
def save_map(call: Call):
    """Apply the links made on the system map, with one reason recorded in the audit trail."""
    from ..perms import can_edit_site
    b: MovesIn = call.body
    require_site(call, b.site_id)
    if not (can_edit_site(call, b.site_id) and _can_edit(call)):
        raise ApiError(403, "forbidden", "Engineering or QA access at this site is required to change the links.")
    call.tx.reason(b.reason.strip())
    for i, m in enumerate(b.moves):
        if m.kind == "room":
            loc = call.tx.one("SELECT id, site_id, kind FROM locations WHERE id = %s::uuid", m.id)
            if not loc or str(loc["site_id"]) != b.site_id or loc["kind"] != "room":
                raise bad(f"moves.{i}", "Choose a room of this site.")
            if m.to:
                sysa = call.tx.one("SELECT site_id FROM assets WHERE id = %s::uuid", m.to.removeprefix("a:"))
                if not sysa or str(sysa["site_id"]) != b.site_id:
                    raise bad(f"moves.{i}", "Choose a system of this site.")
            call.tx.x("INSERT INTO room_specs (location_id, tenant_id, served_by) VALUES (%s, %s, %s::uuid)"
                      " ON CONFLICT (location_id) DO UPDATE SET served_by = EXCLUDED.served_by",
                      loc["id"], call.tenant_id, m.to.removeprefix("a:") if m.to else None)
            continue
        a = call.tx.one("SELECT a.id, a.site_id, a.location_id, c.qual_role, c.code AS class_code FROM assets a"
                        " JOIN asset_classes c ON c.id = a.class_id WHERE a.id = %s::uuid", m.id)
        if not a or str(a["site_id"]) != b.site_id:
            raise bad(f"moves.{i}", "Choose an asset of this site.")
        role = a["qual_role"]
        if m.to is None:
            # back to the tray: a filter or point of use loses its parent; equipment and filters keep their room
            call.tx.x("UPDATE assets SET parent_id = NULL WHERE id = %s AND parent_id IS NOT NULL", a["id"])
        elif m.to.startswith("r:"):
            room = call.tx.one("SELECT id, site_id, kind FROM locations WHERE id = %s::uuid", m.to[2:])
            if not room or str(room["site_id"]) != b.site_id:
                raise bad(f"moves.{i}", "Choose a room of this site.")
            if role not in ("filter", "equipment", "point"):
                raise bad(f"moves.{i}", "Only filters, equipment and points of use are placed in rooms here.")
            # a terminal filter placed in a room belongs to the room, not to a LAF unit
            call.tx.x("UPDATE assets SET location_id = %s, parent_id = CASE WHEN %s = 'point' THEN parent_id ELSE NULL END WHERE id = %s",
                      room["id"], role, a["id"])
        elif m.to.startswith("a:"):
            target = call.tx.one("SELECT a.id, a.site_id, a.location_id, c.qual_role, c.code AS class_code FROM assets a"
                                 " JOIN asset_classes c ON c.id = a.class_id WHERE a.id = %s::uuid", m.to[2:])
            if not target or str(target["site_id"]) != b.site_id or target["id"] == a["id"]:
                raise bad(f"moves.{i}", "Choose a system or equipment of this site.")
            if role == "point" or role == "filter" or role is None:
                # points of use hang under their system; filters under a LAF unit (and sit in its room)
                call.tx.x("UPDATE assets SET parent_id = %s, location_id = coalesce(%s, location_id) WHERE id = %s",
                          target["id"], target["location_id"] if role == "filter" else None, a["id"])
            else:
                raise bad(f"moves.{i}", "Equipment is placed in a room, not under a system.")
        else:
            raise bad(f"moves.{i}", "Unknown target.")
    return map_data(call, b.site_id)


# ================================================================== requalification report (PDF)
@endpoint(auth="tenant_user")
def report_pdf(call: Call):
    """The requalification report of a task; a task that is not completed prints as a draft."""
    from starlette.responses import Response

    from .qual_pdf import render
    from .work import task_detail, today
    t = task_detail(call, call.path["task_id"])
    if t["kind"] != "qualification":
        raise bad("kind", "This is not a qualification task.")
    ids = [str(r["file_id"]) for b in t["qual"]["blocks"] for r in b["rows"] if r.get("file_id")]
    if t.get("certificate"):
        ids.append(str(t["certificate"]["id"]))
    ids += [str(r["report_file_id"]) for r in t["qual"]["records"] if r.get("report_file_id")]
    files = {str(f["id"]): f for f in call.tx.q("SELECT id, filename, sha256 FROM files WHERE id = ANY(%s::uuid[])", ids)} if ids else {}
    company = call.tx.val("SELECT name FROM tenants WHERE id = %s", call.tenant_id)
    t["qual"]["video_reviews_full"] = call.tx.q(
        "SELECT DISTINCT ON (test_id, subject_key, file_id) v.*, f.filename FROM video_reviews v JOIN files f ON f.id = v.file_id"
        " WHERE v.task_id = %s ORDER BY test_id, subject_key, file_id, v.created_at DESC", t["id"])
    data = render(t, company, files, today(call))
    call.tx.event("EXPORT", "tasks", str(t["id"]), f"{t['number']} requalification report",
                  {"format": "pdf", "status": t["status"], "verdict": t["verdict"]})
    name = f"Requalification-report_{t['number']}_{t['asset']['code']}.pdf"
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{name}"'})


# ================================================================== per-test records and signatures
RECORD_SQL = ("SELECT r.*, v.name AS vendor_name, v.code AS vendor_code, f.filename AS report_filename, f.sha256 AS report_sha256,"
              " s.statement AS sig_statement, s.user_email AS sig_email, s.record_hash AS sig_hash"
              " FROM qual_test_records r LEFT JOIN vendors v ON v.id = r.vendor_id LEFT JOIN files f ON f.id = r.report_file_id"
              " LEFT JOIN signatures s ON s.id = r.signature_id")


def test_state(blocks: list[dict]) -> dict:
    """What a test's blocks say: its verdict, and whether it can be signed."""
    sts = [b["status"] for b in blocks]
    incomplete = [s for s in sts if s in ("missing", "too_few_locations", "evidence_missing")]
    empty = all(s == "skipped" for s in sts)
    return {"verdict": "fail" if "fail" in sts else None if incomplete or empty else "pass",
            "complete": not incomplete and not empty, "empty": empty, "incomplete": sorted(set(incomplete))}


def test_records(call: Call, task: dict, tests: list[dict], blocks: list[dict]) -> list[dict]:
    """One record per test that applies to this system; a test nobody has touched yet shows the task's defaults."""
    rows = {str(r["test_id"]): r for r in call.tx.q(RECORD_SQL + " WHERE r.task_id = %s", task["id"])}
    vendor = call.tx.one("SELECT name, code FROM vendors WHERE id = %s", task["vendor_id"]) if task.get("vendor_id") else None
    out = []
    for t in tests:
        bl = [b for b in blocks if b["test_id"] == str(t["id"])]
        if not bl:
            continue
        r = rows.get(str(t["id"]))
        rec = dict(r) if r else {
            "id": None, "task_id": task["id"], "test_id": t["id"], "performed_date": None, "performer": task.get("performer") or "internal",
            "vendor_id": task.get("vendor_id") if task.get("performer") == "external" else None,
            "vendor_name": vendor["name"] if vendor and task.get("performer") == "external" else None,
            "performed_by_name": None, "report_no": None, "report_file_id": None, "report_filename": None, "remarks": None,
            "status": "open", "verdict": None, "signature_id": None, "signed_at": None, "signed_by_name": None, "source": "normal"}
        rec.update({"test_code": t["code"], "test_name": t["name"], "required": t["required"], "state": test_state(bl)})
        out.append(rec)
    return out


def _record_task(call: Call, check_edit: bool = True) -> tuple[dict, dict]:
    from .work import _require_editable, _task
    t = _task(call, call.path["task_id"])
    if t["kind"] != "qualification":
        raise bad("kind", "This is not a qualification task.")
    if check_edit:
        _require_editable(call, t)
    tst = call.tx.one("SELECT * FROM qual_tests WHERE id = %s::uuid AND template_id = %s", call.path.get("test_id"), t["template_id"]) \
        if call.path.get("test_id") else None
    if call.path.get("test_id") and not tst:
        raise not_found("Test")
    return t, tst


class RecordIn(BaseModel):
    performed_date: dt.date | None = None
    performer: Literal["internal", "external"] = "internal"
    vendor_id: str | None = None
    performed_by_name: str | None = Field(default=None, max_length=160)
    report_no: str | None = Field(default=None, max_length=120)
    report_file_id: str | None = None
    remarks: str | None = Field(default=None, max_length=2000)


def _check_record(call: Call, b: dict) -> None:
    from .work import today
    if b.get("performed_date") and b["performed_date"] > today(call):
        raise bad("performed_date", "The date cannot be in the future.")
    if b.get("vendor_id") and not call.tx.val("SELECT 1 FROM vendors WHERE id = %s::uuid", b["vendor_id"]):
        raise bad("vendor_id", "Choose the contractor from the vendor list.")
    if b.get("report_file_id") and not call.tx.val("SELECT 1 FROM files WHERE id = %s::uuid", b["report_file_id"]):
        raise bad("report_file_id", "Upload the report again.")


def _upsert_record(call: Call, t: dict, test_id: str, fields: dict) -> None:
    cur = call.tx.one("SELECT * FROM qual_test_records WHERE task_id = %s AND test_id = %s::uuid", t["id"], test_id)
    if cur and cur["status"] == "signed":
        raise ApiError(409, "signed", "This test is signed. Reopen it to change its record.")
    if fields.get("performer") == "internal":
        fields["vendor_id"] = None
    if cur:
        sets = ", ".join(f"{k} = %s" for k in fields)
        call.tx.x(f"UPDATE qual_test_records SET {sets} WHERE id = %s", *fields.values(), cur["id"])
    else:
        base = {"performer": t["performer"], "vendor_id": t["vendor_id"] if t["performer"] == "external" else None}
        base.update(fields)
        if base.get("performer") == "internal":
            base["vendor_id"] = None
        cols = ", ".join(base)
        call.tx.x(f"INSERT INTO qual_test_records (tenant_id, task_id, test_id, {cols}) VALUES (%s, %s, %s::uuid, "
                  + ", ".join(["%s"] * len(base)) + ")", call.tenant_id, t["id"], test_id, *base.values())
    if t["status"] == "open":
        call.tx.x("UPDATE tasks SET status = 'in_progress' WHERE id = %s AND status = 'open'", t["id"])


@endpoint(auth="tenant_user", body=RecordIn)
def put_test_record(call: Call):
    """Save one test's record: date, in-house or contractor, who, the report and remarks."""
    from .work import task_detail
    t, tst = _record_task(call)
    b = call.body.model_dump()
    _check_record(call, b)
    b = {k: (clean(v) if isinstance(v, str) else v) for k, v in b.items()}
    _upsert_record(call, t, str(tst["id"]), b)
    return task_detail(call, str(t["id"]))


class ApplyIn(BaseModel):
    test_ids: list[str] = Field(min_length=1, max_length=100)
    fields: list[Literal["performed_date", "performer", "performed_by_name", "report_no", "report_file_id"]] = Field(min_length=1)
    values: RecordIn


@endpoint(auth="tenant_user", body=ApplyIn)
def apply_test_records(call: Call):
    """Give several tests the same date, contractor, report: one contractor visit is still one entry."""
    from .work import task_detail
    t, _ = _record_task(call)
    b: ApplyIn = call.body
    vals = b.values.model_dump()
    _check_record(call, vals)
    fields = {}
    for f in b.fields:
        fields[f] = clean(vals[f]) if isinstance(vals[f], str) else vals[f]
        if f == "performer":
            fields["vendor_id"] = vals["vendor_id"]
    if fields.get("performer") == "external" and not fields.get("vendor_id"):
        raise bad("vendor_id", "Choose the contractor.")
    ids = {str(x["id"]) for x in protocol_tests(call, str(t["template_id"]))}
    signed = {str(r["test_id"]) for r in call.tx.q("SELECT test_id FROM qual_test_records WHERE task_id = %s AND status = 'signed'", t["id"])}
    for tid in b.test_ids:
        if tid not in ids:
            raise bad("test_ids", "One of the tests is not in this protocol.")
        if tid in signed:
            continue
        _upsert_record(call, t, tid, dict(fields))
    return task_detail(call, str(t["id"]))


def _test_results(call: Call, task_id, test_id) -> list[dict]:
    return [{"subject": str(r["asset_id"] or r["room_id"]), "seq": r["seq"], "location": r["location"], "vals": r["vals"],
             "outcome": r["outcome"], "file_id": str(r["file_id"]) if r["file_id"] else None}
            for r in call.tx.q("SELECT * FROM qual_results WHERE task_id = %s AND test_id = %s ORDER BY coalesce(asset_id, room_id), seq",
                               task_id, test_id)]


class SignTestIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=200)
    reason: str | None = Field(default=None, max_length=500)


@endpoint(auth="tenant_user", body=SignTestIn)
def sign_test(call: Call):
    """Sign one test: its record and results are frozen; a failed test opens the impact assessment (and, by the company
    rule, the deviation) at once."""
    from .. import esign
    from .work import open_impact, open_oot_deviation, settings_of, task_detail
    t, tst = _record_task(call)
    g = grid(call, t)
    rec = next((r for r in g["records"] if str(r["test_id"]) == str(tst["id"])), None)
    if not rec:
        raise bad("test_id", "This test does not apply to this system.")
    if rec["status"] == "signed":
        raise ApiError(409, "signed", "This test is already signed.")
    problems = []
    st = rec["state"]
    if st["empty"]:
        problems.append("qual_test_empty")
    problems += [f"qual_{k}" for k in st["incomplete"]]
    if not rec["id"] or not rec["performed_date"]:
        problems.append("performed_date")
    if rec["performer"] == "external" and not rec["vendor_id"]:
        problems.append("vendor")
    if rec["performer"] == "external" and t["certificate_required"] and not rec["report_file_id"]:
        problems.append("qual_report_file")
    if problems:
        raise ApiError(422, "incomplete", "This test is not ready to sign.", extra={"problems": problems})
    label = f"{t['number']} {tst['code']}"
    b: SignTestIn = call.body
    signer = esign.verify_signer(call, b.email, b.password, entity="qual_test_records", record_id=str(rec["id"]), label=label,
                                 meaning="qualification_test_signed")
    name = rec["performed_by_name"] or (call.user["full_name"] if rec["performer"] == "internal" else None)
    rhash = esign.record_hash({
        "task": t["number"], "test": {k: tst[k] for k in ("id", "code", "name")},
        "record": {"performed_date": rec["performed_date"], "performer": rec["performer"], "vendor_id": rec["vendor_id"],
                   "performed_by_name": name, "report_no": rec["report_no"], "report_file_id": rec["report_file_id"],
                   "remarks": rec["remarks"]},
        "results": _test_results(call, t["id"], tst["id"]), "verdict": st["verdict"]})
    sig = esign.record(call, signer=signer, entity="qual_test_records", record_id=str(rec["id"]), label=label,
                       meaning="qualification_test_signed", rhash=rhash, reason=b.reason)
    if name != rec["performed_by_name"]:
        call.tx.x("UPDATE qual_test_records SET performed_by_name = %s WHERE id = %s", name, rec["id"])
    call.tx.x("UPDATE qual_test_records SET status = 'signed', verdict = %s, signature_id = %s, signed_at = now(), signed_by = %s,"
              " signed_by_name = %s WHERE id = %s", st["verdict"], sig["id"], call.user["id"], call.user["full_name"], rec["id"])
    impact = dev = None
    if st["verdict"] == "fail":
        a = call.tx.one("SELECT * FROM assets WHERE id = %s", t["asset_id"])
        if not call.tx.val("SELECT 1 FROM impact_assessments WHERE task_id = %s", t["id"]):
            tt = {**t, "performed_date": rec["performed_date"]}
            impact = open_impact(call, tt, a)
            if a["gmp_criticality"] in settings_of(call).get("deviation_on_oot", []) and not call.tx.val(
                    "SELECT 1 FROM deviations WHERE task_id = %s AND kind = 'oot'", t["id"]):
                dev = open_oot_deviation(call, tt, a, "fail", impact, detail=f"test {tst['code']} – {tst['name']} failed")
    out = task_detail(call, str(t["id"]))
    out["impact_created"], out["deviation_created"] = impact, dev
    return out


class ReopenIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


@endpoint(auth="tenant_user", body=ReopenIn)
def reopen_test(call: Call):
    """Reopen a signed test to correct it. Its signature stays in the signature log; the test must be signed again."""
    from .work import task_detail
    t, tst = _record_task(call)
    rec = call.tx.one("SELECT * FROM qual_test_records WHERE task_id = %s AND test_id = %s", t["id"], tst["id"])
    if not rec or rec["status"] != "signed":
        raise ApiError(409, "not_signed", "This test is not signed.")
    call.tx.reason(call.body.reason.strip())
    call.tx.x("UPDATE qual_test_records SET status = 'open', verdict = NULL, signature_id = NULL, signed_at = NULL, signed_by = NULL,"
              " signed_by_name = NULL WHERE id = %s", rec["id"])
    return task_detail(call, str(t["id"]))


# ================================================================== AI review of smoke study videos
class VideoReviewIn(BaseModel):
    file_id: str
    test_id: str
    subject: str
    study_type: Literal["laf_horizontal", "laf_vertical", "room_turbulent", "room_unidirectional"] | None = None


@endpoint(auth="tenant_user", body=VideoReviewIn)
def video_review(call: Call):
    """AI: review a smoke study video against the checklist for the study type; kept as advice with the test."""
    from .. import smoke
    from ..ai_tasks import run_video_review
    from .files import read_bytes, save_upload
    from .work import _task
    t = _task(call, call.path["task_id"])
    if t["kind"] != "qualification":
        raise bad("kind", "This is not a qualification task.")
    b: VideoReviewIn = call.body
    g = grid(call, t)
    tst = next((x for x in g["tests"] if str(x["id"]) == b.test_id), None)
    sub = next((x for x in g["subjects"] if x["key"] == b.subject), None)
    blk = next((x for x in g["blocks"] if x["test_id"] == b.test_id and x["subject"] == b.subject), None)
    if not tst or not sub or not blk:
        raise bad("test_id", "This test does not apply to that room or unit.")
    f, data = read_bytes(call, b.file_id)
    if not f["mime"].startswith("video/"):
        raise bad("file_id", "Choose the video of the smoke study.")
    if len(data) > 300 * 1024 * 1024:
        raise bad("file_id", "The video is too large to review (300 MB at most).")
    study = b.study_type or smoke.default_study(tst["code"], sub)
    outcomes = {r.get("outcome") for r in blk["rows"] if r.get("file_id") and str(r["file_id"]) == b.file_id} or \
        {r.get("outcome") for r in blk["rows"]}
    recorded = "fail" if "fail" in outcomes else "pass" if "pass" in outcomes else None
    asset = call.tx.one("SELECT code, manufacturer, model, serial_no FROM assets WHERE id = %s::uuid", sub["asset_id"]) \
        if sub.get("asset_id") else None
    out = run_video_review(call, study=study, data=data, test=tst, subject=sub, recorded=recorded or "")
    rv = out["review"]
    checks = smoke.own_checks(rv["text_read"], sub, asset)
    # a still of each part of the timeline (at most 16), so the reviewer sees what the AI saw
    stills = {}
    for seg in rv["segments"][:16]:
        t0 = min(out["frames"], key=lambda fr: abs(fr[0] - seg["from"]))
        if t0[0] not in stills:
            stills[t0[0]] = str(save_upload(call, t0[1], f"{f['filename']}@{smoke.fmt_t(t0[0])}.jpg", "photo")["id"])
        seg["frame_file_id"], seg["frame_t"] = stills[t0[0]], t0[0]
    if checks["identity"]["status"] == "mismatch" or checks["identity"].get("manufacturer_differs") or any(x["ok"] is False for x in checks["gauges"]):
        if rv["overall"] == "consistent":
            rv["overall"] = "questions"
    disagreement = recorded == "pass" and rv["overall"] != "consistent" or recorded == "fail" and rv["overall"] == "consistent"
    rid = call.tx.val(
        "INSERT INTO video_reviews (tenant_id, task_id, test_id, subject_key, subject_code, file_id, study_type, duration_s, frames_used,"
        " model, overall, recorded_outcome, disagreement, summary, segments, checklist, technique, checks, text_read, created_by,"
        " created_by_name) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb,"
        " %s::jsonb, %s, %s) RETURNING id",
        call.tenant_id, t["id"], b.test_id, sub["key"], sub["code"], b.file_id, study, rv["duration_s"], rv["frames_used"], rv["model"],
        rv["overall"], recorded, disagreement, rv["summary"], smoke.dumps(rv["segments"]), smoke.dumps(rv["checklist"]),
        smoke.dumps(rv["technique"]), smoke.dumps(checks), smoke.dumps(rv["text_read"]), call.user["id"], call.user["full_name"])
    call.tx.event("AI_SUGGESTED", "video_reviews", str(rid), f"{t['number']} {tst['code']} {sub['code']}",
                  {"overall": rv["overall"], "disagreement": disagreement, "frames": rv["frames_used"]})
    return get_review(call, str(rid))


def get_review(call: Call, rid: str) -> dict:
    r = call.tx.one("SELECT v.*, f.filename, t.number AS task_number, q.code AS test_code, q.name AS test_name FROM video_reviews v"
                    " JOIN files f ON f.id = v.file_id JOIN tasks t ON t.id = v.task_id JOIN qual_tests q ON q.id = v.test_id"
                    " WHERE v.id = %s::uuid", rid)
    if not r:
        raise not_found("Video review")
    from .. import smoke
    r["guidance"] = smoke.GUIDANCE
    return r


@endpoint(auth="tenant_user")
def video_review_get(call: Call):
    from .work import _task
    r = get_review(call, call.path["review_id"])
    _task(call, str(r["task_id"]))          # site access
    return r
