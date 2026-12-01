"""The instrument risk assessment as a printable report for an inspector: instrument, use, the three scores with their
meaning and reasons, RPN, proposal, chosen criticality and interval with rationale, critical parameters next to the
current calibration points, history, and the approval signature."""
from __future__ import annotations

import datetime as dt
import io
from xml.sax.saxutils import escape

from .. import risk, risk_system
from .labels import _font

USE = {"product_contact": "Product contact / in-process measurement", "process_control": "Process control",
       "qc_release": "QC testing and batch release", "environment": "GMP environment (rooms, storage, stability)",
       "utility": "Utility (water, air, steam, gases)", "support": "Supporting measurement", "non_gmp": "Not used for GMP"}
CRIT = {"critical": "Critical", "major": "Major", "minor": "Minor", "non_gmp": "Non-GMP"}


def _every(v, u) -> str:
    if not v:
        return "–"
    return f"Every {v} {u}{'s' if v != 1 else ''}"


def render(ra: dict, company: str, today: dt.date) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    reg, bold = _font()
    base = ParagraphStyle("b", fontName=reg, fontSize=8.6, leading=11)
    small = ParagraphStyle("s", parent=base, fontSize=7.4, leading=9.4, textColor=colors.HexColor("#555555"))
    h2 = ParagraphStyle("h2", parent=base, fontName=bold, fontSize=10.5, leading=13, spaceBefore=8, spaceAfter=3)
    cellb = ParagraphStyle("cb", parent=base, fontName=bold)
    a = ra["asset"]
    status = {"draft": "DRAFT – not approved", "approved": "APPROVED", "superseded": "SUPERSEDED"}[ra["status"]]

    def P(text, st=base):
        return Paragraph(escape(str(text if text not in (None, "") else "–")).replace("\n", "<br/>"), st)

    grid = TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#bbbbbb")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                       ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1eff5")), ("LEFTPADDING", (0, 0), (-1, -1), 4),
                       ("RIGHTPADDING", (0, 0), (-1, -1), 4)])
    head_row = TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#bbbbbb")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1eff5")), ("LEFTPADDING", (0, 0), (-1, -1), 4),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 4)])
    W = A4[0] - 30 * mm
    story = []

    def kv(rows):
        t = Table([[P(k, cellb), P(v)] for k, v in rows], colWidths=[45 * mm, W - 45 * mm])
        t.setStyle(grid)
        story.append(t)

    rng = ""
    if a["range_min"] is not None or a["range_max"] is not None:
        rng = f"{a['range_min'] if a['range_min'] is not None else ''} – {a['range_max'] if a['range_max'] is not None else ''} {a['unit'] or ''}"
    story.append(Paragraph("1. Instrument", h2))
    kv([("Asset", f"{a['code']} – {a['name_en']}"), ("Class", a["class_name_en"]),
        ("Make / model / serial", " / ".join(x or "–" for x in (a["manufacturer"], a["model"], a["serial_no"]))),
        ("Range / resolution", f"{rng or '–'} / {a['resolution'] or '–'}"),
        ("Location / line / part of", " / ".join(x or "–" for x in (a["location_code"], a["line_code"], a["parent_code"]))),
        ("Site", f"{a['site_code']} {a['site_name']}")])

    story.append(Paragraph("2. Use and effect of a wrong reading", h2))
    kv([("What it measures", ra["measures"]), ("Use", USE.get(ra["use_area"] or "", "–")), ("Products / processes", ra["products"]),
        ("Effect of a wrong reading", ra["failure_effect"]), ("Other controls", ra["controls"])])

    story.append(Paragraph("3. Risk scores", h2))
    rows = [[P("Question", cellb), P("Score", cellb), P("Meaning", cellb), P("Reason", cellb)]]
    for k, label in (("severity", "Severity"), ("occurrence", "Occurrence"), ("detectability", "Detectability")):
        n = ra[k]
        rows.append([P(label), P(n), P(risk.SCALE[k].get(n, "–") if n else "–", small), P(ra[f"{k}_reason"])])
    t = Table(rows, colWidths=[24 * mm, 13 * mm, 58 * mm, W - 95 * mm])
    t.setStyle(head_row)
    story.append(t)
    p = ra["proposal"]
    story.append(Spacer(1, 3))
    story.append(P(f"Risk priority number (S × O × D): {ra['rpn'] or '–'}. "
                   + (f"Proposed by the rules: {CRIT[p['criticality']]}, {_every(p['interval_value'], p['interval_unit']).lower()} – {p['why']}"
                      if p else "Not all scores are given."), small))
    story.append(P("Rules: non-GMP use → non-GMP; severity 5 or RPN ≥ 48 → critical; severity ≥ 3 or RPN ≥ 18 → major; "
                   "otherwise minor. Interval: critical 6 months, major 12, minor 24, non-GMP 36; halved (not below 3 months) "
                   "when occurrence ≥ 4.", small))

    story.append(Paragraph("4. Conclusion", h2))
    kv([("GMP criticality", CRIT.get(ra["criticality"] or "", "–")),
        ("Calibration interval", _every(ra["interval_value"], ra["interval_unit"])),
        ("Rationale", ra["rationale"] or ("As proposed by the rules." if not ra["differs"] else "–")),
        ("Periodic review", f"Every {ra['review_months']} months" + (f"; next by {ra['review_due']}" if ra["review_due"] else ""))])

    story.append(Paragraph("5. Critical parameters", h2))
    prow = [[P("Parameter", cellb), P("Points", cellb), P("Tolerance", cellb), P("Process requirement", cellb), P("Rationale", cellb)]]
    for x in ra["parameters"] or []:
        prow.append([P(f"{x.get('parameter')}" + (f" ({x['unit']})" if x.get("unit") else "")), P(x.get("points")),
                     P(x.get("tolerance")), P(x.get("requirement"), small), P(x.get("rationale"), small)])
    if len(prow) == 1:
        prow.append([P("No critical parameters recorded."), P(""), P(""), P(""), P("")])
    t = Table(prow, colWidths=[32 * mm, 30 * mm, 26 * mm, 46 * mm, W - 134 * mm])
    t.setStyle(head_row)
    story.append(t)
    cx = ra["context"]
    if cx["template_points"]:
        sch = cx["schedule"]
        story.append(Spacer(1, 3))
        story.append(P(f"Current calibration template {sch['template_code']} v{sch['template_version']}: " + "; ".join(
            f"{x['parameter']} {float(x['nominal']):g} {x['unit'] or ''} {x['tolerance']}".strip() for x in cx["template_points"]), small))

    story.append(Paragraph("6. Calibration history", h2))
    story.append(P(", ".join(f"{h['number']} {h['performed_date']} {h['verdict']}" for h in cx["history"])
                   or "No calibrations recorded.", small))

    story.append(Paragraph("7. Approval", h2))
    sig = ra["signature"]
    if sig:
        kv([("Approved by", f"{sig['user_name']} <{sig['user_email']}>"), ("Signed", f"{sig['signed_at']:%Y-%m-%d %H:%M} UTC"),
            ("Meaning", sig["statement"]), ("Reason", sig["reason"]), ("Record SHA-256", sig["record_hash"])])
    else:
        story.append(P("Not approved. This copy is not valid for GMP use."))
    if ra["change_reason"]:
        story.append(P(f"Reason for this version: {ra['change_reason']}", small))
    story.append(P(f"Prepared by {ra['created_by_name'] or '–'} on {ra['created_at']:%Y-%m-%d}.", small))

    def page(c, doc):
        c.saveState()
        c.setFont(bold, 12)
        c.drawString(15 * mm, A4[1] - 14 * mm, f"Instrument risk assessment {ra['number']} v{ra['version']}")
        c.setFont(reg, 8)
        c.drawString(15 * mm, A4[1] - 19 * mm, f"{company} · {a['code']} {a['name_en']}"[:110])
        c.setFont(bold, 9)
        c.setFillColorRGB(0.09, 0.5, 0.25) if ra["status"] == "approved" else c.setFillColorRGB(0.75, 0.1, 0.1)
        c.drawRightString(A4[0] - 15 * mm, A4[1] - 14 * mm, status)
        c.setFillColorRGB(0.35, 0.35, 0.35)
        c.setFont(reg, 7)
        c.drawString(15 * mm, 9 * mm, f"Printed {today.isoformat()} from ComMach · page {doc.page}")
        c.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=24 * mm, bottomMargin=15 * mm,
                            title=f"{ra['number']} v{ra['version']} {a['code']}", author=company)
    doc.build(story, onFirstPage=page, onLaterPages=page)
    return buf.getvalue()


def render_system(ra: dict, company: str, today: dt.date) -> bytes:
    """A system risk assessment (FMEA): what the system serves, each failure mode scored and linked to the requalification
    tests that find it, the coverage of the protocol, the proposal and the chosen criticality and interval, and approval."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    reg, bold = _font()
    PAGE = landscape(A4)
    base = ParagraphStyle("b", fontName=reg, fontSize=8.4, leading=10.6)
    small = ParagraphStyle("s", parent=base, fontSize=7.2, leading=9, textColor=colors.HexColor("#555555"))
    tiny = ParagraphStyle("t", parent=base, fontSize=7, leading=8.6)
    h2 = ParagraphStyle("h2", parent=base, fontName=bold, fontSize=10.5, leading=13, spaceBefore=8, spaceAfter=3)
    cellb = ParagraphStyle("cb", parent=base, fontName=bold)
    a, cx = ra["asset"], ra["context"]
    status = {"draft": "DRAFT – not approved", "approved": "APPROVED", "superseded": "SUPERSEDED"}[ra["status"]]
    W = PAGE[0] - 30 * mm
    line = colors.HexColor("#bbbbbb")

    def P(text, st=base):
        return Paragraph(escape(str(text if text not in (None, "") else "–")).replace("\n", "<br/>"), st)

    def style(head_col=False, head_row=False):
        st = [("GRID", (0, 0), (-1, -1), 0.4, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
              ("LEFTPADDING", (0, 0), (-1, -1), 3.5), ("RIGHTPADDING", (0, 0), (-1, -1), 3.5)]
        if head_col:
            st.append(("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1eff5")))
        if head_row:
            st.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1eff5")))
        return st
    story = []

    def kv(rows):
        t = Table([[P(k, cellb), P(v)] for k, v in rows], colWidths=[50 * mm, W - 50 * mm])
        t.setStyle(TableStyle(style(head_col=True)))
        story.append(t)
    sch = cx["schedule"]
    story.append(Paragraph("1. System and scope", h2))
    kv([("System", f"{a['code']} – {a['name_en']} ({a['class_name_en']}) · {a['site_code']}"),
        ("Function and scope", ra["measures"]),
        ("Rooms served", ", ".join(f"{r['code']} {r['name_en']}" + (f" (grade {r['grade']})" if r["grade"] and r["grade"] != "none" else "")
                                   for r in cx["rooms"]) or "–"),
        ("Products and processes", ra["products"]), ("Routine controls", ra["controls"]),
        ("Protocol", f"{sch['template_code']} v{sch['template_version']} – {sch['template_title']}" if sch and sch.get("template_code") else "–")])

    story.append(Paragraph("2. Failure modes (FMEA)", h2))
    head = [P(h, cellb) for h in ("#", "Failure mode", "Effect on product", "Cause", "Routine controls", "Found by test", "S", "O", "D", "RPN", "Action / other control")]
    rows = [head]
    st = style(head_row=True)
    unc = set(ra.get("coverage", {}).get("uncovered", []))
    codes = {t["code"] for t in cx["protocol_tests"]}
    for i, m in enumerate(ra["failure_modes"], start=1):
        r_ = risk_system.rpn(m)
        rows.append([P(i, tiny), P(m["mode"], tiny), P(m.get("effect"), tiny), P(m.get("cause"), tiny), P(m.get("controls"), tiny),
                     P(", ".join(c + ("" if not codes or c in codes else " (not in protocol)") for c in m.get("tests") or []) or "–", tiny),
                     P(m.get("severity"), tiny), P(m.get("occurrence"), tiny), P(m.get("detectability"), tiny), P(r_, tiny), P(m.get("action"), tiny)])
        if r_ and r_ >= risk_system.HIGH_RPN:
            st.append(("BACKGROUND", (9, i), (9, i), colors.HexColor("#fde8e6")))
        elif r_ and r_ >= risk_system.SIGNIFICANT_RPN:
            st.append(("BACKGROUND", (9, i), (9, i), colors.HexColor("#fff4e0")))
        if i - 1 in unc:
            st.append(("BACKGROUND", (5, i), (5, i), colors.HexColor("#fde8e6")))
    t = Table(rows, colWidths=[7 * mm, 40 * mm, 42 * mm, 34 * mm, 38 * mm, 26 * mm, 7 * mm, 7 * mm, 7 * mm, 10 * mm, W - 218 * mm], repeatRows=1)
    t.setStyle(TableStyle(st))
    story.append(t)
    story.append(Spacer(1, 2))
    story.append(P("S severity, O occurrence, D detectability (1–5); RPN = S × O × D. Significant: severity ≥ 4 or RPN ≥ 18 (amber); "
                   "high: RPN ≥ 48 (red). A significant failure mode must be found by a protocol test or have another control stated.", small))
    cov = ra.get("coverage") or {}
    notes = []
    if cov.get("unjustified"):
        notes.append("Protocol tests not linked to a failure mode: " + ", ".join(cov["unjustified"]) + ".")
    if cov.get("not_in_protocol"):
        notes.append("Tests named here but not in the protocol: " + ", ".join(cov["not_in_protocol"]) + ".")
    if notes:
        story.append(P(" ".join(notes), small))

    story.append(Paragraph("3. Evidence from the system's results", h2))
    hist = ", ".join(f"{h['number']} {h['performed_date']} {h['verdict']}" + (f" (failed: {', '.join(h['failed_tests'])})" if h["failed_tests"] else "")
                     for h in cx["history"]) or "No requalification completed yet."
    tr = "; ".join(f"{x['subject']} {x['test']} {x['param']}: {x['status']}" + (f", reaches the limit ~{x['projected_crossing']}" if x["projected_crossing"] else "")
                   for x in cx["trends"]) or "No result near its limit or trending to it."
    kv([("Requalification history", hist), ("Trends", tr)])

    story.append(Paragraph("4. Conclusion", h2))
    p = ra["proposal"]
    kv([("Proposed by the rules", f"{CRIT[p['criticality']]}, {_every(p['interval_value'], p['interval_unit']).lower()} – {p['why']}" if p else "–"),
        ("GMP criticality", CRIT.get(ra["criticality"] or "", "–")),
        ("Requalification interval", _every(ra["interval_value"], ra["interval_unit"])),
        ("Rationale", ra["rationale"] or ("As proposed by the rules." if not ra["differs"] else "–")),
        ("Periodic review", f"Every {ra['review_months']} months" + (f"; next by {ra['review_due']}" if ra["review_due"] else ""))])

    story.append(Paragraph("5. Approval", h2))
    sig = ra["signature"]
    if sig:
        kv([("Approved by", f"{sig['user_name']} <{sig['user_email']}>"), ("Signed", f"{sig['signed_at']:%Y-%m-%d %H:%M} UTC"),
            ("Meaning", sig["statement"]), ("Reason", sig["reason"]), ("Record SHA-256", sig["record_hash"])])
    elif ra["status"] == "approved":
        story.append(P(f"Approved by {ra['approved_by_name'] or '–'} (demonstration record, not signed)."))
    else:
        story.append(P("Not approved. This copy is not valid for GMP use."))
    if ra["change_reason"]:
        story.append(P(f"Reason for this version: {ra['change_reason']}", small))
    story.append(P(f"Prepared by {ra['created_by_name'] or '–'} on {ra['created_at']:%Y-%m-%d}.", small))

    def page(c, doc):
        c.saveState()
        c.setFont(bold, 12)
        c.drawString(15 * mm, PAGE[1] - 14 * mm, f"System risk assessment {ra['number']} v{ra['version']}")
        c.setFont(reg, 8)
        c.drawString(15 * mm, PAGE[1] - 19 * mm, f"{company} · {a['code']} {a['name_en']}"[:150])
        c.setFont(bold, 9)
        c.setFillColorRGB(0.09, 0.5, 0.25) if ra["status"] == "approved" else c.setFillColorRGB(0.75, 0.1, 0.1)
        c.drawRightString(PAGE[0] - 15 * mm, PAGE[1] - 14 * mm, status)
        c.setFillColorRGB(0.35, 0.35, 0.35)
        c.setFont(reg, 7)
        c.drawString(15 * mm, 9 * mm, f"Printed {today.isoformat()} from ComMach · page {doc.page}")
        c.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=PAGE, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=24 * mm, bottomMargin=15 * mm,
                            title=f"{ra['number']} v{ra['version']} {a['code']}", author=company)
    doc.build(story, onFirstPage=page, onLaterPages=page)
    return buf.getvalue()
