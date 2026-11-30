"""Import of a plant's own register laid out its own way: every type, status and impact word gets a proposal."""
from pathlib import Path

from conftest import sign_in_first_time

FILE = Path(__file__).parent / "data" / "plant_register_own_layout.xlsx"
# what a reviewer (or the AI) sets for the columns; the class, status and impact words are left to ComMach
MAPPING = {"S.No.": None, "Instrument / Equip. No.": "code", "Description": "name_en", "الوصف بالعربي": "name_ar",
           "Equipment Group": "class_code", "Make": "manufacturer", "Model": "model", "Sr. No.": "serial_no",
           "Bldg.": "building_code", "Section": "area_code", "Room No.": "room_code", "User Dept.": "department_code",
           "Range": "range", "L.C.": "resolution", "Acc. Criteria": "accuracy", "Impact on Product": "gmp_criticality",
           "Calibration (Y/N)": "calibration_required", "PM Applicable": "pm_required", "Cal. Frequency": None,
           "Last Cal. Date": None, "Inst. Date": "install_date", "Condition": "status", "Remarks": "notes"}


def test_own_register_maps_every_word(server, platform):
    st, body, _ = platform.post("/api/platform/tenants", {"code": "OWNREG", "name": "Own Register Pharma",
                                                          "admin": {"email": "admin@ownreg.test", "full_name": "Reg Admin"}})
    assert st == 200, body
    a = sign_in_first_time(server, "admin@ownreg.test", body["temporary_password"], "OwnReg#Admin2026x")
    st, site, _ = a.post("/api/sites", {"code": "P2", "name": "Plant 2"})
    assert st == 200, site
    st, up = a.upload("Plant2.xlsx", FILE.read_bytes(), "import")
    assert st == 200, up
    st, p, _ = a.post("/api/assets/import/preview", {"file_id": up["id"], "site_id": site["id"], "mapping": MAPPING})
    assert st == 200, p
    assert p["header_row"] == 5 and p["sheet"] == "Equipment List"
    assert set(p["class_values"]) <= set(p["classes"]), set(p["class_values"]) - set(p["classes"])
    assert p["classes"]["Diff. Pressure Gauge"] == "DPGAUGE" and p["classes"]["Pressure Gauge"] == "PGAUGE"
    assert p["classes"]["Temp. & RH Recorder"] == "LOGGER" and p["classes"]["Utility Equipment"] == "UTILITY"
    assert p["classes"]["Process Equipment"] == "MACHINE" and p["classes"]["Timer"] == "TOOL"
    assert p["status"] == {"Working": "in_service", "Under Repair": "out_of_service", "Not in use": "standby",
                           "OK": "in_service", "Scrapped": "retired"}
    assert p["criticality"] == {"Direct": "critical", "Indirect": "major"}
    assert p["summary"]["ok"] == 30 and p["summary"]["errors"] == 0, [r for r in p["rows"] if r["errors"]][:3]
    st, c, _ = a.post("/api/assets/import/commit", {"file_id": up["id"], "site_id": site["id"], "mapping": MAPPING})
    assert st == 200 and len(c["created"]) == 30, c


def test_ai_leaving_out_required_columns_is_covered(server, platform):
    """If the AI does not map the code or class column, plain header names still do (here the stand-in AI maps neither)."""
    st, body, _ = platform.post("/api/platform/tenants", {"code": "OWNREG2", "name": "Own Register 2",
                                                          "admin": {"email": "admin@ownreg2.test", "full_name": "Reg Admin"}})
    a = sign_in_first_time(server, "admin@ownreg2.test", body["temporary_password"], "OwnReg#Admin2026x")
    _, site, _ = a.post("/api/sites", {"code": "P2", "name": "Plant 2"})
    a.put("/api/settings/ai", {"provider": "qwen", "daily_limit": 50})
    _, up = a.upload("Plant2.xlsx", FILE.read_bytes(), "import")
    st, p, _ = a.post("/api/assets/import/preview", {"file_id": up["id"], "site_id": site["id"], "use_ai": True})
    assert st == 200, p
    assert p["mapping"]["Equipment Group"] == "class_code" and p["mapping"]["Instrument / Equip. No."] == "code"
    assert p["missing_required"] == [] and set(p["class_values"]) <= set(p["classes"])
    assert p["summary"]["errors"] == 0 and p["summary"]["ok"] == 30


def test_duplicate_code_names_the_other_row(server, platform):
    st, body, _ = platform.post("/api/platform/tenants", {"code": "OWNREG3", "name": "Own Register 3",
                                                          "admin": {"email": "admin@ownreg3.test", "full_name": "Reg Admin"}})
    a = sign_in_first_time(server, "admin@ownreg3.test", body["temporary_password"], "OwnReg#Admin2026x")
    _, site, _ = a.post("/api/sites", {"code": "P2", "name": "Plant 2"})
    _, up = a.upload("Plant2.xlsx", (Path(__file__).parent / "data" / "plant_register_with_duplicate.xlsx").read_bytes(), "import")
    st, p, _ = a.post("/api/assets/import/preview", {"file_id": up["id"], "site_id": site["id"], "mapping": MAPPING})
    bad = [r for r in p["rows"] if r["errors"]]
    assert p["summary"]["errors"] == 1 and bad[0]["row"] == 30
    assert bad[0]["errors"] == ["code: repeated in the sheet – row 2 already has QC/BAL/002; keep one, or correct the code"]
    st, err, _ = a.post("/api/assets/import/commit", {"file_id": up["id"], "site_id": site["id"], "mapping": MAPPING})
    assert st == 422 and err["error"]["code"] == "import_errors"
