"""Offline regressions for private exports, workspace retention and metadata boundaries."""
import argparse
import errno
import io
import os
import shutil
import stat
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import quote

from openmollab import local_cli, mcp_registry, storage

ARCHIVE = "/projects/p/evidence-runs/r/artifacts/result"


class Response(io.BytesIO):
    def __init__(self, body=b"abc", *, status=200, headers=()):
        super().__init__(body)
        self.status = status
        self.headers = Message()
        for key, value in headers:
            self.headers[key] = value


class Isolated(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="olm-storage-", dir="/tmp")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.target = self.root / "output"


class LocalExportTests(Isolated):
    def setUp(self):
        super().setUp()
        self.client = local_cli.LocalClient.__new__(local_cli.LocalClient)
        self.client.base = "http://127.0.0.1"
        self.client.known = {"/api/v1/projects": {"get": {}, "post": {}, "patch": {}}, "/api/v1" + ARCHIVE: {"get": {}}}
        self.client.token = "offline-test"
        self.client.opener = Mock()

    def invoke(self, *args):
        parser = argparse.ArgumentParser()
        local_cli.add_commands(parser.add_subparsers(dest="command"))
        parsed = parser.parse_args(["call", *args, "--out", str(self.target)])
        with patch.object(local_cli, "LocalClient", return_value=self.client):
            return local_cli.launch(self.root, parsed)

    def test_post_preflights_existing_output_before_request(self):
        self.target.write_bytes(b"preserve")
        self.client.opener.open.return_value = Response()
        with self.assertRaises((ValueError, OSError)):
            self.invoke("POST", "/projects")
        self.client.opener.open.assert_not_called()
        self.assertEqual(self.target.read_bytes(), b"preserve")

    def test_wait_preflights_dangling_symlink(self):
        self.target.symlink_to(self.root / "absent")
        self.client.opener.open.return_value = Response()
        with self.assertRaises((ValueError, OSError)):
            self.invoke("POST", "/projects", "--wait", "10")
        self.client.opener.open.assert_not_called()
        self.assertTrue(self.target.is_symlink())

    def test_missing_parent_prevents_write_request(self):
        self.target = self.target / "missing"
        self.client.opener.open.return_value = Response()
        with self.assertRaises((ValueError, OSError)):
            self.invoke("POST", "/projects")
        self.client.opener.open.assert_not_called()

    def test_unavailable_atomic_link_blocks_mutation_before_request(self):
        for method, flags, error in (("POST", [], errno.EOPNOTSUPP), ("PATCH", [], errno.EPERM),
                                     ("POST", ["--wait", "5"], errno.EOPNOTSUPP)):
            with self.subTest(method=method, flags=flags), patch.object(
                os, "link", side_effect=OSError(error, os.strerror(error))
            ):
                self.client.opener.open.return_value = Response()
                with self.assertRaises(OSError):
                    self.invoke(method, "/projects", *flags)
                self.client.opener.open.assert_not_called()
                self.assertEqual(list(self.root.iterdir()), [])

    def test_partial_length_digest_and_ambiguous_headers_do_not_publish(self):
        size = ("Content-Length", "3")
        digest = ("X-Content-SHA256", storage.sha256(b"abc"))
        for status, headers in (
            (206, [size, digest]), (200, [size, ("Content-Range", "bytes 0-2/9")]),
            (200, [("Content-Length", "2")]), (200, [("Content-Length", "4")]),
            (200, [("Content-Length", "-3")]), (200, [size, size]),
            (200, [size, ("Transfer-Encoding", "chunked")]),
            (200, [size, digest, digest]), (200, [size, ("X-Content-SHA256", "f" * 64)]),
            (200, [size, ("X-Content-SHA256", "bad")]),
            (200, [size, ("Content-Disposition", "attachment")]),
            (200, [size, digest, ("Content-Digest", "sha-256=:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=:")]),
        ):
            with self.subTest(status=status, headers=headers):
                self.client.opener.open.return_value = Response(status=status, headers=headers)
                with self.assertRaises(ValueError):
                    self.invoke("GET", "/projects")
                self.assertEqual(list(self.root.iterdir()), [])

    def test_archive_rejects_partial_status_and_missing_integrity_even_with_query(self):
        size = ("Content-Length", "3")
        digest = ("X-Content-SHA256", storage.sha256(b"abc"))
        for suffix, status, headers in (("", 206, [size, digest]), ("?x=1", 200, [size]), ("", 200, [digest])):
            with self.subTest(suffix=suffix, status=status):
                self.client.opener.open.return_value = Response(status=status, headers=headers)
                with self.assertRaises(ValueError):
                    self.invoke("GET", ARCHIVE + suffix)
                self.assertEqual(list(self.root.iterdir()), [])

    def test_oversized_advertised_length_rejected_before_read(self):
        response = Response(headers=[("Content-Length", str(local_cli.MAX_RESPONSE + 1))])
        response.read = Mock(side_effect=AssertionError("body must not be read"))
        self.client.opener.open.return_value = response
        with self.assertRaises(ValueError):
            self.invoke("GET", "/projects")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_chunked_copy_accepts_complete_private_file(self):
        data = b"x" * (2 * 1024 * 1024 + 7)
        response = Response(data, headers=[("Content-Length", str(len(data))),
                                           ("X-Content-SHA256", storage.sha256(data))])
        response.read = Mock(wraps=response.read)
        self.client.opener.open.return_value = response
        self.assertEqual(self.invoke("GET", "/projects"), {"bytes": len(data), "exported": True})
        self.assertEqual(self.target.read_bytes(), data)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o600)
        self.assertTrue(all(0 < call.args[0] <= 1024 * 1024 for call in response.read.call_args_list))

    def test_response_without_output_also_honors_declared_length(self):
        self.client.opener.open.return_value = Response(headers=[("Content-Length", "6")])
        with self.assertRaises(ValueError):
            self.client.request("GET", "/projects")

    def test_wait_only_publishes_final_result(self):
        self.client.opener.open.return_value = Response(status=202)
        self.client.wait = Mock(return_value=b"final")
        self.assertEqual(self.invoke("POST", "/projects", "--wait", "5"), {"bytes": 5, "exported": True})
        self.assertEqual(self.target.read_bytes(), b"final")

    def test_failed_sync_does_not_expose_incomplete_file(self):
        self.client.opener.open.return_value = Response()
        with patch.object(os, "fsync", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self.invoke("GET", "/projects")
        self.assertEqual(list(self.root.iterdir()), [])


class StorageTests(Isolated):
    def test_unicode_download_and_ascii_compatibility(self):
        digest = storage.sha256(b"data")
        for name in ("数据.xlsx", 'name"\r\n.txt', "old.bin"):
            response = storage.attachment_response(b"data", "application/octet-stream", name, digest)
            disposition = response.headers["Content-Disposition"]
            self.assertTrue(disposition.isascii() and "\r" not in disposition and "\n" not in disposition)
            if name == "数据.xlsx":
                self.assertIn("filename*=UTF-8''" + quote(name), disposition)
            if name == "old.bin":
                self.assertEqual(disposition, 'attachment; filename="old.bin"')

    def test_json_number_overflow_and_deep_nesting_rejected(self):
        for raw in ("1e9999", "-1e9999"):
            with self.subTest(raw=raw[:10]), self.assertRaises(ValueError):
                storage.load_strict_json(raw)
        with patch("json.loads", side_effect=RecursionError), self.assertRaises(ValueError):
            storage.load_strict_json("[]")
        self.assertEqual(storage.load_strict_json("1.25e1"), 12.5)

    def test_winner_between_preflight_and_link_survives(self):
        with self.assertRaises(FileExistsError), storage.new_private_output(self.target) as output:
            output.write(b"loser")
            self.target.write_bytes(b"winner")
        self.assertEqual(list(self.root.iterdir()), [self.target])
        self.assertEqual(self.target.read_bytes(), b"winner")
        with self.assertRaises(storage.ApiError) as caught:
            mcp_registry.publish_new_bytes(self.target, b"other")
        self.assertEqual(caught.exception.code, "OUTPUT_EXISTS")


class BackupTests(Isolated):
    def setUp(self):
        super().setUp()
        from openmollab import backup

        self.backup = backup
        self.workspace = self.root / "workspace"
        storage.Store(self.workspace).initialize()
        self.snapshots = self.root / "backups"

    def snapshot(self, keep=1):
        return self.backup.create_hot_backup(self.workspace, backup_dir=self.snapshots, keep_last=keep)

    def test_extra_files_and_copied_folders_do_not_enter_rotation(self):
        snapshot = Path(self.snapshot()["backup_path"])
        copied = snapshot.with_name(snapshot.name + " -- keep my copy")
        shutil.copytree(snapshot, copied)
        note = snapshot / "blobs" / "notes.txt"
        note.write_text("preserve")
        clean = self.snapshot()
        newest = self.snapshot()
        self.assertEqual(newest["pruned_names"], [clean["backup_name"]])
        self.assertEqual(clean["pruned_names"], [])
        self.assertEqual(note.read_text(), "preserve")
        self.assertTrue((copied / self.backup.DB).is_file())
        self.assertEqual(self.backup.restore_hot_backup(snapshot, self.target)["status"], "ok")

    def test_unexpected_empty_directory_or_symlink_blocks_pruning(self):
        a = Path(self.snapshot()["backup_path"])
        (a / "extra").mkdir()
        b = Path(self.snapshot()["backup_path"])
        (b / "references" / "extra").symlink_to(self.root / "missing")
        self.assertEqual(self.snapshot()["pruned_names"], [])
        self.assertTrue((a / self.backup.DB).is_file())
        self.assertTrue((b / "references" / "extra").is_symlink())

    def test_ambiguous_manifest_is_not_a_verified_snapshot(self):
        snapshot = Path(self.snapshot()["backup_path"])
        path = snapshot / self.backup.MANIFEST
        path.write_text('{"version":0,' + path.read_text()[1:])
        self.assertEqual(self.backup.list_hot_backups(self.workspace, backup_dir=self.snapshots)["count"], 0)
        with self.assertRaises(ValueError):
            self.backup.restore_hot_backup(snapshot, self.target)
        self.assertFalse(self.target.exists())

    def test_restore_never_resolves_a_dangling_destination(self):
        self.target.symlink_to(self.root / "missing")
        snapshot = Path(self.snapshot()["backup_path"])
        with self.assertRaises(ValueError):
            self.backup.restore_hot_backup(snapshot, self.target)
        self.assertFalse((self.root / "missing").exists())

    def test_invalid_backup_configuration_is_safe_and_consistent(self):
        for interval, keep, expected in (("bad", "bad", (0, 5)), ("9" * 128, "0", (0, 1)), ("17", "51", (17, 50))):
            with patch.dict(os.environ, {"OPENMOLLAB_AUTO_BACKUP_INTERVAL_MIN": interval,
                                         "OPENMOLLAB_AUTO_BACKUP_KEEP": keep}):
                self.assertEqual(self.backup.auto_backup_settings(), expected)


class NativeBoundaryTests(Isolated):
    def test_lifespan_and_status_share_safe_defaults(self):
        from fastapi.testclient import TestClient

        from openmollab.app import create_app

        settings = {"OPENMOLLAB_AUTO_BACKUP_INTERVAL_MIN": "invalid", "OPENMOLLAB_AUTO_BACKUP_KEEP": "invalid",
                    "OPENMOLLAB_AUTO_BACKUP_ON_START": "0", "OPENMOLLAB_AUTO_BACKUP_DIR": str(self.root / "backups")}
        with patch.dict(os.environ, settings), TestClient(
            create_app(self.root / "workspace", "offline", start_worker=False),
            base_url="http://localhost", headers={"Authorization": "Bearer offline"},
        ) as api:
            reply = api.get("/api/v1/workspace/backups")
            self.assertEqual(reply.status_code, 200)
            self.assertEqual(reply.json()["auto_backup_interval_min"], 0)
            self.assertEqual(reply.json()["auto_backup_keep_last"], 5)

    def test_duplicate_import_metadata_is_rejected_before_use(self):
        from fastapi.testclient import TestClient

        from openmollab.app import create_app

        settings = {"OPENMOLLAB_AUTO_BACKUP_INTERVAL_MIN": "0", "OPENMOLLAB_AUTO_BACKUP_ON_START": "0"}
        with patch.dict(os.environ, settings), TestClient(
            create_app(self.root / "workspace", "offline", start_worker=False),
            base_url="http://localhost", headers={"Authorization": "Bearer offline"},
        ) as api:
            path = "/api/v1/projects/missing/sequences/import"
            source = '{"dataset":"one","dataset":"two"}'
            body = '{"format":"raw","text":"opaque","source":' + source + '}'
            for reply in (
                api.post(path, content=body, headers={"Content-Type": "application/json"}),
                api.post(path, files={"file": ("input.txt", b"opaque")}, data={"format": "raw", "source": source}),
                api.post(path, files={"file": ("input.txt", b"opaque")}, data={"format": "raw", "text": "other"}),
            ):
                self.assertEqual(reply.status_code, 422)
                self.assertEqual(reply.json()["error"]["code"], "INVALID_SEQUENCE_INPUT")

    def test_cli_and_mcp_export_preflight_before_workspace_or_payload(self):
        from openmollab import design_cli_workspace, mcp_workspace_tools

        self.target.write_bytes(b"preserve")
        workspace = self.root / "unused"
        cli = argparse.Namespace(action="export", project="missing", plan_id="missing", format="zip",
                                 out=self.target, overwrite=False)
        with self.assertRaises(storage.ApiError) as caught:
            design_cli_workspace.dispatch_workspace("plan", workspace, cli)
        self.assertEqual(caught.exception.code, "OUTPUT_EXISTS")
        self.assertFalse(workspace.exists())
        server, exporter = Mock(), Mock()
        args = {"output_path": str(self.target), "project_id": "missing", "plan_id": "missing"}
        with self.assertRaises(storage.ApiError) as caught:
            mcp_workspace_tools._mcp_export_plan(server, args, exporter)
        self.assertEqual(caught.exception.code, "OUTPUT_EXISTS")
        server.init_store.assert_not_called()
        exporter.export_plan_bytes.assert_not_called()
        self.assertEqual(self.target.read_bytes(), b"preserve")

    def test_cli_and_mcp_package_metadata_rejected_before_encryption(self):
        from openmollab import design_cli_workspace, mcp_workspace_tools, package_crypto

        source = self.root / "input"
        cli = argparse.Namespace(encrypt=source, out=self.target, passphrase="offline")
        args = {"input_path": str(source), "output_path": str(self.target), "passphrase": "offline"}
        with patch.object(package_crypto, "encrypt_package_bytes") as encrypt:
            for raw in ('[]', '{"schema_id":"first","schema_id":"second"}'):
                source.write_text(raw)
                with self.assertRaises((storage.ApiError, ValueError)):
                    design_cli_workspace.dispatch_workspace("package-crypto", self.root, cli)
                with self.assertRaises((storage.ApiError, ValueError)):
                    mcp_workspace_tools._mcp_package_crypto(args, package_crypto, encrypt=True)
                encrypt.assert_not_called()
                self.assertFalse(self.target.exists())

    def test_export_writers_never_leave_partial_files(self):
        from openmollab import conversion_cli, design_cli_common

        for writer in (conversion_cli.write_new, design_cli_common.write_new, mcp_registry.publish_new_bytes):
            with self.subTest(writer=writer.__module__), patch.object(os, "fsync", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    writer(self.target, b"partial")
                self.assertEqual(list(self.root.iterdir()), [])
