"""Explicit eLabFTW API v2 metadata reader, not a general network connector.

Official API: https://doc.elabftw.net/docs/usage/api/
Only a single experiment GET is supported. No body, files, or linked records
are returned by this adapter. Private instances can use the local LIMS bridge.
"""
import argparse
import http.client
import ipaddress
import os
import re
import socket
import ssl
import sys

from .storage import ApiError, canonical, load_strict_json

MAX_BODY = 1024 * 1024
TIMEOUT = 5.0
HOST_ENV = "OPENMOLLAB_ELABFTW_HOST"
KEY_ENV = "OPENMOLLAB_ELABFTW_API_KEY"
SCHEMA = "openmollab.elabftw-metadata/v1"
LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
HOST = re.compile(rf"(?:{LABEL}\.)+[a-z][a-z0-9-]{{1,62}}")
KEY = re.compile(r"[!-~]{8,512}")


def fail(message, status=422, code="INVALID_ELABFTW_READ"):
    return ApiError(status, code, message)


def destination(host, address, experiment_id, configured_host):
    if (not isinstance(host, str) or len(host) > 253 or not HOST.fullmatch(host)
            or host != configured_host or host.endswith((".local", ".localhost", ".internal", ".lan"))):
        raise fail("The requested HTTPS hostname must exactly match the explicitly configured eLabFTW host.")
    try:
        ip = ipaddress.IPv4Address(address)
    except (ValueError, TypeError):
        raise fail("Provide the trusted public IPv4 address of the selected eLabFTW host.") from None
    if (not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback
            or ip.is_link_local or ip.is_unspecified):
        raise fail("The eLabFTW reader does not connect to private, reserved or loopback addresses.")
    if type(experiment_id) is not int or not 1 <= experiment_id <= 2_147_483_647:
        raise fail("Provide one positive integer experiment ID.")
    return str(ip), f"/api/v2/experiments/{experiment_id}"


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Use the caller's pinned IP for routing; normal trust and SNI use host."""
    def __init__(self, hostname, ip, *, context):
        super().__init__(hostname, port=443, timeout=TIMEOUT, context=context)
        self.ip = ip
        self._pinned_context = context

    def connect(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(TIMEOUT)
        try:
            sock.connect((self.ip, 443))
            self.sock = self._pinned_context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


def metadata(raw, expected_id):
    try:
        value = load_strict_json(raw.decode("utf-8"))
        if not isinstance(value, dict) or type(value.get("id")) is not int or value["id"] != expected_id:
            raise ValueError("wrong id")
        title = value.get("title")
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 512 or any(ord(c) < 32 or ord(c) == 127 for c in title):
            raise ValueError("bad title")
        view = {"id": expected_id, "title": title.strip()}
        for field in ("date", "category", "status"):
            if field not in value or value[field] is None:
                continue
            content = value[field]
            valid_int = type(content) is int and -2_147_483_648 <= content <= 2_147_483_647
            valid_str = isinstance(content, str) and len(content) <= 128 and not any(ord(c) < 32 or ord(c) == 127 for c in content)
            if valid_int or valid_str:
                view[field] = content
            else:
                raise ValueError("bad metadata field")
        return view
    except (ValueError, UnicodeError, RecursionError):
        raise fail("The eLabFTW response is invalid or does not match the selected experiment.") from None


def read_experiment(host, address, experiment_id, *, confirmed=False, environ=None):
    if confirmed is not True:
        raise fail("Confirm the explicit read-only request first.")
    env = os.environ if environ is None else environ
    ip, path = destination(host, address, experiment_id, env.get(HOST_ENV))
    api_key = env.get(KEY_ENV, "")
    if not KEY.fullmatch(api_key):
        raise fail("Provide the eLabFTW API key via its environment variable.")
    conn = PinnedHTTPSConnection(host, ip, context=ssl.create_default_context())
    try:
        conn.request("GET", path, headers={"Accept": "application/json", "Authorization": api_key,
                                           "Accept-Encoding": "identity", "Connection": "close"})
        response = conn.getresponse()
        if response.status != 200:
            raise fail("The selected eLabFTW experiment did not return HTTP 200; redirects are not followed.", 502)
        content_type = response.headers.get_content_type()
        if content_type != "application/json" or response.headers.get("Content-Encoding", "identity").lower() != "identity":
            raise fail("Expected an uncompressed eLabFTW JSON response.", 502)
        if response.length is not None and not 0 < response.length <= MAX_BODY:
            raise fail("eLabFTW response exceeds the metadata reader's size limit.", 502)
        raw = response.read(MAX_BODY + 1)
        if not 0 < len(raw) <= MAX_BODY:
            raise fail("eLabFTW response exceeds the metadata reader's size limit or is empty.", 502)
        if response.length is not None and response.length != 0:
            raise fail("eLabFTW response was truncated.", 502)
        return {"schema": SCHEMA, "host": host, "experiment": metadata(raw, experiment_id)}
    except (OSError, http.client.HTTPException):
        raise fail("Could not read the selected HTTPS eLabFTW experiment.", 502) from None
    finally:
        conn.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--address", required=True, help="Trusted public IPv4 for this hostname, not inferred or redirected.")
    parser.add_argument("--id", required=True, type=int)
    parser.add_argument("--confirm-read", action="store_true")
    args = parser.parse_args(argv)
    try:
        print(canonical(read_experiment(args.host, args.address, args.id, confirmed=args.confirm_read)))
    except ApiError as exc:
        print(canonical({"error": exc.message, "code": exc.code}), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
