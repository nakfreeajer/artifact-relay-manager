from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from drive_change_detector import DriveChangeDetector, FixtureProvider
from project_folder_config import FakeDriveProvider
from project_registry import ProjectRegistry, ProjectRegistryError
from arm_notification import (ACK_RETENTION_SECONDS, NotificationError, NotificationSender,
                              _atomic_write)
sys.path.insert(0, str(Path(__file__).parent))
from mock_apo import SimulatedApo


KEY_A = b"test-only-project-a-key-32-bytes"
KEY_B = b"test-only-project-b-key-32-bytes"


def _folder_fixture():
    items = []
    for suffix in ("a", "b"):
        root = f"root-{suffix}"
        items.extend([
            {"id": root, "name": f"Project {suffix.upper()}", "mimeType": "application/vnd.google-apps.folder",
             "trashed": False, "parents": []},
            {"id": f"prompts-{suffix}", "name": "Architect_Prompts", "mimeType": "application/vnd.google-apps.folder",
             "trashed": False, "parents": [root]},
            {"id": f"reports-{suffix}", "name": "Executor_Reports", "mimeType": "application/vnd.google-apps.folder",
             "trashed": False, "parents": [root]},
        ])
    return {"items": items, "fail": False}


def _change_fixture(changed=False, arrivals=False):
    folders = {}
    for suffix in ("a", "b"):
        for kind in ("prompts", "reports"):
            folder_id = f"{kind}-{suffix}"
            file_id = f"file-{kind}-{suffix}"
            old = "a" * 32
            checksum = ("b" if changed and (suffix == "a" and kind == "prompts"
                                                or suffix == "b" and kind == "reports") else "a") * 32
            items = [{
                "id": file_id, "name": f"fixture-{file_id}.txt", "mimeType": "text/plain",
                "parents": [folder_id], "trashed": False, "version": "2" if changed and checksum != old else "1",
                "size": "16", "modifiedTime": "2026-10-21T00:00:00Z", "md5Checksum": checksum,
                "webViewLink": f"https://drive.google.com/file/d/{file_id}/view",
            }]
            is_arrival = arrivals and ((suffix == "a" and kind == "prompts")
                                       or (suffix == "b" and kind == "reports"))
            if is_arrival:
                arrival_id = "arriving-prompt-a" if suffix == "a" else "moved-in-report-b"
                items.append({"id": arrival_id, "name": arrival_id + ".txt", "mimeType": "text/plain",
                    "parents": [folder_id], "trashed": False, "version": "3", "size": "23",
                    "modifiedTime": "2026-10-21T00:00:05Z", "md5Checksum": "e" * 32,
                    "webViewLink": f"https://drive.google.com/file/d/{arrival_id}/view"})
            folders[folder_id] = {"complete": True, "items": items}
    return {"folders": folders, "fail": False}


class FakeClock:
    def __init__(self, value=1_800_000_000.0):
        self.value = value

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


class NotificationFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.clock = FakeClock()
        self.a = SimulatedApo("project-a", KEY_A, self.root / "receiver-a.json")
        self.b = SimulatedApo("project-b", KEY_B, self.root / "receiver-b.json")
        self.registry_path = self.root / "projects.json"
        self.detector_path = self.root / "detector.json"
        self.ledger_path = self.root / "notification-ledger.json"
        self.registry = ProjectRegistry(self.registry_path)
        provider = FakeDriveProvider(_folder_fixture())
        for suffix, server in (("a", self.a), ("b", self.b)):
            self.registry.configure_folder_project(
                project_id=f"project-{suffix}", display_name=f"Project {suffix.upper()}",
                root_url=f"https://drive.google.com/drive/folders/root-{suffix}",
                prompts_id=f"prompts-{suffix}", reports_id=f"reports-{suffix}",
                endpoint=server.url, provider=provider, repository=f"owner/project-{suffix}",
                secret_ref=f"test:project-{suffix}", enabled=True)
        detector = DriveChangeDetector(self.registry_path, self.detector_path)
        detector.scan(FixtureProvider(_change_fixture(False)))
        result = detector.scan(FixtureProvider(_change_fixture(True)))
        self.assertEqual(len(result["newEvents"]), 2)
        self.events = {item["projectId"]: item for item in result["newEvents"]}
        self.keys = {"test:project-a": KEY_A, "test:project-b": KEY_B}

    def tearDown(self):
        self.a.close()
        self.b.close()
        self.temp.cleanup()

    def sender(self, **kwargs):
        return NotificationSender(self.registry_path, self.detector_path, self.ledger_path,
                                  secret_resolver=lambda ref: self.keys.get(ref), clock=self.clock,
                                  **kwargs)

    def event_receiver(self, event_id):
        event = next(item for item in self.events.values() if item["eventId"] == event_id)
        return self.a if event["projectId"] == "project-a" else self.b


class NotificationDeliveryTests(NotificationFixture):
    def test_arrival_events_are_accepted_and_acknowledged_by_existing_m04_transport(self):
        detector = DriveChangeDetector(self.registry_path, self.detector_path)
        first = detector.scan(FixtureProvider(_change_fixture(True, arrivals=True)))
        self.assertEqual(first["newEvents"], [])
        self.assertEqual(first["candidateCount"], 2)
        stable = detector.scan(FixtureProvider(_change_fixture(True, arrivals=True)))
        arrivals = stable["newEvents"]
        self.assertEqual({event["changeKind"] for event in arrivals}, {"ARRIVED"})
        self.events.update({event["eventId"]: event for event in arrivals})
        result = self.sender().dispatch()
        self.assertEqual(result["ackedThisRun"], 4)
        ledger = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        for event in arrivals:
            entry = ledger["entries"][event["eventId"]]
            self.assertEqual(entry["status"], "ACKED")
            self.assertEqual(entry["receipt"]["eventId"], event["eventId"])
            receiver = self.a if event["projectId"] == "project-a" else self.b
            self.assertEqual(receiver.receipts["receipts"][event["eventId"]]["eventType"], event["eventType"])

    def test_two_projects_receive_only_their_event_types_and_matching_ack(self):
        result = self.sender().dispatch()
        self.assertEqual(result["ackedThisRun"], 2)
        self.assertEqual(result["pending"], 0)
        self.assertEqual(self.a.processed_count, 1)
        self.assertEqual(self.b.processed_count, 1)
        self.assertEqual(self.a.receipts["receipts"][self.events["project-a"]["eventId"]]["eventType"], "PROMPT_CHANGED")
        self.assertEqual(self.b.receipts["receipts"][self.events["project-b"]["eventId"]]["eventType"], "REPORT_CHANGED")
        ledger = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        for event in self.events.values():
            receipt = ledger["entries"][event["eventId"]]["receipt"]
            self.assertEqual(receipt["projectId"], event["projectId"])
            self.assertEqual(receipt["eventId"], event["eventId"])

    def test_duplicate_dispatch_and_fresh_restart_remain_deduplicated(self):
        first = self.sender().dispatch()
        request_counts = (self.a.request_count, self.b.request_count)
        fresh = self.sender().dispatch()
        self.assertEqual(first["ackedThisRun"], 2)
        self.assertEqual(fresh["ackedThisRun"], 0)
        self.assertEqual(fresh["deduplicated"], 2)
        self.assertEqual((self.a.request_count, self.b.request_count), request_counts)
        self.assertEqual(self.sender().status(), {"result": "VALID", "pending": 0, "acked": 2,
                                                   "queued": 2, "total": 2})

    def test_ack_details_retire_at_ninety_days_and_minimal_marker_dedupes_after_restart(self):
        self.sender().dispatch()
        original = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        event_ids = set(original["entries"])
        request_counts = (self.a.request_count, self.b.request_count)
        acked_at = max(entry["updatedAt"] for entry in original["entries"].values())

        self.clock.value = acked_at + ACK_RETENTION_SECONDS - 1
        before_boundary = self.sender().dispatch()
        still_full = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        self.assertTrue(all(still_full["entries"][event_id]["status"] == "ACKED"
                            for event_id in event_ids))
        self.assertEqual(before_boundary["acked"], 2)

        self.clock.value = acked_at + ACK_RETENTION_SECONDS
        at_boundary = self.sender().dispatch()
        retired = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        for event_id in event_ids:
            marker = retired["entries"][event_id]
            self.assertEqual(marker["status"], "RETIRED_ACK")
            self.assertEqual(set(marker), {"eventId", "projectId", "destination", "status",
                                           "acknowledgedAt", "ackSignature", "retirementSignature"})
            self.assertNotIn("receipt", marker)
            self.assertNotIn("payload", marker)
        self.assertEqual(at_boundary["acked"], 2)
        self.assertEqual(at_boundary["pending"], 0)

        self.clock.value = acked_at + ACK_RETENTION_SECONDS + 1
        after_boundary = self.sender().dispatch()
        self.assertEqual(after_boundary["deduplicated"], 2)

        fresh = self.sender()
        self.assertEqual(fresh.status()["acked"], 2)
        repeated = fresh.dispatch()
        self.assertEqual(repeated["deduplicated"], 2)
        self.assertEqual((self.a.request_count, self.b.request_count), request_counts)

    def test_explicit_retention_maintenance_retires_without_dispatch_or_network(self):
        self.sender().dispatch()
        original = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        request_counts = (self.a.request_count, self.b.request_count)
        self.clock.value = max(entry["updatedAt"] for entry in original["entries"].values()) + ACK_RETENTION_SECONDS

        first = self.sender().maintain_retention()
        ledger = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        self.assertEqual(first, {"retired": 2})
        self.assertTrue(all(entry["status"] == "RETIRED_ACK" for entry in ledger["entries"].values()))
        self.assertEqual((self.a.request_count, self.b.request_count), request_counts)
        self.assertEqual(self.sender().maintain_retention(), {"retired": 0})
        self.assertEqual((self.a.request_count, self.b.request_count), request_counts)

    def test_explicit_maintenance_observes_inclusive_ninety_day_boundary(self):
        self.sender().dispatch()
        ledger = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        acked_at = max(entry["updatedAt"] for entry in ledger["entries"].values())

        self.clock.value = acked_at + ACK_RETENTION_SECONDS - 1
        self.assertEqual(self.sender().maintain_retention(), {"retired": 0})
        self.assertTrue(all(entry["status"] == "ACKED" for entry in
                            json.loads(self.ledger_path.read_text(encoding="utf-8"))["entries"].values()))
        self.clock.value = acked_at + ACK_RETENTION_SECONDS
        self.assertEqual(self.sender().maintain_retention(), {"retired": 2})
        self.clock.value += 1
        self.assertEqual(self.sender().maintain_retention(), {"retired": 0})

    def test_explicit_maintenance_recovery_after_replace_then_error_deduplicates(self):
        self.sender().dispatch()
        self.clock.advance(ACK_RETENTION_SECONDS)
        request_counts = (self.a.request_count, self.b.request_count)

        def replace_then_interrupt(path, data):
            _atomic_write(path, data)
            raise OSError("synthetic interruption after retention replacement")

        with self.assertRaises(NotificationError):
            self.sender(writer=replace_then_interrupt).maintain_retention()
        ledger = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        self.assertTrue(all(entry["status"] == "RETIRED_ACK" for entry in ledger["entries"].values()))
        self.assertEqual(self.sender().maintain_retention(), {"retired": 0})
        self.assertEqual(self.sender().dispatch()["deduplicated"], 2)
        self.assertEqual((self.a.request_count, self.b.request_count), request_counts)

    def test_explicit_maintenance_fails_closed_for_missing_or_changed_key(self):
        self.sender().dispatch()
        self.clock.advance(ACK_RETENTION_SECONDS)
        before = self.ledger_path.read_bytes()
        request_counts = (self.a.request_count, self.b.request_count)
        for resolver in (lambda _ref: None, lambda _ref: b"different-test-key-material-32!!"):
            sender = NotificationSender(self.registry_path, self.detector_path, self.ledger_path,
                secret_resolver=resolver, clock=self.clock)
            with self.assertRaises(NotificationError):
                sender.maintain_retention()
            self.assertEqual(self.ledger_path.read_bytes(), before)
            self.assertEqual((self.a.request_count, self.b.request_count), request_counts)

    def test_explicit_maintenance_write_failure_preserves_ack_and_pending(self):
        self.b.drop_after_accept = 1
        self.sender().dispatch()
        before = self.ledger_path.read_bytes()
        self.clock.advance(ACK_RETENTION_SECONDS + 1)
        request_counts = (self.a.request_count, self.b.request_count)

        def fail_writer(_path, _data):
            raise OSError("synthetic maintenance write failure")

        with self.assertRaises(NotificationError):
            self.sender(writer=fail_writer).maintain_retention()
        self.assertEqual(self.ledger_path.read_bytes(), before)
        self.assertEqual((self.a.request_count, self.b.request_count), request_counts)

    def test_explicit_maintenance_corrupt_ledger_fails_before_provider_or_receiver(self):
        self.ledger_path.write_text("{broken", encoding="utf-8")
        before = self.ledger_path.read_bytes()
        request_counts = (self.a.request_count, self.b.request_count)
        with self.assertRaises(NotificationError):
            self.sender().maintain_retention()
        self.assertEqual(self.ledger_path.read_bytes(), before)
        self.assertEqual((self.a.request_count, self.b.request_count), request_counts)

    def test_pending_entry_survives_retention_and_retries_same_identity_after_restart(self):
        event = self.events["project-b"]
        self.b.drop_after_accept = 1
        first = self.sender().dispatch()
        self.assertEqual(first["pending"], 1)
        before = json.loads(self.ledger_path.read_text(encoding="utf-8"))["entries"][event["eventId"]]
        self.assertEqual(before["status"], "PENDING")
        self.assertIsNone(before["receipt"])

        self.clock.advance(ACK_RETENTION_SECONDS + 10)
        self.sender().dispatch(project_ids=["project-a"])
        after_compaction = json.loads(self.ledger_path.read_text(encoding="utf-8"))["entries"][event["eventId"]]
        self.assertEqual(after_compaction, before)
        retired_a = json.loads(self.ledger_path.read_text(encoding="utf-8"))["entries"][
            self.events["project-a"]["eventId"]]
        self.assertEqual(retired_a["status"], "RETIRED_ACK")

        self.clock.advance(2)
        retry = self.sender().dispatch(project_ids=["project-b"])
        after_retry = json.loads(self.ledger_path.read_text(encoding="utf-8"))["entries"][event["eventId"]]
        self.assertEqual(retry["ackedThisRun"], 1)
        self.assertEqual(after_retry["status"], "ACKED")
        self.assertEqual(after_retry["eventId"], event["eventId"])
        self.assertEqual(after_retry["attemptCount"], before["attemptCount"] + 1)
        self.assertEqual(self.b.processed_count, 1)

    def test_legacy_schema_one_migrates_and_preserves_old_pending_retry(self):
        event_b = self.events["project-b"]
        self.b.drop_after_accept = 1
        self.sender().dispatch()
        legacy = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        pending_before = legacy["entries"][event_b["eventId"]]
        self.assertEqual(pending_before["status"], "PENDING")
        legacy["schemaVersion"] = 1
        self.ledger_path.write_text(json.dumps(legacy), encoding="utf-8")

        self.clock.advance(ACK_RETENTION_SECONDS + 10)
        migrated = self.sender().dispatch(project_ids=["project-a"])
        persisted = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        self.assertEqual(persisted["schemaVersion"], 2)
        self.assertEqual(persisted["entries"][event_b["eventId"]], pending_before)
        self.assertEqual(persisted["entries"][self.events["project-a"]["eventId"]]["status"], "RETIRED_ACK")
        self.assertEqual(migrated["pending"], 1)

        retry = self.sender().dispatch(project_ids=["project-b"])
        after_restart = json.loads(self.ledger_path.read_text(encoding="utf-8"))["entries"][event_b["eventId"]]
        self.assertEqual(retry["ackedThisRun"], 1)
        self.assertEqual(after_restart["eventId"], event_b["eventId"])
        self.assertEqual(after_restart["attemptCount"], pending_before["attemptCount"] + 1)
        self.assertEqual(self.b.processed_count, 1)

    def test_invalid_ack_time_fails_closed_before_delivery_or_retirement(self):
        self.sender().dispatch()
        before = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        event_id = next(iter(before["entries"]))
        before["entries"][event_id]["receipt"]["receivedAt"] = "not-a-timestamp"
        self.ledger_path.write_text(json.dumps(before), encoding="utf-8")
        ledger_bytes = self.ledger_path.read_bytes()
        request_counts = (self.a.request_count, self.b.request_count)
        with self.assertRaises(NotificationError):
            self.sender().dispatch()
        self.assertEqual(self.ledger_path.read_bytes(), ledger_bytes)
        self.assertEqual((self.a.request_count, self.b.request_count), request_counts)

    def test_negative_ack_time_fails_closed_without_state_change(self):
        self.sender().dispatch()
        ledger = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        event_id = next(iter(ledger["entries"]))
        ledger["entries"][event_id]["updatedAt"] = -1
        self.ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
        before = self.ledger_path.read_bytes()
        with self.assertRaises(NotificationError):
            self.sender().dispatch()
        self.assertEqual(self.ledger_path.read_bytes(), before)

    def test_backward_clock_does_not_retire_or_send(self):
        self.sender().dispatch()
        before = self.ledger_path.read_bytes()
        counts = (self.a.request_count, self.b.request_count)
        self.clock.value = 1
        with self.assertRaises(NotificationError):
            self.sender().dispatch()
        self.assertEqual(self.ledger_path.read_bytes(), before)
        self.assertEqual((self.a.request_count, self.b.request_count), counts)

    def test_retirement_write_failure_preserves_ack_and_pending_data(self):
        self.b.drop_after_accept = 1
        self.sender().dispatch()
        full_ledger = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        pending_id = self.events["project-b"]["eventId"]
        pending_before = full_ledger["entries"][pending_id]
        self.clock.advance(ACK_RETENTION_SECONDS + 1)

        def fail_writer(_path, _data):
            raise OSError("synthetic retirement write failure")

        with self.assertRaises(NotificationError):
            self.sender(writer=fail_writer).dispatch(project_ids=["project-a"])
        after_failure = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        self.assertEqual(after_failure["entries"][pending_id], pending_before)
        self.assertTrue(all(entry["status"] == "ACKED" for event_id, entry in after_failure["entries"].items()
                            if event_id != pending_id))

    def test_retirement_interruption_after_atomic_replace_recovers_as_deduped(self):
        self.sender().dispatch()
        self.clock.advance(ACK_RETENTION_SECONDS)

        def replace_then_interrupt(path, data):
            _atomic_write(path, data)
            raise OSError("synthetic interruption after atomic replace")

        with self.assertRaises(NotificationError):
            self.sender(writer=replace_then_interrupt).dispatch()
        ledger = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        self.assertTrue(all(entry["status"] == "RETIRED_ACK" for entry in ledger["entries"].values()))
        counts = (self.a.request_count, self.b.request_count)
        recovered = self.sender()
        self.assertEqual(recovered.status()["acked"], 2)
        self.assertEqual(recovered.dispatch()["deduplicated"], 2)
        self.assertEqual((self.a.request_count, self.b.request_count), counts)

    def test_competing_dispatch_fails_closed_while_ledger_lock_is_held(self):
        from relay_userhost import SingleInstanceLock

        lock = SingleInstanceLock(self.ledger_path.with_name(self.ledger_path.name + ".lock"))
        self.assertTrue(lock.acquire())
        try:
            before = self.ledger_path.read_bytes() if self.ledger_path.exists() else None
            with self.assertRaises(NotificationError):
                self.sender().dispatch()
            after = self.ledger_path.read_bytes() if self.ledger_path.exists() else None
            self.assertEqual(after, before)
            self.assertEqual(self.a.request_count + self.b.request_count, 0)
        finally:
            lock.release()

    def test_retired_marker_tampering_fails_closed_before_any_delivery(self):
        self.sender().dispatch()
        self.clock.advance(ACK_RETENTION_SECONDS)
        self.sender().dispatch()
        ledger = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        event_id = next(iter(ledger["entries"]))
        ledger["entries"][event_id]["retirementSignature"] = "0" * 64
        self.ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
        before = (self.a.request_count, self.b.request_count)
        with self.assertRaises(NotificationError):
            self.sender().dispatch()
        self.assertEqual((self.a.request_count, self.b.request_count), before)

    def test_retired_marker_preserves_project_and_destination_binding(self):
        self.sender().dispatch()
        self.clock.advance(ACK_RETENTION_SECONDS)
        self.sender().dispatch()
        ledger = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        event_id = self.events["project-a"]["eventId"]
        original = ledger["entries"][event_id]
        counts = (self.a.request_count, self.b.request_count)

        ledger["entries"][event_id]["projectId"] = "project-b"
        self.ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
        with self.assertRaises(NotificationError):
            self.sender().dispatch()
        self.assertEqual((self.a.request_count, self.b.request_count), counts)

        ledger["entries"][event_id] = original
        ledger["entries"][event_id]["destination"] = "http://127.0.0.1:9/notify"
        self.ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
        with self.assertRaises(NotificationError):
            self.sender().dispatch()
        self.assertEqual((self.a.request_count, self.b.request_count), counts)

    def test_timeout_after_accept_retries_same_event_after_restart_once(self):
        event = self.events["project-b"]
        self.b.drop_after_accept = 1
        first = self.sender().dispatch()
        self.assertEqual(first["pending"], 1)
        entry = json.loads(self.ledger_path.read_text(encoding="utf-8"))["entries"][event["eventId"]]
        self.assertEqual(entry["status"], "PENDING")
        self.assertEqual(entry["attemptCount"], 1)
        self.assertEqual(self.b.processed_count, 1)
        self.clock.advance(2)
        second = self.sender().dispatch()
        entry = json.loads(self.ledger_path.read_text(encoding="utf-8"))["entries"][event["eventId"]]
        self.assertEqual(entry["status"], "ACKED")
        self.assertEqual(entry["attemptCount"], 2)
        self.assertEqual(entry["receipt"]["eventId"], event["eventId"])
        self.assertEqual(second["acked"], 2)
        self.assertEqual(self.b.request_count, 2)
        self.assertEqual(self.b.processed_count, 1)

    def test_retry_is_deferred_and_exponential_with_a_hard_cap(self):
        event_id = sorted(item["eventId"] for item in self.events.values())[0]
        receiver = self.event_receiver(event_id)
        receiver.mode = "server_error"
        self.sender(retry_base_seconds=3, retry_max_seconds=5).dispatch(limit=1)
        entry = json.loads(self.ledger_path.read_text(encoding="utf-8"))["entries"][event_id]
        self.assertEqual(entry["nextAttemptAt"], self.clock.value + 3)
        before = receiver.request_count
        deferred = self.sender(retry_base_seconds=3, retry_max_seconds=5).dispatch(limit=1)
        self.assertEqual(receiver.request_count, before)
        self.assertEqual(deferred["deferred"], 1)
        self.clock.advance(3)
        receiver.mode = "server_error"
        self.sender(retry_base_seconds=3, retry_max_seconds=5).dispatch(limit=1)
        entry = json.loads(self.ledger_path.read_text(encoding="utf-8"))["entries"][event_id]
        self.assertEqual(entry["nextAttemptAt"], self.clock.value + 5)

    def test_wrong_or_missing_ack_and_receiver_errors_remain_pending(self):
        modes = ("wrong_event", "wrong_project", "missing_ack", "wrong_signature", "server_error", "redirect")
        for index, mode in enumerate(modes):
            if index:
                self.tearDown()
                self.setUp()
            with self.subTest(mode=mode):
                event_id = sorted(item["eventId"] for item in self.events.values())[0]
                receiver = self.event_receiver(event_id)
                receiver.mode = mode
                sender = self.sender()
                sender.dispatch(limit=1)
                entry = json.loads(self.ledger_path.read_text(encoding="utf-8"))["entries"].get(event_id)
                self.assertIsNotNone(entry)
                self.assertEqual(entry["status"], "PENDING")
                self.assertIsNone(entry["receipt"])
                self.clock.advance(600)
                receiver.mode = "normal"
                sender.dispatch(limit=1)
                self.assertEqual(json.loads(self.ledger_path.read_text(encoding="utf-8"))["entries"][event_id]["status"], "ACKED")

    def test_unauthorized_receiver_and_wrong_key_remain_pending(self):
        event_id = sorted(item["eventId"] for item in self.events.values())[0]
        receiver = self.event_receiver(event_id)
        receiver.mode = "unauthorized"
        self.sender().dispatch(limit=1)
        entry = json.loads(self.ledger_path.read_text(encoding="utf-8"))["entries"][event_id]
        self.assertEqual(entry["status"], "PENDING")
        self.clock.advance(600)
        project = next(item for item in self.events.values() if item["eventId"] == event_id)["projectId"]
        ref = "test:" + project
        self.keys[ref] = b"incorrect-test-key-material-32-bytes"
        self.sender().dispatch(limit=1)
        self.assertEqual(json.loads(self.ledger_path.read_text(encoding="utf-8"))["entries"][event_id]["status"], "PENDING")

    def test_disabled_project_is_not_queued_or_delivered(self):
        document = self.registry.load()
        document["folderProjects"][0]["enabled"] = False
        self.registry._write_document(document)
        result = self.sender().dispatch()
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["queued"], 1)
        self.assertEqual(result["pending"], 0)
        self.assertEqual(self.a.processed_count, 0)
        self.assertEqual(self.b.processed_count, 1)

    def test_project_destination_mismatch_fails_closed_without_delivery(self):
        # First persist pending work with an unavailable endpoint by keeping a future retry deadline.
        event_id = sorted(item["eventId"] for item in self.events.values())[0]
        receiver = self.event_receiver(event_id)
        receiver.mode = "server_error"
        self.sender().dispatch(limit=1)
        before = (self.a.request_count, self.b.request_count)
        ledger = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        ledger["entries"][event_id]["destination"] = "http://127.0.0.1:9/notify"
        self.ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
        with self.assertRaises(NotificationError):
            self.sender().dispatch()
        self.assertEqual((self.a.request_count, self.b.request_count), before)

    def test_changed_configured_destination_fails_closed_and_keeps_pending(self):
        event_id = sorted(item["eventId"] for item in self.events.values())[0]
        self.event_receiver(event_id).mode = "server_error"
        self.sender().dispatch(limit=1)
        before = (self.a.request_count, self.b.request_count)
        document = self.registry.load()
        project_id = next(item for item in self.events.values() if item["eventId"] == event_id)["projectId"]
        project = next(p for p in document["folderProjects"] if p["projectId"] == project_id)
        project["orchestratorEndpoint"] = "http://127.0.0.1:9/notify"
        self.registry._write_document(document)
        with self.assertRaises(NotificationError):
            self.sender().dispatch()
        entry = json.loads(self.ledger_path.read_text(encoding="utf-8"))["entries"][event_id]
        self.assertEqual(entry["status"], "PENDING")
        self.assertEqual((self.a.request_count, self.b.request_count), before)

    def test_invalid_source_or_corrupt_ledger_fails_closed_before_delivery(self):
        source = json.loads(self.detector_path.read_text(encoding="utf-8"))
        source["events"][0]["projectId"] = "other-project"
        self.detector_path.write_text(json.dumps(source), encoding="utf-8")
        with self.assertRaises(NotificationError):
            self.sender().dispatch()
        self.assertEqual(self.a.request_count + self.b.request_count, 0)
        self.detector_path.write_text("{}", encoding="utf-8")
        self.ledger_path.write_text("{broken", encoding="utf-8")
        with self.assertRaises(NotificationError):
            self.sender().dispatch()
        self.assertEqual(self.a.request_count + self.b.request_count, 0)

    def test_semantic_ledger_tampering_fails_closed(self):
        self.sender().dispatch(limit=1)
        ledger = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        event_id = next(iter(ledger["entries"]))
        ledger["entries"][event_id]["payload"]["projectId"] = "project-b" if ledger["entries"][event_id]["projectId"] == "project-a" else "project-a"
        self.ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
        before = (self.a.request_count, self.b.request_count)
        with self.assertRaises(NotificationError):
            self.sender().dispatch()
        self.assertEqual((self.a.request_count, self.b.request_count), before)

    def test_forged_acknowledged_ledger_entry_fails_closed(self):
        self.sender().dispatch(limit=1)
        ledger = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        event_id = next(iter(ledger["entries"]))
        entry = ledger["entries"][event_id]
        entry["status"] = "ACKED"
        entry["receipt"] = {"projectId": entry["projectId"], "eventId": event_id,
                             "destination": entry["destination"], "receivedAt": "2026-10-21T00:00:00Z",
                             "signature": "0" * 64}
        entry["nextAttemptAt"] = None
        self.ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
        before = (self.a.request_count, self.b.request_count)
        with self.assertRaises(NotificationError):
            self.sender().dispatch()
        self.assertEqual((self.a.request_count, self.b.request_count), before)

    def test_initial_atomic_ledger_failure_causes_zero_delivery(self):
        def fail_writer(_path, _data):
            raise OSError("synthetic disk full")
        with self.assertRaises(NotificationError):
            self.sender(writer=fail_writer).dispatch()
        self.assertFalse(self.ledger_path.exists())
        self.assertEqual(self.a.request_count + self.b.request_count, 0)
        # M03 remains the durable source, so a later healthy invocation can enqueue it.
        self.assertEqual(self.sender().dispatch()["acked"], 2)

    def test_ack_write_failure_keeps_durable_pending_and_retry_dedupes_receiver(self):
        event_id = sorted(item["eventId"] for item in self.events.values())[0]
        receiver = self.event_receiver(event_id)
        calls = {"count": 0}
        def fail_after_attempt(path, data):
            calls["count"] += 1
            if calls["count"] == 3:
                raise OSError("synthetic failure persisting ACK")
            from arm_notification import _atomic_write
            _atomic_write(path, data)
        # Writes: new intent, attempt record, ACK record (which fails).
        with self.assertRaises(NotificationError):
            self.sender(writer=fail_after_attempt).dispatch(limit=1)
        entry = json.loads(self.ledger_path.read_text(encoding="utf-8"))["entries"][event_id]
        self.assertEqual(entry["status"], "PENDING")
        self.assertEqual(receiver.processed_count, 1)
        self.clock.advance(10)
        self.sender().dispatch(limit=1)
        self.assertEqual(json.loads(self.ledger_path.read_text(encoding="utf-8"))["entries"][event_id]["status"], "ACKED")
        self.assertEqual(receiver.processed_count, 1)

    def test_payload_and_logs_exclude_content_secrets_and_local_paths(self):
        result = self.sender().dispatch()
        self.assertEqual(result["ackedThisRun"], 2)
        for event in self.events.values():
            receiver = self.a if event["projectId"] == "project-a" else self.b
            receipt = receiver.receipts["receipts"][event["eventId"]]
            self.assertNotIn("body", receipt)
            self.assertNotIn("content", receipt)
            self.assertNotIn("token", receipt)
        raw = self.ledger_path.read_text(encoding="utf-8")
        self.assertNotIn(KEY_A.decode(), raw)
        self.assertNotIn(KEY_B.decode(), raw)
        self.assertNotIn(str(self.root), raw)
        self.assertNotIn("artifact body", raw)

    def test_state_path_aliases_are_rejected(self):
        with self.assertRaises(NotificationError):
            NotificationSender(self.registry_path, self.detector_path, self.detector_path,
                               secret_resolver=lambda ref: self.keys.get(ref), clock=self.clock)


if __name__ == "__main__":
    unittest.main()
