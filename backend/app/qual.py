"""Qualification: who is tested (subjects), which tests apply, how many locations, the acceptance limits, and the
evaluation of the results. The standard protocol library is at the end.

Subjects of a qualification task, from the task's asset (the "root"):
  - the root itself, at its role (system, e.g. an AHU or a compressor; or equipment, e.g. a LAF unit or a cold room);
  - its child assets that are filters, points of use or equipment;
  - the rooms it serves (room_specs.served_by), and the terminal filters located in those rooms.
A test applies to the subjects of its level; a room test can be limited to some grades or to unidirectional zones.

Criteria of a parameter (all limits inclusive):
  {"mode": "fixed", "low": x, "high": y}
  {"mode": "grade", "by_grade": {"A": {"high": 3520}, ...}}        grade of the room (filters: their room; equipment: A)
  {"mode": "room", "low_field": "design_ach"} / {"low_field": "dp_min", "high_field": "dp_max"} / temp / rh ranges
  {"mode": "asset_range"}                                          the asset's own range_min .. range_max
  {"mode": "pct_of", "ref": "design", "minus": 10, "plus": 10}     within ±% of another value of the same row
A limit that resolves to nothing makes the value informative only.
"""
from __future__ import annotations

import math

ROLES = ("system", "room", "filter", "equipment", "point")
GRADES = ("A", "B", "C", "D", "CNC", "none")

# EU GMP Annex 1 (2022) Table 1: maximum airborne particles per m³ (≥0.5 µm, ≥5.0 µm). None: not specified.
PARTICLES = {
    "at_rest": {"A": (3520, None), "B": (3520, None), "C": (352000, 2930), "D": (3520000, 29300)},
    "in_operation": {"A": (3520, None), "B": (352000, 2930), "C": (3520000, 29300)},
}
# EU GMP Annex 1 (2022) Table 2: action limits for viable air samples, CFU/m³ (A: no growth).
VIABLE_AIR = {"A": 1, "B": 10, "C": 100, "D": 200}
# Maximum requalification interval for particle classification, months (Annex 1 §4.31).
MAX_MONTHS = {"A": 6, "B": 6, "C": 12, "D": 12}

# ISO 14644-1:2015 Table A.1: minimum number of sampling locations by cleanroom area (m², up to and including).
ISO_LOCATIONS = [(2, 1), (4, 2), (6, 3), (8, 4), (10, 5), (24, 6), (28, 7), (32, 8), (36, 9), (52, 10), (56, 11), (64, 12),
                 (68, 13), (72, 14), (76, 15), (104, 16), (108, 17), (116, 18), (148, 19), (156, 20), (192, 21), (232, 22),
                 (276, 23), (352, 24), (436, 25), (636, 26), (1000, 27)]


def iso_locations(area: float | None) -> int | None:
    if not area or area <= 0:
        return None
    for limit, n in ISO_LOCATIONS:
        if area <= limit:
            return n
    return math.ceil(27 * area / 1000)


def required_locations(test: dict, subj: dict) -> tuple[int, str | None]:
    """(minimum rows, warning)."""
    if test["locations"] == "fixed":
        return test["n_locations"] or 1, None
    if test["locations"] == "iso14644":
        n = iso_locations((subj.get("room") or {}).get("area_m2"))
        return (n, None) if n else (1, "area_missing")
    return 1, None


def applies(test: dict, subj: dict) -> bool:
    if test["level"] != subj["role"]:
        return False
    if subj["role"] in ("room", "filter"):
        g = subj.get("grade") or "none"
        if test["grades"] and g not in test["grades"]:
            return False
        if test["unidirectional_only"] and not (subj.get("room") or {}).get("unidirectional"):
            return False
    return True


def _num(x):
    try:
        return None if x is None or x == "" else float(x)
    except (TypeError, ValueError):
        return None


def limits(param: dict, test: dict, subj: dict, row: dict | None = None) -> tuple[float | None, float | None]:
    c = param.get("criteria") or {}
    m = c.get("mode")
    if m == "fixed":
        return _num(c.get("low")), _num(c.get("high"))
    if m == "grade":
        g = (c.get("by_grade") or {}).get(subj.get("grade") or "none") or {}
        return _num(g.get("low")), _num(g.get("high"))
    if m == "room":
        r = subj.get("room") or {}
        return _num(r.get(c.get("low_field"))) if c.get("low_field") else None, \
            _num(r.get(c.get("high_field"))) if c.get("high_field") else None
    if m == "asset_range":
        a = subj.get("asset") or {}
        return _num(a.get("range_min")), _num(a.get("range_max"))
    if m == "pct_of" and row is not None:
        ref = _num((row.get("vals") or {}).get(c.get("ref")))
        if ref is None:
            return None, None
        return ref * (1 - (_num(c.get("minus")) or 0) / 100), ref * (1 + (_num(c.get("plus")) or 0) / 100)
    return None, None


def check(v, lo, hi) -> str:
    if v is None:
        return "missing"
    if lo is None and hi is None:
        return "info"
    return "pass" if (lo is None or v >= lo - 1e-12) and (hi is None or v <= hi + 1e-12) else "fail"


def evaluate_row(test: dict, subj: dict, row: dict) -> dict:
    """{status, params: {key: {value, low, high, status}}}."""
    out: dict = {"params": {}}
    if test["result_type"] in ("passfail", "visual"):
        st = row.get("outcome") or "missing"
        if st != "missing" and test["evidence"] == "required" and not row.get("file_id"):
            st = "evidence_missing"
        out["status"] = st
    else:
        sts = []
        for p in test["parameters"]:
            v = _num((row.get("vals") or {}).get(p["key"]))
            lo, hi = limits(p, test, subj, row)
            s = check(v, lo, hi)
            if s == "missing" and p.get("optional"):
                s = "info"
            out["params"][p["key"]] = {"value": v, "low": lo, "high": hi, "status": s}
            sts.append(s)
        if test["evidence"] == "required" and not row.get("file_id") and "missing" not in sts:
            sts.append("evidence_missing")
        out["status"] = "fail" if "fail" in sts else "missing" if "missing" in sts else \
            "evidence_missing" if "evidence_missing" in sts else "pass"
    return out


def evaluate_block(test: dict, subj: dict, rows: list[dict]) -> dict:
    """One test on one subject: every location row evaluated, and the block status."""
    need, warn = required_locations(test, subj)
    evs = [evaluate_row(test, subj, r) for r in rows]
    filled = [e for e, r in zip(evs, rows) if not _empty(test, r)]
    if any(e["status"] == "fail" for e in evs):
        st = "fail"
    elif not filled:
        st = "missing" if test["required"] else "skipped"
    elif len(filled) < need:
        st = "too_few_locations"
    elif any(e["status"] in ("missing", "evidence_missing") for e in filled):
        st = next(e["status"] for e in filled if e["status"] in ("missing", "evidence_missing"))
    else:
        st = "pass"
    return {"status": st, "required_locations": need, "warning": warn, "rows": evs}


def _empty(test: dict, r: dict) -> bool:
    if test["result_type"] in ("passfail", "visual"):
        return not r.get("outcome") and not r.get("file_id")
    return all(_num(v) is None for v in (r.get("vals") or {}).values())


def verdict(blocks: list[dict]) -> str | None:
    """pass / fail, or None while required results are missing."""
    sts = [b["status"] for b in blocks]
    if "fail" in sts:
        return "fail"
    if any(s in ("missing", "too_few_locations", "evidence_missing") for s in sts):
        return None
    return "pass"


def max_interval_months(grades: list[str]) -> int | None:
    m = [MAX_MONTHS[g] for g in grades if g in MAX_MONTHS]
    return min(m) if m else None


# ================================================================== standard protocol library
def _p(key, name, unit, **criteria):
    return {"key": key, "name": name, "unit": unit, "criteria": criteria or {}}


def _grade_particles(state: str, idx: int) -> dict:
    return {"mode": "grade", "by_grade": {g: ({"high": v[idx]} if v[idx] is not None else {}) for g, v in PARTICLES[state].items()}}


def _t(code, name, level, params=(), **kw):
    return {"code": code, "name": name, "level": level, "parameters": list(params), "state": kw.get("state"),
            "grades": kw.get("grades", []), "unidirectional_only": kw.get("uni", False), "locations": kw.get("loc", "one"),
            "n_locations": kw.get("n"), "result_type": kw.get("rt", "values"), "evidence": kw.get("ev", "none"),
            "method_ref": kw.get("ref"), "required": kw.get("req", True), "notes": kw.get("notes"), "name_ar": kw.get("ar")}


PC_PARAMS = lambda state: [  # noqa: E731
    {"key": "p05", "name": "≥0.5 µm", "unit": "/m³", "criteria": _grade_particles(state, 0)},
    {"key": "p50", "name": "≥5.0 µm", "unit": "/m³", "criteria": _grade_particles(state, 1)},
]
AIR_PARTICLES = [_p("p01", "0.1–0.5 µm", "/m³", mode="fixed", high=400000), _p("p05", "0.5–1.0 µm", "/m³", mode="fixed", high=6000),
                 _p("p10", "1.0–5.0 µm", "/m³", mode="fixed", high=100)]

LIBRARY = [
    {"code": "QP-HVAC", "system_type": "hvac", "title": "HVAC requalification – AHU and the rooms it serves",
     "title_ar": "إعادة تأهيل نظام التكييف – وحدة مناولة الهواء والغرف التي تخدمها",
     "method_ref": "EU GMP Annex 1 (2022) §4.25–4.36; Annex 15; ISO 14644-1/-2/-3", "interval": (12, "month"),
     "description": "Periodic requalification of an air handling unit and its classified rooms. Particle limits follow the room "
                    "grade (Annex 1 Table 1); air changes, pressure, temperature and humidity follow each room's design data.",
     "tests": [
         _t("AHU-VOL", "Supply air volume against design", "system",
            [_p("measured", "Measured", "m³/h", mode="pct_of", ref="design", minus=10, plus=10), _p("design", "Design", "m³/h")],
            ref="ISO 14644-3 B.4", notes="Within ±10 % of the design volume."),
         _t("AHU-FDP", "Filter differential pressures within range", "system", rt="passfail",
            notes="Pre, bag and HEPA stages within the manufacturer's clean/change range."),
         _t("AHU-ALM", "Alarms and BMS readings verified", "system", rt="passfail"),
         _t("RM-ACH", "Air changes per hour", "room", [_p("ach", "Air changes", "/h", mode="room", low_field="design_ach")],
            grades=["B", "C", "D", "CNC"], ref="ISO 14644-3 B.4", notes="At least the room's design value."),
         _t("RM-VEL", "Unidirectional airflow velocity", "room", [_p("v", "Velocity", "m/s", mode="fixed", low=0.36, high=0.54)],
            grades=["A"], uni=True, loc="free", ref="EU GMP Annex 1 §4.27; ISO 14644-3 B.4",
            notes="Measured at working height; 0.36–0.54 m/s unless justified in the CCS."),
         _t("RM-DP", "Pressure difference to the adjacent room", "room",
            [_p("dp", "Pressure difference", "Pa", mode="room", low_field="dp_min", high_field="dp_max")],
            grades=["A", "B", "C", "D", "CNC"], loc="free", ref="EU GMP Annex 1 §4.29; ISO 14644-3 B.5",
            notes="One row per adjacent room (name the lower-pressure room as the location); within the room's accepted range."),
         _t("RM-PC-R", "Particle classification – at rest", "room", PC_PARAMS("at_rest"), state="at_rest",
            grades=["A", "B", "C", "D"], loc="iso14644", ev="optional", ref="ISO 14644-1:2015; EU GMP Annex 1 Table 1",
            notes="Average of each location against the grade limit; locations per ISO 14644-1 Table A.1."),
         _t("RM-PC-O", "Particle classification – in operation", "room", PC_PARAMS("in_operation"), state="in_operation",
            grades=["A", "B", "C"], loc="iso14644", ev="optional", ref="ISO 14644-1:2015; EU GMP Annex 1 Table 1"),
         _t("RM-REC", "Recovery (100:1)", "room", [_p("min", "Recovery time", "min", mode="fixed", high=20)],
            grades=["B", "C", "D"], ref="ISO 14644-3 B.12; EU GMP Annex 1 §4.32", notes="Guidance: 15–20 minutes."),
         _t("RM-SMOKE", "Airflow visualisation (smoke study)", "room", rt="visual", ev="required", grades=["A", "B"],
            state="in_operation", ref="EU GMP Annex 1 §4.20; ISO 14644-3 B.7",
            notes="Video of the smoke study at critical points and interventions; unidirectional, no backflow into the critical zone. "
                  "Recording: room code and date on camera at the start; steady camera at each point for 10 s or more; light smoke, "
                  "not a fog; every diffuser, return and closed door gap; keep the raw, unedited file."),
         _t("RM-TEMP", "Temperature", "room", [_p("t", "Temperature", "°C", mode="room", low_field="temp_low", high_field="temp_high")],
            grades=["A", "B", "C", "D", "CNC"], loc="free", ref="ISO 14644-3 B.8"),
         _t("RM-RH", "Relative humidity", "room", [_p("rh", "Humidity", "%RH", mode="room", low_field="rh_low", high_field="rh_high")],
            grades=["A", "B", "C", "D", "CNC"], loc="free", ref="ISO 14644-3 B.9"),
         _t("FLT-LEAK", "Terminal HEPA filter integrity (scan test)", "filter",
            [_p("pen", "Max. local penetration", "%", mode="fixed", high=0.01)], ev="optional",
            ref="ISO 14644-3 B.6; EU GMP Annex 1 §4.30", notes="PAO/DOP aerosol scan; no leak above 0.01 % of upstream concentration."),
     ]},
    {"code": "QP-LAF", "system_type": "laf", "title": "LAF unit / dispensing booth requalification",
     "title_ar": "إعادة تأهيل وحدة التدفق الهوائي الطبقي / كابينة الوزن",
     "method_ref": "EU GMP Annex 1 (2022); ISO 14644-1/-3", "interval": (6, "month"),
     "description": "Unidirectional airflow equipment providing a Grade A zone.",
     "tests": [
         _t("EQ-VEL", "Downflow velocity and uniformity", "equipment", [_p("v", "Velocity", "m/s", mode="fixed", low=0.36, high=0.54)],
            loc="fixed", n=9, ref="EU GMP Annex 1 §4.27; ISO 14644-3 B.4"),
         _t("EQ-PC", "Particle count in the work zone (Grade A)", "equipment",
            [_p("p05", "≥0.5 µm", "/m³", mode="fixed", high=3520), _p("p50", "≥5.0 µm", "/m³", mode="fixed")],
            loc="fixed", n=3, state="at_rest", ev="optional", ref="ISO 14644-1:2015; EU GMP Annex 1 Table 1"),
         _t("EQ-SMOKE", "Airflow visualisation (smoke study)", "equipment", rt="visual", ev="required",
            ref="EU GMP Annex 1 §4.20", notes="Unidirectional flow over the work surface; no turbulence or backflow. Recording: unit "
                                              "code and date on camera; steady side view across the flow; light smoke across the whole "
                                              "filter face, the front opening and around an object; keep the raw, unedited file."),
         _t("EQ-ALM", "Airflow alarm and indicators", "equipment", rt="passfail"),
         _t("EQ-LUX", "Lighting at the work surface", "equipment", [_p("lux", "Illuminance", "lux", mode="fixed", low=500)], req=False),
         _t("EQ-NOISE", "Noise level", "equipment", [_p("db", "Noise", "dB(A)", mode="fixed", high=65)], req=False),
         _t("FLT-LEAK", "HEPA filter integrity (scan test)", "filter", [_p("pen", "Max. local penetration", "%", mode="fixed", high=0.01)],
            ev="optional", ref="ISO 14644-3 B.6"),
     ]},
    {"code": "QP-AIR", "system_type": "compressed_air", "title": "Compressed air requalification (points of use)",
     "title_ar": "إعادة تأهيل الهواء المضغوط (نقاط الاستخدام)",
     "method_ref": "ISO 8573-1:2010 class 2:2:1; ISO 8573-2/-3/-4/-7", "interval": (12, "month"),
     "description": "Product-contact compressed air at each point of use. Default purity class 2:2:1 (particles : water : oil).",
     "tests": [
         _t("SYS-P", "Distribution pressure", "system", [_p("bar", "Pressure", "bar", mode="fixed", low=6, high=8)], req=False),
         _t("PT-PART", "Solid particles (ISO 8573-1 class 2)", "point", AIR_PARTICLES, ev="optional", ref="ISO 8573-4"),
         _t("PT-DEW", "Pressure dew point (class 2)", "point", [_p("pdp", "Pressure dew point", "°C", mode="fixed", high=-40)], ref="ISO 8573-3"),
         _t("PT-OIL", "Total oil (class 1)", "point", [_p("oil", "Total oil", "mg/m³", mode="fixed", high=0.01)], ref="ISO 8573-2/-5"),
         _t("PT-MICRO", "Viable microorganisms", "point", [_p("cfu", "Count", "CFU/m³", mode="fixed", high=100)], ref="ISO 8573-7",
            notes="Set the limit to the grade of the room where the air is used (A <1, B 10, C 100, D 200 CFU/m³)."),
     ]},
    {"code": "QP-N2", "system_type": "nitrogen", "title": "Nitrogen requalification (points of use)",
     "title_ar": "إعادة تأهيل النيتروجين (نقاط الاستخدام)",
     "method_ref": "Ph. Eur. Nitrogen (1247); ISO 8573-1", "interval": (12, "month"),
     "tests": [
         _t("PT-PUR", "Purity (assay)", "point", [_p("n2", "Nitrogen", "% v/v", mode="fixed", low=99.5)], ref="Ph. Eur. 1247"),
         _t("PT-O2", "Oxygen", "point", [_p("o2", "Oxygen", "ppm", mode="fixed", high=50)], req=False, ref="Ph. Eur. 1247 (low-oxygen)"),
         _t("PT-H2O", "Water (dew point)", "point", [_p("pdp", "Pressure dew point", "°C", mode="fixed", high=-40)]),
         _t("PT-OIL", "Total oil", "point", [_p("oil", "Total oil", "mg/m³", mode="fixed", high=0.01)]),
         _t("PT-PART", "Solid particles", "point", AIR_PARTICLES, ev="optional"),
         _t("PT-MICRO", "Viable microorganisms", "point", [_p("cfu", "Count", "CFU/m³", mode="fixed", high=100)]),
     ]},
    {"code": "QP-PS", "system_type": "pure_steam", "title": "Pure steam requalification (points of use)",
     "title_ar": "إعادة تأهيل البخار النقي (نقاط الاستخدام)",
     "method_ref": "EN 285 §13.3; Ph. Eur. Water for injections (condensate)", "interval": (12, "month"),
     "tests": [
         _t("PT-NCG", "Non-condensable gases", "point", [_p("ncg", "Non-condensable gases", "% v/v", mode="fixed", high=3.5)], ref="EN 285 §13.3.2"),
         _t("PT-SH", "Superheat", "point", [_p("sh", "Superheat", "°C", mode="fixed", high=25)], ref="EN 285 §13.3.3"),
         _t("PT-DRY", "Dryness", "point", [_p("dry", "Dryness value", "", mode="fixed", low=0.95)], ref="EN 285 §13.3.4",
            notes="0.9 is accepted for loads without metal."),
         _t("PT-COND", "Condensate conductivity", "point", [_p("us", "Conductivity at 25 °C", "µS/cm", mode="fixed", high=1.3)], ref="Ph. Eur. WFI"),
         _t("PT-TOC", "Condensate TOC", "point", [_p("toc", "TOC", "ppb", mode="fixed", high=500)], ref="Ph. Eur. 2.2.44"),
         _t("PT-BET", "Condensate bacterial endotoxins", "point", [_p("eu", "Endotoxin", "EU/mL", mode="fixed", high=0.25)], ref="Ph. Eur. 2.6.14"),
     ]},
    {"code": "QP-MAP", "system_type": "mapping", "title": "Temperature mapping – storage area or chamber",
     "title_ar": "توزيع الحرارة – منطقة تخزين أو غرفة",
     "method_ref": "WHO TRS 961 Annex 9 Suppl. 8; USP <1079.4>", "interval": (12, "month"),
     "description": "Minimum and maximum at each logger location against the storage range of the asset (its measuring range).",
     "tests": [
         _t("MAP-T", "Temperature at each logger location", "equipment",
            [_p("tmin", "Minimum", "°C", mode="asset_range"), _p("tmax", "Maximum", "°C", mode="asset_range")], loc="free", ev="optional"),
         _t("MAP-HS", "Hot and cold spots identified, monitoring probes placed", "equipment", rt="passfail", ev="optional"),
         _t("MAP-DOOR", "Door-opening and power-failure recovery", "equipment", rt="passfail", req=False),
     ]},
]

# Asset classes used by qualification (added to a company when it loads the library).
CLASSES = [
    ("AHU", "Air handling unit", "وحدة مناولة الهواء", "utility", "system"),
    ("HEPA", "Terminal HEPA filter", "فلتر HEPA طرفي", "facility", "filter"),
    ("LAF", "Laminar airflow unit / booth", "وحدة تدفق هوائي طبقي / كابينة", "equipment", "equipment"),
    ("POU", "Point of use (air, gas, steam)", "نقطة استخدام (هواء، غاز، بخار)", "utility", "point"),
    ("N2GEN", "Nitrogen generator", "مولد نيتروجين", "utility", "system"),
    ("PSG", "Pure steam generator", "مولد بخار نقي", "utility", "system"),
]
