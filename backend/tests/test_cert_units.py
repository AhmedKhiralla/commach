"""Certificate reading: error and uncertainty columns printed in another unit than the readings (mg against g)."""
import datetime as dt

from app.ai_tasks import certificate_checks, convert_unit

ST = {"uncertainty_ratio_min": 4}


def test_convert_unit():
    assert abs(convert_unit(0.06, "mg", "g") - 0.06e-3) < 1e-15
    assert abs(convert_unit(2.5, "mbar", "Pa") - 250) < 1e-9
    assert convert_unit(0.3, "°C", "K") == 0.3 and convert_unit(5, None, "g") == 5 and convert_unit(5, "g", "g") == 5
    assert convert_unit(1, "mg", "bar") is None and convert_unit(1, "furlong", "m") is None


def _check(uncertainty):
    rows = [{"seq": 1, "item_type": "point", "low_limit": 9.9998, "high_limit": 10.0002}]     # 10 g ± 0.2 mg
    task = {"asset": {"serial_no": "SN1"}, "results": rows, "window_end": dt.date.today(), "vendor_id": None}
    x = {"instrument": {"serial_no": "SN1"}, "calibration_date": dt.date.today().isoformat(), "standards": [{"id": "W1"}]}
    checks = certificate_checks(None, task, x, [{"seq": 1, "as_found": 10.00004, "uncertainty": uncertainty}], [], ST)
    return next(c for c in checks if c["key"] == "uncertainty")


def test_uncertainty_ratio_and_unit_mixups():
    assert _check(0.04e-3)["status"] == "ok"                      # 0.2 mg / 0.04 mg = 5:1
    low = _check(0.06e-3)                                          # 3.3:1, a real finding
    assert low["status"] == "warn" and low["values"]["low"] == [{"seq": 1, "ratio": 3.33}] and "units" not in low["values"]
    mixup = _check(0.06)                                           # 0.06 read as g: a unit mix-up, not a ratio of 0:1
    assert mixup["status"] == "warn" and mixup["values"]["units"] is True
