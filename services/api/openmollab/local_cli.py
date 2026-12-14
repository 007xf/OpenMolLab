"""Owner-operated CLI for the same private loopback API used by the macOS client."""
import base64
import hashlib
import io
import json
import os
import re
import stat
import time
import uuid
from contextlib import nullcontext
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .storage import DIGEST, load_strict_json, new_private_output, read_bounded

BASE = "/api/v1"
MAX_FILE = 8 * 1024 * 1024
MAX_RESPONSE = 32 * 1024 * 1024
TOKEN_RE = re.compile(r"^[A-Za-z0-9_\-]{40,90}$")
SEGMENT = r"[^/?#\\%]+"
HEADER_NAMES = ("Idempotency-Key", "X-OpenMolLab-Package-SHA256", "X-OpenMolLab-Lab-Import-SHA256")
OPERATIONS = {"get", "post", "patch"}
FILE_EXPORT = re.compile(r"/api/v1/projects/[^/]+/evidence-runs/[^/]+/artifacts/(?:bam|matrix|droplet_analysis|result)")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, hdrs, newurl):
        # Credentials and laboratory data must not be forwarded to another service.
        return None


def read_private(path, bound):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        st = os.fstat(handle.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError("Workspace connection file is not a private owner-only file.")
        value = handle.read(bound + 1)
    if len(value) > bound:
        raise ValueError("Workspace connection file is invalid.")
    return value


def operations():
    from tempfile import TemporaryDirectory

    from .app import create_app

    with TemporaryDirectory(prefix="openmollab-cli-schema-") as scratch:
        spec = create_app(Path(scratch), "schema-only", start_worker=False).openapi()
    return {path: {verb: item for verb, item in methods.items() if verb in OPERATIONS}
            for path, methods in spec["paths"].items() if path.startswith(BASE + "/")}


def checked_url(method, path, known):
    if not path.startswith("/") or "//" in path or any(ord(c) < 33 or c == "\\" for c in path):
        raise ValueError("Use a local API path such as /projects; URLs are not accepted.")
    parsed = urlsplit(path)
    if parsed.scheme or parsed.netloc or parsed.fragment or any(piece in {".", ".."} for piece in parsed.path.split("/")):
        raise ValueError("Invalid local API path.")
    full = parsed.path if parsed.path.startswith(BASE + "/") else BASE + parsed.path
    for template, methods in known.items():
        if method.lower() in methods:
            regex = re.sub(r"\\\{[^{}]+\\\}", lambda _: SEGMENT, re.escape(template))
            if re.fullmatch(regex, full):
                return full + ("?" + parsed.query if parsed.query else "")
    raise ValueError("Method/path is not a documented local operation; run 'surface'.")


class LocalClient:
    def __init__(self, root):
        root = root.expanduser()
        try:
            endpoint = load_strict_json(read_private(root / "session-endpoint.json", 128))
            port = endpoint.get("port") if isinstance(endpoint, dict) else None
            token = read_private(root / "session-token", 128).decode().strip()
        except FileNotFoundError:
            raise ValueError("Open the macOS app for this workspace or run 'serve' first.") from None
        if type(port) is not int or not 1 <= port <= 65535 or not TOKEN_RE.fullmatch(token):
            raise ValueError("Invalid workspace connection.")
        self.base = f"http://127.0.0.1:{port}"
        self.token = token
        self.known = operations()
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(self, method, path, *, body=None, content_type=None, headers=None, output=None):
        guarded = checked_url(method, path, self.known)
        header = {"Authorization": "Bearer " + self.token, **(headers or {})}
        if body is not None:
            header["Content-Type"] = content_type or "application/json"
        request = Request(self.base + guarded, data=body, headers=header, method=method.upper())
        try:
            # Reserve a private staging file before a POST or PATCH can change the workspace.
            staging = (new_private_output(Path(output), probe_link=method.upper() != "GET")
                       if output is not None else nullcontext())
            with staging as pending, self.opener.open(request, timeout=45) as response:
                archive = method.upper() == "GET" and FILE_EXPORT.fullmatch(urlsplit(guarded).path) is not None
                if pending is not None:
                    return _receive_response(response, pending, archive=archive)
                with io.BytesIO() as buffer:
                    _receive_response(response, buffer, archive=archive, limit=MAX_RESPONSE)
                    return buffer.getvalue()
        except HTTPError as exc:
            try:
                error = json.loads(exc.read(8192))["error"]
                raise ValueError(f"HTTP {exc.code}: {error['code']}: {error['message']}") from None
            except (KeyError, TypeError, json.JSONDecodeError):
                raise ValueError(f"Local operation failed: HTTP {exc.code}.") from None
        except URLError:
            raise ValueError("Cannot reach the running local OpenMolLab service.") from None
        except IncompleteRead:
            raise ValueError("The local archive download ended before the file was complete.") from None

    def wait(self, result, seconds):
        job = json.loads(result)
        path = job.get("status_url")
        if not isinstance(path, str) or not re.fullmatch(r"/api/v1/jobs/[a-f0-9]{32}", path):
            raise ValueError("This operation did not return a waitable job.")
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            outcome = self.request("GET", path)
            state = json.loads(outcome).get("state")
            if state == "succeeded":
                return outcome
            if state in {"failed", "cancelled", "timed_out", "interrupted"}:
                raise ValueError("Local job " + state + "; inspect it with GET " + path)
            time.sleep(.1)
        raise ValueError("Local job is still running; inspect it with GET " + path)


def _receive_response(response, output, *, archive=False, limit=None):
    """Check all advertised integrity fields before a local response can be published."""
    headers = {}
    for name, value in response.headers.items():
        key = name.lower()
        if key in {"content-length", "x-content-sha256", "content-range", "transfer-encoding",
                   "content-disposition", "content-digest"}:
            if key in headers:
                raise ValueError("Local response has duplicate integrity headers.")
            headers[key] = value
    if response.status == 206 or "content-range" in headers or (archive and response.status != 200):
        raise ValueError("Partial file responses cannot be exported.")
    length = headers.get("content-length")
    expected = headers.get("x-content-sha256")
    if (archive or "content-disposition" in headers) and (length is None or expected is None):
        raise ValueError("Archived file response is missing its checksum or size.")
    if length is not None and ("transfer-encoding" in headers or not re.fullmatch(r"[0-9]{1,20}", length)):
        raise ValueError("Invalid local response length.")
    if expected is not None and not DIGEST.fullmatch(expected):
        raise ValueError("Invalid local response checksum.")
    # The local service emits only sha-256, alongside X-Content-SHA256.
    if "content-digest" in headers and (
        expected is None or headers["content-digest"] != "sha-256=:" + base64.b64encode(bytes.fromhex(expected)).decode() + ":"
    ):
        raise ValueError("Inconsistent local response digests.")
    size = int(length) if length is not None else None
    if not archive and limit is None:
        limit = MAX_RESPONSE
    if limit is not None and size is not None and size > limit:
        raise ValueError("Local response exceeds the CLI size limit.")
    digest = hashlib.sha256() if expected is not None else None
    written = 0
    for block in iter(lambda: response.read(1024 * 1024), b""):
        written += len(block)
        if limit is not None and written > limit:
            raise ValueError("Local response exceeds the CLI size limit.")
        if size is not None and written > size:
            raise ValueError("Local response exceeds its declared size.")
        if digest is not None:
            digest.update(block)
        output.write(block)
    if (size is not None and written != size) or (digest is not None and digest.hexdigest() != expected):
        raise ValueError("Local response failed its checksum or size check.")
    return {"bytes": written, "exported": True}


def pairs(values, *, allow=None):
    result = {}
    for item in values or ():
        key, separator, value = item.partition("=")
        if not separator or key in result or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", key):
            raise ValueError("Use unique KEY=VALUE options.")
        if allow is not None and key not in allow:
            raise ValueError("This header is not supported.")
        # Prevent forged multipart/header content; perform text syntax validation at the API.
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("Control characters are not allowed in command fields.")
        result[key] = value
    return result


def multipart(file, fields):
    path = Path(file)
    filename = path.name
    if (not filename or len(filename) > 255
            or any(ord(c) < 32 or ord(c) == 127 or c in '"\\' for c in filename)):
        raise ValueError("Use a safe attachment filename.")
    boundary = uuid.uuid4().hex
    result = bytearray()
    for key, value in fields.items():
        result.extend(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
    result.extend(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                  'Content-Type: application/octet-stream\r\n\r\n'.encode())
    result.extend(read_bounded(path))
    result.extend(f"\r\n--{boundary}--\r\n".encode())
    if len(result) > MAX_FILE:
        raise ValueError("Multipart request exceeds 8 MiB.")
    return bytes(result), "multipart/form-data; boundary=" + boundary


def add_commands(sub):
    sub.add_parser("surface", help="List documented CLI-callable local API methods and input types.")
    p = sub.add_parser("call", help="Call a documented operation in the selected local workspace.")
    p.add_argument("method", choices=[v.upper() for v in sorted(OPERATIONS)])
    p.add_argument("path")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--json-file", type=Path)
    group.add_argument("--body-file", type=Path)
    group.add_argument("--file", type=Path, help="Send one multipart attachment.")
    p.add_argument("--field", action="append", help="Multipart KEY=VALUE field.")
    p.add_argument("--header", action="append", help="Supported confirmation/idempotency KEY=VALUE header.")
    p.add_argument("--media", choices=["application/octet-stream", "application/zip", "application/json"],
                   default="application/octet-stream")
    p.add_argument("--out", type=Path, help="Create output file without overwriting.")
    p.add_argument("--wait", type=int, metavar="SECONDS")


def launch(root, args):
    if args.command == "surface":
        return {"service": "authenticated_local_loopback", "base_path": BASE,
                "operations": [{"path": path, "method": method.upper(),
                                "input": list(spec.get("requestBody", {}).get("content", {})),
                                "operation_id": spec.get("operationId", "")}
                               for path, entries in operations().items() for method, spec in entries.items()]}
    if args.out is not None and (args.out.exists() or args.out.is_symlink() or not args.out.parent.is_dir()):
        raise ValueError("Choose a new output file in an existing directory.")
    if args.method == "GET" and (args.json_file or args.body_file or args.file):
        raise ValueError("GET does not accept an input file.")
    if args.field and args.file is None:
        raise ValueError("--field requires --file.")
    media = None
    data = None
    if args.file:
        data, media = multipart(args.file, pairs(args.field))
    elif args.json_file:
        data, media = read_bounded(args.json_file), "application/json"
        load_strict_json(data)
    elif args.body_file:
        data, media = read_bounded(args.body_file), args.media
    if args.wait is not None and not 1 <= args.wait <= 300:
        raise ValueError("Use --wait between 1 and 300 seconds.")
    client = LocalClient(root)
    headers = pairs(args.header, allow=HEADER_NAMES)
    if args.wait is None:
        raw = client.request(args.method, args.path, body=data, content_type=media, headers=headers, output=args.out)
        if args.out is not None:
            return raw
    else:
        staging = (new_private_output(args.out, probe_link=args.method != "GET")
                   if args.out is not None else nullcontext())
        with staging as pending:
            job = client.request(args.method, args.path, body=data, content_type=media, headers=headers)
            raw = client.wait(job, args.wait)
            if pending is not None:
                pending.write(raw)
                return {"bytes": len(raw), "exported": True}
    import sys
    sys.stdout.buffer.write(raw)
    return None
