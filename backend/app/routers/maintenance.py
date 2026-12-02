"""Breakdown (corrective) work orders and the spare parts store.

Work order: anyone at the site reports a breakdown -> a technician starts it (and, when the machine is down, takes the
asset out of service under signature) -> records the cause, the action, the parts and the hours -> signs it complete
(parts are issued from the store at that moment) -> a second person (engineering manager or QA) verifies it and returns
the asset to service under signature. When the repair needs recalibration or requalification, the asset returns to
service only after that result. A breakdown with GMP impact opens a deviation.

Store: a catalogue of spare parts with reorder levels; every receipt, issue and stock count is a line in an append-only
ledger, and the quantity on hand (kept by the database from the ledger) can never go below zero.
"""
from __future__ import annotations

import datetime as dt
import decimal
from typing import Literal

from pydantic import BaseModel, Field

from .. import esign, notify
from ..api import ApiError, Call, endpoint, not_found
from ..common import bad, clean
from ..perms import EDITORS, is_admin, require_site, site_roles, visible_site_ids

REPAIRERS = {"maintenance_technician", "engineering_supervisor", "engineering_manager"}
VERIFIERS = {"engineering_manager", "qa_approver"}
STORE = EDITORS | {"maintenance_technician"}          # receive stock, issue parts
STORE_ADMIN = EDITORS                                 # catalogue, stock counts
OPEN = ("reported", "in_progress", "completed")
CATEGORIES = ("mechanical", "electrical", "pneumatic", "hydraulic", "instrument", "software", "utility", "operation", "wear", "other")


def _today(call: Call) -> dt.date:
    from .work import today
    return today(call)


def _roles(call: Call, site_id) -> set[str]:
    return {"*"} if is_admin(call) else site_roles(call, str(site_id))


def _has(call: Call, site_id, roles: set[str]) -> bool:
    r = _roles(call, site_id)
    return "*" in r or bool(r & roles)


# ================================================================== the store
def _part(call: Call, pid: str) -> dict:
    p = call.tx.one("SELECT * FROM spare_parts WHERE id = %s::uuid", pid)
    if not p:
        raise not_found("Spare part")
    require_site(call, str(p["site_id"]))
    return p


def stock_state(p: dict) -> str:
    if p["on_hand"] <= 0:
        return "out"
    if p["min_qty"] and p["on_hand"] <= p["min_qty"]:
        return "low"
    return "ok"


def move(call: Call, part_id, kind: str, qty, *, ref_type=None, ref_id=None, ref_label=None, doc_no=None, reason=None,
         source="normal") -> dict:
    """One line in the ledger; the database applies it to the quantity on hand."""
    before = call.tx.one("SELECT * FROM spare_parts WHERE id = %s", part_id)
    m = call.tx.one(
        "INSERT INTO stock_movements (tenant_id, part_id, kind, qty, balance_after, ref_type, ref_id, ref_label, doc_no, reason,"
        " user_id, user_name, source) VALUES (%s, %s, %s, %s, 0, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
        call.tenant_id, part_id, kind, qty, ref_type, ref_id, ref_label, doc_no, reason,
        call.user["id"] if call.user else None, call.user["full_name"] if call.user else "system", source)
    after = m["balance_after"]
    if before["min_qty"] and before["on_hand"] > before["min_qty"] >= after and source == "normal":
        to = notify.with_delegates(call.tx, notify.role_holders(call.tx, before["site_id"], {"engineering_supervisor", "engineering_manager"}),
                                   _today(call))
        notify.notify(call.tx, call.tenant_id, to, "stock", f"Stock low: {before['code']} {before['name_en']}",
                      f"{_fmt(after)} {before['unit']} left after {ref_label or kind}; reorder level {_fmt(before['min_qty'])}."
                      + (" Critical spare." if before["critical"] else ""), f"/maintenance/parts/{before['id']}",
                      level=2 if before["critical"] or after <= 0 else 1)
    return m


def _fmt(v) -> str:
    d = decimal.Decimal(str(v)).normalize()
    return format(d, "f")


def issued(call: Call, ref_type: str, ref_id) -> dict[str, decimal.Decimal]:
    """What the store has already issued to this work order or task, net of returns."""
    return {str(r["part_id"]): -r["q"] for r in call.tx.q(
        "SELECT part_id, sum(qty) AS q FROM stock_movements WHERE ref_type = %s AND ref_id = %s GROUP BY part_id", ref_type, ref_id)}


def wanted(rows: list[dict]) -> dict[str, decimal.Decimal]:
    out: dict[str, decimal.Decimal] = {}
    for r in rows:
        if r.get("spare_part_id"):
            k = str(r["spare_part_id"])
            out[k] = out.get(k, decimal.Decimal(0)) + decimal.Decimal(str(r["qty"]))
    return out


def shortages(call: Call, rows: list[dict], ref_type: str, ref_id) -> list[str]:
    """Parts the store cannot supply for these rows (beyond what it already issued): 'stock:<code>:<on hand>'."""
    want, done = wanted(rows), issued(call, ref_type, ref_id)
    out = []
    for pid, q in want.items():
        delta = q - done.get(pid, 0)
        if delta > 0:
            p = call.tx.one("SELECT code, on_hand FROM spare_parts WHERE id = %s", pid)
            if p and p["on_hand"] < delta:
                out.append(f"stock:{p['code']}:{_fmt(p['on_hand'])}")
    return out


def settle(call: Call, rows: list[dict], ref_type: str, ref_id, label: str) -> None:
    """Issue (or return) the difference between the parts recorded and what the store already issued."""
    want, done = wanted(rows), issued(call, ref_type, ref_id)
    for pid in sorted(set(want) | set(done)):
        delta = want.get(pid, 0) - done.get(pid, 0)
        if delta > 0:
            move(call, pid, "issue", -delta, ref_type=ref_type, ref_id=ref_id, ref_label=label)
        elif delta < 0:
            move(call, pid, "return", -delta, ref_type=ref_type, ref_id=ref_id, ref_label=label, reason="Not used")


def forecast(call: Call, site_ids: list[str] | None, days: int = 90) -> dict[str, dict]:
    """Parts the planned PM work of the next `days` days needs, from the checklists' spare parts, matched to the
    catalogue by part number (else by name)."""
    t0 = _today(call)
    where, params = ["t.kind = 'pm'", "t.status NOT IN ('completed', 'cancelled')", "t.due_date <= %s"], [t0 + dt.timedelta(days=days)]
    if site_ids is not None:
        where.append("t.site_id = ANY(%s::uuid[])")
        params.append(site_ids)
    tasks = call.tx.q("SELECT t.id, t.number, t.due_date, t.site_id, a.code AS asset_code, tp.spare_parts FROM tasks t"
                      " JOIN templates tp ON tp.id = t.template_id JOIN assets a ON a.id = t.asset_id WHERE " + " AND ".join(where)
                      + " AND jsonb_array_length(tp.spare_parts) > 0 ORDER BY t.due_date", *params)
    if not tasks:
        return {}
    parts = call.tx.q("SELECT id, site_id, lower(coalesce(part_no, '')) AS pn, lower(name_en) AS nm FROM spare_parts WHERE active")
    by_pn = {(str(p["site_id"]), p["pn"]): str(p["id"]) for p in parts if p["pn"]}
    by_nm = {(str(p["site_id"]), p["nm"]): str(p["id"]) for p in parts}
    out: dict[str, dict] = {}
    for t in tasks:
        for sp in t["spare_parts"] or []:
            s = str(t["site_id"])
            pid = by_pn.get((s, (sp.get("part_no") or "").strip().lower())) or by_nm.get((s, (sp.get("name") or "").strip().lower()))
            if not pid:
                continue
            q = decimal.Decimal(str(sp.get("qty") or 1))
            f = out.setdefault(pid, {"qty": decimal.Decimal(0), "tasks": []})
            f["qty"] += q
            f["tasks"].append({"id": str(t["id"]), "number": t["number"], "due_date": t["due_date"], "asset_code": t["asset_code"], "qty": q})
    return out


PART_COLS = ("code", "name_en", "name_ar", "part_no", "manufacturer", "unit", "store_location", "min_qty", "reorder_qty",
             "unit_cost", "critical", "notes", "active")


class PartIn(BaseModel):
    site_id: str | None = None
    code: str | None = Field(default=None, min_length=1, max_length=40)
    name_en: str | None = Field(default=None, min_length=1, max_length=200)
    name_ar: str | None = Field(default=None, max_length=200)
    part_no: str | None = Field(default=None, max_length=80)
    manufacturer: str | None = Field(default=None, max_length=120)
    unit: str | None = Field(default=None, min_length=1, max_length=20)
    store_location: str | None = Field(default=None, max_length=80)
    min_qty: decimal.Decimal | None = Field(default=None, ge=0, le=1_000_000)
    reorder_qty: decimal.Decimal | None = Field(default=None, gt=0, le=1_000_000)
    unit_cost: decimal.Decimal | None = Field(default=None, ge=0, le=100_000_000)
    critical: bool | None = None
    notes: str | None = Field(default=None, max_length=1000)
    active: bool | None = None
    asset_ids: list[str] | None = Field(default=None, max_length=200)
    opening_qty: decimal.Decimal | None = Field(default=None, ge=0, le=1_000_000, description="create only: stock on hand now")


@endpoint(auth="tenant_user")
def list_parts(call: Call):
    q = (call.query.get("q") or "").strip().lower()
    state = call.query.get("state")
    sites = visible_site_ids(call)
    if call.query.get("site_id"):
        require_site(call, call.query["site_id"])
        sites = [call.query["site_id"]]
    where, params = ["p.active OR %s"], [state == "all"]
    if sites is not None:
        where.append("p.site_id = ANY(%s::uuid[])")
        params.append(sites)
    if q:
        where.append("(lower(p.code) LIKE %s OR lower(p.name_en) LIKE %s OR lower(coalesce(p.part_no, '')) LIKE %s)")
        params += [f"%{q}%"] * 3
    rows = call.tx.q("SELECT p.*, s.code AS site_code, (SELECT max(created_at) FROM stock_movements m WHERE m.part_id = p.id) AS last_move"
                     " FROM spare_parts p JOIN sites s ON s.id = p.site_id WHERE " + " AND ".join(f"({w})" for w in where)
                     + " ORDER BY p.code", *params)
    fc = forecast(call, sites)
    asset = call.query.get("asset_id")
    items = []
    for r in rows:
        f = fc.get(str(r["id"]))
        need = f["qty"] if f else decimal.Decimal(0)
        r["state"] = stock_state(r)
        r["needed_90d"] = need
        r["shortfall_90d"] = max(decimal.Decimal(0), need - r["on_hand"])
        r["fits"] = bool(asset and asset in {str(x) for x in r["asset_ids"]})
        items.append(r)
    counts = {"total": len(items), "out": sum(1 for r in items if r["state"] == "out"), "low": sum(1 for r in items if r["state"] == "low"),
              "short": sum(1 for r in items if r["shortfall_90d"] > 0), "critical_low": sum(1 for r in items if r["critical"] and r["state"] != "ok")}
    if state in ("out", "low"):
        items = [r for r in items if r["state"] == state or (state == "low" and r["state"] == "out")]
    elif state == "short":
        items = [r for r in items if r["shortfall_90d"] > 0]
    elif state == "critical":
        items = [r for r in items if r["critical"]]
    if asset:
        items.sort(key=lambda r: (not r["fits"], r["code"]))
    can_admin = any(_has(call, s, STORE_ADMIN) for s in (sites or [str(x["id"]) for x in call.tx.q("SELECT id FROM sites")]))
    return {"items": items, "counts": counts, "can_admin": can_admin}


def part_detail(call: Call, pid: str) -> dict:
    p = _part(call, pid)
    p["state"] = stock_state(p)
    p["site_code"] = call.tx.val("SELECT code FROM sites WHERE id = %s", p["site_id"])
    p["movements"] = call.tx.q("SELECT * FROM stock_movements WHERE part_id = %s ORDER BY id DESC LIMIT 300", p["id"])
    p["assets"] = call.tx.q("SELECT id, code, name_en, name_ar, status FROM assets WHERE id = ANY(%s::uuid[]) ORDER BY code",
                            [str(x) for x in p["asset_ids"]])
    f = forecast(call, [str(p["site_id"])]).get(str(p["id"]))
    p["forecast"] = {"qty": f["qty"], "tasks": f["tasks"]} if f else {"qty": 0, "tasks": []}
    p["shortfall_90d"] = max(decimal.Decimal(0), decimal.Decimal(str(p["forecast"]["qty"])) - p["on_hand"])
    p["can_admin"] = _has(call, p["site_id"], STORE_ADMIN)
    p["can_receive"] = _has(call, p["site_id"], STORE)
    return p


@endpoint(auth="tenant_user")
def get_part(call: Call):
    return part_detail(call, call.path["part_id"])


def _asset_ids(call: Call, ids: list[str], site_id) -> list[str]:
    ids = list(dict.fromkeys(ids))
    if ids and call.tx.val("SELECT count(*) FROM assets WHERE id = ANY(%s::uuid[]) AND site_id = %s", ids, site_id) != len(ids):
        raise bad("asset_ids", "Choose equipment of the same site.")
    return ids


@endpoint(auth="tenant_user", body=PartIn)
def create_part(call: Call):
    b: PartIn = call.body
    if not b.site_id or not b.code or not b.name_en:
        raise bad("code", "The site, code and name are required.")
    require_site(call, b.site_id)
    if not _has(call, b.site_id, STORE_ADMIN):
        raise ApiError(403, "forbidden", "Engineering access is required to add spare parts.")
    code = b.code.strip().upper()
    if call.tx.val("SELECT 1 FROM spare_parts WHERE code = %s", code):
        raise ApiError(409, "duplicate", f"A spare part {code} already exists.")
    vals = {k: (clean(v) if isinstance(v, str) else v) for k, v in b.model_dump().items() if k in PART_COLS and v is not None}
    vals["code"] = code
    vals.setdefault("unit", "pcs")
    cols = ", ".join(vals)
    pid = call.tx.val(f"INSERT INTO spare_parts (tenant_id, site_id, asset_ids, {cols}) VALUES (%s, %s, %s::uuid[], "
                      + ", ".join(["%s"] * len(vals)) + ") RETURNING id", call.tenant_id, b.site_id,
                      _asset_ids(call, b.asset_ids or [], b.site_id), *vals.values())
    if b.opening_qty:
        move(call, pid, "adjust", b.opening_qty, reason="Opening stock")
    return part_detail(call, str(pid))


@endpoint(auth="tenant_user", body=PartIn)
def update_part(call: Call):
    p = _part(call, call.path["part_id"])
    if not _has(call, p["site_id"], STORE_ADMIN):
        raise ApiError(403, "forbidden", "Engineering access is required to change spare parts.")
    data = call.body.model_dump(exclude_unset=True)
    sets, params = [], []
    for k, v in data.items():
        if k in PART_COLS and k != "code":
            sets.append(f"{k} = %s")
            params.append(clean(v) if isinstance(v, str) else v)
    if "asset_ids" in data:
        sets.append("asset_ids = %s::uuid[]")
        params.append(_asset_ids(call, data["asset_ids"] or [], p["site_id"]))
    if sets:
        call.tx.x(f"UPDATE spare_parts SET {', '.join(sets)} WHERE id = %s", *params, p["id"])
    return part_detail(call, str(p["id"]))


class ReceiveIn(BaseModel):
    qty: decimal.Decimal = Field(gt=0, le=1_000_000)
    doc_no: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=300)


@endpoint(auth="tenant_user", body=ReceiveIn)
def receive(call: Call):
    p = _part(call, call.path["part_id"])
    if not _has(call, p["site_id"], STORE):
        raise ApiError(403, "forbidden", "Store access is required to receive stock.")
    b: ReceiveIn = call.body
    move(call, p["id"], "receipt", b.qty, doc_no=clean(b.doc_no), reason=clean(b.notes))
    return part_detail(call, str(p["id"]))


class CountIn(BaseModel):
    counted: decimal.Decimal = Field(ge=0, le=1_000_000)
    reason: str = Field(min_length=3, max_length=300)


@endpoint(auth="tenant_user", body=CountIn)
def count(call: Call):
    """A stock count: the difference to the books is booked as an adjustment with the reason."""
    p = _part(call, call.path["part_id"])
    if not _has(call, p["site_id"], STORE_ADMIN):
        raise ApiError(403, "forbidden", "Engineering access is required to correct stock.")
    b: CountIn = call.body
    diff = b.counted - p["on_hand"]
    if diff == 0:
        raise bad("counted", "The count matches the books; nothing to correct.")
    move(call, p["id"], "adjust", diff, reason=b.reason.strip())
    return part_detail(call, str(p["id"]))


# ================================================================== work orders
WO_SQL = ("SELECT w.*, a.code AS asset_code, a.name_en AS asset_name_en, a.name_ar AS asset_name_ar, a.status AS asset_status,"
          " a.gmp_criticality, s.code AS site_code, l.code AS location_code, v.name AS vendor_name, u.full_name AS assigned_name"
          " FROM work_orders w JOIN assets a ON a.id = w.asset_id JOIN sites s ON s.id = w.site_id LEFT JOIN locations l ON l.id = a.location_id"
          " LEFT JOIN vendors v ON v.id = w.vendor_id LEFT JOIN users u ON u.id = w.assigned_user_id")


def _hours(a, b) -> float | None:
    return round((b - a).total_seconds() / 3600, 2) if a and b else None


def downtime(w: dict) -> float | None:
    """Hours the machine could not be used: from the report until it was returned to service (or, while it is not yet,
    until now)."""
    if not w["machine_down"]:
        return None
    end = w["verified_at"] if w["status"] == "closed" else None
    if w["status"] == "cancelled":
        return None
    return _hours(w["reported_at"], end or dt.datetime.now(dt.timezone.utc))


def _wo(call: Call, wid: str) -> dict:
    w = call.tx.one(WO_SQL + " WHERE w.id = %s::uuid", wid)
    if not w:
        raise not_found("Work order")
    require_site(call, str(w["site_id"]))
    return w


def wo_detail(call: Call, wid: str) -> dict:
    w = _wo(call, wid)
    w["parts"] = call.tx.q("SELECT wp.*, p.code AS part_code, p.on_hand, p.unit AS stock_unit FROM work_order_parts wp"
                           " LEFT JOIN spare_parts p ON p.id = wp.spare_part_id WHERE wp.work_order_id = %s ORDER BY wp.created_at", w["id"])
    w["issued"] = {k: v for k, v in issued(call, "work_order", w["id"]).items() if v}
    w["signatures"] = esign.list_for(call, "work_orders", str(w["id"]))
    w["downtime_h"] = downtime(w)
    w["repair_h"] = _hours(w["started_at"], w["finished_at"])
    w["deviation"] = call.tx.one("SELECT id, number, status FROM deviations WHERE id = %s", w["deviation_id"]) if w["deviation_id"] else None
    w["history"] = call.tx.q("SELECT id, number, status, reported_at, failure_category, symptom FROM work_orders WHERE asset_id = %s"
                             " AND id <> %s ORDER BY reported_at DESC LIMIT 8", w["asset_id"], w["id"])
    roles = _roles(call, w["site_id"])
    me = str(call.user["id"])
    rep = "*" in roles or bool(roles & REPAIRERS)
    w["can_start"] = rep and w["status"] == "reported"
    w["can_edit"] = rep and w["status"] == "in_progress"
    w["can_complete"] = w["can_edit"]
    w["can_verify"] = ("*" in roles or bool(roles & VERIFIERS)) and w["status"] == "completed"
    w["can_send_back"] = w["can_verify"]
    w["can_cancel"] = w["status"] in ("reported", "in_progress") and (rep or (w["status"] == "reported" and str(w["reported_by"]) == me))
    w["can_sign_out"] = bool(roles & (EDITORS | {"qa_approver", "maintenance_technician"})) or "*" in roles
    w["gate"] = _gate(call, w)
    w["technicians"] = call.tx.q(
        "SELECT DISTINCT u.id, u.full_name FROM users u JOIN user_site_roles r ON r.user_id = u.id WHERE r.site_id = %s"
        " AND r.role = ANY(%s) AND u.status = 'active' ORDER BY u.full_name", w["site_id"], sorted(REPAIRERS)) if rep else []
    return w


def _gate(call: Call, w: dict) -> list[str]:
    """What must happen before the asset may return to service."""
    out = []
    since = (w["finished_at"] or w["reported_at"]).date()
    for need, kind, key in ((w["recal_needed"], "calibration", "recalibration"), (w["requal_needed"], "qualification", "requalification")):
        if need and not call.tx.val("SELECT 1 FROM tasks WHERE asset_id = %s AND kind = %s AND status = 'completed'"
                                    " AND verdict IN ('pass', 'adjusted') AND performed_date >= %s", w["asset_id"], kind, since):
            out.append(key)
    return out


@endpoint(auth="tenant_user")
def list_work_orders(call: Call):
    sites = visible_site_ids(call)
    if call.query.get("site_id"):
        require_site(call, call.query["site_id"])
        sites = [call.query["site_id"]]
    where, params = [], []
    if sites is not None:
        where.append("w.site_id = ANY(%s::uuid[])")
        params.append(sites)
    if call.query.get("asset_id"):
        where.append("w.asset_id = %s::uuid")
        params.append(call.query["asset_id"])
    q = (call.query.get("q") or "").strip().lower()
    if q:
        where.append("(lower(w.number) LIKE %s OR lower(a.code) LIKE %s OR lower(w.symptom) LIKE %s)")
        params += [f"%{q}%"] * 3
    rows = call.tx.q(WO_SQL + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY w.reported_at DESC LIMIT 500", *params)
    t0 = dt.datetime.now(dt.timezone.utc)
    year = [r for r in rows if r["reported_at"] >= t0 - dt.timedelta(days=365) and r["status"] != "cancelled"]
    repairs = [h for h in (_hours(r["started_at"], r["finished_at"]) for r in year) if h is not None]
    for r in rows:
        r["downtime_h"] = downtime(r)
    by_cat: dict[str, int] = {}
    for r in year:
        if r["failure_category"]:
            by_cat[r["failure_category"]] = by_cat.get(r["failure_category"], 0) + 1
    kpi = {"open": sum(1 for r in rows if r["status"] in ("reported", "in_progress")),
           "to_verify": sum(1 for r in rows if r["status"] == "completed"),
           "down_now": sum(1 for r in rows if r["status"] in OPEN and r["machine_down"]),
           "year": len(year), "downtime_h": round(sum(r["downtime_h"] or 0 for r in year), 1),
           "mttr_h": round(sum(repairs) / len(repairs), 1) if repairs else None, "by_category": by_cat}
    state = call.query.get("state")
    if state == "open":
        rows = [r for r in rows if r["status"] in ("reported", "in_progress")]
    elif state == "to_verify":
        rows = [r for r in rows if r["status"] == "completed"]
    elif state == "closed":
        rows = [r for r in rows if r["status"] in ("closed", "cancelled")]
    return {"items": rows, "kpi": kpi}


class ReportIn(BaseModel):
    asset_id: str
    symptom: str = Field(min_length=3, max_length=2000)
    priority: Literal["urgent", "high", "normal", "low"] = "normal"
    machine_down: bool = True
    batch_ref: str | None = Field(default=None, max_length=120)


@endpoint(auth="tenant_user", body=ReportIn)
def report(call: Call):
    """Anyone with access to the site reports a breakdown; engineering is told at once."""
    b: ReportIn = call.body
    a = call.tx.one("SELECT * FROM assets WHERE id = %s::uuid", b.asset_id)
    if not a:
        raise not_found("Asset")
    require_site(call, str(a["site_id"]))
    if a["status"] in ("retired", "disposed", "transferred", "draft"):
        raise bad("asset_id", "This asset is not in use.")
    number = notify._number(call.tx, call.tenant_id, "WO", 4)
    wid = call.tx.val(
        "INSERT INTO work_orders (tenant_id, site_id, asset_id, number, priority, symptom, machine_down, batch_ref, reported_by,"
        " reported_by_name) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
        call.tenant_id, a["site_id"], a["id"], number, b.priority, b.symptom.strip(), b.machine_down, clean(b.batch_ref),
        call.user["id"], call.user["full_name"])
    to = notify.with_delegates(call.tx, notify.role_holders(call.tx, a["site_id"], REPAIRERS), _today(call)) - {str(call.user["id"])}
    level = {"urgent": 3, "high": 2}.get(b.priority)
    notify.notify(call.tx, call.tenant_id, to, "breakdown",
                  f"Breakdown {number}: {a['code']} {a['name_en']}" + (" – machine down" if b.machine_down else ""),
                  f"{b.priority.title()} priority, reported by {call.user['full_name']}: {b.symptom.strip()[:300]}",
                  f"/maintenance/breakdowns/{wid}", level=level, email="breakdown" if b.priority in ("urgent", "high") else None)
    return wo_detail(call, str(wid))


@endpoint(auth="tenant_user")
def get_work_order(call: Call):
    return wo_detail(call, call.path["wo_id"])


class StartIn(BaseModel):
    assigned_user_id: str | None = None
    take_out_of_service: bool = False
    email: str | None = Field(default=None, max_length=254)
    password: str | None = Field(default=None, max_length=256)


@endpoint(auth="tenant_user", body=StartIn)
def start(call: Call):
    """The technician takes the job; a machine that is down can be taken out of service under signature."""
    from .assets import TRANSITIONS, apply_status, may_sign
    w = wo_detail(call, call.path["wo_id"])
    if not w["can_start"]:
        raise ApiError(403, "forbidden", "Only engineering can start a reported breakdown.")
    b: StartIn = call.body
    who = b.assigned_user_id or str(call.user["id"])
    if b.assigned_user_id and not any(str(t["id"]) == who for t in w["technicians"]):
        raise bad("assigned_user_id", "Choose a technician of this site.")
    took = False
    if b.take_out_of_service:
        a = call.tx.one("SELECT * FROM assets WHERE id = %s", w["asset_id"])
        if a["status"] not in ("out_of_service", "quarantined"):
            if "out_of_service" not in TRANSITIONS[a["status"]]:
                raise bad("take_out_of_service", "This asset cannot be taken out of service from its current status.")
            if not may_sign(call, str(a["site_id"]), a["status"], "out_of_service"):
                raise ApiError(403, "forbidden", "You may not take this asset out of service.")
            if not b.email or not b.password:
                raise bad("password", "Sign to take the asset out of service.")
            label = f"{a['code']} ({w['number']})"
            signer = esign.verify_signer(call, b.email, b.password, entity="assets", record_id=str(a["id"]), label=label, meaning="out_of_service")
            sig = esign.record(call, signer=signer, entity="assets", record_id=str(a["id"]), label=label, meaning="out_of_service",
                               rhash=esign.record_hash({"asset": a["code"], "work_order": w["number"], "symptom": w["symptom"]}),
                               reason=f"Breakdown {w['number']}")
            apply_status(call, a, "out_of_service", f"Breakdown {w['number']}", w["symptom"][:300], sig["id"])
            took = True
    call.tx.x("UPDATE work_orders SET status = 'in_progress', assigned_user_id = %s::uuid, started_at = now(), started_by_name = %s,"
              " took_out_of_service = %s WHERE id = %s", who, call.user["full_name"], took, w["id"])
    return wo_detail(call, str(w["id"]))


class WoPart(BaseModel):
    spare_part_id: str | None = None
    name: str = Field(min_length=1, max_length=200)
    part_no: str | None = Field(default=None, max_length=80)
    qty: decimal.Decimal = Field(default=decimal.Decimal(1), gt=0, le=100_000)
    unit: str | None = Field(default=None, max_length=20)
    notes: str | None = Field(default=None, max_length=300)


class RecordIn(BaseModel):
    assigned_user_id: str | None = None
    priority: Literal["urgent", "high", "normal", "low"] | None = None
    failure_category: Literal[CATEGORIES] | None = None  # type: ignore[valid-type]
    cause: str | None = Field(default=None, max_length=4000)
    action_taken: str | None = Field(default=None, max_length=4000)
    performer: Literal["internal", "external"] | None = None
    vendor_id: str | None = None
    labour_hours: decimal.Decimal | None = Field(default=None, ge=0, le=10000)
    finished_at: dt.datetime | None = None
    gmp_impact: bool | None = None
    gmp_impact_note: str | None = Field(default=None, max_length=2000)
    recal_needed: bool | None = None
    requal_needed: bool | None = None
    post_checks: str | None = Field(default=None, max_length=4000)
    parts: list[WoPart] | None = Field(default=None, max_length=100)


@endpoint(auth="tenant_user", body=RecordIn)
def record(call: Call):
    w = wo_detail(call, call.path["wo_id"])
    if not w["can_edit"]:
        raise ApiError(409, "not_editable", "Only an open work order in progress can be changed.")
    data = call.body.model_dump(exclude_unset=True)
    parts = data.pop("parts", None)
    if data.get("finished_at"):
        fin = data["finished_at"] if data["finished_at"].tzinfo else data["finished_at"].replace(tzinfo=dt.timezone.utc)
        if fin > dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5) or fin < w["reported_at"] - dt.timedelta(minutes=1):
            raise bad("finished_at", "The repair finished between the report and now.")
        data["finished_at"] = fin
    if data.get("vendor_id") and not call.tx.val("SELECT 1 FROM vendors WHERE id = %s::uuid", data["vendor_id"]):
        raise bad("vendor_id", "Choose the contractor from the vendor list.")
    if data.get("performer") == "internal":
        data["vendor_id"] = None
    if data.get("assigned_user_id") and not any(str(t["id"]) == data["assigned_user_id"] for t in w["technicians"]):
        raise bad("assigned_user_id", "Choose a technician of this site.")
    if data:
        call.tx.x("UPDATE work_orders SET " + ", ".join(f"{k} = %s" for k in data) + " WHERE id = %s",
                  *[clean(v) if isinstance(v, str) else v for v in data.values()], w["id"])
    if parts is not None:
        call.tx.x("DELETE FROM work_order_parts WHERE work_order_id = %s", w["id"])
        for p in parts:
            if p.get("spare_part_id"):
                sp = call.tx.one("SELECT site_id FROM spare_parts WHERE id = %s::uuid", p["spare_part_id"])
                if not sp or str(sp["site_id"]) != str(w["site_id"]):
                    raise bad("parts", "A spare part is not in this site's store.")
            call.tx.x("INSERT INTO work_order_parts (tenant_id, work_order_id, spare_part_id, name, part_no, qty, unit, notes)"
                      " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)", call.tenant_id, w["id"], p.get("spare_part_id"), p["name"].strip(),
                      clean(p.get("part_no")), p["qty"], clean(p.get("unit")), clean(p.get("notes")))
    return wo_detail(call, str(w["id"]))


class SignIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)
    reason: str | None = Field(default=None, max_length=500)


def _content(w: dict) -> dict:
    keys = ("number", "asset_code", "symptom", "machine_down", "batch_ref", "reported_at", "failure_category", "cause", "action_taken",
            "performer", "vendor_id", "labour_hours", "started_at", "finished_at", "gmp_impact", "gmp_impact_note", "recal_needed",
            "requal_needed", "post_checks")
    return {**{k: w[k] for k in keys}, "parts": [{k: p[k] for k in ("spare_part_id", "name", "part_no", "qty", "unit")} for p in w["parts"]]}


@endpoint(auth="tenant_user", body=SignIn)
def complete(call: Call):
    """The technician signs the repair. The store issues the parts used; GMP impact opens a deviation."""
    w = wo_detail(call, call.path["wo_id"])
    if not w["can_complete"]:
        raise ApiError(409, "not_editable", "Only a work order in progress can be completed.")
    problems = [k for k in ("failure_category", "cause", "action_taken", "finished_at") if not w[k]]
    if w["performer"] == "external" and not w["vendor_id"]:
        problems.append("vendor")
    if w["gmp_impact"] and not w["gmp_impact_note"]:
        problems.append("gmp_impact_note")
    problems += shortages(call, w["parts"], "work_order", w["id"])
    if problems:
        raise ApiError(422, "incomplete", "The work order is not ready to sign.", extra={"problems": problems})
    b: SignIn = call.body
    label = f"{w['number']} {w['asset_code']}"
    signer = esign.verify_signer(call, b.email, b.password, entity="work_orders", record_id=str(w["id"]), label=label,
                                 meaning="breakdown_completed")
    sig = esign.record(call, signer=signer, entity="work_orders", record_id=str(w["id"]), label=label, meaning="breakdown_completed",
                       rhash=esign.record_hash(_content(w)), reason=b.reason)
    settle(call, w["parts"], "work_order", w["id"], label)
    dev = None
    if w["gmp_impact"] and not w["deviation_id"]:
        dev = _open_deviation(call, w)
    call.tx.x("UPDATE work_orders SET status = 'completed', completed_at = now(), completed_by = %s, completed_by_name = %s,"
              " signature_id = %s, deviation_id = coalesce(%s, deviation_id) WHERE id = %s",
              call.user["id"], call.user["full_name"], sig["id"], dev["id"] if dev else None, w["id"])
    to = notify.with_delegates(call.tx, notify.role_holders(call.tx, w["site_id"], VERIFIERS), _today(call)) - {str(call.user["id"])}
    notify.notify(call.tx, call.tenant_id, to, "breakdown", f"Verify repair {w['number']}: {w['asset_code']}",
                  f"{call.user['full_name']} completed the repair: {(w['action_taken'] or '')[:250]}", f"/maintenance/breakdowns/{w['id']}")
    out = wo_detail(call, str(w["id"]))
    out["deviation_created"] = dev
    return out


def _open_deviation(call: Call, w: dict) -> dict:
    number = notify._number(call.tx, call.tenant_id, "DEV", 3)
    title = f"Breakdown {w['number']} of {w['asset_code']} with GMP impact"
    desc = (f"{w['asset_code']} {w['asset_name_en']} broke down on {w['reported_at']:%Y-%m-%d %H:%M} UTC: {w['symptom']}\n"
            f"GMP impact: {w['gmp_impact_note']}" + (f"\nProduct / batch in process: {w['batch_ref']}" if w["batch_ref"] else "")
            + f"\nCause: {w['cause']}\nAction: {w['action_taken']}")
    d = call.tx.one("INSERT INTO deviations (tenant_id, site_id, asset_id, number, title, description, kind, work_order_id)"
                    " VALUES (%s, %s, %s, %s, %s, %s, 'breakdown', %s) RETURNING id, number, status",
                    call.tenant_id, w["site_id"], w["asset_id"], number, title, desc, w["id"])
    to = notify.with_delegates(call.tx, notify.role_holders(call.tx, w["site_id"], {"qa_approver", "engineering_manager"}), _today(call))
    notify.notify(call.tx, call.tenant_id, to, "deviation", f"Deviation {number}: {title}", desc[:400], f"/deviations/{d['id']}",
                  level=2, email="deviation")
    return d


class VerifyIn(SignIn):
    note: str | None = Field(default=None, max_length=2000)
    return_to_service: bool = True


@endpoint(auth="tenant_user", body=VerifyIn)
def verify(call: Call):
    """A second person verifies the repair and, under the same signature, returns the asset to service."""
    from .assets import apply_status, may_sign
    w = wo_detail(call, call.path["wo_id"])
    if not w["can_verify"]:
        raise ApiError(403, "forbidden", "Engineering management or QA verifies completed repairs.")
    if str(w["completed_by"]) == str(call.user["id"]):
        raise ApiError(403, "four_eyes", "The repair is verified by someone other than the person who completed it.")
    b: VerifyIn = call.body
    a = call.tx.one("SELECT * FROM assets WHERE id = %s", w["asset_id"])
    back = b.return_to_service and a["status"] == "out_of_service"
    if back and w["gate"]:
        raise ApiError(422, "incomplete", "The asset returns to service only after its post-repair checks.", extra={"problems": w["gate"]})
    if back and not may_sign(call, str(a["site_id"]), a["status"], "in_service"):
        raise ApiError(403, "forbidden", "You may not return this asset to service.")
    label = f"{w['number']} {w['asset_code']}"
    signer = esign.verify_signer(call, b.email, b.password, entity="work_orders", record_id=str(w["id"]), label=label, meaning="breakdown_verified")
    sig = esign.record(call, signer=signer, entity="work_orders", record_id=str(w["id"]), label=label, meaning="breakdown_verified",
                       rhash=esign.record_hash({**_content(w), "completed_by": w["completed_by_name"], "note": b.note,
                                                "return_to_service": back}), reason=b.reason)
    if back:
        apply_status(call, a, "in_service", f"Repaired under {w['number']}", (b.note or "")[:300] or None, sig["id"])
    call.tx.x("UPDATE work_orders SET status = 'closed', verified_at = now(), verified_by_name = %s, verify_signature_id = %s,"
              " verify_note = %s, returned_to_service = %s WHERE id = %s", call.user["full_name"], sig["id"], clean(b.note), back, w["id"])
    if w["reported_by"]:
        notify.notify(call.tx, call.tenant_id, {str(w["reported_by"])} - {str(call.user["id"])}, "breakdown",
                      f"{a['code']} repaired ({w['number']})", "The repair was verified" + (" and the equipment is back in service." if back else "."),
                      f"/maintenance/breakdowns/{w['id']}")
    return wo_detail(call, str(w["id"]))


class ReasonIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


@endpoint(auth="tenant_user", body=ReasonIn)
def send_back(call: Call):
    """The verifier sends the repair back to the technician; it must be completed and signed again."""
    w = wo_detail(call, call.path["wo_id"])
    if not w["can_send_back"]:
        raise ApiError(403, "forbidden", "Only the verifier can send a completed repair back.")
    call.tx.reason(call.body.reason.strip())
    call.tx.x("UPDATE work_orders SET status = 'in_progress', signature_id = NULL, completed_at = NULL, completed_by = NULL,"
              " completed_by_name = NULL WHERE id = %s", w["id"])
    if w["completed_by"]:
        notify.notify(call.tx, call.tenant_id, {str(w["completed_by"])}, "breakdown", f"Repair {w['number']} sent back",
                      call.body.reason.strip(), f"/maintenance/breakdowns/{w['id']}", level=1)
    return wo_detail(call, str(w["id"]))


@endpoint(auth="tenant_user", body=ReasonIn)
def cancel(call: Call):
    w = wo_detail(call, call.path["wo_id"])
    if not w["can_cancel"]:
        raise ApiError(403, "forbidden", "This work order cannot be cancelled by you.")
    call.tx.reason(call.body.reason.strip())
    call.tx.x("UPDATE work_orders SET status = 'cancelled', cancel_reason = %s WHERE id = %s", call.body.reason.strip(), w["id"])
    return wo_detail(call, str(w["id"]))


@endpoint(auth="tenant_user")
def wo_pdf(call: Call):
    from starlette.responses import Response

    from .wo_pdf import render
    w = wo_detail(call, call.path["wo_id"])
    company = call.tx.val("SELECT name FROM tenants WHERE id = %s", call.tenant_id)
    data = render(w, company, _today(call))
    call.tx.event("EXPORT", "work_orders", str(w["id"]), w["number"], {"format": "pdf", "status": w["status"]})
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="Breakdown-{w["number"]}_{w["asset_code"]}.pdf"'})
