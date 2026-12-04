"""Owner-operated CLI for the same private loopback API used by the macOS client."""
import hashlib
import json
import os
import re
import stat
import tempfile
import time
import uuid
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .storage import read_bounded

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
            port = json.loads(read_private(root / "session-endpoint.json", 128))["port"]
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
            with self.opener.open(request, timeout=45) as response:
                if output is not None:
                    return _archive_download(response, Path(output))
                raw = response.read(MAX_RESPONSE + 1)
                if len(raw) > MAX_RESPONSE:
                    raise ValueError("Local response exceeds the CLI size limit.")
                return raw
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


def _archive_download(response, target: Path) -> dict:
    expected = response.headers.get("X-Content-SHA256", "")
    length = response.headers.get("Content-Length", "")
    if not re.fullmatch(r"[a-f0-9]{64}", expected) or not re.fullmatch(r"[0-9]{1,20}", length):
        raise ValueError("Archived file response is missing its checksum or size.")
    size = int(length)
    if target.exists() or target.is_symlink():
        raise ValueError("Choose a new output file.")
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".openmollab-download-") as pending:
        actual = hashlib.sha256()
        written = 0
        for block in iter(lambda: response.read(1024 * 1024), b""):
            written += len(block)
            if written > size:
                raise ValueError("Archived file response exceeds its declared size.")
            actual.update(block)
            pending.write(block)
        if written != size or actual.hexdigest() != expected:
            raise ValueError("Archived file response failed its checksum or size check.")
        pending.flush()
        os.link(pending.name, target)
    return {"bytes": size, "exported": True}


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
        json.loads(data)
    elif args.body_file:
        data, media = read_bounded(args.body_file), args.media
    if args.wait is not None and not 1 <= args.wait <= 300:
        raise ValueError("Use --wait between 1 and 300 seconds.")
    client = LocalClient(root)
    if args.out and args.method == "GET" and args.wait is None and FILE_EXPORT.fullmatch(checked_url(args.method, args.path, client.known)):
        return client.request(args.method, args.path, headers=pairs(args.header, allow=HEADER_NAMES), output=args.out)
    raw = client.request(args.method, args.path, body=data, content_type=media,
                         headers=pairs(args.header, allow=HEADER_NAMES))
    if args.wait is not None:
        raw = client.wait(raw, args.wait)
    if args.out:
        fd = os.open(args.out, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
        return {"bytes": len(raw), "exported": True}
    import sys
    sys.stdout.buffer.write(raw)
    return None
