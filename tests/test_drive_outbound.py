import hashlib
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import drive_outbound
import drive_adapter


class FakeDrive:
    def __init__(self, state_path, *, destination=None):
        self.state_path = state_path
        self.destination = destination
        self.remote = {}
        self.calls = []
        self.fail_generate = False
        self.fail_after_create = False
        self.conflict_when_existing = False
        self.miss_existing_once = False
        self.corrupt_response = False
        self.next_id = 0
        self.lock = threading.Lock()

    def verify_destination(self, config):
        self.calls.append("verify_destination")
        state = json.loads(self.state_path.read_text(encoding="utf-8"))
        record = next(iter(state["uploads"].values()))
        assert record["projectId"] == config["projectId"]
        assert record["folderId"] == config["folderId"]
        assert record["status"] in {"PREPARED", "PENDING"}
        return self.destination or {"folderId": config["folderId"], "projectId": config["projectId"],
                                    "repository": config["repository"]}

    def generate_file_id(self):
        self.calls.append("generate_file_id")
        state = json.loads(self.state_path.read_text(encoding="utf-8"))
        assert next(iter(state["uploads"].values()))["status"] == "PREPARED"
        if self.fail_generate:
            raise RuntimeError("offline")
        with self.lock:
            self.next_id += 1
            return f"remote-{self.next_id}"

    def get_file(self, file_id):
        self.calls.append("get_file")
        if file_id in self.remote and self.miss_existing_once:
            self.miss_existing_once = False
            raise drive_outbound.DriveNotFound("temporarily not visible")
        if file_id not in self.remote:
            raise drive_outbound.DriveNotFound("missing")
        return dict(self.remote[file_id])

    def create_raw(self, file_id, folder_id, name, data, properties):
        self.calls.append("create_raw")
        if file_id in self.remote and self.conflict_when_existing:
            raise RuntimeError("provider reports ID already used")
        state = json.loads(self.state_path.read_text(encoding="utf-8"))
        record = next(iter(state["uploads"].values()))
        self.assert_intent(record, file_id, data)
        response = {"id": file_id, "name": name, "mimeType": "application/octet-stream",
                    "parents": [folder_id], "trashed": False, "size": str(len(data)), "version": "1",
                    "md5Checksum": hashlib.md5(data, usedforsecurity=False).hexdigest(),
                    "appProperties": properties}
        if self.corrupt_response:
            response["parents"] = ["wrong-folder"]
        self.remote[file_id] = response
        if self.fail_after_create:
            self.fail_after_create = False
            raise TimeoutError("response lost")
        return dict(response)

    @staticmethod
    def assert_intent(record, file_id, data):
        assert record["remoteFileId"] == file_id
        assert record["status"] == "PENDING"
        assert record["sha256"] == hashlib.sha256(data).hexdigest()
        assert record["byteLength"] == len(data)


class DriveOutboundTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.config_path = self.root / "config.json"
        self.state_path = self.root / "outbound-state.json"
        self.artifact = self.workspace / "opaque.bin"
        self.data = b"opaque \xc3\xa9\r\n\x00tail\n"
        self.artifact.write_bytes(self.data)
        self.config = {"schemaVersion": 1, "projectId": "project-a", "repository": "owner/repo",
                       "folderId": "folder-a", "relayWorkspace": str(self.workspace),
                       "watcherEndpoint": "http://127.0.0.1:49152/", "eventType": "ARTIFACT_CHANGED"}
        self.config_path.write_text(json.dumps(self.config), encoding="utf-8")
        (self.workspace / ".relay-project.json").write_text(
            json.dumps({"schemaVersion": 1, "projectId": "project-a", "repository": "owner/repo"}),
            encoding="utf-8")
        self.provider = FakeDrive(self.state_path)

    def tearDown(self):
        self.temp.cleanup()

    def publish(self, provider=None, **kwargs):
        return drive_outbound.publish(self.config_path, self.state_path, self.artifact,
                                      provider or self.provider, **kwargs)

    def state(self):
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def test_exact_opaque_bytes_digest_length_and_durable_intent_before_upload(self):
        with patch("urllib.request.urlopen") as network:
            result = self.publish()
        network.assert_not_called()
        self.assertEqual(result["result"], "published")
        self.assertEqual(result["sha256"], hashlib.sha256(self.data).hexdigest())
        self.assertEqual(result["byteLength"], len(self.data))
        self.assertEqual(self.provider.calls, ["verify_destination", "generate_file_id", "get_file", "create_raw"])
        record = next(iter(self.state()["uploads"].values()))
        self.assertEqual(record["status"], "ACKNOWLEDGED")
        self.assertNotIn("body", record)
        remote = self.provider.remote[result["remoteFileId"]]
        self.assertTrue(all(len((key + value).encode("utf-8")) <= 124
                            for key, value in remote["appProperties"].items()))
        self.assertRegex(record["remoteVersion"], r"^[0-9]+$")

    def test_drive_http_adapter_builds_raw_multipart_request_without_network(self):
        provider = drive_outbound.DriveOutboundProvider("offline-token", "http://127.0.0.1:49153/drive/v3")
        captured = []
        response = {"id": "remote-id", "name": "opaque.bin", "mimeType": "application/octet-stream",
                    "parents": ["folder-a"], "trashed": False, "size": str(len(self.data)), "version": "1",
                    "md5Checksum": hashlib.md5(self.data, usedforsecurity=False).hexdigest(),
                    "appProperties": {"relayUploadId": "a" * 64}}
        def fake_request(*args, **kwargs):
            captured.append((args, kwargs))
            return json.dumps(response).encode("utf-8")
        with patch.object(drive_adapter.DriveClient, "request", side_effect=fake_request):
            result = provider.create_raw("remote-id", "folder-a", "opaque.bin", self.data,
                                         {"relayUploadId": "a" * 64})
        self.assertEqual(result, response)
        args, kwargs = captured[0]
        self.assertEqual(args[0], "upload/drive/v3/files")
        self.assertEqual(kwargs["method"], "POST")
        self.assertEqual(kwargs["content_type"].split("; ")[0], "multipart/related")
        self.assertIn(self.data, kwargs["data"])
        self.assertIn(b'"id":"remote-id"', kwargs["data"])

    def test_project_repository_destination_mismatch_fails_before_provider(self):
        for kwargs in ({"expected_project_id": "other"}, {"expected_repository": "other/repo"},
                       {"expected_folder_id": "other-folder"}):
            provider = FakeDrive(self.state_path)
            with self.subTest(kwargs=kwargs), self.assertRaises(drive_outbound.OutboundError):
                self.publish(provider, **kwargs)
            self.assertEqual(provider.calls, [])

    def test_local_project_marker_mismatch_fails_before_provider(self):
        (self.workspace / ".relay-project.json").write_text(
            json.dumps({"schemaVersion": 1, "projectId": "other", "repository": "owner/repo"}),
            encoding="utf-8")
        with self.assertRaises(drive_outbound.OutboundError):
            self.publish()
        self.assertEqual(self.provider.calls, [])

    def test_path_escape_and_symlink_escape_fail_before_provider(self):
        outside = self.root / "outside.bin"
        outside.write_bytes(self.data)
        with self.assertRaises(drive_outbound.OutboundError):
            drive_outbound.publish(self.config_path, self.state_path, outside, self.provider)
        link = self.workspace / "escape.bin"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation is unavailable")
        with self.assertRaises(drive_outbound.OutboundError):
            drive_outbound.publish(self.config_path, self.state_path, link, self.provider)
        self.assertEqual(self.provider.calls, [])

    def test_oversized_artifact_is_rejected_before_provider(self):
        self.artifact.write_bytes(b"x" * (1024 * 1024 + 1))
        with self.assertRaises(drive_outbound.OutboundError):
            self.publish()
        self.assertEqual(self.provider.calls, [])

    def test_repeated_request_deduplicates_acknowledged_upload(self):
        first = self.publish()
        second = self.publish()
        self.assertEqual(first["remoteFileId"], second["remoteFileId"])
        self.assertEqual(second["result"], "deduplicated")
        self.assertEqual(self.provider.calls.count("create_raw"), 1)

    def test_provider_unavailable_leaves_durable_prepared_state_then_recovers(self):
        self.provider.fail_generate = True
        first = self.publish()
        self.assertEqual(first["result"], "pending")
        initial_id = first["uploadId"]
        self.assertEqual(next(iter(self.state()["uploads"].values()))["status"], "PREPARED")
        self.provider.fail_generate = False
        second = self.publish()
        self.assertEqual(second["result"], "published")
        self.assertEqual(second["uploadId"], initial_id)

    def test_ambiguous_create_reconciles_by_same_remote_id_after_reload(self):
        self.provider.fail_after_create = True
        first = self.publish()
        self.assertEqual(first["result"], "pending")
        original = self.state()
        remote_id = next(iter(original["uploads"].values()))["remoteFileId"]
        fresh_process_provider = FakeDrive(self.state_path)
        fresh_process_provider.remote = dict(self.provider.remote)
        second = self.publish(fresh_process_provider)
        self.assertEqual(second["result"], "published")
        self.assertEqual(second["remoteFileId"], remote_id)
        self.assertNotIn("create_raw", fresh_process_provider.calls)

    def test_conflict_after_stale_lookup_stays_pending_then_reconciles_same_id(self):
        self.provider.fail_after_create = True
        first = self.publish()
        remote_id = first["remoteFileId"]
        self.provider.conflict_when_existing = True
        self.provider.miss_existing_once = True
        second = self.publish()
        self.assertEqual(second["result"], "pending")
        self.assertEqual(second["remoteFileId"], remote_id)
        self.assertEqual(len(self.provider.remote), 1)
        third = self.publish()
        self.assertEqual(third["result"], "published")
        self.assertEqual(third["remoteFileId"], remote_id)
        self.assertEqual(len(self.provider.remote), 1)

    def test_verified_wrong_remote_identity_stops_ambiguous(self):
        self.provider.corrupt_response = True
        result = self.publish()
        self.assertEqual(result["result"], "ambiguous")
        calls = list(self.provider.calls)
        replay = self.publish()
        self.assertEqual(replay["result"], "ambiguous")
        self.assertEqual(calls, self.provider.calls)

    def test_corrupt_and_cross_project_state_fail_closed(self):
        self.state_path.write_text("{bad", encoding="utf-8")
        with self.assertRaises(drive_outbound.OutboundError):
            self.publish()
        self.assertEqual(self.provider.calls, [])
        self.state_path.write_text(json.dumps({"schemaVersion": 1, "projectId": "other",
                                               "repository": "owner/repo", "folderId": "folder-a",
                                               "uploads": {}}), encoding="utf-8")
        with self.assertRaises(drive_outbound.OutboundError):
            self.publish()
        self.assertEqual(self.provider.calls, [])

    def test_retry_attempts_are_bounded(self):
        self.provider.fail_generate = True
        for _ in range(drive_outbound.MAX_ATTEMPTS):
            self.assertEqual(self.publish()["result"], "pending")
        self.assertEqual(self.publish()["result"], "retry_exhausted")
        self.assertEqual(self.provider.calls.count("generate_file_id"), drive_outbound.MAX_ATTEMPTS)
        self.assertEqual(next(iter(self.state()["uploads"].values()))["status"], "RETRY_EXHAUSTED")

    def test_concurrent_duplicate_claims_create_only_one_remote_file(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.publish(), range(2)))
        self.assertEqual({item["result"] for item in results}, {"published", "deduplicated"})
        self.assertEqual(self.provider.calls.count("create_raw"), 1)


if __name__ == "__main__":
    unittest.main()
