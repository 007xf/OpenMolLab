"""Black-box acceptance test harness for OpenMolLab 0.13.1.

Strictly black-box: interacts only with the built .app bundle, loopback HTTP API,
CLI launcher (`tools/openmollab-local`), and MCP launcher (`tools/openmollab-mcp`).
Never imports `openmollab` internals.
"""
from __future__ import annotations

import base64
import io
import json
import os
import signal
import socket
import struct
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_APP = Path(os.environ.get("OPENMOLLAB_ACCEPTANCE_APP") or (REPO_ROOT / "OpenMolLab 0.13.1 Dev.app"))
APP_BINARY = DEFAULT_APP / "Contents" / "MacOS" / "OpenMolLab"
APP_PYTHON = DEFAULT_APP / "Contents" / "Resources" / "PythonRuntime" / "bin" / "python3.13"
BLAST_BIN_DIR = Path.home() / ".local" / "share" / "openmollab-tools" / "blast-2.17.0" / "bin"
LOCAL_CLI = REPO_ROOT / "tools" / "openmollab-local"
MCP_CLI = REPO_ROOT / "tools" / "openmollab-mcp"


@dataclass
class CheckResult:
    check_id: str
    category: str
    title: str
    command: str
    status: str  # "通过" | "失败" | "未测"
    key_output: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class Issue:
    severity: str  # "算错或崩溃" | "功能不可用" | "体验问题" | "文档不符"
    check_id: str
    title: str
    repro_steps: str
    actual: str
    expected: str


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def extract_seq_id(resp: Any) -> str:
    """Extract sequence_id from import / from-vector / get-sequence responses."""
    if not isinstance(resp, dict):
        return ""
    if resp.get("id"):
        return str(resp["id"])
    if isinstance(resp.get("record"), dict) and resp["record"].get("id"):
        return str(resp["record"]["id"])
    if isinstance(resp.get("records"), list) and resp["records"] and isinstance(resp["records"][0], dict):
        return str(resp["records"][0].get("id", ""))
    if isinstance(resp.get("sequence"), dict) and resp["sequence"].get("id"):
        return str(resp["sequence"]["id"])
    return ""


def process_rss_kb(pid: int) -> int:
    out = subprocess.check_output(["/bin/ps", "-o", "rss=", "-p", str(pid)], text=True).strip()
    return int(out) if out else 0


class LiveServer:
    """Manages a real loopback OpenMolLab HTTP server launched from the built .app's Python."""

    def __init__(self, data_dir: Path, extra_env: dict[str, str] | None = None, sandbox_profile: str | None = None):
        self.data_dir = Path(data_dir)
        self.port = free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.extra_env = extra_env or {}
        self.sandbox_profile = sandbox_profile
        self.proc: subprocess.Popen[str] | None = None
        self.token: str = ""
        self.log_path = self.data_dir.parent / f"server-{self.port}.log"

    def start(self, timeout: float = 25.0) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        env = {
            **os.environ,
            "OPENMOLLAB_BLAST_BIN_DIR": str(BLAST_BIN_DIR),
            **self.extra_env,
        }
        cmd = [
            str(APP_PYTHON),
            "-I",
            "-B",
            "-m",
            "openmollab.cli",
            "--data-dir",
            str(self.data_dir),
            "serve",
            "--port",
            str(self.port),
        ]
        if self.sandbox_profile:
            cmd = ["/usr/bin/sandbox-exec", "-p", self.sandbox_profile, *cmd]
        self._log_fp = self.log_path.open("w", encoding="utf-8")
        self.proc = subprocess.Popen(cmd, stdout=self._log_fp, stderr=subprocess.STDOUT, text=True, env=env)

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                self._log_fp.flush()
                log_txt = self.log_path.read_text("utf-8", errors="replace")[-1200:]
                raise RuntimeError(f"Server exited early (rc={self.proc.returncode}): {log_txt}")
            try:
                with urllib.request.urlopen(f"{self.base_url}/health/live", timeout=1.0) as resp:
                    if resp.status == 200:
                        tok_path = self.data_dir / "session-token"
                        if tok_path.is_file():
                            self.token = tok_path.read_text("utf-8").strip()
                            return
            except (urllib.error.URLError, TimeoutError, OSError):
                time.sleep(0.15)
        raise TimeoutError(f"Server failed to start within {timeout}s on port {self.port}")

    def stop(self, force_kill: bool = False) -> None:
        if self.proc is not None and self.proc.poll() is None:
            if force_kill:
                self.proc.send_signal(signal.SIGKILL)
            else:
                self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        if hasattr(self, "_log_fp") and not self._log_fp.closed:
            self._log_fp.close()

    def __enter__(self) -> LiveServer:
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop()

    def request(
        self,
        method: str,
        path: str,
        json_body: Any | None = None,
        raw_body: bytes | None = None,
        content_type: str | None = None,
        headers: dict[str, str] | None = None,
        timeout: float = 45.0,
    ) -> tuple[int, Any, dict[str, str]]:
        url = f"{self.base_url}{path}"
        hdrs = {"Authorization": f"Bearer {self.token}"}
        if headers:
            hdrs.update(headers)
        data: bytes | None = None
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        elif raw_body is not None:
            data = raw_body
            if content_type:
                hdrs["Content-Type"] = content_type
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                ct = resp_headers.get("content-type", "")
                if "application/json" in ct:
                    return resp.status, json.loads(raw.decode("utf-8")), resp_headers
                return resp.status, raw, resp_headers
        except urllib.error.HTTPError as err:
            raw = err.read()
            resp_headers = {k.lower(): v for k, v in err.headers.items()}
            try:
                parsed: Any = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                parsed = raw.decode("utf-8", errors="replace")
            return err.code, parsed, resp_headers

    def post_multipart(
        self,
        path: str,
        files: dict[str, tuple[str, bytes, str]],
        fields: dict[str, str] | None = None,
        timeout: float = 45.0,
    ) -> tuple[int, Any, dict[str, str]]:
        boundary = f"----OpenMolLabAcc{int(time.time() * 1000)}"
        buf = io.BytesIO()
        for k, v in (fields or {}).items():
            buf.write(f"--{boundary}\r\n".encode())
            buf.write(f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode())
            buf.write(v.encode("utf-8"))
            buf.write(b"\r\n")
        for field_name, (filename, content, mime) in files.items():
            buf.write(f"--{boundary}\r\n".encode())
            buf.write(
                f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'.encode()
            )
            buf.write(f"Content-Type: {mime}\r\n\r\n".encode())
            buf.write(content)
            buf.write(b"\r\n")
        buf.write(f"--{boundary}--\r\n".encode())
        return self.request(
            "POST",
            path,
            raw_body=buf.getvalue(),
            content_type=f"multipart/form-data; boundary={boundary}",
            timeout=timeout,
        )


def run_cli(
    args: list[str],
    data_dir: Path,
    extra_env: dict[str, str] | None = None,
    timeout: float = 60.0,
) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "OPENMOLLAB_PYTHON": str(APP_PYTHON),
        "OPENMOLLAB_DATA_DIR": str(data_dir),
        "OPENMOLLAB_BLAST_BIN_DIR": str(BLAST_BIN_DIR),
        **(extra_env or {}),
    }
    return subprocess.run(
        [str(LOCAL_CLI), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        check=False,
    )


def run_mcp_calls(
    calls: list[dict[str, Any]],
    data_dir: Path,
    extra_env: dict[str, str] | None = None,
    timeout: float = 60.0,
) -> tuple[int, list[dict[str, Any]], str]:
    env = {
        **os.environ,
        "OPENMOLLAB_PYTHON": str(APP_PYTHON),
        "OPENMOLLAB_DATA_DIR": str(data_dir),
        "OPENMOLLAB_BLAST_BIN_DIR": str(BLAST_BIN_DIR),
        **(extra_env or {}),
    }
    msgs = [
        {"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        *calls,
    ]
    payload = "\n".join(json.dumps(m) for m in msgs) + "\n"
    proc = subprocess.run(
        [str(MCP_CLI)],
        input=payload,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        check=False,
    )
    replies = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    return proc.returncode, replies, proc.stderr


def build_synthetic_ab1(sequence: str, quality: int = 45, secondary_at: dict[int, str] | None = None) -> bytes:
    """Build a minimal valid ABIF 1.01 chromatogram (.ab1) with PBAS, PCON, PLOC, FWO_1, DATA9-12."""
    seq = sequence.upper().encode("ascii")
    n = len(seq)
    step = 10
    trace_len = n * step + 20
    channels = {b: [15] * trace_len for b in ("G", "A", "T", "C")}
    ploc = []
    for i, base in enumerate(sequence.upper()):
        center = 10 + i * step
        ploc.append(center)
        sec = (secondary_at or {}).get(i)
        for offset in range(-3, 4):
            pos = center + offset
            amp = int(1200 * max(0.0, 1.0 - abs(offset) / 4.0))
            if base in channels:
                channels[base][pos] = max(channels[base][pos], amp)
            if sec and sec in channels:
                channels[sec][pos] = max(channels[sec][pos], int(amp * 0.55))

    entries: list[tuple[bytes, int, int, int, int, bytes]] = [
        (b"FWO_", 1, 2, 1, 4, b"GATC"),
        (b"PBAS", 1, 2, 1, n, seq),
        (b"PBAS", 2, 2, 1, n, seq),
        (b"PCON", 1, 2, 1, n, bytes([quality] * n)),
        (b"PCON", 2, 2, 1, n, bytes([quality] * n)),
        (b"PLOC", 1, 4, 2, n, struct.pack(f">{n}H", *ploc)),
        (b"PLOC", 2, 4, 2, n, struct.pack(f">{n}H", *ploc)),
    ]
    for idx, ch in enumerate(("G", "A", "T", "C"), start=9):
        raw_ch = struct.pack(f">{trace_len}H", *channels[ch])
        entries.append((b"DATA", idx, 4, 2, trace_len, raw_ch))

    header_size = 128
    data_blobs = bytearray()
    dir_records = bytearray()
    for name, number, etype, esize, num_elem, raw in entries:
        dsize = len(raw)
        if dsize <= 4:
            padded = raw + b"\x00" * (4 - dsize)
            data_offset = struct.unpack(">I", padded)[0]
        else:
            data_offset = header_size + len(data_blobs)
            data_blobs.extend(raw)
        dir_records.extend(struct.pack(">4sIHHIII4s", name, number, etype, esize, num_elem, dsize, data_offset, b"\x00\x00\x00\x00"))

    dir_offset = header_size + len(data_blobs)
    header = bytearray(header_size)
    header[0:4] = b"ABIF"
    struct.pack_into(">H", header, 4, 101)
    # Root directory entry at offset 6 (28 bytes)
    struct.pack_into(">4sIHHIII4s", header, 6, b"tdir", 1, 1023, 28, len(entries), len(dir_records), dir_offset, b"\x00\x00\x00\x00")
    return bytes(header) + bytes(data_blobs) + bytes(dir_records)


def build_synthetic_ab1_b64(sequence: str, quality: int = 45, secondary_at: dict[int, str] | None = None) -> str:
    return base64.b64encode(build_synthetic_ab1(sequence, quality=quality, secondary_at=secondary_at)).decode("ascii")


def build_synthetic_snapgene_dna(sequence: str, circular: bool = True) -> bytes:
    """Build a minimal valid SnapGene .dna binary packet (cookie packet 9 + DNA packet 0)."""
    # Cookie packet (type 9, 14 bytes: 'SnapGene' + flags)
    cookie_body = b"SnapGene\x00\x01\x00\x0e\x00\x0f"
    seq_bytes = sequence.upper().encode("ascii")
    topo_flag = 0x01 if circular else 0x00
    dna_body = bytes([topo_flag]) + seq_bytes
    return (
        struct.pack(">BI", 9, len(cookie_body)) + cookie_body
        + struct.pack(">BI", 0, len(dna_body)) + dna_body
    )


def build_synthetic_xlsx() -> bytes:
    """Build a minimal values-only OpenXML .xlsx file for qPCR import black-box testing."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="qPCR" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            "</Relationships>",
        )
        rows = [
            ("Well", "Sample", "Target", "Cq", "Role"),
            ("A1", "Ctrl1", "ACTB", "20.1", "unknown"),
            ("A2", "Ctrl1", "ACTB", "20.2", "unknown"),
            ("A3", "Ctrl1", "GOI", "24.0", "unknown"),
            ("A4", "Ctrl1", "GOI", "24.1", "unknown"),
            ("B1", "Treat1", "ACTB", "20.0", "unknown"),
            ("B2", "Treat1", "ACTB", "20.1", "unknown"),
            ("B3", "Treat1", "GOI", "22.0", "unknown"),
            ("B4", "Treat1", "GOI", "22.1", "unknown"),
            ("C1", "NTC", "ACTB", "", "ntc"),
        ]
        cols = ["A", "B", "C", "D", "E"]
        sheet_rows = []
        for r_idx, row in enumerate(rows, start=1):
            cells = []
            for c_idx, val in enumerate(row):
                ref = f"{cols[c_idx]}{r_idx}"
                if r_idx > 1 and c_idx == 3 and val:
                    cells.append(f'<c r="{ref}"><v>{val}</v></c>')
                else:
                    cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{val}</t></is></c>')
            sheet_rows.append(f'<row r="{r_idx}">{"".join(cells)}</row>')
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData>{"".join(sheet_rows)}</sheetData></worksheet>',
        )
    return buf.getvalue()


def build_synthetic_rdml() -> bytes:
    """Build a minimal valid RDML 1.2 archive (.rdml zip containing rdml_data.xml)."""
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<rdml xmlns="http://www.rdml.org" version="1.2">
  <sample id="Ctrl1"><type>unkn</type></sample>
  <sample id="Treat1"><type>unkn</type></sample>
  <sample id="NTC"><type>ntc</type></sample>
  <target id="ACTB"><type>ref</type></target>
  <target id="GOI"><type>toi</type></target>
  <experiment id="Exp1">
    <run id="Run1">
      <react id="1"><sample id="Ctrl1"/><data><tar id="ACTB"/><cq>20.1</cq></data></react>
      <react id="2"><sample id="Ctrl1"/><data><tar id="GOI"/><cq>24.0</cq></data></react>
      <react id="3"><sample id="Treat1"/><data><tar id="ACTB"/><cq>20.0</cq></data></react>
      <react id="4"><sample id="Treat1"/><data><tar id="GOI"/><cq>22.0</cq></data></react>
      <react id="5"><sample id="NTC"/><data><tar id="ACTB"/><cq>NaN</cq></data></react>
    </run>
  </experiment>
</rdml>
"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("rdml_data.xml", xml)
    return buf.getvalue()
