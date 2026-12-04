import base64
import hashlib
import json
import sqlite3

import pytest

from openmollab import elisa
from openmollab.mcp_server import MCPServer
from openmollab.storage import ApiError, Store
from test_backend import BASE, client, ok, project


def plate(decreasing=False):
    # Known, analytically invertible curve and reference-free dilution check.
    def response(x):
        return .18 + (2.2 if not decreasing else -2.2) * (x ** 1.3 / (4 ** 1.3 + x ** 1.3)) + (2.2 if decreasing else 0)

    rows = ["well,role,sample,concentration,od450,dilution,unit", "A1,blank,,,.08,,"]
    for n, x in enumerate((0, .25, .5, 1, 2, 4, 8, 16, 32), 2):
        rows.append(f"A{n},standard,,{x},{response(x)},,ng/mL")
    for i, offset in enumerate((.003, -.003), 1):
        rows.append(f"B{i},sample,Case,,{response(3) + offset},5,ng/mL")
    rows.append("B3,sample,Outside,,4,1,ng/mL")
    return ("\r\n".join(rows) + "\r\n").encode()


@pytest.mark.parametrize("decreasing", [False, True])
def test_logistic_interpolation_and_bounds(decreasing):
    result = elisa.analyze(plate(decreasing))
    assert result["fit"]["ec50"] == pytest.approx(4, rel=1e-6)
    assert result["fit"]["hill_slope"] == pytest.approx(1.3, rel=1e-6)
    assert result["fit"]["direction"] == ("decreasing" if decreasing else "increasing")
    assert result["mean_blank_od450"] == .08 and result["well_count"] == 13
    sample, outside = result["samples"]
    assert sample["concentration"] == pytest.approx(15, rel=1e-6)
    assert sample["replicates"] == 2
    assert outside["concentration"] is None and outside["status"] == "outside_calibration_range"


@pytest.mark.parametrize("original, replacement", [
    (b"A1,blank", b"A002,blank"), (b".08,,", b"NaN,,"), (b",5,ng/mL", b",0,ng/mL"),
    (b"B1,sample", b"B1,missing"), (b",5,ng/mL", b",5,mg/L"), (b"A3,standard", b"AG1,standard"),
    (b",5,ng/mL", b",5,"), (b",concentration,", b",od450,"), (b"B2,sample", b"B2,standard"),
])
def test_malformed_inputs(original, replacement):
    with pytest.raises(ApiError, match=".+"):
        elisa.analyze(plate().replace(original, replacement))


def test_flat_curve_no_archive(tmp_path):
    import csv
    import io

    rows = list(csv.reader(io.StringIO(plate().decode())))
    for row in rows[1:]:
        row[4] = "0.12"
    raw = "\n".join(",".join(row) for row in rows).encode()
    with client(tmp_path, False) as c:
        pid = project(c)
        path = f"{BASE}/projects/{pid}/evidence-runs"
        assert c.post(path, data={"kind": "elisa"}, files={"file": ("bad.csv", raw)}).status_code == 422
        assert ok(c.get(path))["total"] == 0


def test_immutable_source_result_and_cross_interface(tmp_path):
    raw = b"\xef\xbb\xbf" + plate()
    with client(tmp_path, False) as c:
        pid = project(c)
        path = f"{BASE}/projects/{pid}/evidence-runs"
        saved = ok(c.post(path, data={"kind": "elisa", "instrument": "simulated"}, files={"file": ("input.csv", raw)}), 201)
        assert saved["input_sha256"] == hashlib.sha256(raw).hexdigest()
        assert saved["filename"] == "input.csv" and saved["input_media_type"] == "text/csv"
        assert c.get(saved["artifacts"]["input"]).content == raw
        frozen = c.get(saved["artifacts"]["result"]).content
        assert hashlib.sha256(frozen).hexdigest() == saved["result_sha256"]
        assert ok(c.get(saved["detail_url"]))["result"] == json.loads(frozen)
        server = MCPServer(tmp_path)
        id_args = {"project_id": pid, "run_id": saved["id"]}
        read = server.call_tool("get_elisa_measurement", {**id_args, "include_input": True})
        assert base64.b64decode(read["input_base64"]) == raw and read["result"] == json.loads(frozen)
        with pytest.raises(ApiError, match="not found"):
            server.call_tool("get_elisa_measurement", {**id_args, "project_id": project(c)})
        with pytest.raises(sqlite3.IntegrityError, match="immutable"), Store(tmp_path).tx(write=True) as db:
            db.execute("DELETE FROM evidence_runs WHERE id=?", (saved["id"],))
