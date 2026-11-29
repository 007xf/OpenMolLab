import copy
import json

import pytest
from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from openmollab import safe_plugins as plugins
from openmollab.storage import ApiError

PATH = "/api/v1/safe-plugins"


@pytest.fixture
def client():
    app = FastAPI()
    isolated = APIRouter(prefix="/api/v1")
    isolated.include_router(plugins.router)
    app.include_router(isolated)

    @app.exception_handler(ApiError)
    async def domain_error(_request: Request, exc):
        return JSONResponse({"error": {"code": exc.code, "details": exc.details}}, status_code=exc.status)

    with TestClient(app) as c:
        yield c


def sample(steps=None):
    return {
        "manifest": {"schema": plugins.SCHEMA, "name": "Synthetic table",
                     "steps": steps if steps is not None else [{"op": "select", "columns": ["sample", "cq"]}]},
        "table": {"columns": ["sample", "cq", "scratch"],
                  "rows": [["A", 20.5, "Synthetic"], ["A", 19.5, "Synthetic"], ["A", None, "Synthetic"],
                           ["B", 21.0, "Synthetic"], ["excluded", 23.0, "Synthetic"]]},
    }


def test_preview_then_worker_deterministic_summarize(client):
    first = sample([
        {"op": "filter", "column": "sample", "comparison": "ne", "value": "excluded"},
        {"op": "select", "columns": ["sample", "cq"]},
        {"op": "rename", "column": "cq", "name": "measure"},
        {"op": "summarize", "column": "measure", "group_by": "sample"},
        {"op": "sort", "column": "mean", "descending": True},
    ])
    caps = client.get(PATH + "/capabilities").json()
    assert caps["executes_third_party_code"] is False and caps["manifest_network_access"] is False
    assert caps["database_write"] is False
    preview = client.post(PATH + "/preview", json=first)
    assert preview.status_code == 200, preview.text
    info = preview.json()
    assert info["input_rows"] == 5 and info["effect"] == "read_only_selected_table"
    assert info["output_columns"] == ["group", "count", "missing", "mean", "min", "max"]
    assert "Synthetic" not in json.dumps(info["output_columns"])
    response = client.post(PATH + "/run", json={**first, "confirmation_sha256": info["confirmation_sha256"]})
    assert response.status_code == 200, response.text
    archived = response.json()
    assert archived["input_rows"] == 5 and archived["output_rows"] == 2
    assert archived["rows"] == [["B", 1, 0, 21.0, 21.0, 21.0], ["A", 2, 1, 20.0, 19.5, 20.5]]
    assert client.post(PATH + "/run", json={**first, "confirmation_sha256": info["confirmation_sha256"]}).json() == archived


def test_preview_hash_changes_with_values_and_blocks_run(client, monkeypatch):
    original = sample()
    hi = client.post(PATH + "/preview", json=original).json()
    changed = copy.deepcopy(original)
    changed["table"]["rows"][0][1] = 2
    hj = client.post(PATH + "/preview", json=changed).json()
    assert hi["confirmation_sha256"] != hj["confirmation_sha256"]

    def wrong(*_args):
        pytest.fail("Mismatched hash cannot start worker.")

    monkeypatch.setattr(plugins, "run_worker", wrong)
    failure = client.post(PATH + "/run", json={**changed, "confirmation_sha256": hi["confirmation_sha256"]})
    assert failure.status_code == 409


@pytest.mark.parametrize("steps", [
    [{"op": "python", "script": "data_only"}],
    [{"op": "select", "columns": ["sample"], "path": "/not-allowed"}],
    [{"op": "select", "columns": ["wrong"]}],
    [{"op": "select", "columns": ["sample", "sample"]}],
    [{"op": "rename", "column": "sample", "name": "cq"}],
    [{"op": "filter", "column": "sample", "comparison": "regex", "value": "^x"}],
    [{"op": "filter", "column": "cq", "comparison": "lt", "value": "10"}],
    [{"op": "summarize", "column": "cq", "group_by": "cq"}],
    [{"op": "sort", "column": "cq"}] * (plugins.MAX_STEPS + 1),
])
def test_only_bounded_allowlisted_steps(client, steps):
    response = client.post(PATH + "/preview", json=sample(steps))
    assert response.status_code == 422


def test_input_bounds_utf8_and_scalar_types(client):
    addr = PATH + "/preview"
    table = sample()
    cases = [table["table"]["rows"][0] + ["extra"], [True, {}, "Synthetic"], ["A", 10**15, "Synthetic"],
             ["A", 1, "x\ud800"], ["A", 1, "x"*1025]]
    for row in cases:
        bad = copy.deepcopy(table)
        bad["table"]["rows"][0] = row
        response = client.post(addr, content=json.dumps(bad), headers={"content-type": "application/json"})
        assert response.status_code == 422, response.text
    response = client.post(addr, content=b" " * (plugins.MAX_REQUEST_BYTES + 1),
                           headers={"content-type": "application/json"})
    assert response.status_code == 413
    duplicate = '{"table":{},"table":{}, "manifest":{}}'
    assert client.post(addr, content=duplicate, headers={"content-type": "application/json"}).status_code == 422
    assert client.post(addr, content='{"value":NaN}', headers={"content-type": "application/json"}).status_code == 422


def test_worker_argv_and_environment_are_not_supplied_by_manifest(client, monkeypatch):
    def mock_execute(args, data, **options):
        assert options["cwd"] == options["env"]["HOME"] == options["env"]["TMPDIR"]
        assert set(options["env"]) == {"HOME", "TMPDIR", "LC_ALL"}
        assert args[1:3] == ["-I", "-B"] and args[3].endswith("/safe_plugins.py")
        assert json.loads(data)["manifest"]["name"] == "Synthetic table"
        assert options["limit"] == plugins.MAX_RESULT_BYTES
        assert options["timeout"] == plugins.RUN_TIMEOUT
        return '{"result":{"columns":["sample","cq"],"rows":[]}}'

    monkeypatch.setattr(plugins, "execute", mock_execute)
    body = sample()
    preview = client.post(PATH + "/preview", json=body).json()
    out = client.post(PATH + "/run", json={**body, "confirmation_sha256": preview["confirmation_sha256"]})
    assert out.status_code == 200 and out.json()["output_rows"] == 0


def test_data_mismatch_and_workers_refuse_without_partial_results(client, monkeypatch):
    body = sample([{"op": "summarize", "column": "sample"}])
    info = client.post(PATH + "/preview", json=body).json()
    packet = {**body, "confirmation_sha256": info["confirmation_sha256"]}
    response = client.post(PATH + "/run", json=packet)
    assert response.status_code == 422 and response.json()["error"]["code"] == "PLUGIN_DATA_MISMATCH"
    import threading
    gate = threading.BoundedSemaphore(1)
    assert gate.acquire()
    monkeypatch.setattr(plugins, "worker_slots", gate)
    assert client.post(PATH + "/run", json=packet).status_code == 429
