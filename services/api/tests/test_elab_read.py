import json
import ssl
from email.message import Message

import pytest

from openmollab import elab_read
from openmollab.storage import ApiError

HOST = "eln.example.invalid"
IP = "93.184.215.14"
ENV = {elab_read.HOST_ENV: HOST, elab_read.KEY_ENV: "1-test-only-key"}


class Response:
    def __init__(self, payload=b"", status=200, content_type="application/json"):
        self.payload = payload
        self.status = status
        self.length = len(payload)
        self.headers = Message()
        self.headers["Content-Type"] = content_type

    def read(self, cap):
        chunk = self.payload[:cap]
        self.length -= len(chunk)
        return chunk


def stub(monkeypatch, response):
    actions = []

    class Connection:
        def __init__(self, host, ip, context):
            assert context.verify_mode == ssl.CERT_REQUIRED
            assert context.check_hostname
            actions.append(("connect", host, ip))

        def request(self, method, path, headers):
            actions.append((method, path, headers["Authorization"]))

        def getresponse(self):
            return response

        def close(self):
            actions.append(("close",))

    monkeypatch.setattr(elab_read, "PinnedHTTPSConnection", Connection)
    return actions


def test_single_get_and_metadata_scrubbed(monkeypatch):
    wire = {"id": 2, "title": "QC results", "date": "2026-11-27", "status": 1,
            "body": "body omitted", "uploads": [{"path": "https://example.invalid"}]}
    events = stub(monkeypatch, Response(json.dumps(wire).encode()))
    output = elab_read.read_experiment(HOST, IP, 2, confirmed=True, environ=ENV)
    assert events == [("connect", HOST, IP), ("GET", "/api/v2/experiments/2", "1-test-only-key"), ("close",)]
    assert output["experiment"] == {"id": 2, "title": "QC results", "date": "2026-11-27", "status": 1}
    assert "test-only-key" not in str(output)


@pytest.mark.parametrize("host,ip,experiment,consent", [
    ("alt.example.invalid", IP, 2, True),
    (HOST + "/any", IP, 2, True),
    (HOST, "127.0.0.1", 2, True),
    (HOST, "169.254.169.254", 2, True),
    (HOST, "192.168.0.2", 2, True),
    (HOST, "224.0.0.2", 2, True),
    (HOST, "localhost", 2, True),
    (HOST, IP, True, True),
    (HOST, IP, 2, False),
])
def test_invalid_destination_refused_before_open(monkeypatch, host, ip, experiment, consent):
    events = stub(monkeypatch, Response())
    with pytest.raises(ApiError):
        elab_read.read_experiment(host, ip, experiment, confirmed=consent, environ=ENV)
    assert not events


@pytest.mark.parametrize("response", [
    Response(status=302),
    Response(status=401),
    Response(b'{"id":3,"title":"wrong id"}'),
    Response(b'{"id":2,"id":2,"title":"duplicate"}'),
    Response(b'{"id":2,"title":"ok"}', content_type="text/html"),
    Response(b"x" * (elab_read.MAX_BODY + 1)),
])
def test_wrong_http_or_record_refused_without_second_request(monkeypatch, response):
    events = stub(monkeypatch, response)
    with pytest.raises(ApiError) as exc:
        elab_read.read_experiment(HOST, IP, 2, confirmed=True, environ=ENV)
    assert len(events) == 3 and events[-1] == ("close",)
    assert "test-only-key" not in exc.value.message


def test_tls_pin_and_hostname_routing(monkeypatch):
    events = []

    class Wire:
        def settimeout(self, timeout):
            assert timeout == elab_read.TIMEOUT

        def connect(self, addr):
            events.append(addr)

    class TrustContext:
        verify_mode = ssl.CERT_REQUIRED
        check_hostname = True

        def wrap_socket(self, sock, server_hostname):
            assert isinstance(sock, Wire)
            events.append(server_hostname)
            return sock

    monkeypatch.setattr(elab_read.socket, "socket", lambda *args: Wire())
    conn = elab_read.PinnedHTTPSConnection(HOST, IP, context=TrustContext())
    conn.connect()
    assert events == [(IP, 443), HOST]
