"""The requalification report: one printable record of a qualification task for QA and the inspector — the system and
protocol, what was in scope, a pass/fail summary, every result against its acceptance limit, failures and what they
opened, the evidence files with their checksums, and the electronic signatures. A task that is not completed prints
as a draft that is not valid for GMP use."""
from __future__ import annotations

import datetime as dt
import io
from xml.sax.saxutils import escape

from .. import qual
from .labels import _font

ROLE = {"system": "System", "room": "Room", "filter": "HEPA filter", "equipment": "Equipment", "point": "Point of use"}
STATE = {"at_rest": "at rest", "in_operation": "in operation"}
BLOCK = {"pass": "Pass", "fail": "FAIL", "missing": "Not done", "too_few_locations": "Too few locations",
         "evidence_missing": "Evidence missing", "skipped": "Not tested (optional)"}
CELL = {"pass": "P", "fail": "F", "missing": "?", "too_few_locations": "<n", "evidence_missing": "E", "skipped": "n/t"}
VERDICT = {"pass": "Meets the acceptance criteria", "fail": "Does not meet the acceptance criteria"}
UNIT = {"day": "day", "week": "week", "month": "month", "year": "year"}


def fnum(v) -> str:
    if v is None:
        return "–"
    try:
        x = float(v)
    except (TypeError, ValueError):
        return str(v)
    if abs(x) >= 1000:
        r = round(x, 1)
        txt = f"{int(r):,}" if r == int(r) else f"{r:,.1f}"
        return txt.replace(",", " ")
    return f"{x:.4g}"


def limit_text(lo, hi) -> str:
    if lo is None and hi is None:
        return ""
    if lo is None:
        return f"≤ {fnum(hi)}"
    if hi is None:
        return f"≥ {fnum(lo)}"
    return f"{fnum(lo)} – {fnum(hi)}"


def criteria_text(p: dict) -> str:
    c = p.get("criteria") or {}
    m = c.get("mode")
    u = f" {p['unit']}" if p.get("unit") else ""
    if m == "fixed":
        t = limit_text(qual._num(c.get("low")), qual._num(c.get("high")))
        return f"{t}{u}" if t else "Recorded for information"
    if m == "grade":
        parts = [f"{g}: {limit_text(qual._num(v.get('low')), qual._num(v.get('high'))) or 'no limit'}"
                 for g, v in (c.get("by_grade") or {}).items() if v]
        return ("By room grade – " + "; ".join(parts) + u) if parts else "By room grade"
    if m == "room":
        f = [x for x in (c.get("low_field"), c.get("high_field")) if x]
        return "From the room's design data (" + ", ".join(x.replace("_", " ") for x in f) + ")"
    if m == "asset_range":
        return "Within the asset's design range"
    if m == "pct_of":
        return f"−{c.get('minus') or 0}% / +{c.get('plus') or 0}% of {c.get('ref')}"
    return "Recorded for information"


STUDY_NAMES = {"laf_horizontal": "horizontal LAF unit", "laf_vertical": "vertical LAF unit",
               "room_turbulent": "turbulent-flow room", "room_unidirectional": "unidirectional-flow room"}


def render(t: dict, company: str, files: dict, today: dt.date) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import CondPageBreak, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    reg, bold = _font()
    base = ParagraphStyle("b", fontName=reg, fontSize=8.4, leading=10.6)
    small = ParagraphStyle("s", parent=base, fontSize=7.2, leading=9, textColor=colors.HexColor("#555555"))
    tiny = ParagraphStyle("t", parent=base, fontSize=6.6, leading=8)
    tinyc = ParagraphStyle("tc", parent=tiny, alignment=1)
    h2 = ParagraphStyle("h2", parent=base, fontName=bold, fontSize=10.5, leading=13, spaceBefore=9, spaceAfter=3)
    h3 = ParagraphStyle("h3", parent=base, fontName=bold, fontSize=9, leading=11, spaceBefore=7, spaceAfter=2)
    cellb = ParagraphStyle("cb", parent=base, fontName=bold)
    red, green, amber = colors.HexColor("#b42318"), colors.HexColor("#17803d"), colors.HexColor("#b06d00")
    lilac, line = colors.HexColor("#f1eff5"), colors.HexColor("#bbbbbb")
    W = A4[0] - 30 * mm
    a, g, tpl, sch = t["asset"], t["qual"], t["template"] or {}, t["schedule"] or {}
    done = t["status"] == "completed"
    demo = t["source"] == "demo"
    tests = {str(x["id"]): x for x in g["tests"]}
    subs = {s["key"]: s for s in g["subjects"]}

    def P(text, st=base):
        return Paragraph(escape(str(text if text not in (None, "") else "–")).replace("\n", "<br/>"), st)

    def style(head_col=False, head_row=False):
        s = [("GRID", (0, 0), (-1, -1), 0.4, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("LEFTPADDING", (0, 0), (-1, -1), 3.5), ("RIGHTPADDING", (0, 0), (-1, -1), 3.5),
             ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]
        if head_col:
            s.append(("BACKGROUND", (0, 0), (0, -1), lilac))
        if head_row:
            s.append(("BACKGROUND", (0, 0), (-1, 0), lilac))
        return s

    story = []

    def kv(rows, w=45):
        tb = Table([[P(k, cellb), v if not isinstance(v, (str, int, float, type(None))) else P(v)] for k, v in rows],
                   colWidths=[w * mm, W - w * mm])
        tb.setStyle(TableStyle(style(head_col=True)))
        story.append(tb)

    def subj_label(s):
        return f"{s['code']} – {s['name_en']}" + (f" (grade {s['grade']})" if s["role"] == "room" and s.get("grade") not in (None, "none") else "")

    # ---------------------------------------------------------------- 1. system and protocol
    story.append(Paragraph("1. System and protocol", h2))
    perf = "External contractor" if t["performer"] == "external" else "In-house"
    if t["performer"] == "external" and t.get("vendor_name"):
        perf += f" – {t['vendor_name']}"
    rep = t.get("certificate")
    recs = {str(r["test_id"]): r for r in g.get("records") or []}
    dates = sorted({r["performed_date"] for r in recs.values() if r.get("performed_date")})
    who = sorted({(r.get("vendor_name") + " (contractor)") if r["performer"] == "external" and r.get("vendor_name")
                  else (r.get("performed_by_name") or "In-house") + " (in-house)" for r in recs.values() if r.get("performed_date")})
    reports = sorted({f"{r.get('report_no') or ''} {r.get('report_filename') or ''}".strip() for r in recs.values()
                      if r.get("report_no") or r.get("report_filename")})
    kv([("System", f"{a['code']} – {a['name_en']}"), ("Class / site", f"{a['class_name_en']} · {t['site_code']}"),
        ("Protocol", f"{tpl.get('code') or '–'} v{tpl.get('version') or '–'} – {tpl.get('title') or ''}"
         + (f" (approved {tpl['approved_at']:%Y-%m-%d} by {tpl.get('approved_by_name') or '–'})" if tpl.get("approved_at") else "")),
        ("Interval", f"Every {sch['interval_value']} {UNIT.get(sch['interval_unit'], sch['interval_unit'])}{'s' if sch['interval_value'] != 1 else ''}"
         if sch else "–"),
        ("Due / performed", f"Due {t['due_date']} · " + (f"tests performed {dates[0]}" + (f" to {dates[-1]}" if len(dates) > 1 else "")
                                                        if dates else "not performed yet")),
        ("Performed by", "; ".join(who) or perf),
        ("Reports", "; ".join(reports) or ((f"No. {t['certificate_no']} · " if t.get("certificate_no") else "")
                                           + (f"{rep['filename']}" if rep else "none attached")))])

    # ---------------------------------------------------------------- 2. scope
    story.append(Paragraph("2. Scope", h2))
    rows = [[P(h, cellb) for h in ("Code", "Name", "Type", "Grade", "Area m² / design")]]
    for s in g["subjects"]:
        r = s.get("room") or {}
        extra = ""
        if s["role"] == "room":
            extra = " · ".join(x for x in (fnum(r.get("area_m2")) if r.get("area_m2") else "",
                                           "unidirectional" if r.get("unidirectional") else "",
                                           f"{fnum(r.get('design_ach'))} ACH" if r.get('design_ach') else "") if x)
        rows.append([P(s["code"]), P(s["name_en"]), P(ROLE.get(s["role"], s["role"])),
                     P(s["grade"] if s.get("grade") not in (None, "none") else "–"), P(extra or "–", small)])
    tb = Table(rows, colWidths=[28 * mm, 70 * mm, 26 * mm, 14 * mm, W - 138 * mm], repeatRows=1)
    tb.setStyle(TableStyle(style(head_row=True)))
    story.append(tb)
    grades = [s["grade"] for s in g["subjects"] if s["role"] == "room"]
    mx = qual.max_interval_months(grades)
    if mx:
        months = None
        if sch:
            months = {"day": sch["interval_value"] / 30.4, "week": sch["interval_value"] / 4.35, "month": sch["interval_value"],
                      "year": sch["interval_value"] * 12}.get(sch["interval_unit"])
        ok = months is not None and months <= mx + 1e-9
        story.append(Spacer(1, 2))
        story.append(P(f"EU GMP Annex 1 §4.31: the highest grade served allows at most {mx} months between requalifications"
                       + (f"; the schedule ({fnum(months)} months) {'complies' if ok else 'EXCEEDS this'}." if months else "."), small))

    # ---------------------------------------------------------------- 3. summary
    story.append(Paragraph("3. Summary of results", h2))
    vd = t["verdict"] if done else g["verdict_preview"]
    vtxt = VERDICT.get(vd or "", "Not concluded – results are still missing")
    vt = Table([[P("Overall result", cellb), Paragraph(f"<font color='{'#17803d' if vd == 'pass' else '#b42318' if vd == 'fail' else '#b06d00'}'>"
                                                      f"<b>{escape(vtxt)}</b></font>", base)]], colWidths=[45 * mm, W - 45 * mm])
    vt.setStyle(TableStyle(style(head_col=True)))
    story.append(vt)
    c = g["counts"]
    story.append(Spacer(1, 2))
    story.append(P(f"{len(g['blocks'])} test blocks: {c['pass']} passed, {c['fail']} failed, {c['missing'] + c['too_few_locations'] + c['evidence_missing']}"
                   f" incomplete, {c['skipped']} optional not tested.", small))
    used = [x for x in g["tests"] if any(b["test_id"] == str(x["id"]) for b in g["blocks"])]
    status = {(b["subject"], b["test_id"]): b["status"] for b in g["blocks"]}
    if used:
        story.append(Spacer(1, 4))
        first = 38 * mm
        cw = min(14 * mm, (W - first) / len(used))
        hdr = [P("Subject", tiny)] + [P(x["code"], tinyc) for x in used]
        mrows = [hdr]
        st = style(head_row=True) + [("ALIGN", (1, 0), (-1, -1), "CENTER")]
        for i, s in enumerate(g["subjects"], start=1):
            row = [P(s["code"], tiny)]
            for j, x in enumerate(used, start=1):
                k = status.get((s["key"], str(x["id"])))
                row.append(P(CELL.get(k, "") if k else "", tinyc))
                if k == "fail":
                    st.append(("BACKGROUND", (j, i), (j, i), colors.HexColor("#fde8e6")))
                elif k == "pass":
                    st.append(("BACKGROUND", (j, i), (j, i), colors.HexColor("#e8f5ec")))
                elif k in ("missing", "too_few_locations", "evidence_missing"):
                    st.append(("BACKGROUND", (j, i), (j, i), colors.HexColor("#fff4e0")))
            mrows.append(row)
        mt = Table(mrows, colWidths=[first] + [cw] * len(used), repeatRows=1)
        mt.setStyle(TableStyle(st))
        story.append(mt)
        story.append(P("P pass · F fail · ? not done · <n too few locations · E evidence missing · n/t optional, not tested · "
                       "blank: the test does not apply.", small))

    # ---------------------------------------------------------------- 4. results per test
    for x in used:
        blocks = [b for b in g["blocks"] if b["test_id"] == str(x["id"])]
        st_txt = STATE.get(x.get("state") or "")
        head = [Paragraph(f"{escape(x['code'])} – {escape(x['name'])}" + (f" ({st_txt})" if st_txt and st_txt not in x["name"] else ""), h3)]
        meta = []
        if x.get("method_ref"):
            meta.append(f"Method: {x['method_ref']}")
        if x["result_type"] == "values":
            meta.append("Acceptance: " + "; ".join(f"{p['name']}: {criteria_text(p)}" for p in x["parameters"]))
        else:
            meta.append("Acceptance: " + ("visual check" if x["result_type"] == "visual" else "pass/fail")
                        + ("; evidence required" if x.get("evidence") == "required" else ""))
        head.append(P(" · ".join(meta), small))
        r = recs.get(str(x["id"]))
        if r:
            rline = [f"Performed {r['performed_date'] or '–'}",
                    (f"{r.get('vendor_name') or 'contractor'} (contractor)" + (f", {r['performed_by_name']}" if r.get("performed_by_name")
                                                                             and r["performed_by_name"] != r.get("vendor_name") else ""))
                    if r["performer"] == "external" else f"{r.get('performed_by_name') or '–'} (in-house)"]
            if r.get("report_no") or r.get("report_filename"):
                rline.append("report " + " ".join(x_ for x_ in (r.get("report_no"), r.get("report_filename")) if x_))
            if r["status"] == "signed":
                rline.append(f"signed by {r.get('signed_by_name') or '–'}" + (f" {r['signed_at']:%Y-%m-%d %H:%M} UTC" if r.get("signed_at") else "")
                            + (" (demo)" if r.get("source") == "demo" and not r.get("signature_id") else ""))
            else:
                rline.append("NOT SIGNED")
            head.append(Paragraph(escape(" · ".join(rline)), ParagraphStyle("rl", parent=small, textColor=colors.HexColor("#333333")
                                                                       if r["status"] == "signed" else red)))
            if r.get("remarks"):
                head.append(P(f"Remarks: {r['remarks']}", small))
        if x["result_type"] == "values":
            params = x["parameters"]
            first = [32 * mm, 26 * mm]
            rest = W - sum(first) - 16 * mm
            pw = rest / max(1, len(params))
            lims = {p["key"]: {limit_text(((r["eval"].get("params") or {}).get(p["key"]) or {}).get("low"),
                                          ((r["eval"].get("params") or {}).get(p["key"]) or {}).get("high"))
                               for b in blocks for r in b["rows"]} for p in params}
            one = {k: next(iter(v)) for k, v in lims.items() if len(v) == 1}     # the same limit on every row: say it once
            hdr = [P("Subject", tiny), P("Location", tiny)] + \
                  [P(f"{p['name']}" + (f" ({p['unit']})" if p.get("unit") else "") + (f"  limit {one[p['key']]}" if one.get(p["key"]) else ""), tiny)
                   for p in params] + [P("Result", tiny)]
            rows, st = [hdr], style(head_row=True)
            for b in blocks:
                s = subs[b["subject"]]
                if not b["rows"]:
                    rows.append([P(s["code"], tiny), P("–", tiny)] + [P("", tiny) for _ in params] + [P(BLOCK[b["status"]], tiny)])
                    if b["status"] in ("missing",):
                        st.append(("TEXTCOLOR", (-1, len(rows) - 1), (-1, len(rows) - 1), amber))
                    continue
                for r in b["rows"]:
                    ev = r["eval"]
                    cells = []
                    for p in params:
                        pe = (ev.get("params") or {}).get(p["key"]) or {}
                        val = (r.get("vals") or {}).get(p["key"])
                        lim = "" if p["key"] in one else limit_text(pe.get("low"), pe.get("high"))
                        txt = f"{fnum(val)}" + (f"<br/><font size='6' color='#777777'>{escape(lim)}</font>" if lim else "")
                        if pe.get("status") == "fail":
                            txt = f"<font color='#b42318'><b>{fnum(val)}</b></font>" + (f"<br/><font size='6' color='#777777'>{escape(lim)}</font>" if lim else "")
                        cells.append(Paragraph(txt, tiny))
                    res = {"pass": "Pass", "fail": "FAIL", "info": "Recorded", "missing": "Missing"}.get(ev["status"], ev["status"])
                    rows.append([P(s["code"], tiny), P(r.get("location") or f"#{r['seq']}", tiny)] + cells + [P(res, tiny)])
                    if ev["status"] == "fail":
                        st.append(("BACKGROUND", (0, len(rows) - 1), (-1, len(rows) - 1), colors.HexColor("#fde8e6")))
                if b["status"] == "too_few_locations":
                    rows.append([P(s["code"], tiny), P(f"{len(b['rows'])} of {b['required_locations']} locations measured", tiny)]
                                + [P("", tiny) for _ in params] + [P("Too few", tiny)])
                    st.append(("TEXTCOLOR", (0, len(rows) - 1), (-1, len(rows) - 1), amber))
            tb = Table(rows, colWidths=first + [pw] * len(params) + [16 * mm], repeatRows=1)
        else:
            hdr = [P(h, tiny) for h in ("Subject", "Location", "Outcome", "Evidence", "Notes")]
            rows, st = [hdr], style(head_row=True)
            for b in blocks:
                s = subs[b["subject"]]
                if not b["rows"]:
                    rows.append([P(s["code"], tiny), P("–", tiny), P(BLOCK[b["status"]], tiny), P("", tiny), P("", tiny)])
                    continue
                for r in b["rows"]:
                    ev = r["eval"]
                    rows.append([P(s["code"], tiny), P(r.get("location") or f"#{r['seq']}", tiny),
                                 P({"pass": "Pass", "fail": "FAIL", "evidence_missing": "Evidence missing"}.get(ev["status"], "Missing"), tiny),
                                 P(r.get("filename") or "–", tiny), P(r.get("notes") or "", tiny)])
                    if ev["status"] == "fail":
                        st.append(("BACKGROUND", (0, len(rows) - 1), (-1, len(rows) - 1), colors.HexColor("#fde8e6")))
            tb = Table(rows, colWidths=[32 * mm, 30 * mm, 22 * mm, 50 * mm, W - 134 * mm], repeatRows=1)
        tb.setStyle(TableStyle(st))
        story.append(CondPageBreak(40 * mm))
        if x is used[0]:
            head.insert(0, Paragraph("4. Results", h2))
        story.append(KeepTogether(head))
        story.append(tb)
        for v in [v for v in g.get("video_reviews_full") or [] if str(v["test_id"]) == str(x["id"])]:
            OV = {"consistent": "consistent with the expected airflow", "questions": "questions for the reviewer",
                  "not_assessable": "the video cannot support a conclusion"}
            missing = [c["label"] for c in v["checklist"] if c["status"] in ("not_filmed", "not_assessable")]
            concern = [c["label"] for c in v["checklist"] if c["status"] == "shown_concern"]
            txt = (f"AI video review of {v['filename']} ({v['subject_code']}, {STUDY_NAMES.get(v['study_type'], v['study_type'])}; advice, not a result): "
                   f"{OV[v['overall']]}." + (" Disagrees with the result recorded." if v["disagreement"] else "")
                   + (f" Concerns: {'; '.join(concern)}." if concern else "") + (f" Not shown or not assessable: {'; '.join(missing)}." if missing else "")
                   + (f" Identity: {v['checks'].get('identity', {}).get('status', '').replace('_', ' ')}." if v.get("checks") else "")
                   + f" {v['summary'] or ''}")
            story.append(Paragraph(escape(txt), ParagraphStyle("vr", parent=small, textColor=red if v["disagreement"] else colors.HexColor("#555555"))))
        notes = [f"{subs[b['subject']]['code']}: {b['warning']}" for b in blocks if b.get("warning")]
        if notes:
            story.append(P("; ".join(notes), small))

    # ---------------------------------------------------------------- 5. failures and follow-up
    story.append(Paragraph("5. Deviations and follow-up", h2))
    fails = [b for b in g["blocks"] if b["status"] == "fail"]
    follow = []
    if fails:
        follow.append(("Failed tests", "; ".join(f"{tests[b['test_id']]['code']} on {subs[b['subject']]['code']}" for b in fails)))
    if t.get("impact"):
        follow.append(("Impact assessment", f"{t['impact']['number']} – {t['impact']['status'].replace('_', ' ')}"))
    if t.get("deviation"):
        follow.append(("Deviation", f"{t['deviation']['number']} – {t['deviation']['status'].replace('_', ' ')}"))
    if t.get("remarks"):
        follow.append(("Remarks", t["remarks"]))
    if follow:
        kv(follow)
    else:
        story.append(P("No failures; no deviation or impact assessment was needed." if done and vd == "pass" else "None recorded."))

    # ---------------------------------------------------------------- 6. evidence
    ev_rows = [(r.get("filename"), str(r["file_id"])) for b in g["blocks"] for r in b["rows"] if r.get("file_id")]
    for r in recs.values():
        if r.get("report_file_id"):
            ev_rows.insert(0, (r.get("report_filename"), str(r["report_file_id"])))
    if rep:
        ev_rows.insert(0, (rep["filename"], str(rep["id"])))
    if ev_rows:
        story.append(Paragraph("6. Evidence files", h2))
        seen, rows = set(), [[P(h, cellb) for h in ("File", "SHA-256")]]
        for name, fid in ev_rows:
            if fid in seen:
                continue
            seen.add(fid)
            rows.append([P(name, small), P((files.get(fid) or {}).get("sha256") or "–", tiny)])
        tb = Table(rows, colWidths=[75 * mm, W - 75 * mm], repeatRows=1)
        tb.setStyle(TableStyle(style(head_row=True)))
        story.append(tb)

    # ---------------------------------------------------------------- 7. signatures
    story.append(Paragraph(f"{7 if ev_rows else 6}. Signatures", h2))
    sigs = []
    for label, s in (("Completed", t.get("signature")), ("Reviewed", t.get("review_signature"))):
        if s:
            sigs.append((label, "<br/>".join(escape(x) for x in (
                f"{s['user_name']} <{s['user_email']}> · {s['signed_at']:%Y-%m-%d %H:%M} UTC", f"Meaning: {s['statement']}",
                f"Record SHA-256: {s['record_hash']}"))))
    tsig = [r for r in recs.values() if r["status"] == "signed" and r.get("signature_id")]
    if tsig:
        rows = [[P(h, cellb) for h in ("Test", "Signed by", "Date (UTC)", "Record SHA-256")]]
        for r in sorted(tsig, key=lambda r: r["test_code"]):
            rows.append([P(r["test_code"], small), P(f"{r.get('signed_by_name')} <{r.get('sig_email') or ''}>", small),
                         P(f"{r['signed_at']:%Y-%m-%d %H:%M}", small), P(r.get("sig_hash") or "–", tiny)])
        tb = Table(rows, colWidths=[24 * mm, 58 * mm, 28 * mm, W - 110 * mm], repeatRows=1)
        tb.setStyle(TableStyle(style(head_row=True)))
        story.append(P("Each test is signed by the person who recorded it: “I confirm this test was performed as recorded and its "
                       "results are true and complete.”", small))
        story.append(tb)
        story.append(Spacer(1, 4))
    if sigs:
        tb = Table([[P(k, cellb), Paragraph(v, small)] for k, v in sigs],
                   colWidths=[45 * mm, W - 45 * mm])
        tb.setStyle(TableStyle(style(head_col=True)))
        story.append(tb)
    if demo and done:
        story.append(P("Demonstration record loaded with the sample data – not signed, not valid for GMP use."))
    elif not done:
        story.append(P("The task is not completed. This draft is not valid for GMP use."))
    elif not t.get("review_signature"):
        story.append(P("Completed and signed; QA review not yet signed.", small))

    status = ("DEMO" if demo else "REVIEWED" if t.get("review_signature") else "COMPLETED") if done else "DRAFT – not valid"

    def page(cv, doc):
        cv.saveState()
        cv.setFont(bold, 12)
        cv.drawString(15 * mm, A4[1] - 14 * mm, f"Requalification report {t['number']}")
        cv.setFont(reg, 8)
        cv.drawString(15 * mm, A4[1] - 19 * mm, f"{company} · {a['code']} {a['name_en']}"[:115])
        cv.setFont(bold, 9)
        if done and not demo:
            cv.setFillColorRGB(0.09, 0.5, 0.25)
        else:
            cv.setFillColorRGB(0.75, 0.1, 0.1)
        cv.drawRightString(A4[0] - 15 * mm, A4[1] - 14 * mm, status)
        cv.setFillColorRGB(0.35, 0.35, 0.35)
        cv.setFont(reg, 7)
        cv.drawString(15 * mm, 9 * mm, f"Printed {today.isoformat()} from ComMach · {t['number']} · page {doc.page}")
        cv.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=24 * mm, bottomMargin=15 * mm,
                            title=f"Requalification report {t['number']} {a['code']}", author=company)
    doc.build(story, onFirstPage=page, onLaterPages=page)
    return buf.getvalue()
