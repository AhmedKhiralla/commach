"""System risk assessment (HVAC and the rooms it serves, LAF units, compressed air, nitrogen, pure steam, storage areas).

A system is assessed by its failure modes (FMEA): what can go wrong, its effect on product, the cause, the routine
controls, and the requalification tests that would find it. Each failure mode is scored severity x occurrence x
detectability (1-5 each, RPN 1-125). From the failure modes and the grades of the rooms served ComMach proposes:

  criticality  grade A/B served, or a severity-5 failure -> critical; grade C/D served, a severity >= 4 failure or an
               RPN >= 18 -> major; otherwise minor
  interval     the EU GMP Annex 1 §4.31 maximum for the grades served (A/B 6 months, C/D 12) or 12 months for utilities
               and equipment (24 for HVAC serving only CNC areas); 6 months when a failure mode reaches RPN 48, and
               halved (not below 3 months) when a failure mode has occurrence 4 or more

and checks coverage: every significant failure mode (severity >= 4 or RPN >= 18) must be found by a test of the
protocol, or say how else it is controlled; protocol tests that no failure mode needs are listed for review.
"""
from __future__ import annotations

SIGNIFICANT_RPN = 18
HIGH_RPN = 48

SCALE = {
    "severity": {
        5: "Contamination of exposed sterile product (grade A/B), or a product-contact utility out of specification without detection",
        4: "Product quality affected: exposed product in grade C/D, or a product-contact utility",
        3: "GMP environment affected; deviation, product unlikely affected",
        2: "Minor GMP effect: efficiency or comfort only",
        1: "No GMP effect",
    },
    "occurrence": {
        5: "Failed at two of the last three requalifications, or known to be unstable",
        4: "Failed once in the last three requalifications, or an adverse trend toward the limit",
        3: "Occasional excursions seen in routine monitoring",
        2: "Rare; stable history",
        1: "Never seen; robust design",
    },
    "detectability": {
        5: "Not detectable before product is affected; found only by chance",
        4: "Found only at the next requalification",
        3: "Found by periodic routine checks (environmental monitoring, weekly or monthly readings)",
        2: "Found the same day (daily readings, BMS trend review)",
        1: "Found at once (continuous monitoring with an alarm)",
    },
}


def _m(key, mode, effect, cause, controls, tests, s, o, d, contam=False):
    return {"key": key, "mode": mode, "effect": effect, "cause": cause, "controls": controls, "tests": tests,
            "severity": s, "occurrence": o, "detectability": d, "contam": contam}


LIBRARY = {
    "hvac": [
        _m("dp", "Loss or reversal of the room pressure cascade", "Air and contaminants flow from less clean to cleaner rooms; cross-contamination between products",
           "Fan or damper fault, door seals, filter loading, room changes", "Room pressure gauges read each shift; BMS pressure alarms", ["RM-DP"], 4, 2, 2, True),
        _m("leak", "Terminal HEPA filter leak or frame bypass", "Unfiltered air enters the room over exposed product",
           "Filter damage, gasket ageing, poor installation after maintenance", "None between requalifications", ["FLT-LEAK"], 4, 2, 5, True),
        _m("ach", "Supply air volume or air changes below design", "Slower dilution and removal of airborne contamination",
           "Filter loading, fan belt wear, damper drift", "AHU filter pressure gauges; fan status on BMS", ["AHU-VOL", "RM-ACH"], 3, 2, 3),
        _m("vel", "Unidirectional airflow velocity out of range", "Loss of first-air protection over critical operations",
           "Filter loading, fan control drift", "Velocity alarm where fitted", ["RM-VEL"], 4, 2, 4, True),
        _m("part", "Airborne particles above the grade limits", "Particle and microbial load on exposed product",
           "Leaks, high occupancy, poor practices, insufficient air changes", "Environmental monitoring by QC (particles and viable)",
           ["RM-PC-R", "RM-PC-O"], 4, 2, 3, True),
        _m("rec", "Slow recovery after a contamination event", "Contamination lingers after interventions or door openings",
           "Low air changes, poor air distribution", "None between requalifications", ["RM-REC"], 3, 2, 4),
        _m("flow", "Disturbed airflow at critical points (turbulence, dead zones, reverse flow)", "Contamination carried onto exposed product",
           "Equipment or layout changes, blocked returns", "Change control on layout and equipment changes", ["RM-SMOKE"], 4, 2, 4, True),
        _m("th", "Room temperature or humidity out of range", "Degradation of sensitive or hygroscopic products; operator comfort and shedding",
           "Cooling or heating coil faults, control drift, season", "BMS temperature and humidity alarms; daily records", ["RM-TEMP", "RM-RH"], 3, 3, 2),
        _m("ahu", "AHU filters overloaded or damaged", "Reduced air volume; load passed to the terminal filters",
           "Missed filter changes", "Preventive filter changes; filter pressure gauges", ["AHU-FDP"], 2, 3, 2),
        _m("alm", "Alarms or BMS readings not working", "Excursions go unnoticed", "Sensor drift, configuration changes",
           "Calibration of the sensors", ["AHU-ALM"], 3, 2, 4),
    ],
    "laf": [
        _m("vel", "Downflow velocity out of range or not uniform", "Loss of grade A protection over open product",
           "Filter loading, fan control drift", "Airflow alarm on the unit", ["EQ-VEL"], 5, 2, 3, True),
        _m("leak", "HEPA filter leak or frame bypass", "Unfiltered air over open product", "Filter damage, gasket ageing",
           "None between requalifications", ["FLT-LEAK"], 5, 2, 5, True),
        _m("part", "Grade A particle limits exceeded in the work zone", "Particle and microbial load on open product",
           "Leaks, disturbed airflow, poor practices", "Environmental monitoring by QC during use", ["EQ-PC"], 5, 2, 3, True),
        _m("flow", "Airflow disturbed in the work zone", "Contamination carried onto open product", "Equipment placed in the zone, room drafts",
           "Operator training; layout control", ["EQ-SMOKE"], 4, 2, 4, True),
        _m("alm", "Airflow alarm or indicators not working", "A loss of airflow goes unnoticed", "Sensor or indicator failure",
           "Daily pre-use check", ["EQ-ALM"], 3, 2, 3),
        _m("ergo", "Lighting or noise out of range", "Operator errors and fatigue", "Lamp ageing, fan wear", "None", ["EQ-LUX", "EQ-NOISE"], 2, 2, 3),
    ],
    "compressed_air": [
        _m("part", "Solid particles above the specified class", "Particles on product or product-contact surfaces",
           "Filter failure, pipe corrosion", "Filter pressure gauges; filter changes", ["PT-PART"], 4, 2, 4),
        _m("water", "Pressure dew point too high (water in the lines)", "Condensation and microbial growth in the lines; wet product",
           "Dryer fault, overload", "Dew point display on the dryer", ["PT-DEW"], 4, 3, 2),
        _m("oil", "Oil carry-over", "Oil on product or product-contact surfaces", "Compressor wear (oil-lubricated), filter saturation",
           "Oil-free compressor; activated carbon filter changes", ["PT-OIL"], 4, 2, 4),
        _m("micro", "Microbial contamination of the air", "Microbial contamination of product", "Water in the lines, dead legs, filter failure",
           "Sterile point-of-use filters where required", ["PT-MICRO"], 4, 2, 4),
        _m("press", "Distribution pressure too low", "Equipment malfunction; process interruption", "Compressor or regulator fault, leaks",
           "Pressure gauges and low-pressure alarm", ["SYS-P"], 2, 2, 1),
    ],
    "nitrogen": [
        _m("pur", "Purity too low / oxygen too high", "Oxidation of sensitive product; inerting fails", "Generator membrane or sieve ageing",
           "Online oxygen analyser with alarm", ["PT-PUR", "PT-O2"], 4, 2, 2),
        _m("water", "Water content too high", "Moisture-sensitive product affected", "Dryer or generator fault", "Dew point display",
           ["PT-H2O"], 4, 2, 3),
        _m("oil", "Oil carry-over", "Oil on product", "Feed-air compressor wear, filter saturation", "Filter changes", ["PT-OIL"], 4, 1, 4),
        _m("part", "Solid particles above the specification", "Particles in product", "Filter failure", "Filter pressure gauges", ["PT-PART"], 4, 2, 4),
        _m("micro", "Microbial contamination of the gas", "Microbial contamination of product", "Filter failure, dead legs",
           "Sterile point-of-use filters where required", ["PT-MICRO"], 4, 2, 4),
    ],
    "pure_steam": [
        _m("ncg", "Non-condensable gases too high", "Sterilisation fails (air pockets)", "Feed-water degassing fault, leaks",
           "Bowie-Dick test each day", ["PT-NCG"], 5, 2, 2),
        _m("sh", "Steam superheated", "Sterilisation less effective", "Pressure reduction too large, control fault", "None between requalifications",
           ["PT-SH"], 4, 2, 4),
        _m("dry", "Steam too wet", "Wet loads; sterilisation less effective", "Poor trapping, carry-over", "Load dryness checks", ["PT-DRY"], 4, 2, 3),
        _m("cond", "Condensate quality out of specification (conductivity, TOC, endotoxins)", "Product-contact surfaces contaminated",
           "Feed-water quality, generator fouling", "Feed-water monitoring", ["PT-COND", "PT-TOC", "PT-BET"], 5, 2, 4),
    ],
    "mapping": [
        _m("temp", "Temperature outside the range at some locations (hot or cold spots)", "Product stored out of its storage condition",
           "Air distribution, load pattern, cooling unit faults", "Continuous monitoring probe with alarm", ["MAP-T", "MAP-HS"], 4, 2, 3),
        _m("door", "Slow recovery after door openings or a power failure", "Product exposed to excursions", "Door practices, unit capacity",
           "Door alarm; backup power", ["MAP-DOOR"], 4, 2, 3),
    ],
}


def rpn(m: dict) -> int | None:
    s, o, d = m.get("severity"), m.get("occurrence"), m.get("detectability")
    return s * o * d if s and o and d else None


def starter(system_type: str | None, protocol_codes: set[str], grades: list[str]) -> list[dict]:
    """The library's failure modes for the system type, kept when the protocol tests at least one of them; contamination
    modes are one step more severe when grade A/B is served."""
    ab = any(g in ("A", "B") for g in grades)
    out = []
    for m in LIBRARY.get(system_type or "", []):
        tests = [t for t in m["tests"] if not protocol_codes or t in protocol_codes]
        if protocol_codes and not tests:
            continue
        s = min(5, m["severity"] + (1 if m["contam"] and ab else 0))
        out.append({k: m[k] for k in ("key", "mode", "effect", "cause", "controls", "occurrence", "detectability")}
                   | {"tests": tests, "severity": s, "action": ""})
    return out


def grade_cap(grades: list[str], role: str, system_type: str | None) -> tuple[int, str]:
    if any(g in ("A", "B") for g in grades):
        return 6, "grade A/B is served: at most 6 months (EU GMP Annex 1 §4.31)"
    if any(g in ("C", "D") for g in grades):
        return 12, "grade C/D is served: at most 12 months (EU GMP Annex 1 §4.31)"
    if system_type == "hvac":
        return 24, "only non-classified areas are served"
    return 12, "utility or equipment: annual requalification"


def propose(modes: list[dict], grades: list[str], role: str, system_type: str | None) -> dict | None:
    scored = [(rpn(m), m) for m in modes if rpn(m)]
    if not scored:
        return None
    top, tm = max(scored, key=lambda x: x[0])
    smax = max(m["severity"] for _, m in scored)
    omax = max(m["occurrence"] for _, m in scored)
    ab = any(g in ("A", "B") for g in grades)
    cd = any(g in ("C", "D") for g in grades)
    if ab or smax == 5:
        crit, why = "critical", "Grade A/B is served." if ab else "A failure mode has severity 5."
    elif cd or smax >= 4 or top >= SIGNIFICANT_RPN:
        crit = "major"
        why = "Grade C/D is served." if cd else f"A failure mode has severity {smax}." if smax >= 4 else f"Highest RPN {top} is 18 or more."
    else:
        crit, why = "minor", f"Highest RPN {top} is below 18."
    months, cap_why = grade_cap(grades, role, system_type)
    why += f" Interval: {cap_why}."
    if top >= HIGH_RPN and months > 6:
        months = 6
        why += f" Shortened to 6 months: {tm['mode']} has RPN {top}."
    if omax >= 4:
        months = max(3, months // 2)
        why += f" Halved: a failure mode has occurrence {omax}."
    value, unit = (months // 12, "year") if months % 12 == 0 and months >= 24 else (months, "month")
    return {"criticality": crit, "interval_value": value, "interval_unit": unit, "rpn": top, "why": why,
            "top_mode": tm.get("mode")}


def coverage(modes: list[dict], protocol: list[dict]) -> dict:
    codes = {t["code"] for t in protocol}
    used = {c for m in modes for c in (m.get("tests") or [])}
    uncovered, not_in_protocol = [], []
    for i, m in enumerate(modes):
        tested = [c for c in (m.get("tests") or []) if c in codes]
        significant = (m.get("severity") or 0) >= 4 or (rpn(m) or 0) >= SIGNIFICANT_RPN
        if significant and not tested and not (m.get("action") or "").strip():
            uncovered.append(i)
        not_in_protocol += [c for c in (m.get("tests") or []) if codes and c not in codes]
    return {"uncovered": uncovered, "unjustified": sorted(codes - used), "not_in_protocol": sorted(set(not_in_protocol))}


def hints(history: list[dict], trends: list[dict]) -> dict:
    """Minimum occurrence the system's own results support, per test code: failures in the last three requalifications,
    and adverse trends."""
    out: dict[str, dict] = {}
    for code in {c for h in history[:3] for c in h.get("failed_tests", [])}:
        n = sum(1 for h in history[:3] if code in h.get("failed_tests", []))
        out[code] = {"min": 5 if n >= 2 else 4, "why": f"failed in {n} of the last three requalifications"}
    for t in trends:
        if t["status"] in ("near", "trend", "fail"):
            cur = out.get(t["test"])
            if not cur or cur["min"] < 3:
                out[t["test"]] = {"min": max(3, cur["min"] if cur else 0),
                                  "why": f"{t['subject']}: {'near the limit' if t['status'] == 'near' else 'trending to the limit' if t['status'] == 'trend' else 'failed'}"}
    return out
