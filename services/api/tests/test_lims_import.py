import json
import socket

import pytest

from openmollab import lab_import
from openmollab import lims_import as lims
from openmollab.storage import ApiError
from test_evidence_runs import _qpcr_file


def source(**options):
    return {"schema": lims.SOURCE_SCHEMA, "batch": "run_001", "measurements": [json.loads(_qpcr_file())], **options}


class MockSocket:
    def __init__(self, raw):
        self.raw = raw
        self.sent = None
        self.addr = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def connect(self, addr):
        self.addr = addr

    def settimeout(self, time):
        assert 0 < time <= lims.TIMEOUT

    def sendall(self, packet):
        self.sent = packet

    def recv(self, size):
        read = min(size, 23)
        data, self.raw = self.raw[:read], self.raw[read:]
        return data


def stub(monkeypatch, raw):
    wire = MockSocket(raw)

    def make(family, kind):
        assert family == socket.AF_INET and kind == socket.SOCK_STREAM
        return wire

    monkeypatch.setattr(lims.socket, "socket", make)
    return wire


def http(body, status="200 OK", headers=None, length=None):
    body = json.dumps(body).encode() if not isinstance(body, bytes) else body
    fields = {"Content-Type": "application/json; charset=utf-8", "Content-Length": len(body) if length is None else length}
    fields.update(headers or {})
    return (f"HTTP/1.1 {status}\r\n" + "".join(f"{k}: {v}\r\n" for k,v in fields.items()) + "\r\n").encode() + body


def test_fixed_get_and_offline_archive(monkeypatch):
    wire = stub(monkeypatch, http(source()))
    preview = lims.fetch_measurements(15560, "run_001")
    assert wire.addr == ("127.0.0.1", 15560)
    assert wire.sent == (b"GET /openmollab/v1/measurements/run_001 HTTP/1.1\r\n"
                         b"Host: 127.0.0.1:15560\r\nAccept: application/json\r\nConnection: close\r\n\r\n")
    assert preview["schema"] == lims.PREVIEW_SCHEMA and preview["count"] == 1
    packet = lims.prepare_archive(preview, preview["sha256"])
    assert packet == lims.prepare_archive(preview, preview["sha256"])
    result = lab_import.prepare(packet)
    assert len(result) == 1
    assert b"wells" in result[0].input_bytes
    preview["measurements"][0]["wells"][0]["cq"] = 29
    with pytest.raises(ApiError, match="preview") as e:
        lims.prepare_archive(preview, preview["sha256"])
    assert e.value.status == 409


@pytest.mark.parametrize("response", [
    http(source(), status="302 Found", headers={"Location": "https://example.invalid"}),
    http(source(), headers={"Transfer-Encoding": "chunked"}),
    http(source(), headers={"Content-Encoding": "gzip"}),
    http(source(), headers={"Content-Type": "text/html"}),
    http(source(), length=lims.MAX_RESPONSE + 1),
    http(source(), length=20000),
    http(source(batch="run_002")),
    http(source(schema="other")),
    http(b'{"schema":"x","schema":"y"}'),
    http(b'\xff\x00'),
    b"x" * (lims.MAX_HEADER+1),
])
def test_bad_responses_fail_closed(monkeypatch, response):
    stub(monkeypatch, response)
    with pytest.raises(ApiError):
        lims.fetch_measurements(15560, "run_001")


@pytest.mark.parametrize("port,batch", [(True,"1"), (99,"1"), (99999,"1"), (15560,"../secret"), (15560,"x?host=a"), (15560,"x\r\ny")])
def test_invalid_target_is_rejected_before_connection(monkeypatch, port, batch):
    wire = stub(monkeypatch, b"")
    with pytest.raises(ApiError):
        lims.fetch_measurements(port, batch)
    assert wire.addr is None


def test_real_loopback_fixture_to_workspace(tmp_path):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    from test_backend import BASE, client, ok, project

    recorded = []
    raw = json.dumps(source()).encode()

    class Fixture(BaseHTTPRequestHandler):
        def do_GET(self):
            recorded.append((self.command, self.path))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *_):
            pass

    try:
        listener = HTTPServer(("127.0.0.1", 0), Fixture)
    except PermissionError:
        pytest.skip("Sandbox does not permit localhost test sockets.")
    with listener:
        listener.timeout = 5
        worker = Thread(target=listener.handle_request, daemon=True)
        worker.start()
        retrieved = lims.fetch_measurements(listener.server_port, "run_001")
        worker.join(5)
    assert recorded == [("GET", "/openmollab/v1/measurements/run_001")]
    assert not worker.is_alive()
    batch = lims.prepare_archive(retrieved, retrieved["sha256"])
    with client(tmp_path, False) as c:
        pid = project(c)
        endpoint = f"{BASE}/projects/{pid}/lab-import"
        header = {"Content-Type": "application/zip"}
        preview = ok(c.post(endpoint + "/preview", headers=header, content=batch))
        result = ok(c.post(endpoint + "/commit", headers={**header, lab_import.HEADER: preview["sha256"]},
                           content=batch), 201)
        archived = result["runs"][0]
        assert c.get(archived["artifacts"]["input"]).json() == retrieved["measurements"][0]


def test_mcp_packages_old_large_preview_and_refuses_changed_digest(tmp_path, monkeypatch):
    from openmollab.mcp_server import MCPServer

    originals = source()
    plate = originals["measurements"][0]
    plate["wells"] = [
        {"well_id": f"pos{i}", "sample_id": "baseline", "assay": "reference", "cq": 18} for i in range(1200)
    ]
    originals["measurements"] = [plate] * 12
    body = json.dumps(originals).encode()
    assert len(body) < lims.MAX_RESPONSE
    monkeypatch.setattr(lims, "_fetch", lambda port, batch: body)
    srv = MCPServer(tmp_path / "workspace")
    preview = tmp_path / "preview.json"
    receipt = srv.call_tool("fetch_lims_preview", {"port": 18080, "batch": "run_001", "preview_path": str(preview)})
    assert receipt["count"] == 12 and not srv.root.exists()
    parsed = json.loads(preview.read_bytes())
    preview.write_text(json.dumps(parsed, indent=2))
    assert preview.stat().st_size > lims.MAX_RESPONSE
    path = tmp_path / "batch.zip"
    args = {"preview_path": str(preview), "archive_path": str(path), "confirmation_sha256": receipt["sha256"]}
    with pytest.raises(ApiError, match="digest"):
        srv.call_tool("package_lims_preview", {**args, "confirmation_sha256": "0" * 64})
    assert not path.exists()
    packaged = srv.call_tool("package_lims_preview", args)
    assert packaged["sha256"] == lims.sha256(path.read_bytes())
    with pytest.raises(FileExistsError):
        srv.call_tool("package_lims_preview", args)
    assert not srv.root.exists()
