"""AI review of airflow visualisation (smoke study) videos.

The video is sampled into frames (ffmpeg); the AI describes each frame — what is filmed, what the smoke does, whether
the camera is steady, any text it can read (room or unit codes, labels, nameplates, dates, pressure gauges) — and then
builds a timeline and walks the checklist for the study type. ComMach itself checks what it can against its own data:
the codes read against the room or unit, gauge readings against the room's pressure limits, and the review against the
result recorded for the test. The review is advice for the person who signs the test; it never sets a result.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile

STUDIES = ("laf_horizontal", "laf_vertical", "room_turbulent", "room_unidirectional")

EXPECTED = {
    "laf_horizontal": "A horizontal (cross-flow) laminar airflow unit: the HEPA filter is the back wall and the air should travel "
                      "in straight, parallel streams across the work surface towards the open front, without turbulence, reverse "
                      "flow or dead zones, and leave at the front without room air being drawn in.",
    "laf_vertical": "A vertical (down-flow) laminar airflow unit: the HEPA filter is in the ceiling of the unit and the air should "
                    "travel straight down onto the work surface in parallel streams and leave at the front and rear grilles or "
                    "edges, without turbulence, upward or reverse flow, and without smoke escaping out towards the operator.",
    "room_turbulent": "A cleanroom with turbulent (mixing) ventilation: supply air comes from ceiling diffusers and mixes with the "
                      "room air; return grilles (often low on the walls) should draw smoke in; with doors closed, smoke at a door "
                      "gap should move from the higher-pressure room to the lower-pressure room; no smoke should stagnate in "
                      "corners or behind equipment, and critical points near open product should be swept clean.",
    "room_unidirectional": "A cleanroom or zone with unidirectional (laminar) downflow: air should come straight down from the "
                           "filter ceiling over the critical zone, sweep critical points (first air) without turbulence or "
                           "backflow, and leave at low-level returns; door gaps should show flow from higher to lower pressure.",
}

# (key, what must be shown)
CHECKLIST = {
    "laf_horizontal": [
        ("face_coverage", "Smoke released across the filter face: left, centre and right, at several heights"),
        ("parallel_flow", "Flow in straight, parallel streams across the work surface towards the opening"),
        ("no_reverse", "No reverse flow, turbulence or dead zones, including the corners"),
        ("front_edge", "At the front opening: smoke leaves outwards, no room air drawn in"),
        ("obstruction", "Flow around an object placed in the work zone"),
    ],
    "laf_vertical": [
        ("curtain", "Smoke curtain under the filter across the work zone"),
        ("downward", "Flow straight down to the work surface in parallel streams"),
        ("no_escape", "At the front opening: no smoke escaping towards the operator"),
        ("grilles", "Air leaves at the front and rear grilles or edges"),
        ("obstruction", "Flow around an object placed in the work zone"),
    ],
    "room_turbulent": [
        ("diffusers", "Each supply diffuser: smoke pushed out and mixed into the room"),
        ("returns", "Each return grille draws the smoke in"),
        ("door_gaps", "Closed door gaps: flow from the higher- to the lower-pressure room"),
        ("dead_zones", "Corners and behind equipment: no stagnant smoke"),
        ("critical_points", "Critical points near open product swept clean"),
    ],
    "room_unidirectional": [
        ("curtain", "Smoke curtain under the filter ceiling over the critical zone"),
        ("downward", "Flow straight down over the critical zone, no turbulence or backflow"),
        ("critical_points", "First air at the critical points and during interventions"),
        ("returns", "Air leaves at the low-level returns"),
        ("door_gaps", "Closed door gaps: flow from the higher- to the lower-pressure room"),
    ],
}
TECHNIQUE = [
    ("identified", "The room or unit is identified on camera (code or label)"),
    ("dated", "The date is shown on camera"),
    ("steady", "Steady camera at each point"),
    ("smoke_amount", "Light smoke that shows the streams, not a fog that fills the view"),
    ("raw", "The raw recording (no titles, cuts or music)"),
    ("time_per_point", "Enough time at each point to see the behaviour"),
]
STATUS = ("shown_ok", "shown_concern", "not_assessable", "not_filmed")
OVERALL = ("consistent", "questions", "not_assessable")
MAX_FRAMES = 60
GUIDANCE = ("Recording: say or show the room / unit code and the date at the start; keep the camera steady (a tripod or "
            "a support) at each point for at least 10 seconds; release light smoke so the streams are visible, not a fog; "
            "film every supply diffuser and return, each closed door gap, the critical points; keep the raw, unedited file.")


def default_study(test_code: str, subject: dict) -> str:
    if subject.get("role") == "room":
        return "room_unidirectional" if (subject.get("room") or {}).get("unidirectional") else "room_turbulent"
    text = " ".join(str(subject.get(k) or "") for k in ("name_en", "code", "model")).lower()
    return "laf_horizontal" if re.search(r"horizontal|cross.?flow|\bh\d*\b", text) else "laf_vertical"


def ffmpeg_ok() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def frames(data: bytes, max_frames: int = MAX_FRAMES, width: int = 640) -> tuple[float, list[tuple[float, bytes]]]:
    """Sample the video evenly (at most one frame every 2 s, at most `max_frames`); returns (duration, [(t, jpeg)])."""
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "v")
        with open(src, "wb") as fh:
            fh.write(data)
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", src],
                             capture_output=True, text=True, timeout=60)
        try:
            dur = float(out.stdout.strip())
        except ValueError:
            raise ValueError("not a readable video")
        step = max(2.0, dur / max_frames)
        n = max(1, min(max_frames, int(dur / step) + 1))
        times = [round(min(dur - 0.05, i * step + 0.5), 2) for i in range(n)]
        res = []
        for i, t in enumerate(times):
            p = os.path.join(d, f"f{i:03d}.jpg")
            subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", src, "-frames:v", "1", "-vf",
                            f"scale='min({width},iw)':-2", "-q:v", "4", p], timeout=60, check=False)
            if os.path.exists(p):
                with open(p, "rb") as fh:
                    res.append((t, fh.read()))
        if not res:
            raise ValueError("no frames could be read")
        return dur, res


def fmt_t(t: float) -> str:
    t = int(round(t))
    return f"{t // 60}:{t % 60:02d}"


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def own_checks(text_read: list[dict], subject: dict, asset: dict | None) -> dict:
    """What ComMach checks itself: identity against the room / unit, pressure gauges against the room's limits."""
    codes = [c for c in (subject.get("code"), (subject.get("room") or {}).get("alt_code"), (asset or {}).get("serial_no"),
                         (asset or {}).get("model")) if c]
    ids = [x for x in text_read if x.get("kind") in ("room_code", "equipment_label", "nameplate", "title")]
    match = [x for x in ids if any(_norm(c) and (_norm(c) in _norm(x.get("text", "")) or _norm(x.get("text", "")) in _norm(c))
                                   for c in codes if len(_norm(c)) >= 3)]
    identity = {"expected": codes, "read": ids[:12], "status": "match" if match else ("mismatch" if ids else "not_shown")}
    if asset and asset.get("manufacturer"):
        mf = _norm(asset["manufacturer"])
        named = [x for x in ids if x.get("kind") in ("nameplate", "equipment_label") and x.get("manufacturer")]
        if named and not any(mf in _norm(x["manufacturer"]) or _norm(x["manufacturer"]) in mf for x in named):
            identity["manufacturer_differs"] = [x["manufacturer"] for x in named]
    gauges = []
    room = subject.get("room") or {}
    lo, hi = room.get("dp_min"), room.get("dp_max")
    for x in text_read:
        if x.get("kind") != "gauge" or x.get("value") is None:
            continue
        try:
            v = float(x["value"])
        except (TypeError, ValueError):
            continue
        unit = str(x.get("unit") or "").lower()
        if unit in ("mmh2o", "mm wc", "mmwc", "mm h2o"):
            v = v * 9.80665
        elif unit in ("inwc", "in wc", "in h2o", "inh2o"):
            v = v * 249.089
        ok = None if (lo is None and hi is None) or unit not in ("pa", "mmh2o", "mm wc", "mmwc", "mm h2o", "inwc", "in wc", "in h2o", "inh2o", "") \
            else (lo is None or v >= float(lo)) and (hi is None or v <= float(hi))
        gauges.append({"t": x.get("t"), "text": x.get("text"), "pa": round(v, 1), "low": lo, "high": hi, "ok": ok})
    dates = [x for x in text_read if x.get("kind") == "date"][:4]
    return {"identity": identity, "gauges": gauges, "dates": dates}


def clean_review(d: dict, study: str, times: list[float]) -> dict:
    """Keep only what the schema allows; fill every checklist and technique item."""
    keys = dict(CHECKLIST[study])
    tmax = max(times) if times else 0
    segs = []
    for s in (d.get("segments") or [])[:40]:
        if not isinstance(s, dict):
            continue
        try:
            a, b = float(s.get("from") or 0), float(s.get("to") or s.get("from") or 0)
        except (TypeError, ValueError):
            continue
        segs.append({"from": max(0.0, min(a, tmax)), "to": max(0.0, min(max(a, b), tmax + 2)), "location": str(s.get("location") or "other")[:40],
                     "observation": str(s.get("observation") or "")[:400], "assessable": bool(s.get("assessable")), "concern": bool(s.get("concern"))})
    got = {str(c.get("key")): c for c in (d.get("checklist") or []) if isinstance(c, dict)}
    checklist = []
    for k, label in CHECKLIST[study]:
        c = got.get(k) or {}
        st = c.get("status") if c.get("status") in STATUS else "not_filmed"
        checklist.append({"key": k, "label": label, "status": st, "evidence": str(c.get("evidence") or "")[:80], "note": str(c.get("note") or "")[:300]})
    tgot = {str(c.get("key")): c for c in (d.get("technique") or []) if isinstance(c, dict)}
    technique = [{"key": k, "label": label, "ok": tgot.get(k, {}).get("ok") if isinstance(tgot.get(k, {}).get("ok"), bool) else None,
                  "note": str(tgot.get(k, {}).get("note") or "")[:300]} for k, label in TECHNIQUE]
    overall = d.get("overall") if d.get("overall") in OVERALL else "not_assessable"
    if overall == "consistent" and any(c["status"] in ("shown_concern", "not_filmed") for c in checklist):
        overall = "questions"
    if all(c["status"] in ("not_assessable", "not_filmed") for c in checklist):
        overall = "not_assessable"
    del keys
    return {"segments": segs, "checklist": checklist, "technique": technique, "overall": overall,
            "summary": str(d.get("summary") or "")[:1500]}


def dumps(v) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)
