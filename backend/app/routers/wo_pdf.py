"""The breakdown work order as a printable record: the report, the repair, parts used, post-repair checks, and the
technician's and verifier's signatures (the equipment history card's evidence for this repair)."""
from __future__ import annotations

import datetime as dt
import io
from xml.sax.saxutils import escape

from .labels import _font

STATUS = {"reported": "REPORTED", "in_progress": "IN PROGRESS", "completed": "COMPLETED – awaiting verification",
          "closed": "CLOSED", "cancelled": "CANCELLED"}
CAT = {"mechanical": "Mechanical", "electrical": "Electrical", "pneumatic": "Pneumatic", "hydraulic": "Hydraulic",
       "instrument": "Instrument / sensor", "software": "Software / control", "utility": "Utility supply", "operation": "Operation / handling",
       "wear": "Normal wear", "other": "Other"}


def _dt(v) -> str:
    return f"{v:%Y-%m-%d %H:%M} UTC" if v else "–"


def render(w: dict, company: str, today: dt.date) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    reg, bold = _font()
    base = ParagraphStyle("b", fontName=reg, fontSize=8.6, leading=11)
    small = ParagraphStyle("s", parent=base, fontSize=7.4, leading=9.2, textColor=colors.HexColor("#555555"))
    h2 = ParagraphStyle("h2", parent=base, fontName=bold, fontSize=10.5, leading=13, spaceBefore=9, spaceAfter=3)
    cellb = ParagraphStyle("cb", parent=base, fontName=bold)
    W = A4[0] - 30 * mm
    line = colors.HexColor("#bbbbbb")

    def P(text, st=base):
        return Paragraph(escape(str(text if text not in (None, "") else "–")).replace("\n", "<br/>"), st)

    def kv(rows):
        t = Table([[P(k, cellb), P(v)] for k, v in rows], colWidths=[48 * mm, W - 48 * mm])
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1eff5"))]))
        story.append(t)
    story = []
    story.append(Paragraph("1. Breakdown report", h2))
    kv([("Equipment", f"{w['asset_code']} – {w['asset_name_en']}" + (f" · {w['location_code']}" if w["location_code"] else "") + f" · {w['site_code']}"),
        ("Reported", f"{_dt(w['reported_at'])} by {w['reported_by_name'] or '–'}"), ("Priority", w["priority"].title()),
        ("Machine stopped", "Yes" if w["machine_down"] else "No – still running"), ("Symptom", w["symptom"]),
        ("Product / batch in process", w["batch_ref"])])
    if w["status"] == "cancelled":
        story.append(Paragraph("Cancelled", h2))
        story.append(P(w["cancel_reason"]))
    else:
        story.append(Paragraph("2. Repair", h2))
        who = (f"Contractor: {w['vendor_name']}" if w["performer"] == "external" else "In-house") + \
              (f" · {w['assigned_name']}" if w.get("assigned_name") else "")
        kv([("Started", f"{_dt(w['started_at'])} by {w['started_by_name'] or '–'}" + (" · asset taken out of service" if w["took_out_of_service"] else "")),
            ("Performed by", who), ("Failure category", CAT.get(w["failure_category"] or "", "–")), ("Cause", w["cause"]),
            ("Action taken", w["action_taken"]), ("Finished", _dt(w["finished_at"])),
            ("Labour", f"{w['labour_hours']} h" if w["labour_hours"] is not None else "–"),
            ("Repair time / downtime", " · ".join(x for x in (f"repair {w['repair_h']} h" if w["repair_h"] is not None else "",
                                                               f"downtime {w['downtime_h']} h" if w["downtime_h"] is not None else "") if x) or "–")])
        story.append(Paragraph("3. Parts used", h2))
        if w["parts"]:
            rows = [[P(h, cellb) for h in ("Part", "Part no.", "Store code", "Qty")]]
            for p in w["parts"]:
                rows.append([P(p["name"]), P(p["part_no"]), P(p.get("part_code") or "bought in"), P(f"{p['qty']} {p['unit'] or ''}")])
            t = Table(rows, colWidths=[W - 95 * mm, 35 * mm, 35 * mm, 25 * mm], repeatRows=1)
            t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, line), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1eff5"))]))
            story.append(t)
        else:
            story.append(P("None."))
        story.append(Paragraph("4. GMP impact and post-repair checks", h2))
        kv([("GMP impact", ("Yes – " + (w["gmp_impact_note"] or "")) if w["gmp_impact"] else "No"),
            ("Deviation", f"{w['deviation']['number']} ({w['deviation']['status']})" if w.get("deviation") else "–"),
            ("Recalibration needed", "Yes" if w["recal_needed"] else "No"), ("Requalification needed", "Yes" if w["requal_needed"] else "No"),
            ("Post-repair checks", w["post_checks"])])
    story.append(Paragraph("5. Signatures", h2))
    sigs = w["signatures"]
    if sigs:
        rows = [[P(h, cellb) for h in ("Meaning", "Signed by", "Date (UTC)", "Record SHA-256")]]
        for s in sigs:
            rows.append([P(s["statement"], small), P(f"{s['user_name']} <{s['user_email']}>", small), P(f"{s['signed_at']:%Y-%m-%d %H:%M}", small),
                         P(s["record_hash"], ParagraphStyle("h", parent=small, fontSize=6.4))])
        t = Table(rows, colWidths=[70 * mm, 45 * mm, 25 * mm, W - 140 * mm])
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1eff5"))]))
        story.append(t)
    if w["status"] == "closed":
        story.append(Spacer(1, 3))
        story.append(P(f"Verified by {w['verified_by_name'] or '–'} on {_dt(w['verified_at'])}" +
                       (" and returned to service." if w["returned_to_service"] else ".") + (f" {w['verify_note']}" if w["verify_note"] else "")))
    if w["source"] == "demo":
        story.append(P("Demonstration record loaded with the sample data – not valid for GMP use.", small))

    def page(c, doc):
        c.saveState()
        c.setFont(bold, 12)
        c.drawString(15 * mm, A4[1] - 14 * mm, f"Breakdown work order {w['number']}")
        c.setFont(reg, 8)
        c.drawString(15 * mm, A4[1] - 19 * mm, f"{company} · {w['asset_code']} {w['asset_name_en']}"[:115])
        c.setFont(bold, 9)
        c.setFillColorRGB(0.09, 0.5, 0.25) if w["status"] == "closed" else c.setFillColorRGB(0.75, 0.1, 0.1)
        c.drawRightString(A4[0] - 15 * mm, A4[1] - 14 * mm, STATUS[w["status"]])
        c.setFillColorRGB(0.35, 0.35, 0.35)
        c.setFont(reg, 7)
        c.drawString(15 * mm, 9 * mm, f"Printed {today.isoformat()} from ComMach · {w['number']} · page {doc.page}")
        c.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=24 * mm, bottomMargin=15 * mm,
                            title=f"Breakdown work order {w['number']}", author=company)
    doc.build(story, onFirstPage=page, onLaterPages=page)
    return buf.getvalue()
