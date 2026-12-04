import json
from xml.etree.ElementTree import tostring

import pytest

from openmollab.mcp_server import MCPServer
from openmollab.storage import ApiError, sha256
from test_backend import BASE, client, ok, project
from test_dpcr import document, well
from test_gel_image import LADDER, gel_bytes


@pytest.fixture(params=["gel", "dpcr"])
def acquired(request, tmp_path):
    kind = request.param
    if kind == "gel":
        path = tmp_path / "fixture.png"
        data = gel_bytes()
        media = "image/png"
        options = {"expected_lanes": 3, "ladder_lane": 1, "ladder_bands_bp": list(LADDER)}
    else:
        path = tmp_path / "fixture.xml"
        tree = document()
        well(tree.find(".//run"))
        data = tostring(tree)
        media = "application/xml"
        options = {"experiment": "Study", "run": "Plate", "assay": "REF-A"}
    path.write_bytes(data)
    return path, kind, data, media, options


def test_input_and_settings_survive_reuse_export_and_restore(tmp_path, acquired):
    path, kind, raw, media, options = acquired
    with client(tmp_path, False) as c:
        pid = project(c)
        url = f"{BASE}/projects/{pid}/evidence-runs"
        archived = ok(c.post(url, data={"kind": kind, "analysis_options": json.dumps(options)},
                             files={"file": (path.name, raw)}), 201)
        tool, arguments = ("analyze_gel_image", {"options": options}) if kind == "gel" else ("analyze_dpcr", options)
        server = MCPServer(tmp_path)
        duplicate = server.call_tool(tool, {**arguments, "project_id": pid, "input_file": str(path)})
        assert duplicate["archive"]["id"] == archived["id"] and ok(c.get(url))["total"] == 1
        original = c.get(archived["artifacts"]["input"])
        assert original.content == raw and original.headers["content-type"] == media
        assert archived["input_sha256"] == sha256(raw)

        exported = tmp_path / "download.out"
        read_args = {"project_id": pid, "run_id": archived["id"]}
        readback = server.call_tool("get_measurement_evidence", {**read_args, "output_input_path": str(exported)})
        assert exported.read_bytes() == raw
        settings = readback["result"]["analysis"]["analysis_options"]
        assert all(settings[key] == value for key, value in options.items())
        other = project(c)
        with pytest.raises(ApiError, match="not found in this project"):
            server.call_tool("get_measurement_evidence", {**read_args, "project_id": other})

        payload = c.get(f"{BASE}/projects/{pid}/sequence-package?include_archive=true").content
        headers = {"Content-Type": "application/octet-stream"}
        preview = ok(c.post(f"{BASE}/sequence-packages/preview", content=payload, headers=headers))
        headers["X-OpenMolLab-Package-SHA256"] = preview["package_sha256"]
        unpack = ok(c.post(f"{BASE}/sequence-packages/import", content=payload, headers=headers), 201)
        restored = ok(c.get(f"{BASE}/projects/{unpack['project']['id']}/evidence-runs"))["items"][0]
        assert restored["id"] != archived["id"] and restored["input_media_type"] == media
        assert restored["result_sha256"] == archived["result_sha256"]
        assert c.get(restored["artifacts"]["input"]).content == raw
        assert c.get(restored["artifacts"]["result"]).content == c.get(archived["artifacts"]["result"]).content


def test_gel_review_remains_preview_and_does_not_archive(tmp_path):
    raw = gel_bytes(empty=True, noise=0)
    f = tmp_path / "blank.png"
    f.write_bytes(raw)
    with client(tmp_path, False) as c:
        pid = project(c)
        srv = MCPServer(tmp_path)
        preview = srv.call_tool("analyze_gel_image", {"input_file": str(f)})
        assert preview["status"] == "needs_review" and preview["sizing"] is None
        url = f"{BASE}/projects/{pid}/evidence-runs"
        fault = c.post(url, data={"kind": "gel"}, files={"file": (f.name, raw)})
        assert fault.status_code == 422 and fault.json()["error"]["code"] == "GEL_IMAGE_REVIEW_REQUIRED"
        assert ok(c.get(url))["total"] == 0
