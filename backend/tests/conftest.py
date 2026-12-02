"""End-to-end test harness: a fresh database and a real uvicorn server.

Set TEST_DATABASE_ADMIN_URL to a PostgreSQL URL with rights to create databases,
for example postgresql://postgres@127.0.0.1:5432/postgres
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent
ADMIN_URL = os.environ.get("TEST_DATABASE_ADMIN_URL", "postgresql://postgres@127.0.0.1:5433/postgres")
TEST_DB = "commach_e2e"
PLATFORM_EMAIL = "owner@comp11labs.test"
PLATFORM_PASSWORD = "Initial#Pass2026"


def _db_url(name: str) -> str:
    base, _, _ = ADMIN_URL.rpartition("/")
    return f"{base}/{name}"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Client:
    """Minimal browser-like client with its own cookie jar."""

    def __init__(self, base: str):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def call(self, method: str, path: str, body=None, csrf: bool = True, raw: bool = False):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if csrf:
            req.add_header("X-Requested-With", "commach")
        try:
            with self.opener.open(req) as resp:
                content = resp.read()
                return resp.status, (content if raw else json.loads(content or b"{}")), resp.headers
        except urllib.error.HTTPError as e:
            content = e.read()
            return e.code, (content if raw else json.loads(content or b"{}")), e.headers

    def get(self, path, **kw):
        return self.call("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.call("POST", path, body if body is not None else {}, **kw)

    def patch(self, path, body, **kw):
        return self.call("PATCH", path, body, **kw)

    def put(self, path, body, **kw):
        return self.call("PUT", path, body, **kw)

    def upload(self, filename: str, data: bytes, purpose: str = "attachment"):
        import urllib.parse
        req = urllib.request.Request(self.base + "/api/files?filename=" + urllib.parse.quote(filename) + "&purpose=" + purpose,
                                     data=data, method="POST")
        req.add_header("Content-Type", "application/octet-stream")
        req.add_header("X-Requested-With", "commach")
        try:
            with self.opener.open(req) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def login(self, email: str, password: str):
        return self.post("/api/auth/login", {"email": email, "password": password})


@pytest.fixture(scope="session")
def db_url():
    import psycopg
    conn = psycopg.connect(ADMIN_URL, autocommit=True)
    conn.execute(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)')
    conn.execute(f'CREATE DATABASE "{TEST_DB}"')
    conn.close()
    return _db_url(TEST_DB)


class FakeAI:
    """Stands in for an OpenAI-compatible vision/chat API: answers the nameplate and import-mapping prompts."""

    def __init__(self):
        import http.server
        import threading
        self.requests: list[dict] = []
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
                out = json.dumps(fake.reply(body)).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @staticmethod
    def reply(body):
        text = json.dumps(body["messages"], ensure_ascii=False)
        if "You are a GMP qualification reviewer" in text:
            content = {"segments": [{"from": 0, "to": 6, "location": "title", "observation": "Room code R-101 and the date shown.",
                                     "assessable": True, "concern": False},
                                    {"from": 6, "to": 14, "location": "diffuser", "observation": "Smoke pushed out of the diffuser and mixed.",
                                     "assessable": True, "concern": False},
                                    {"from": 14, "to": 20, "location": "return", "observation": "Smoke does not reach the return grille.",
                                     "assessable": True, "concern": True}],
                       "checklist": [{"key": "diffusers", "status": "shown_ok", "evidence": "0:06-0:14"},
                                     {"key": "returns", "status": "shown_concern", "evidence": "0:14-0:20", "note": "No smoke drawn into the grille."},
                                     {"key": "door_gaps", "status": "not_filmed"}, {"key": "bogus", "status": "shown_ok"}],
                       "technique": [{"key": "identified", "ok": True}, {"key": "steady", "ok": False, "note": "Handheld"}],
                       "overall": "consistent", "summary": "The diffuser is shown; the return does not draw the smoke in; no door gap was filmed."}
        elif "Each image below is one frame" in text:
            import re as _re
            ts = [float(x) for x in _re.findall(r"Frame at t = ([0-9.]+) s", text)]
            content = {"frames": [{"t": t, "location": "diffuser" if t < 14 else "return", "smoke": "light_streams",
                                   "direction": "outwards" if t < 14 else "unclear", "camera": "moving", "note": "Smoke at the point."} for t in ts],
                       "text_read": ([{"t": ts[0], "kind": "room_code", "text": "Room R-101 Dispensing"},
                                      {"t": ts[0], "kind": "gauge", "text": "8 Pa", "value": 8, "unit": "Pa"}] if ts and ts[0] < 1 else [])}
        elif "read equipment nameplates" in text:
            content = {"fields": {"name_en": "Analytical balance", "name_ar": "ميزان تحليلي", "manufacturer": "Mettler Toledo",
                                  "model": "XPR205", "serial_no": "B123456789", "capacity": "220 g", "range_min": 0,
                                  "range_max": 220, "unit": "g", "resolution": "d = 0.01 mg", "class_code": "BALANCE"},
                       "confidence": {"serial_no": "high", "model": "high"}, "printed_text": ["METTLER TOLEDO", "XPR205"],
                       "notes": "Clear photo."}
        elif "own equipment register" in text:
            content = {"columns": {"Equip. ID": "code", "Description": "name_en", "Type": "class_code",
                                   "Make": "manufacturer", "S/N": "serial_no", "Location": "room_code",
                                   "Measuring range": "range", "Condition": "status", "Wrong header": "code"},
                       "classes": {"Magnehelic": "DPGAUGE", "Balance": "BALANCE", "P. gauge": "PGAUGE", "Weird": "NOPE"},
                       "status": {"OK": "in_service", "Under repair": "out_of_service"},
                       "criticality": {}, "notes": "Check the Location column."}
        elif "calibration certificates" in text:
            content = {"certificate_no": "NCS-2026-0457", "lab_name": "Nile Calibration Services",
                       "accreditation_no": "EGAC CL-000", "calibration_date": "2026-01-10", "next_due_date": "2027-01-10",
                       "instrument": {"manufacturer": "Sartorius", "model": "X1", "serial_no": "sn-ext-1"},
                       "environment": {"temperature": "21.0 °C", "humidity": "45 %RH"},
                       "standards": [{"description": "E2 weights", "id": "W-9", "certificate_no": "W-2025-1", "due_date": "2027-05-01"}],
                       "readings": [{"parameter": "Mass", "nominal": "100", "unit": "g", "as_found": "100,0004", "uncertainty": 0.0001},
                                    {"parameter": "Mass", "nominal": 200, "unit": "g", "as_found": 200.0002, "uncertainty": 0.0002},
                                    {"parameter": "Mass", "nominal": 50, "unit": "g", "as_found": 50.0001}],
                       "conformity": "The instrument complies with the stated tolerance.", "notes": ""}
        elif "equipment maintenance manuals" in text:
            content = {"equipment": {"manufacturer": "Fette", "model": "P1200", "description": "Rotary tablet press"},
                       "groups": [{"title": "Monthly maintenance", "interval_value": 1, "interval_unit": "month", "est_minutes": 120,
                                   "items": [{"item_type": "check", "parameter": "Lubricate the cam tracks", "file_page": 2, "section": "6.1.2"},
                                             {"item_type": "reading", "parameter": "Hydraulic pressure", "unit": "bar",
                                              "low_limit": "120", "high_limit": 80, "file_page": "3", "section": "9.9", "notes": "at full speed"},
                                             {"item_type": "weird", "parameter": "Check punches", "file_page": 7},
                                             {"item_type": "check", "parameter": ""}],
                                   "spare_parts": [{"name": "Feeder seal kit", "part_no": "P1200-FS-01", "qty": "1", "file_page": 1}]},
                                  {"title": "Yearly overhaul", "interval_value": "12", "interval_unit": "month", "hours_interval": "4000",
                                   "items": [{"item_type": "check", "parameter": "Replace turret bearings", "page": "6-20"}],
                                   "spare_parts": []},
                                  {"title": "Empty", "interval_value": 1, "interval_unit": "week", "items": []}],
                       "notes": "Hours-based intervals converted."}
        elif "You are Ask ComMach" in text:
            import re as _re
            if "LOOKUP RESULTS" not in text:
                content = {"lookups": [{"tool": "tasks", "args": {"kind": "calibration", "state": "completed", "limit": 5}},
                                       {"tool": "kpis", "args": {"kind": "calibration", "months": 12}},
                                       {"tool": "nope", "args": {}}]}
            else:
                nums = _re.findall(r"CAL-\d{4}-\d{4}", text)
                content = {"answer": f"The last calibration was **{nums[0] if nums else 'none'}**.",
                           "refs": [{"type": "task", "code": nums[0] if nums else ""}, {"type": "asset", "code": "THG-110"}]}
        elif "requalification report" in text:
            content = {"report_no": "RQ-DEMO-01", "notes": "Page 2 is the particle counter certificate.",
                       "pages": [{"page": 1, "kind": "results", "title": "Rooms temperature and relative humidity", "instrument": "T-55"}],
                       "entries": [{"test": "RM-TEMP", "subject": "R-105", "printed": "Coating room 01XX105", "location": f"P{i}",
                                    "values": {"t": v}, "contractor_result": "Yes"} for i, v in enumerate([21.4, 21.6, 22.0, 26.1, 21.9], 1)]
                       + [{"test": "RM-RH", "subject": "R-105", "printed": "Coating room", "location": "P1", "values": {"rh": "50.4"}},
                          {"test": "RM-DP", "subject": "R-106", "printed": "Capsule filling", "location": "Corridor B1-CT", "values": {"dp": 7}},
                          {"test": "RM-TEMP", "subject": None, "printed": "Production MGT II 01XX129", "location": "P1", "values": {"t": 20.4}},
                          {"test": "NOPE", "subject": "R-105", "printed": "?", "values": {"x": 1}}]}
        elif "instrument risk assessment" in text:
            content = {"measures": "Temperature and humidity of the finished goods store.", "use_area": "environment",
                       "products": "[products stored in the warehouse]", "failure_effect": "Storage outside label conditions not seen.",
                       "controls": "none known", "severity": 3, "severity_reason": "Storage conditions.", "occurrence": "2",
                       "occurrence_reason": "Stable type.", "detectability": 4, "detectability_reason": "Only at calibration.",
                       "parameters": [{"parameter": "Temperature", "points": "15, 25, 30", "unit": "°C", "tolerance": "± 0.5 °C",
                                       "requirement": "Store below 25 °C", "rationale": "Covers the storage range."}, {"parameter": ""}],
                       "rationale": "Environment monitoring.", "reviewer_notes": ["Confirm the products stored."]}
        elif "impact assessment" in text:
            content = {"summary": "The balance was found out of tolerance at 100 g.", "scope": "QC balance room R-203.",
                       "products": "Review assay results weighed on the balance during the period.", "risk": "medium",
                       "risk_reason": "Error is small relative to assay limits.", "actions": ["Quarantine", "Review results"],
                       "conclusion": "Draft: no product impact expected pending the review.",
                       "risk_assessment_review": "No risk assessment: write one for this instrument."}
        else:
            content = {"ok": True}
        return {"model": body["model"], "choices": [{"message": {"role": "assistant", "content": json.dumps(content, ensure_ascii=False)}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}}


@pytest.fixture(scope="session")
def fake_ai():
    f = FakeAI()
    yield f
    f.httpd.shutdown()


@pytest.fixture(scope="session")
def server(db_url, fake_ai):
    port = _free_port()
    env = dict(os.environ, DATABASE_URL=db_url, COOKIE_SECURE="false",
               QWEN_API_KEY="test-key", QWEN_BASE_URL=fake_ai.url, DATA_DIR=str(BACKEND / "tests" / ".data"),
               PLATFORM_ADMIN_EMAIL=PLATFORM_EMAIL, PLATFORM_ADMIN_PASSWORD=PLATFORM_PASSWORD,
               FRONTEND_DIST=str(BACKEND / "tests" / "no-frontend"), LOG_LEVEL="WARNING", SCHEDULER_SECONDS="0",
               GMAIL_APP_PASSWORD="")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port),
                             "--host", "127.0.0.1"], cwd=BACKEND, env=env)
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(base + "/api/health", timeout=1)
            break
        except Exception:
            if proc.poll() is not None:
                raise RuntimeError("Server exited during start-up")
            time.sleep(0.1)
    else:
        proc.kill()
        raise RuntimeError("Server did not start")
    yield base
    proc.terminate()
    proc.wait(timeout=10)


@pytest.fixture
def client(server):
    return Client(server)


@pytest.fixture(scope="session")
def platform(server):
    """A signed-in platform administrator who has already changed the first password."""
    c = Client(server)
    status, body, _ = c.login(PLATFORM_EMAIL, PLATFORM_PASSWORD)
    assert status == 200, body
    status, body, _ = c.post("/api/auth/change-password",
                             {"current_password": PLATFORM_PASSWORD, "new_password": "Owner#Secure2026"})
    assert status == 200, body
    return c


def sign_in_first_time(server: str, email: str, temp: str, new_password: str) -> Client:
    c = Client(server)
    status, body, _ = c.login(email, temp)
    assert status == 200, body
    status, body, _ = c.post("/api/auth/change-password", {"current_password": temp, "new_password": new_password})
    assert status == 200, body
    return c


@pytest.fixture(scope="session")
def two_companies(server, platform):
    out = {}
    for code, email in (("ACME", "admin@acme.test"), ("NILE", "admin@nile.test")):
        status, body, _ = platform.post("/api/platform/tenants", {
            "code": code, "name": f"{code} Pharma", 
            "admin": {"email": email, "full_name": f"{code} Admin"}})
        assert status == 200, body
        admin = sign_in_first_time(server, email, body["temporary_password"], f"{code}#Admin2026x")
        status, site, _ = admin.post("/api/sites", {"code": "CAI", "name": f"{code} Cairo plant"})
        assert status == 200, site
        out[code] = {"tenant": body["tenant"], "admin": admin, "site": site}
    return out


