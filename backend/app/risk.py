"""Instrument risk assessment: the scoring rules.

The assessment scores three questions from 1 to 5:

  Severity       if the instrument reads wrong, the worst effect on patient, product or GMP data
  Occurrence     how likely it is to drift or fail within its calibration interval
  Detectability  how likely a wrong reading escapes other checks before it affects product (5 = not detected)

Risk priority number RPN = severity x occurrence x detectability (1-125). ComMach proposes the GMP criticality and
calibration interval from these; the assessor may choose otherwise with a written rationale, which QA approves.

  criticality  non-GMP use -> non_gmp; severity 5 or RPN >= 48 -> critical; severity >= 3 or RPN >= 18 -> major; else minor
  interval     critical 6 months, major 12, minor 24, non-GMP 36; halved (not below 3 months) when occurrence >= 4
"""
from __future__ import annotations

import datetime as dt

CRIT_RANK = {"non_gmp": 0, "minor": 1, "major": 2, "critical": 3}
BASE_MONTHS = {"critical": 6, "major": 12, "minor": 24, "non_gmp": 36}
UNIT_MONTHS = {"day": 1 / 30.4375, "week": 7 / 30.4375, "month": 1.0, "year": 12.0}

# What each score means, shown next to the question and printed on the report.
SCALE = {
    "severity": {
        5: "Patient safety, or product released out of specification without detection",
        4: "Product quality affected; batch rejection or recall possible",
        3: "Process or GMP environment affected; deviation, product unlikely affected",
        2: "Minor GMP effect: documentation or efficiency only",
        1: "No GMP effect",
    },
    "occurrence": {
        5: "Repeated out-of-tolerance results, or known to be unstable",
        4: "One out-of-tolerance result in the last three calibrations, or harsh conditions",
        3: "Occasional drift; moderate use or conditions",
        2: "Stable; drift seen rarely",
        1: "Very stable; no drift in its history",
    },
    "detectability": {
        5: "Not detectable before the product is affected",
        4: "Found only at the next calibration",
        3: "Found by a periodic check (weekly or monthly)",
        2: "Found the same day (daily check, trend review)",
        1: "Found at once (duplicate instrument, system suitability, check before use)",
    },
}


def rpn(s: int | None, o: int | None, d: int | None) -> int | None:
    return s * o * d if s and o and d else None


def propose(use_area: str | None, s: int | None, o: int | None, d: int | None) -> dict | None:
    """Criticality and interval ComMach proposes from the scores (None until all three are answered)."""
    if use_area == "non_gmp":
        return {"criticality": "non_gmp", "interval_value": BASE_MONTHS["non_gmp"], "interval_unit": "month", "rpn": rpn(s, o, d),
                "why": "Not used for GMP purposes."}
    r = rpn(s, o, d)
    if r is None:
        return None
    if s == 5 or r >= 48:
        crit = "critical"
        why = "Severity 5." if s == 5 else f"RPN {r} is 48 or more."
    elif s >= 3 or r >= 18:
        crit = "major"
        why = f"Severity {s}." if s >= 3 else f"RPN {r} is 18 or more."
    else:
        crit = "minor"
        why = f"Severity {s} and RPN {r} below 18."
    months = BASE_MONTHS[crit]
    if o >= 4:
        months = max(3, months // 2)
        why += f" Interval halved: occurrence {o}."
    value, unit = (months // 12, "year") if months % 12 == 0 and months >= 24 else (months, "month")
    return {"criticality": crit, "interval_value": value, "interval_unit": unit, "rpn": r, "why": why}


def months(value: int | None, unit: str | None) -> float | None:
    return value * UNIT_MONTHS[unit] if value and unit else None


def occurrence_hint(history: list[str]) -> int | None:
    """Minimum occurrence the calibration history supports (last three verdicts, newest first)."""
    oot = sum(1 for v in history[:3] if v in ("adjusted", "fail"))
    return 5 if oot >= 2 else 4 if oot == 1 else None


def differs_from_proposal(ra: dict, p: dict | None) -> list[str]:
    if not p:
        return []
    out = []
    if ra.get("criticality") and ra["criticality"] != p["criticality"]:
        out.append("criticality")
    if ra.get("interval_value") and abs((months(ra["interval_value"], ra["interval_unit"]) or 0)
                                         - (months(p["interval_value"], p["interval_unit"]) or 0)) > 0.01:
        out.append("interval")
    return out


def flags(ra: dict | None, asset_criticality: str, schedule: dict | None, oot_since: list[str], today: dt.date) -> list[str]:
    """Reasons an approved assessment needs a look."""
    if not ra:
        return []
    out = []
    if ra.get("review_due") and ra["review_due"] <= today:
        out.append("review_due")
    if oot_since:
        out.append("oot_since")
    if ra.get("criticality") and asset_criticality != ra["criticality"]:
        out.append("criticality_differs")
    if schedule and ra.get("interval_value") and abs((months(schedule["interval_value"], schedule["interval_unit"]) or 0)
                                                     - (months(ra["interval_value"], ra["interval_unit"]) or 0)) > 0.01:
        out.append("interval_differs")
    return out


def tolerance_text(i: dict) -> str:
    """A template point's tolerance, as people write it."""
    u = f" {i['unit']}" if i.get("unit") else ""

    def n(x):
        return f"{float(x):g}" if x is not None else ""
    if i.get("tol_mode") == "pct":
        if i.get("tol_minus") == i.get("tol_plus"):
            return f"± {n(i['tol_plus'])} %"
        return f"- {n(i['tol_minus'])} % / + {n(i['tol_plus'])} %"
    if i.get("tol_mode") == "abs":
        if i.get("tol_minus") == i.get("tol_plus"):
            return f"± {n(i['tol_plus'])}{u}"
        return f"- {n(i['tol_minus'])} / + {n(i['tol_plus'])}{u}"
    if i.get("low_limit") is not None or i.get("high_limit") is not None:
        return f"{n(i.get('low_limit')) or '–'} … {n(i.get('high_limit')) or '–'}{u}"
    return ""


def parameters_from_template(items: list[dict]) -> list[dict]:
    """Starting critical parameters: one row per parameter of the calibration template, its points listed."""
    rows: dict[tuple, dict] = {}
    for i in items:
        if i["item_type"] != "point":
            continue
        tol = tolerance_text(i)
        key = (i["parameter"].strip(), i.get("unit") or "", tol)
        r = rows.setdefault(key, {"parameter": key[0], "points": [], "unit": key[1] or None, "tolerance": tol,
                                  "requirement": "", "rationale": ""})
        if i.get("nominal") is not None:
            r["points"].append(f"{float(i['nominal']):g}")
    return [{**r, "points": ", ".join(r["points"])} for r in rows.values()][:30]
