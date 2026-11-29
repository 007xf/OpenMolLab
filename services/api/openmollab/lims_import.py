"""Read-only connector for an explicitly selected local LIMS measurement bridge.

Bridge contract: serve an HTTP/1.1 (or HTTP/1.0) response on 127.0.0.1 using
Content-Type: application/json and one Content-Length. The only request is a GET
of /openmollab/v1/measurements/<batch>. No redirects, credentials, proxies,
compression, uploads, chunked encoding, or remote addresses are supported.
"""
import hmac
import io
import re
import socket
import time
import zipfile
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .qpcr_experiment import QpcrExperiment
from .storage import ApiError, canonical, load_strict_json, sha256

SOURCE_SCHEMA = "openmollab.lims-measurements/v1"
PREVIEW_SCHEMA = "openmollab.lims-preview/v1"
MAX_RESPONSE = 2 * 1024 * 1024
MAX_MEASUREMENT = 1024 * 1024
MAX_HEADER = 8 * 1024
MAX_FILES = 20
TIMEOUT = 4.0
BATCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
DIGEST = re.compile(r"[a-f0-9]{64}")


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch: str
    measurements: Annotated[list[QpcrExperiment], Field(min_length=1, max_length=MAX_FILES)]


class Source(Payload):
    schema_id: Literal["openmollab.lims-measurements/v1"] = Field(alias="schema")


class Preview(Payload):
    schema_id: Literal["openmollab.lims-preview/v1"] = Field(alias="schema")
    sha256: str
    count: int


def invalid(message: str, code: str = "INVALID_LIMS_BRIDGE", status: int = 422) -> ApiError:
    return ApiError(status, code, message)


def _fetch(port: int, batch: str) -> bytes:
    if type(port) is not int or not 1024 <= port <= 65535 or not isinstance(batch, str) or not BATCH.fullmatch(batch):
        raise invalid("Provide a local bridge port (1024–65535) and a batch ID of up to 64 letters, digits, underscores or hyphens.")
    path = f"/openmollab/v1/measurements/{batch}"
    request = (f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
               "Accept: application/json\r\nConnection: close\r\n\r\n").encode("ascii")
    deadline = time.monotonic() + TIMEOUT
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as conn:
        def set_timeout():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            conn.settimeout(remaining)

        def read(size):
            set_timeout()
            return conn.recv(size)

        try:
            set_timeout()
            conn.connect(("127.0.0.1", port))
            set_timeout()
            conn.sendall(request)
            buffer = bytearray()
            while (header_end := buffer.find(b"\r\n\r\n")) < 0:
                if len(buffer) >= MAX_HEADER:
                    raise invalid("Bridge response headers exceed their limit.")
                chunk = read(min(MAX_HEADER - len(buffer), 2048))
                if not chunk:
                    raise invalid("Bridge returned an incomplete HTTP response.")
                buffer += chunk
            head = buffer[:header_end].decode("ascii").split("\r\n")
            if not re.fullmatch(r"HTTP/1\.[01] 200(?: [\x20-\x7e]*)?", head[0]):
                raise invalid("Bridge did not return HTTP 200. Redirects and authentication challenges are not followed.")
            fields = {}
            for line in head[1:]:
                name, sep, value = line.partition(":")
                if not sep or not re.fullmatch(r"[A-Za-z0-9_-]+", name):
                    raise invalid("Bridge response contains a malformed header.")
                name = name.lower()
                if name in fields:
                    raise invalid("Bridge response contains duplicate headers.")
                fields[name] = value.strip(" \t")
            if ("transfer-encoding" in fields or "content-encoding" in fields
                    or fields.get("content-type", "").lower().strip() not in
                    {"application/json", "application/json; charset=utf-8", "application/json;charset=utf-8"}):
                raise invalid("Expect uncompressed application/json with a fixed Content-Length.")
            length = fields.get("content-length", "")
            if not re.fullmatch(r"[0-9]{1,8}", length):
                raise invalid("Bridge response must advertise one valid Content-Length.")
            size = int(length)
            body = bytearray(buffer[header_end + 4:])
            if size <= 0 or size > MAX_RESPONSE or len(body) > size:
                raise invalid("Bridge body is empty, oversized or inconsistent with its declared length.")
            while len(body) < size:
                chunk = read(min(size - len(body), 32768))
                if not chunk:
                    raise invalid("Bridge body was truncated.")
                body += chunk
            return bytes(body)
        except TimeoutError:
            raise invalid("The local bridge timed out.", "LIMS_BRIDGE_TIMEOUT", 504) from None
        except OSError:
            raise invalid("Could not read the selected local bridge.", "LIMS_BRIDGE_UNAVAILABLE", 502) from None
        except UnicodeError:
            raise invalid("Bridge HTTP headers must be ASCII.") from None


def _normalized(source: Payload) -> dict:
    values = [item.model_dump(mode="json") for item in source.measurements]
    lengths = [len(canonical(value).encode("utf-8")) for value in values]
    if sum(lengths) > 5 * 1024 * 1024:
        raise invalid("The normalized measurements exceed the combined local archive limit.")
    if any(size > MAX_MEASUREMENT for size in lengths):
        raise invalid("One measurement exceeds the local archive's size limit.")
    return {"batch": source.batch, "measurements": values}


def fetch_measurements(port: int, batch: str) -> dict:
    """Explicitly fetch and preview a bridge batch; no local data is written."""
    raw = _fetch(port, batch)
    try:
        source = Source.model_validate(load_strict_json(raw.decode("utf-8")))
    except (ValueError, UnicodeError, RecursionError):
        raise invalid("Bridge returned invalid UTF-8 measurement JSON or an unsupported schema.") from None
    if source.batch != batch:
        raise invalid("Bridge returned a different batch than requested.")
    normalized = _normalized(source)
    return {"schema": PREVIEW_SCHEMA, **normalized, "count": len(source.measurements),
            "sha256": sha256(canonical(normalized))}


def prepare_archive(preview: dict, confirmation_sha256: str) -> bytes:
    """Verify the same normalized preview and construct a flat lab archive offline."""
    try:
        value = Preview.model_validate(preview)
    except ValidationError:
        raise invalid("Invalid LIMS measurement preview.") from None
    if not BATCH.fullmatch(value.batch) or value.count != len(value.measurements):
        raise invalid("Invalid LIMS measurement preview.")
    normalized = _normalized(value)
    digest = sha256(canonical(normalized))
    if not all(isinstance(candidate, str) and DIGEST.fullmatch(candidate) and hmac.compare_digest(candidate, digest)
               for candidate in (confirmation_sha256, value.sha256)):
        raise invalid("Confirm the exact LIMS preview; its content or digest changed.", "LIMS_CONFIRMATION_MISMATCH", 409)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        manifest = []
        for idx, measurement in enumerate(normalized["measurements"], 1):
            name = f"lims-measurement-{idx:02d}.json"
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, canonical(measurement).encode("utf-8"))
            manifest.append({"filename": name, "label": f"LIMS bridge {value.batch} · {idx}"})
        info = zipfile.ZipInfo("manifest.json")
        info.compress_type = zipfile.ZIP_DEFLATED
        archive.writestr(info, canonical({"schema_version": 1, "files": manifest}))
    return buffer.getvalue()
