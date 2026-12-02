"""AI jobs in ComMach. Each answer is stored as a suggestion (provider, model, prompt version, SHA-256 of the
input and of the raw answer) and becomes data only when a person accepts it, with their corrections recorded.

  nameplate       photo of an equipment nameplate -> manufacturer, model, serial, ranges, class, name
  import_mapping  headers and sample rows of a customer's own register -> ComMach columns and value mappings
  certificate     calibration certificate -> readings mapped to the task's points, plus validation checks
  impact          out-of-tolerance result -> first draft of the impact assessment for QA
"""
from __future__ import annotations

import hashlib
import io
import json
import re

from .api import ApiError, Call
from .common import features
from .defaults import effective_ai
from .engine import ai

PROMPTS = {"nameplate": "nameplate-v1", "import_mapping": "import-mapping-v1"}


# ------------------------------------------------------------------ shared
def provider_for(call: Call, feature: str) -> ai.Provider:
    if not features(call).get(feature, True):
        raise ApiError(403, "ai_off", "This AI function is switched off in Company settings.")
    settings = effective_ai(call.tx.val("SELECT engine FROM tenants WHERE id = %s", call.tenant_id))
    p = ai.pick(settings["provider"])
    if not p:
        raise ApiError(503, "ai_unavailable", "No AI provider is configured on the server. Set QWEN_API_KEY (or AI_API_KEY).")
    limit = settings["daily_limit"]
    used = call.tx.val("SELECT requests FROM ai_usage WHERE user_id = %s AND day = current_date", call.user["id"]) or 0
    if limit and used >= limit:
        raise ApiError(429, "ai_limit", f"You have used today's {limit} AI requests. The limit resets tomorrow.")
    return p


def record_usage(call: Call, usage: dict) -> None:
    tokens = int((usage or {}).get("total_tokens") or 0)
    call.tx.x("INSERT INTO ai_usage (tenant_id, user_id, day, requests, tokens) VALUES (%s, %s, current_date, 1, %s)"
              " ON CONFLICT (user_id, day) DO UPDATE SET requests = ai_usage.requests + 1, tokens = ai_usage.tokens + %s",
              call.tenant_id, call.user["id"], tokens, tokens)


def store_suggestion(call: Call, kind: str, provider: ai.Provider, model: str, output: dict,
                     file_id: str | None = None, input_sha: str | None = None) -> dict:
    raw = json.dumps(output, sort_keys=True, ensure_ascii=False)
    row = call.tx.one(
        "INSERT INTO ai_suggestions (tenant_id, kind, file_id, provider, model, prompt_version, input_sha256, output,"
        " output_sha256, created_by, created_by_name) VALUES (%s, %s, %s::uuid, %s, %s, %s, %s, %s::jsonb, %s, %s, %s)"
        " RETURNING id, kind, model, prompt_version, output_sha256, created_at",
        call.tenant_id, kind, file_id, provider.name, model, PROMPTS[kind], input_sha, raw,
        hashlib.sha256(raw.encode("utf-8")).hexdigest(), call.user["id"], call.user["full_name"])
    call.tx.event("AI_SUGGESTED", "ai_suggestions", str(row["id"]), kind,
                  {"model": model, "prompt": PROMPTS[kind], "output_sha256": row["output_sha256"], "file_id": file_id})
    return row


def _norm(v):
    if v is None:
        return None
    s = str(v).strip()
    try:
        return float(s)
    except ValueError:
        return s.lower() or None


def accept_suggestion(call: Call, suggestion_id: str, entity: str, record_id: str, final: dict) -> None:
    """Record that a person accepted the suggestion, and which proposed values they changed."""
    s = call.tx.one("SELECT * FROM ai_suggestions WHERE id = %s::uuid", suggestion_id)
    if not s:
        raise ApiError(404, "not_found", "The AI suggestion was not found.")
    if s["status"] != "proposed":
        raise ApiError(409, "already_reviewed", "This AI suggestion has already been reviewed.")
    proposed = (s["output"] or {}).get("fields") or {}
    changed = {}
    for k, v in proposed.items():
        if k in final and _norm(v) != _norm(final.get(k)):
            changed[k] = {"ai": v, "final": final.get(k)}
    final_json = json.dumps({k: final[k] for k in final}, default=str, ensure_ascii=False)
    call.tx.x("UPDATE ai_suggestions SET status = 'accepted', record_entity = %s, record_id = %s::uuid, final = %s::jsonb,"
              " changed_fields = %s::jsonb, reviewed_by = %s, reviewed_by_name = %s, reviewed_at = now() WHERE id = %s",
              entity, record_id, final_json, json.dumps(changed, default=str, ensure_ascii=False), call.user["id"],
              call.user["full_name"], s["id"])
    call.tx.event("AI_REVIEWED", "ai_suggestions", str(s["id"]), s["kind"],
                  {"decision": "accepted", "record": f"{entity}:{record_id}", "changed_fields": sorted(changed)})


def reject_suggestion(call: Call, suggestion_id: str) -> None:
    s = call.tx.one("SELECT id, kind, status FROM ai_suggestions WHERE id = %s::uuid", suggestion_id)
    if not s or s["status"] != "proposed":
        return
    call.tx.x("UPDATE ai_suggestions SET status = 'rejected', reviewed_by = %s, reviewed_by_name = %s, reviewed_at = now()"
              " WHERE id = %s", call.user["id"], call.user["full_name"], s["id"])
    call.tx.event("AI_REVIEWED", "ai_suggestions", str(s["id"]), s["kind"], {"decision": "rejected"})


def image_from_file(mime: str, data: bytes):
    from PIL import Image, ImageOps
    if mime == "application/pdf":
        import pypdfium2 as pdfium
        page = pdfium.PdfDocument(io.BytesIO(data))[0]
        img = page.render(scale=2).to_pil()
    else:
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
    img = img.convert("RGB")
    img.thumbnail((1800, 1800))
    return img


# ------------------------------------------------------------------ nameplate
NAMEPLATE_PROMPT = """You read equipment nameplates and labels for a GMP calibration and maintenance register.
The photo shows a nameplate, rating plate or label of: {hint}.
Read only what is printed. Never guess a value that is not visible; use null instead.
Asset classes available (code: name): {classes}

Return JSON:
{{"fields": {{
   "name_en": "short descriptive English name, e.g. 'Analytical balance' or 'Tablet press'",
   "name_ar": "the same name in Arabic",
   "manufacturer": "...", "model": "...", "serial_no": "...",
   "capacity": "capacity or rating as printed, e.g. '220 g' or '45 stations'",
   "range_min": number or null, "range_max": number or null, "unit": "unit of the measuring range, e.g. 'g', 'bar', '°C'",
   "resolution": "readability / division as printed, e.g. 'd = 0.1 mg'",
   "accuracy": "accuracy class or tolerance as printed",
   "year": "year of manufacture if printed",
   "power": "voltage / power as printed",
   "class_code": "the best matching class code from the list, or null"
 }},
 "confidence": {{"<field>": "high" | "medium" | "low"}},
 "printed_text": ["every line of text you can read, as printed"],
 "notes": "anything the reviewer should check (blur, glare, partly hidden text)"}}"""


def run_nameplate(call: Call, file_row: dict, data: bytes, hint: str | None) -> dict:
    p = provider_for(call, "ai_nameplate")
    classes = call.tx.q("SELECT code, name_en FROM asset_classes WHERE active ORDER BY code")
    prompt = NAMEPLATE_PROMPT.format(hint=(hint or "a piece of pharmaceutical plant or laboratory equipment")[:200],
                                     classes="; ".join(f"{c['code']}: {c['name_en']}" for c in classes))
    try:
        img = image_from_file(file_row["mime"], data)
    except Exception:
        raise ApiError(422, "bad_file", "This photo could not be opened.")
    msgs = [{"role": "user", "content": [{"type": "text", "text": prompt},
                                         {"type": "image_url", "image_url": {"url": ai.img_data_url(img)}}]}]
    try:
        out = ai.chat(p, p.vision_model, msgs, max_tokens=1500, timeout=90)
    except ai.AIUnavailable as e:
        raise ApiError(502, "ai_failed", f"The AI could not read the photo: {e}")
    record_usage(call, out.get("usage"))
    data_out = out["data"] if isinstance(out["data"], dict) else {}
    fields = data_out.get("fields") if isinstance(data_out.get("fields"), dict) else {}
    clean_fields = {}
    for k in ("name_en", "name_ar", "manufacturer", "model", "serial_no", "capacity", "unit", "resolution", "accuracy",
              "year", "power", "class_code"):
        v = fields.get(k)
        if v not in (None, "", "null"):
            clean_fields[k] = str(v).strip()[:200]
    for k in ("range_min", "range_max"):
        v = fields.get(k)
        try:
            if v not in (None, "", "null"):
                clean_fields[k] = float(str(v).replace(",", "."))
        except ValueError:
            pass
    codes = {c["code"] for c in classes}
    if clean_fields.get("class_code") and clean_fields["class_code"].upper() not in codes:
        clean_fields.pop("class_code")
    elif clean_fields.get("class_code"):
        clean_fields["class_code"] = clean_fields["class_code"].upper()
    result = {"fields": clean_fields,
              "confidence": {k: v for k, v in (data_out.get("confidence") or {}).items() if isinstance(v, str)},
              "printed_text": [str(x)[:200] for x in (data_out.get("printed_text") or [])][:60],
              "notes": str(data_out.get("notes") or "")[:1000]}
    s = store_suggestion(call, "nameplate", p, out["model"], result, file_id=str(file_row["id"]), input_sha=file_row["sha256"])
    if clean_fields.get("class_code"):
        cid = call.tx.val("SELECT id FROM asset_classes WHERE code = %s", clean_fields["class_code"])
        result["class_id"] = cid
    return {"suggestion": s, **result}


# ------------------------------------------------------------------ import mapping
IMPORT_PROMPT = """You map a pharmaceutical company's own equipment register (an Excel sheet) to the columns of
ComMach, a GMP calibration and preventive maintenance system.

ComMach columns (key: meaning):
{targets}

Asset classes in ComMach (code: name, category):
{classes}

The sheet's header row and sample rows:
{sample}

Return JSON:
{{"columns": {{"<sheet header exactly as given>": "<ComMach column key, or null to ignore>"}},
  "classes": {{"<distinct value of the sheet column you mapped to class_code, or of a type/description column>": "<class code>"}},
  "status": {{"<distinct status value in the sheet>": "in_service" | "standby" | "out_of_service" | "retired" | "draft"}},
  "criticality": {{"<distinct value>": "critical" | "major" | "minor" | "non_gmp"}},
  "notes": "short notes for the reviewer: columns you were unsure about, values that need a decision"}}
Rules: map each ComMach column at most once. "all_values_of_short_columns" lists every value of the columns with few
distinct values: give a class for EVERY value of the column you map to class_code, and a status and a criticality for
EVERY value of the columns you map to status and gmp_criticality, not only those in the sample rows. If the sheet has no class column, fill "classes" from the equipment
name or type (e.g. "Magnehelic" -> DPGAUGE, "Balance" -> BALANCE, "Pressure gauge" -> PGAUGE).
Never invent values that are not in the sheet."""


def run_import_mapping(call: Call, headers: list[str], rows: list[list], targets: dict[str, str],
                       class_values: list[str], column_values: dict[str, list[str]] | None = None) -> dict:
    p = provider_for(call, "ai_import")
    classes = call.tx.q("SELECT code, name_en, category FROM asset_classes WHERE active ORDER BY code")
    sample = json.dumps({"headers": headers, "rows": rows[:12], "distinct_type_values": class_values[:120],
                         "all_values_of_short_columns": column_values or {}}, ensure_ascii=False, default=str)
    prompt = IMPORT_PROMPT.format(targets="\n".join(f"- {k}: {v}" for k, v in targets.items()),
                                  classes="\n".join(f"- {c['code']}: {c['name_en']} ({c['category']})" for c in classes),
                                  sample=sample[:20000])
    try:
        out = ai.chat(p, p.text_model, [{"role": "user", "content": prompt}], max_tokens=3000, timeout=120)
    except ai.AIUnavailable as e:
        raise ApiError(502, "ai_failed", f"The AI could not map the sheet: {e}")
    record_usage(call, out.get("usage"))
    d = out["data"] if isinstance(out["data"], dict) else {}
    codes = {c["code"] for c in classes}
    cols = {}
    used = set()
    for h, t in (d.get("columns") or {}).items():
        if h in headers and t in targets and t not in used:
            cols[h] = t
            used.add(t)
    result = {
        "fields": {"columns": cols},
        "columns": cols,
        "classes": {str(k): str(v).upper() for k, v in (d.get("classes") or {}).items() if str(v).upper() in codes},
        "status": {str(k): v for k, v in (d.get("status") or {}).items()
                   if v in ("in_service", "standby", "out_of_service", "retired", "draft")},
        "criticality": {str(k): v for k, v in (d.get("criticality") or {}).items()
                        if v in ("critical", "major", "minor", "non_gmp")},
        "notes": str(d.get("notes") or "")[:1500],
    }
    sha = hashlib.sha256(sample.encode("utf-8")).hexdigest()
    s = store_suggestion(call, "import_mapping", p, out["model"], result, input_sha=sha)
    return {"suggestion": s, **result}


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (s or "").lower()).strip("_")


# ------------------------------------------------------------------ calibration certificate
PROMPTS["certificate"] = "certificate-v1"
PROMPTS["impact"] = "impact-v1"

CERT_PROMPT = """You read calibration certificates (English or Arabic) for a GMP calibration system.
Read only what is printed on the certificate pages. Never guess; use null for anything not printed.
Numbers: give plain numbers with a dot as decimal separator (convert Arabic-Indic digits and commas).
Dates: YYYY-MM-DD.

The instrument we expect: {expected}

Return JSON:
{{"certificate_no": "...", "lab_name": "...", "accreditation_body": "...", "accreditation_no": "...",
  "calibration_date": "YYYY-MM-DD", "next_due_date": "YYYY-MM-DD or null", "issue_date": "YYYY-MM-DD or null",
  "instrument": {{"description": "...", "manufacturer": "...", "model": "...", "serial_no": "...", "id": "..."}},
  "environment": {{"temperature": "e.g. 21.3 °C", "humidity": "e.g. 45 %RH"}},
  "standards": [{{"description": "...", "id": "...", "certificate_no": "...", "due_date": "YYYY-MM-DD or null"}}],
  "readings": [{{"parameter": "...", "nominal": number, "unit": "...", "as_found": number or null,
                 "as_left": number or null, "error": number or null, "error_unit": "unit of the error column as printed",
                 "uncertainty": number or null, "uncertainty_unit": "unit of the uncertainty column as printed",
                 "tolerance": "as printed or null"}}],
  "conformity": "the statement of conformity as printed, or null",
  "technician": "name of the person who calibrated, or null",
  "notes": "anything the reviewer should check (unreadable cells, stamps over text, missing pages)"}}
If the certificate gives only one reading per point (no adjustment), put it in as_found and leave as_left null.
If it gives a reading "before adjustment" and "after adjustment", those are as_found and as_left.
Columns often use different units (readings in g, error and uncertainty in mg): give each number exactly as printed and
its own unit in unit / error_unit / uncertainty_unit; never convert."""


UNIT_SCALE = {  # unit -> (quantity, factor to the base unit)
    "ug": ("mass", 1e-6), "mg": ("mass", 1e-3), "g": ("mass", 1.0), "kg": ("mass", 1e3), "t": ("mass", 1e6),
    "pa": ("pressure", 1.0), "hpa": ("pressure", 100.0), "kpa": ("pressure", 1e3), "mpa": ("pressure", 1e6),
    "mbar": ("pressure", 100.0), "bar": ("pressure", 1e5), "psi": ("pressure", 6894.757), "mmhg": ("pressure", 133.322),
    "um": ("length", 1e-6), "mm": ("length", 1e-3), "cm": ("length", 1e-2), "m": ("length", 1.0),
    "c": ("temperature", 1.0), "degc": ("temperature", 1.0), "k": ("temperature", 1.0), "f": ("temperature", 5 / 9),
    "ms": ("time", 1e-3), "s": ("time", 1.0), "sec": ("time", 1.0), "min": ("time", 60.0), "h": ("time", 3600.0),
    "ul": ("volume", 1e-6), "ml": ("volume", 1e-3), "l": ("volume", 1.0),
    "rh": ("humidity", 1.0), "%rh": ("humidity", 1.0), "ph": ("ph", 1.0), "rpm": ("speed", 1.0),
}


def _unit_key(u) -> str:
    t = str(u or "").strip().lower().replace("µ", "u").replace("μ", "u").replace("°", "").replace(" ", "")
    return {"degreesc": "c", "deg.c": "c", "gram": "g", "grams": "g", "milligram": "mg", "kilogram": "kg"}.get(t, t)


def convert_unit(value, from_unit, to_unit):
    """value in from_unit expressed in to_unit; the value unchanged when either unit is missing or they are the same;
    None when the units cannot be converted (different quantities or unknown)."""
    if value is None:
        return None
    f, t = _unit_key(from_unit), _unit_key(to_unit)
    if not f or not t or f == t:
        return value
    if f not in UNIT_SCALE or t not in UNIT_SCALE or UNIT_SCALE[f][0] != UNIT_SCALE[t][0]:
        return None
    return value * UNIT_SCALE[f][1] / UNIT_SCALE[t][1]


def _num(v):
    if v is None or v == "":
        return None
    try:
        return float(str(v).replace(",", ".").replace("٫", ".").strip())
    except ValueError:
        return None


def _date(v):
    import datetime as _dt
    try:
        return _dt.date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def _norm_id(v) -> str:
    return re.sub(r"[^a-z0-9]", "", str(v or "").lower())


def certificate_images(f: dict, data: bytes) -> list:
    from PIL import Image, ImageOps
    if f["mime"] == "application/pdf":
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(io.BytesIO(data))
        out = []
        for i in range(min(len(pdf), 3)):
            img = pdf[i].render(scale=2).to_pil().convert("RGB")
            img.thumbnail((1700, 2200))
            out.append(img)
        return out
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    img.thumbnail((1800, 2400))
    return [img]


def run_certificate(call: Call, task: dict, f: dict, data: bytes) -> dict:
    """Read a certificate, map its readings to the task's points and check it. Nothing is saved to the task."""
    from . import work
    p = provider_for(call, "ai_certificate")
    a = task["asset"]
    expected = (f"{a['code']} {a['name_en']}; manufacturer {a.get('manufacturer') or '?'}; model {a.get('model') or '?'};"
                f" serial {a.get('serial_no') or '?'}; points: " +
                ", ".join(f"{r['parameter']} {r['nominal']} {r['unit'] or ''}" for r in task["results"] if r["item_type"] == "point"))
    try:
        imgs = certificate_images(f, data)
    except Exception:
        raise ApiError(422, "bad_file", "This certificate could not be opened.")
    content = [{"type": "text", "text": CERT_PROMPT.format(expected=expected[:1500])}]
    content += [{"type": "image_url", "image_url": {"url": ai.img_data_url(i)}} for i in imgs]
    try:
        out = ai.chat(p, p.vision_model, [{"role": "user", "content": content}], max_tokens=3500, timeout=150)
    except ai.AIUnavailable as e:
        raise ApiError(502, "ai_failed", f"The AI could not read the certificate: {e}")
    record_usage(call, out.get("usage"))
    x = out["data"] if isinstance(out["data"], dict) else {}
    readings = [r for r in (x.get("readings") or []) if isinstance(r, dict)]
    for r in readings:
        for k in ("nominal", "as_found", "as_left", "error", "uncertainty"):
            r[k] = _num(r.get(k))
    # map readings to the task's points by nominal value (then by parameter name)
    mapped, used = [], set()
    for row in task["results"]:
        if row["item_type"] != "point":
            continue
        nominal = float(row["nominal"]) if row["nominal"] is not None else None
        best = None
        for i, r in enumerate(readings):
            if i in used or r["nominal"] is None or nominal is None:
                continue
            if abs(r["nominal"] - nominal) <= max(1e-9, abs(nominal) * 0.005):
                if best is None or (row["parameter"].lower()[:4] in str(r.get("parameter", "")).lower()):
                    best = i
        if best is not None:
            used.add(best)
            r = dict(readings[best])
            point_unit = row.get("unit") or r.get("unit")
            for k in ("as_found", "as_left"):
                if r[k] is not None and r.get("unit"):
                    c = convert_unit(r[k], r.get("unit"), point_unit)
                    r[k] = c if c is not None else r[k]
            for k in ("error", "uncertainty"):
                unit = r.get(f"{k}_unit") or r.get("unit")
                if r[k] is not None:
                    c = convert_unit(r[k], unit, point_unit)
                    if c is None:
                        r[f"{k}_unit_problem"] = f"{unit} → {point_unit}"
                        r[k] = None
                    else:
                        r[k] = c
            mapped.append({"seq": row["seq"], "as_found": r["as_found"] if r["as_found"] is not None else
                           (nominal + r["error"] if r["error"] is not None else None),
                           "as_left": r["as_left"], "uncertainty": r["uncertainty"],
                           **({"unit_problem": r.get("uncertainty_unit_problem") or r.get("error_unit_problem")}
                              if r.get("uncertainty_unit_problem") or r.get("error_unit_problem") else {})})
        else:
            mapped.append({"seq": row["seq"], "as_found": None, "as_left": None, "uncertainty": None, "missing": True})
    extra = [r for i, r in enumerate(readings) if i not in used]
    st = work.effective_settings(call.tx.val("SELECT work_settings FROM tenants WHERE id = %s", call.tenant_id))
    checks = certificate_checks(call, task, x, mapped, extra, st)
    fields = {"certificate_no": x.get("certificate_no"), "performed_date": x.get("calibration_date"),
              "env_temperature": (x.get("environment") or {}).get("temperature"),
              "env_humidity": (x.get("environment") or {}).get("humidity")}
    for m in mapped:
        for k in ("as_found", "as_left", "uncertainty"):
            fields[f"p{m['seq']}.{k}"] = m.get(k)
    result = {"fields": fields, "extracted": x, "mapped": mapped, "extra_readings": extra, "checks": checks}
    s = store_suggestion(call, "certificate", p, out["model"], result, file_id=str(f["id"]), input_sha=f["sha256"])
    return {"suggestion": s, **result}


def certificate_checks(call: Call, task: dict, x: dict, mapped: list, extra: list, st: dict) -> list[dict]:
    from . import work
    checks = []

    def add(key, status, **vals):
        checks.append({"key": key, "status": status, "values": vals})

    a = task["asset"]
    cert_sn, our_sn = _norm_id((x.get("instrument") or {}).get("serial_no")), _norm_id(a.get("serial_no"))
    if cert_sn and our_sn:
        add("serial", "ok" if cert_sn == our_sn else "fail", certificate=(x.get("instrument") or {}).get("serial_no"),
            register=a.get("serial_no"))
    else:
        add("serial", "warn", certificate=(x.get("instrument") or {}).get("serial_no"), register=a.get("serial_no"))
    cdate = _date(x.get("calibration_date"))
    import datetime as _dt
    today_ = _dt.date.today()
    if not cdate:
        add("date", "fail", date=None)
    elif cdate > today_:
        add("date", "fail", date=str(cdate))
    elif task["window_end"] and cdate > task["window_end"]:
        add("date", "warn", date=str(cdate), window_end=str(task["window_end"]))
    else:
        add("date", "ok", date=str(cdate))
    missing = [m["seq"] for m in mapped if m.get("missing")]
    if not mapped:
        # no template points: the certificate's own readings become the points, to be checked by the user
        add("coverage", "warn", found=0, expected=0, missing=[], extra=len(extra), no_points=True)
    else:
        add("coverage", "ok" if not missing else "fail", found=len(mapped) - len(missing), expected=len(mapped),
            missing=missing, extra=len(extra))
    # tolerance per point and uncertainty ratio
    oot, low_ratio = [], []
    rows = {r["seq"]: r for r in task["results"]}
    for m in mapped:
        r = rows[m["seq"]]
        lo = float(r["low_limit"]) if r["low_limit"] is not None else None
        hi = float(r["high_limit"]) if r["high_limit"] is not None else None
        if m["as_found"] is not None and not work.within(m["as_found"], work.D(lo), work.D(hi)):
            oot.append(m["seq"])
        if m.get("uncertainty") and lo is not None and hi is not None:
            ratio = ((hi - lo) / 2) / m["uncertainty"] if m["uncertainty"] else None
            if ratio is not None and ratio < float(st["uncertainty_ratio_min"]):
                low_ratio.append({"seq": m["seq"], "ratio": round(ratio, 2)})
    add("tolerance", "ok" if not oot else "fail", out=oot)
    unit_problems = [{"seq": m["seq"], "units": m["unit_problem"]} for m in mapped if m.get("unit_problem")]
    # a ratio far below 1 almost always means the uncertainty is in another unit than the readings: say so, not "low"
    suspect = [x for x in low_ratio if x["ratio"] < 0.1]
    if unit_problems or (suspect and len(suspect) == len(low_ratio)):
        add("uncertainty", "warn", units=True, low=low_ratio, unit_problems=unit_problems, minimum=st["uncertainty_ratio_min"])
    else:
        add("uncertainty", "ok" if not low_ratio else "warn", low=low_ratio, minimum=st["uncertainty_ratio_min"])
    conf = str(x.get("conformity") or "").lower()
    if conf:
        lab_pass = any(w in conf for w in ("pass", "conform", "within", "complies", "مطابق", "ضمن"))
        lab_fail = any(w in conf for w in ("fail", "not conform", "out of", "does not", "غير مطابق"))
        agree = (lab_pass and not oot) or (lab_fail and oot) or not (lab_pass or lab_fail)
        add("conformity", "ok" if agree else "warn", statement=x.get("conformity"))
    if task.get("vendor_id"):
        v = call.tx.one("SELECT name, accreditation_no, accreditation_expiry FROM vendors WHERE id = %s", task["vendor_id"])
        cert_acc = _norm_id(x.get("accreditation_no"))
        if v and v["accreditation_no"] and cert_acc and _norm_id(v["accreditation_no"]) not in cert_acc and cert_acc not in _norm_id(v["accreditation_no"]):
            add("accreditation", "warn", certificate=x.get("accreditation_no"), register=v["accreditation_no"])
        elif v and v["accreditation_expiry"] and cdate and v["accreditation_expiry"] < cdate:
            add("accreditation", "fail", expired=str(v["accreditation_expiry"]))
        else:
            add("accreditation", "ok" if v and v["accreditation_no"] else "warn", register=v["accreditation_no"] if v else None)
    stds = [s for s in (x.get("standards") or []) if isinstance(s, dict)]
    bad_std = [s.get("id") or s.get("description") for s in stds if _date(s.get("due_date")) and cdate and _date(s.get("due_date")) < cdate]
    add("standards", "warn" if not stds else ("fail" if bad_std else "ok"), count=len(stds), expired=bad_std)
    return checks


# ------------------------------------------------------------------ impact assessment draft
IMPACT_PROMPT = """You are a pharmaceutical QA specialist writing the first draft of an impact assessment for an
out-of-tolerance (OOT) calibration result, for a QA approver to review and complete. Be factual and specific to the
data below. Do not invent batch numbers, product names or test results that are not given: where they are needed,
say exactly which records QA must pull (for example "batches processed on line L-TAB1 between 2026-03-04 and 2026-09-02").

Instrument and result:
{context}

When the instrument's approved risk assessment is given, use it: its "products and processes that rely on it" are the
starting scope, its "effect of a wrong reading" and severity guide the risk, and compare the as-found error with the
tolerance the process needs (critical parameters). Say if the result means the risk assessment should be revised.

Return JSON:
{{"summary": "what was found, in 2-4 sentences",
  "scope": "which rooms, lines, equipment, processes or tests relied on this instrument during the period",
  "products": "which products, batches or test results may be affected and which records to review",
  "risk": "low" | "medium" | "high",
  "risk_reason": "one or two sentences why",
  "actions": "numbered list of actions (containment, record review, recalculation, CAPA, re-qualification)",
  "conclusion": "a draft conclusion that QA must confirm after the review",
  "risk_assessment_review": "whether and why the instrument's risk assessment should be revised (occurrence, interval, tolerance), or 'no risk assessment'"}}"""


def run_impact(call: Call, i: dict) -> dict:
    p = provider_for(call, "ai_impact")
    a = i["asset"]
    pts = "; ".join(
        f"{r['parameter']} nominal {r['nominal']} {r['unit'] or ''}: limits {r['low_limit']}..{r['high_limit']}, as found "
        f"{r['as_found']}{' (OUT)' if r['ok_found'] is False else ''}, as left {r['as_left'] if r['as_left'] is not None else '-'}"
        for r in i["results"])
    children = call.tx.q("SELECT code, name_en FROM assets WHERE parent_id = %s", a["id"])
    users = call.tx.q("SELECT p.code, p.name_en FROM assets p WHERE p.id = (SELECT parent_id FROM assets WHERE id = %s)", a["id"])
    context = (f"Asset {a['code']} – {a['name_en']} (GMP criticality {a['gmp_criticality']}); location {a['location_code'] or '-'} "
               f"{a['location_name_en'] or ''}; line {a['line_code'] or '-'} {a['line_name_en'] or ''}; part of "
               f"{(users[0]['code'] + ' ' + users[0]['name_en']) if users else 'none'}; components "
               f"{', '.join(c['code'] for c in children) or 'none'}.\nCalibration {i['task_number']} on {i['performed_date']}: "
               f"verdict {i['verdict']} (adjusted = out of tolerance as found, corrected as left; fail = still out of tolerance).\n"
               f"Readings: {pts}\nPeriod at risk: from the last calibration in tolerance ({i['period_from'] or 'unknown'}) "
               f"to {i['period_to']}.")
    ra = i.get("risk_assessment")
    if ra:
        params = "; ".join(f"{x.get('parameter')} points {x.get('points') or '-'} {x.get('unit') or ''} tolerance {x.get('tolerance') or '-'}"
                           f" (process needs: {x.get('requirement') or '-'})" for x in ra["parameters"] or [])
        context += (f"\nApproved risk assessment {ra['number']} v{ra['version']} ({ra['approved_at']:%Y-%m-%d}): used for {ra['use_area']};"
                    f" relied on by: {ra['products'] or '-'}; effect of a wrong reading: {ra['failure_effect'] or '-'};"
                    f" other controls: {ra['controls'] or '-'}; severity {ra['severity']}, occurrence {ra['occurrence']},"
                    f" detectability {ra['detectability']}; criticality {ra['criticality']}; interval {ra['interval_value']}"
                    f" {ra['interval_unit']}. Critical parameters: {params or '-'}.")
    else:
        context += "\nNo approved risk assessment for this instrument."
    try:
        out = ai.chat(p, p.text_model, [{"role": "user", "content": IMPACT_PROMPT.format(context=context)}],
                      max_tokens=2500, timeout=120)
    except ai.AIUnavailable as e:
        raise ApiError(502, "ai_failed", f"The AI could not draft the assessment: {e}")
    record_usage(call, out.get("usage"))
    d = out["data"] if isinstance(out["data"], dict) else {}
    fields = {k: str(d.get(k) or "").strip()[:8000] for k in ("summary", "scope", "products", "actions", "conclusion")}
    if isinstance(d.get("actions"), list):
        fields["actions"] = "\n".join(f"{n}. {x}" for n, x in enumerate(d["actions"], 1))
    risk = d.get("risk") if d.get("risk") in ("low", "medium", "high") else None
    fields["risk"] = risk
    result = {"fields": fields, "risk_reason": str(d.get("risk_reason") or "")[:1000],
              "risk_assessment_review": str(d.get("risk_assessment_review") or "")[:1000] or None,
              "risk_assessment": {"id": str(ra["id"]), "number": ra["number"], "version": ra["version"]} if ra else None}
    s = store_suggestion(call, "impact", p, out["model"], result, input_sha=hashlib.sha256(context.encode()).hexdigest())
    return {"suggestion": s, **result}


# ------------------------------------------------------------------ maintenance manual -> PM checklists
PROMPTS["manual"] = "manual-v4"

MANUAL_PROMPT = """You read equipment maintenance manuals (operation and maintenance manuals, service manuals) for a GMP
preventive-maintenance system. From the manual pages below, draft the preventive maintenance checklists the
manufacturer asks for, grouped by frequency (for example daily, weekly, monthly, every 6 months, yearly, or every
N operating hours converted to the nearest calendar interval with a note).

Rules:
- Use only what the manual says. Every item and spare part says where it is written: "file_page" is the number N of
  the "--- file page N ---" marker above the text it comes from (always give it), and "section" is the manual's own
  task or section number if it has one (e.g. "9.1.4"). Do not put section numbers in "file_page".
- Item types: "check" (inspect/clean/lubricate/tighten, answered OK / not OK), "reading" (a value to measure with
  "unit", "low_limit", "high_limit" when the manual gives them), "text" (a value to note, e.g. a counter), "photo".
- Write each item as a short imperative instruction a technician can follow on a tablet.
- Leave out operator tasks done at every batch (cleaning between batches) unless the manual lists them as maintenance.
- Spare parts: the parts the manual says to replace at that frequency, with part numbers and quantities if given.
- interval_unit is one of day, week, month, year.

Equipment we expect: {expected}

Return JSON:
{{"equipment": {{"manufacturer": "...", "model": "...", "description": "..."}},
  "groups": [{{"title": "e.g. Monthly preventive maintenance", "interval_value": 1, "interval_unit": "month",
              "est_minutes": number or null, "hours_interval": number or null,
              "items": [{{"item_type": "check", "parameter": "...", "unit": null, "low_limit": null, "high_limit": null,
                         "file_page": 1, "section": "9.1.4", "notes": "..."}}],
              "spare_parts": [{{"name": "...", "part_no": "...", "qty": 1, "unit": "pcs", "file_page": 1, "section": "9.2", "notes": "..."}}]}}],
  "warnings": [{{"kind": "equipment_mismatch | interval_converted | unreadable | other", "text": "one short sentence"}}],
  "notes": "anything else the reviewer should know, short"}}
"warnings" lists every point the reviewer must check before using the drafts: the manual is for other equipment than
we expect, an interval was converted, pages could not be read, a limit was unclear. One warning per point.
"equipment" is only what the manual says it covers; you do not change the asset record. If it differs from the
equipment we expect, add an "equipment_mismatch" warning so the reviewer can check the manual is the right one. For an interval given
as "N months or H operating hours, whichever comes first", also put the hours in that group's "hours_interval" (a
number) so the schedule can be set to fall due after H run-hours too.

Manual pages:
{pages}"""


def manual_pages(data: bytes, max_pages: int = 80) -> tuple[list[tuple[int, str]], int]:
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(io.BytesIO(data))
    out = []
    for i in range(min(len(pdf), max_pages)):
        try:
            text = pdf[i].get_textpage().get_text_range() or ""
        except Exception:
            text = ""
        out.append((i + 1, " ".join(text.split())))
    return out, len(pdf)


def _ident(v) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(v or "").lower())


def equipment_mismatch(asset: dict | None, equipment: dict) -> str | None:
    """Compare the asset's maker/model with what the manual says it covers. Text for the reviewer, or None."""
    if not asset:
        return None
    diffs = []
    for key, label in (("manufacturer", "manufacturer"), ("model", "model")):
        mine, theirs = _ident(asset.get(key)), _ident(equipment.get(key))
        if mine and theirs and mine not in theirs and theirs not in mine:
            diffs.append(f"{label} {equipment.get(key)} (asset {asset['code']}: {asset.get(key)})")
    if not diffs:
        return None
    return "The manual is for " + " and ".join(diffs) + ". Confirm it is the right manual before using these checklists."


PRINTED_RE = re.compile(r"\b(?:page|p\.|pg\.?|صفحة)\s*(\d{1,4}(?:[-–.]\d{1,4})?)(?:\s*(?:of|/|من)\s*\d+)?", re.I)


def printed_page(text: str) -> str | None:
    """The page number printed on a manual page: "Page 42", "Page 9-3 of 20", or a bare number ending the page."""
    m = PRINTED_RE.findall(text or "")
    if m:
        return m[-1].replace("–", "-")
    tail = (text or "").split()[-1:] or [""]
    return tail[0] if re.fullmatch(r"\d{1,4}|\d{1,3}-\d{1,3}", tail[0]) else None


def _where(x: dict, printed: dict, mode: str, notes_len: int) -> dict:
    """page_ref from the file page the AI names, using the number printed on that page; the manual's section
    number goes into the notes. In vision mode (no text) the AI's own page is kept."""
    notes = str(x.get("notes") or "").strip()
    section = str(x.get("section") or "").strip()[:30]
    fp = _int(x.get("file_page"))
    if mode == "vision" or not printed:
        page = str(x.get("page") or x.get("file_page") or "").strip()[:40] or None
    else:
        if fp not in printed:
            fp = next(iter(printed)) if len(printed) == 1 else None
        page = (printed.get(fp) or str(fp)) if fp else None
    if section and section not in notes:
        notes = f"Section {section}" + (f" – {notes}" if notes else "")
    return {"page_ref": page, "notes": notes[:notes_len] or None}


def run_manual(call: Call, f: dict, data: bytes, expected: str, asset: dict | None = None) -> dict:
    """Draft PM checklists from a manual. One suggestion per frequency group; nothing is saved as a template."""
    p = provider_for(call, "ai_manual")
    mode = "text"
    if f["mime"] == "application/pdf":
        try:
            pages, total = manual_pages(data)
        except Exception:
            raise ApiError(422, "bad_file", "This manual could not be opened.")
        text_len = sum(len(t) for _, t in pages)
    else:
        pages, total, text_len = [], 1, 0
    printed: dict[int, str | None] = {}
    if text_len >= 400:
        budget, parts = 48000, []
        for n, t in pages:
            if not t:
                continue
            chunk = f"--- file page {n} ---\n{t}\n"
            printed[n] = printed_page(t)
            if budget - len(chunk) < 0:
                parts.append(f"--- file page {n} ---\n{t[:max(0, budget)]}\n")
                break
            parts.append(chunk)
            budget -= len(chunk)
        content = [{"type": "text", "text": MANUAL_PROMPT.format(expected=expected[:600], pages="".join(parts))}]
        model = p.text_model
        pages_read = len(parts)
    else:
        # scanned manual: read the first pages as images
        mode = "vision"
        imgs = []
        try:
            if f["mime"] == "application/pdf":
                import pypdfium2 as pdfium
                pdf = pdfium.PdfDocument(io.BytesIO(data))
                for i in range(min(len(pdf), 8)):
                    img = pdf[i].render(scale=1.6).to_pil().convert("RGB")
                    img.thumbnail((1400, 1900))
                    imgs.append(img)
            else:
                imgs = [image_from_file(f["mime"], data)]
        except Exception:
            raise ApiError(422, "bad_file", "This manual could not be opened.")
        content = [{"type": "text", "text": MANUAL_PROMPT.format(expected=expected[:600],
                                                                  pages="(images of the first pages follow; page numbers in order)")}]
        content += [{"type": "image_url", "image_url": {"url": ai.img_data_url(i)}} for i in imgs]
        model = p.vision_model
        pages_read = len(imgs)
    try:
        out = ai.chat(p, model, [{"role": "user", "content": content}], max_tokens=6000, timeout=180)
    except ai.AIUnavailable as e:
        raise ApiError(502, "ai_failed", f"The AI could not read the manual: {e}")
    record_usage(call, out.get("usage"))
    x = out["data"] if isinstance(out["data"], dict) else {}
    groups = []
    for g in (x.get("groups") or [])[:12]:
        if not isinstance(g, dict):
            continue
        unit = g.get("interval_unit") if g.get("interval_unit") in ("day", "week", "month", "year") else None
        try:
            value = max(1, min(3650, int(g.get("interval_value") or 1)))
        except (TypeError, ValueError):
            value = 1
        items = []
        for it in (g.get("items") or [])[:120]:
            if not isinstance(it, dict) or not str(it.get("parameter") or "").strip():
                continue
            t = it.get("item_type") if it.get("item_type") in ("check", "reading", "text", "photo") else "check"
            lo, hi = _num(it.get("low_limit")), _num(it.get("high_limit"))
            if lo is not None and hi is not None and lo > hi:
                lo, hi = hi, lo
            items.append({"item_type": t, "parameter": str(it["parameter"]).strip()[:200], "unit": (str(it.get("unit") or "").strip() or None),
                          "low_limit": lo if t == "reading" else None, "high_limit": hi if t == "reading" else None,
                          **_where(it, printed, mode, 500)})
        parts_ = []
        for sp in (g.get("spare_parts") or [])[:60]:
            if isinstance(sp, dict) and str(sp.get("name") or "").strip():
                parts_.append({"name": str(sp["name"]).strip()[:200], "part_no": str(sp.get("part_no") or "").strip()[:80] or None,
                               "qty": _num(sp.get("qty")), "unit": str(sp.get("unit") or "").strip()[:20] or None,
                               **_where(sp, printed, mode, 300)})
        if not items:
            continue
        group = {"title": str(g.get("title") or "Preventive maintenance").strip()[:200], "interval_value": value,
                 "interval_unit": unit or "month", "est_minutes": _int(g.get("est_minutes")),
                 "hours_interval": _int(g.get("hours_interval")), "items": items, "spare_parts": parts_}
        fields = {"title": group["title"], "interval": f"{value} {group['interval_unit']}",
                  "items": [f"{i['item_type']}: {i['parameter']}" for i in items], "spare_parts": [sp["name"] for sp in parts_]}
        s = store_suggestion(call, "manual", p, out["model"], {"fields": fields, "group": group}, file_id=str(f["id"]),
                             input_sha=f["sha256"])
        groups.append({"suggestion": s, **group})
    warnings = []
    for w in (x.get("warnings") or [])[:20]:
        if isinstance(w, dict) and str(w.get("text") or "").strip():
            k = w.get("kind") if w.get("kind") in ("equipment_mismatch", "interval_converted", "unreadable", "other") else "other"
            warnings.append({"kind": k, "text": str(w["text"]).strip()[:400]})
    equipment = x.get("equipment") if isinstance(x.get("equipment"), dict) else {}
    mm = equipment_mismatch(asset, equipment)
    if mm and not any(w["kind"] == "equipment_mismatch" for w in warnings):
        warnings.insert(0, {"kind": "equipment_mismatch", "text": mm})
    warnings.sort(key=lambda w: w["kind"] != "equipment_mismatch")
    return {"groups": groups, "equipment": equipment, "warnings": warnings,
            "equipment_mismatch": bool(mm) or any(w["kind"] == "equipment_mismatch" for w in warnings),
            "notes": str(x.get("notes") or "")[:2000],
            "pages_read": pages_read, "pages_total": total, "mode": mode}


def _int(v):
    try:
        return max(1, min(100000, int(float(v)))) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ instrument risk assessment
PROMPTS["risk"] = "risk-v1"

RISK_PROMPT = """You are a pharmaceutical QA and metrology specialist writing the first draft of an
instrument risk assessment for calibration under GMP (ISPE GAMP Good Practice Guide: Calibration Management; ICH Q9 quality risk
management). An engineer will review it and QA will approve it. Be specific to the instrument below.

Do not invent product names, batch numbers, SOP numbers or specification limits that are not given. Where they are
needed, write what the reviewer must fill in, in square brackets, e.g. "[products granulated on this line]".

Score each question 1-5 using exactly these scales:
{scales}

Use the calibration history for occurrence: one out-of-tolerance result (verdict adjusted or fail) in the last three
calibrations means at least 4; two or more means 5.

Critical parameters: the measured quantities the process relies on, the calibration points that cover the range the
process uses, and the tolerance the process needs (it must be tighter than or equal to what the process can accept).
Start from the current calibration points when they are given; say if a point is missing for the range the process
uses or if a tolerance looks too wide or too tight.

Instrument:
{context}

Return JSON:
{{"measures": "what it measures or controls, its range and resolution, one or two sentences",
  "use_area": "product_contact | process_control | qc_release | environment | utility | support | non_gmp",
  "products": "the products, processes or tests that rely on the reading",
  "failure_effect": "what a wrong reading would do to product, patient or GMP data",
  "controls": "other checks that would catch a wrong reading (or 'none known')",
  "severity": 1-5, "severity_reason": "...",
  "occurrence": 1-5, "occurrence_reason": "...",
  "detectability": 1-5, "detectability_reason": "...",
  "parameters": [{{"parameter": "...", "points": "e.g. 10, 100, 200", "unit": "g", "tolerance": "e.g. ± 0.1 %",
                   "requirement": "what the process needs", "rationale": "why these points and this tolerance"}}],
  "rationale": "why the criticality and calibration interval are right for this instrument",
  "reviewer_notes": ["points the reviewer must check or fill in, one per item"]}}"""


def run_risk(call: Call, ra: dict) -> dict:
    from . import risk as rk
    p = provider_for(call, "ai_risk")
    a, cx = ra["asset"], ra["context"]
    scales = "\n".join(f"{k}: " + "; ".join(f"{n} = {txt}" for n, txt in sorted(v.items(), reverse=True))
                       for k, v in rk.SCALE.items())
    pts = "; ".join(f"{x['parameter']} {float(x['nominal']):g} {x['unit'] or ''} tolerance {x['tolerance'] or '-'}"
                    for x in cx["template_points"]) or "none"
    hist = ", ".join(f"{h['performed_date']} {h['verdict']}" for h in cx["history"]) or "no calibrations recorded"
    sch = cx["schedule"]
    context = (
        f"Asset {a['code']} – {a['name_en']}; class {a['class_name_en']}; {a['manufacturer'] or ''} {a['model'] or ''}; "
        f"range {a['range_min'] if a['range_min'] is not None else '?'} – {a['range_max'] if a['range_max'] is not None else '?'} "
        f"{a['unit'] or ''}; resolution {a['resolution'] or '?'}; accuracy {a['accuracy'] or '?'}.\n"
        f"Location {a['location_code'] or '-'} {a['location_name_en'] or ''}; line {a['line_code'] or '-'} {a['line_name_en'] or ''}; "
        f"part of {(a['parent_code'] + ' ' + (a['parent_name_en'] or '')) if a['parent_code'] else 'no equipment'}.\n"
        f"Current GMP criticality in the register: {a['gmp_criticality']}.\n"
        f"Calibration: {'every ' + str(sch['interval_value']) + ' ' + sch['interval_unit'] if sch else 'not scheduled'}; "
        f"template {sch['template_code'] + ' ' + (sch['template_title'] or '') if sch and sch['template_code'] else 'none'}.\n"
        f"Calibration points: {pts}.\nHistory (newest first): {hist}. Deviations recorded: {cx['deviations']}.\n"
        f"What the assessor has written so far: measures: {ra['measures'] or '-'}; products: {ra['products'] or '-'}.")
    try:
        out = ai.chat(p, p.text_model, [{"role": "user", "content": RISK_PROMPT.format(scales=scales, context=context)}],
                      max_tokens=3000, timeout=120)
    except ai.AIUnavailable as e:
        raise ApiError(502, "ai_failed", f"The AI could not draft the assessment: {e}")
    record_usage(call, out.get("usage"))
    d = out["data"] if isinstance(out["data"], dict) else {}
    f: dict = {k: (str(d.get(k) or "").strip()[:8000] or None)
               for k in ("measures", "products", "failure_effect", "controls", "severity_reason", "occurrence_reason",
                         "detectability_reason", "rationale")}
    f["use_area"] = d.get("use_area") if d.get("use_area") in (
        "product_contact", "process_control", "qc_release", "environment", "utility", "support", "non_gmp") else None
    for k in ("severity", "occurrence", "detectability"):
        n = _int(d.get(k))
        f[k] = n if n is not None and 1 <= n <= 5 else None
    hint = cx.get("occurrence_hint")
    if hint and (f["occurrence"] or 0) < hint:
        f["occurrence"] = hint
    params = []
    for x in (d.get("parameters") or [])[:30]:
        if isinstance(x, dict) and str(x.get("parameter") or "").strip():
            params.append({k: (str(x.get(k)).strip()[:lim] if x.get(k) not in (None, "") else None)
                           for k, lim in (("parameter", 200), ("points", 500), ("unit", 40), ("tolerance", 200),
                                          ("requirement", 1000), ("rationale", 1000))})
    f["parameters"] = params
    notes = [str(n).strip()[:400] for n in (d.get("reviewer_notes") or []) if str(n).strip()][:15] \
        if isinstance(d.get("reviewer_notes"), list) else []
    proposal = rk.propose(f["use_area"], f["severity"], f["occurrence"], f["detectability"])
    if proposal:
        f["criticality"] = proposal["criticality"]
        f["interval_value"], f["interval_unit"] = proposal["interval_value"], proposal["interval_unit"]
    result = {"fields": f, "reviewer_notes": notes, "proposal": proposal}
    s = store_suggestion(call, "risk", p, out["model"], result, input_sha=hashlib.sha256(context.encode()).hexdigest())
    return {"suggestion": s, **result}


# ------------------------------------------------------------------ requalification reports
PROMPTS["qual_report"] = "qual-report-v1"

QUAL_REPORT_PROMPT = """You read pages of a contractor's requalification report (HVAC, cleanroom, LAF, compressed air, gases,
pure steam or temperature mapping) and copy the measured results into a requalification record.

The record has these tests (code: name [level] parameters key=name (unit)):
{tests}

and these subjects (our code: name, level, grade):
{subjects}

For every results table on these pages, return one entry per measured location:
- "test": the code of the test above that the table reports (match by meaning: "temperature and relative humidity"
  gives RM-TEMP and RM-RH entries; "non-viable particulate classification, at rest / in operation" gives the at-rest or
  in-operation particle test; "pressure difference" gives the pressure test; "HEPA filter integrity / leak test" the
  filter test; "air change rate / airflow volume" the air-change test; "recovery" the recovery test).
- "subject": our subject code the row belongs to, matching the printed room or equipment name or code (codes in the
  report may differ from ours: match by name when the code does not match; null if no subject fits).
- "printed": the room or equipment name and code exactly as printed.
- "location": the point label (P1, Location 2, L3, the adjacent room for a pressure difference, the filter ID ...).
- "values": {{parameter key: number}} using the parameter keys above, in the units above (convert if the report uses
  other units). Use the individual readings of each point, never the average row or column.
- "outcome": "pass" or "fail" for tests without values (e.g. smoke study), else null.
- "contractor_result": the pass/fail or comply/does-not-comply the report states for that row, or null.
For a pressure difference between two rooms, the entry belongs to the higher-pressure room and "location" names the
lower-pressure room.
Ignore cover pages, procedures, the test instruments' calibration data and signatures.

Return JSON: {{"pages": [{{"page": n, "kind": "results" | "other", "title": "datasheet title", "instrument": "serial or null",
"date": "YYYY-MM-DD or null"}}], "entries": [...], "report_no": "document number or null", "notes": "anything the reviewer
should check"}}"""


def _report_images(f: dict, data: bytes, first: int, last: int) -> list[tuple[int, object]]:
    from PIL import Image, ImageOps
    if f["mime"] == "application/pdf":
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(io.BytesIO(data))
        out = []
        for i in range(max(0, first - 1), min(len(pdf), last)):
            img = pdf[i].render(scale=2).to_pil().convert("RGB")
            img.thumbnail((1700, 2300))
            out.append((i + 1, img))
        return out
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    img.thumbnail((1800, 2400))
    return [(1, img)]


def run_qual_report(call: Call, task: dict, files: list[tuple[dict, bytes]], first: int = 1, last: int = 40) -> dict:
    """Read contractor report pages (PDF pages or photos), two pages per AI call, and turn the result tables into grid
    blocks. Nothing is saved: the person applies the result to the grid, checks it and saves."""
    from concurrent.futures import ThreadPoolExecutor
    p = provider_for(call, "ai_certificate")
    g = task["qual"]
    tests = {t["code"]: t for t in g["tests"]}
    subs = {s["code"]: s for s in g["subjects"]}
    applicable = {(b["test_id"], b["subject"]) for b in g["blocks"]}
    tests_txt = "\n".join(f"{t['code']}: {t['name']} [{t['level']}{', ' + t['state'] if t['state'] else ''}] "
                          + (", ".join(f"{q['key']}={q['name']} ({q['unit'] or ''})" for q in t["parameters"]) or t["result_type"])
                          for t in g["tests"])
    subs_txt = "\n".join(f"{s['code']}: {s['name_en']}, {s['role']}{', grade ' + s['grade'] if s.get('grade') and s['grade'] != 'none' else ''}"
                         + (f" (code in the contractor's report: {(s.get('room') or {}).get('alt_code')})" if (s.get('room') or {}).get('alt_code') else "")
                         for s in g["subjects"])
    prompt = QUAL_REPORT_PROMPT.format(tests=tests_txt[:6000], subjects=subs_txt[:6000])
    pages: list[tuple[int, object]] = []
    try:
        for f, data in files:
            pages += _report_images(f, data, first, last) if f["mime"] == "application/pdf" else \
                [(len(pages) + 1, _report_images(f, data, 1, 1)[0][1])]
    except Exception:
        raise ApiError(422, "bad_file", "This report could not be opened.")
    if not pages:
        raise ApiError(422, "no_pages", "No pages in the chosen range.")
    batches = [pages[i:i + 2] for i in range(0, len(pages), 2)]

    def read(batch):
        content = [{"type": "text", "text": prompt + f"\n\nThe pages below are report pages {', '.join(str(n) for n, _ in batch)}."}]
        content += [{"type": "image_url", "image_url": {"url": ai.img_data_url(img)}} for _, img in batch]
        return ai.chat(p, p.vision_model, [{"role": "user", "content": content}], max_tokens=6000, timeout=170)
    try:
        with ThreadPoolExecutor(max_workers=4) as ex:
            outs = list(ex.map(read, batches))
    except ai.AIUnavailable as e:
        raise ApiError(502, "ai_failed", f"The AI could not read the report: {e}")
    model, entries, page_info, notes, report_no = None, [], [], [], None
    for out in outs:
        record_usage(call, out.get("usage"))
        model = out["model"]
        d = out["data"] if isinstance(out["data"], dict) else {}
        entries += [e for e in (d.get("entries") or []) if isinstance(e, dict)]
        page_info += [x for x in (d.get("pages") or []) if isinstance(x, dict)]
        if d.get("notes"):
            notes.append(str(d["notes"])[:500])
        report_no = report_no or (str(d.get("report_no"))[:80] if d.get("report_no") else None)
    # entries -> blocks
    blocks: dict[tuple[str, str], list[dict]] = {}
    unmatched, disagree = [], []
    for e in entries:
        t = tests.get(str(e.get("test") or "").strip().upper()) or tests.get(str(e.get("test") or "").strip())
        s = subs.get(str(e.get("subject") or "").strip())
        if not t or not s or (str(t["id"]), s["key"]) not in applicable:
            unmatched.append({"test": e.get("test"), "printed": str(e.get("printed") or "")[:120], "location": str(e.get("location") or "")[:60]})
            continue
        keys = {q["key"] for q in t["parameters"]}
        vals = {k: _num(v) for k, v in (e.get("values") or {}).items() if k in keys and _num(v) is not None} \
            if isinstance(e.get("values"), dict) else {}
        outcome = e.get("outcome") if e.get("outcome") in ("pass", "fail") else None
        if not vals and not outcome:
            continue
        rows = blocks.setdefault((str(t["id"]), s["key"]), [])
        rows.append({"seq": len(rows) + 1, "location": str(e.get("location") or "")[:100] or None, "vals": vals, "outcome": outcome,
                     "file_id": None, "notes": None, "contractor_result": e.get("contractor_result"), "printed": e.get("printed")})
    # where ComMach and the contractor judge a row differently
    from . import qual
    sub_by_key = {s["key"]: s for s in g["subjects"]}
    test_by_id = {str(t["id"]): t for t in g["tests"]}
    for (tid_, skey), rows in blocks.items():
        t, s = test_by_id[tid_], sub_by_key[skey]
        for r in rows:
            mine = qual.evaluate_row(t, s, r)["status"]
            theirs = str(r.get("contractor_result") or "").lower()
            theirs = "pass" if theirs in ("pass", "yes", "comply", "complies", "ok") else "fail" if theirs in ("fail", "no", "does not comply", "not ok") else None
            if theirs and mine in ("pass", "fail") and theirs != mine:
                disagree.append({"test": t["code"], "subject": s["code"], "location": r["location"], "commach": mine, "report": theirs})
    result = {"blocks": [{"test_id": k[0], "subject": k[1], "rows": v} for k, v in blocks.items()],
              "unmatched": unmatched[:200], "disagree": disagree[:100], "pages": page_info, "report_no": report_no,
              "notes": " ".join(notes)[:2000], "pages_read": len(pages),
              "fields": {f"{test_by_id[k[0]]['code']}|{sub_by_key[k[1]]['code']}|{r['seq']}|{q}": v
                         for k, rows in blocks.items() for r in rows for q, v in r["vals"].items()}}
    s = store_suggestion(call, "qual_report", p, model or p.vision_model, result,
                         file_id=str(files[0][0]["id"]), input_sha=files[0][0].get("sha256"))
    return {"suggestion": s, **{k: v for k, v in result.items() if k != "fields"}}


# ================================================================== smoke study videos
SMOKE_FRAMES_PROMPT = """You review frames of an airflow visualisation (smoke study) video filmed for a GMP pharmaceutical
requalification. What the video should show: {expected}

Each image below is one frame; its time in seconds is given before it. For each frame say what is filmed, what the smoke does
and whether the camera is steady, using only what you can see. Read any text that is visible: room or equipment codes, labels,
nameplates (manufacturer, model, serial), title cards, dates, and pressure gauge readings (number and unit). Do not guess
what is not visible; a moving camera or a view filled with fog cannot show the direction of flow.

Return JSON only:
{{"frames": [{{"t": 12.5, "location": "diffuser|return|door_gap|filter_face|work_zone|work_surface|front_opening|critical_point|corner|equipment|ceiling|floor|wall|label|title|other",
   "smoke": "none|light_streams|dense_fog", "direction": "down|up|outwards|towards_return|towards_opening|horizontal|turbulent_mixing|stagnant|reverse|into_room|unclear",
   "camera": "steady|moving", "note": "one short sentence"}}],
 "text_read": [{{"t": 12.5, "kind": "room_code|equipment_label|nameplate|title|date|gauge|other", "text": "as printed",
   "manufacturer": "if a nameplate or label names one", "value": null, "unit": "Pa"}}]}}"""

SMOKE_REVIEW_PROMPT = """You are a GMP qualification reviewer. From the frame-by-frame observations of a smoke study video, build the
review. Study type: {study}. What the video should show: {expected}
The test being reviewed: {test}. Subject: {subject}. Result recorded for it by the company: {recorded}.

Checklist items (use these keys): {checklist}
Technique items (use these keys): {technique}

Rules: a checklist item is "shown_ok" only when steady frames clearly show the expected behaviour at that point;
"shown_concern" when frames show turbulence, reverse or stagnant flow, smoke not reaching a return, flow in the wrong direction
or smoke escaping; "not_assessable" when the point is filmed but the camera moves, the view is filled with fog or the direction
cannot be seen; "not_filmed" when the point does not appear. Cite the times as evidence (for example "1:36-1:51").
overall: "consistent" when everything needed is shown and fits the expected behaviour, "questions" when something is a concern
or missing, "not_assessable" when the video cannot support a conclusion. Write the summary for the QA reviewer, plainly, in
three to six sentences: what was filmed, what can and cannot be concluded, what to ask the contractor to redo.

Observations (t in seconds):
{observations}

Return JSON only:
{{"segments": [{{"from": 0, "to": 14, "location": "diffuser", "observation": "...", "assessable": true, "concern": false}}],
 "checklist": [{{"key": "...", "status": "shown_ok|shown_concern|not_assessable|not_filmed", "evidence": "0:20-0:30", "note": "..."}}],
 "technique": [{{"key": "...", "ok": true, "note": "..."}}],
 "overall": "consistent|questions|not_assessable", "summary": "..."}}"""


def run_video_review(call: Call, *, study: str, data: bytes, test: dict, subject: dict, recorded: str) -> dict:
    """Frames -> observations (vision, 6 frames a call) -> timeline and checklist (text). Returns the review and the
    frames (t, jpeg) so the caller can keep stills of the timeline."""
    from concurrent.futures import ThreadPoolExecutor

    from PIL import Image

    from . import smoke
    p = provider_for(call, "ai_certificate")
    if not smoke.ffmpeg_ok():
        raise ApiError(503, "no_video_tools", "Video tools are not installed on this server.")
    try:
        duration, frames = smoke.frames(data)
    except Exception:
        raise ApiError(422, "bad_file", "This video could not be read.")
    expected = smoke.EXPECTED[study]
    prompt = SMOKE_FRAMES_PROMPT.format(expected=expected)
    batches = [frames[i:i + 6] for i in range(0, len(frames), 6)]

    def look(batch):
        content = [{"type": "text", "text": prompt}]
        for t, jpg in batch:
            content.append({"type": "text", "text": f"Frame at t = {t:.1f} s ({smoke.fmt_t(t)})"})
            content.append({"type": "image_url", "image_url": {"url": ai.img_data_url(Image.open(io.BytesIO(jpg)))}})
        return ai.chat(p, p.vision_model, [{"role": "user", "content": content}], max_tokens=3000, timeout=170)
    try:
        with ThreadPoolExecutor(max_workers=4) as ex:
            outs = list(ex.map(look, batches))
    except ai.AIUnavailable as e:
        raise ApiError(502, "ai_failed", f"The AI could not review the video: {e}")
    obs, text_read, model = [], [], None
    for out in outs:
        record_usage(call, out.get("usage"))
        model = out["model"]
        d = out["data"] if isinstance(out["data"], dict) else {}
        obs += [f for f in (d.get("frames") or []) if isinstance(f, dict)]
        text_read += [x for x in (d.get("text_read") or []) if isinstance(x, dict) and x.get("text")]
    obs.sort(key=lambda f: float(f.get("t") or 0))
    lines = "\n".join(f"t={float(f.get('t') or 0):.1f} [{f.get('location')}] smoke={f.get('smoke')} direction={f.get('direction')} "
                      f"camera={f.get('camera')}: {str(f.get('note') or '')[:200]}" for f in obs)
    review_prompt = SMOKE_REVIEW_PROMPT.format(
        study=study.replace("_", " "), expected=expected, test=f"{test['code']} {test['name']}",
        subject=f"{subject['code']} {subject.get('name_en') or ''} ({subject.get('role')})", recorded=recorded or "not recorded yet",
        checklist="; ".join(f"{k} = {v}" for k, v in smoke.CHECKLIST[study]),
        technique="; ".join(f"{k} = {v}" for k, v in smoke.TECHNIQUE), observations=lines[:24000])
    try:
        out = ai.chat(p, p.text_model, [{"role": "user", "content": review_prompt}], max_tokens=4000, timeout=170)
    except ai.AIUnavailable as e:
        raise ApiError(502, "ai_failed", f"The AI could not review the video: {e}")
    record_usage(call, out.get("usage"))
    review = smoke.clean_review(out["data"] if isinstance(out["data"], dict) else {}, study, [t for t, _ in frames])
    review.update({"duration_s": round(duration, 1), "frames_used": len(frames), "model": f"{model} / {out['model']}",
                   "text_read": text_read[:40], "observations": obs[:80]})
    return {"review": review, "frames": frames}
