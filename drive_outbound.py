"""One-project, exact-byte Google Drive raw upload transport.

This module never obtains credentials. Callers must inject an already-authorized
Drive client. The checked-in OAuth flow remains read-only, so live writes are not
available through the current CLI/authentication path.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

import drive_adapter
import relay

STATE_VERSION = 1
MAX_FILE_NAME = 255
UPLOAD_STATES = {"PREPARED", "PENDING", "ACKNOWLEDGED", "AMBIGUOUS", "BLOCKED", "RETRY_EXHAUSTED"}
MAX_ATTEMPTS = 5
_LOCKS_GUARD = threading.Lock()
_THREAD_LOCKS: dict[str, threading.Lock] = {}


class OutboundError(relay.RelayError):
    """Sanitized outbound configuration, identity, or state failure."""


class DriveNotFound(OutboundError):
    pass


class DriveOutboundProvider:
    """Small Google Drive v3 adapter, given a token without acquiring one."""

    def __init__(self, token: str, api_base_url: str | None = None):
        self.client = drive_adapter.DriveClient(token, api_base_url)

    def verify_destination(self, config: dict) -> dict:
        drive_adapter._identity(self.client, config)
        return {"folderId": config["folderId"], "projectId": config["projectId"],
                "repository": config["repository"]}

    def generate_file_id(self) -> str:
        result = drive_adapter._safe_json(self.client.request(
            "files/generateIds", {"count": "1", "space": "drive", "type": "files"}, 65536))
        ids = result.get("ids")
        if not isinstance(ids, list) or len(ids) != 1 or not isinstance(ids[0], str) or not re.fullmatch(r"[A-Za-z0-9_-]+", ids[0]):
            raise OutboundError("Drive returned invalid upload identity")
        return ids[0]

    def get_file(self, file_id: str) -> dict:
        try:
            raw = self.client.request("files/" + file_id, {
                "fields": "id,name,mimeType,parents,trashed,size,md5Checksum,version,appProperties",
                "supportsAllDrives": "true",
            }, 65536)
        except drive_adapter.DriveHttpError as exc:
            if exc.status_code == 404:
                raise DriveNotFound("Drive file is not present") from None
            raise
        return drive_adapter._safe_json(raw)

    def create_raw(self, file_id: str, folder_id: str, name: str, data: bytes,
                   properties: dict[str, str]) -> dict:
        boundary = "relay-" + hashlib.sha256(file_id.encode("ascii")).hexdigest()[:32]
        metadata = {"id": file_id, "name": name, "mimeType": "application/octet-stream",
                    "parents": [folder_id], "appProperties": properties}
        body = (b"--" + boundary.encode("ascii") + b"\r\n"
                b"Content-Type: application/json; charset=UTF-8\r\n\r\n"
                + json.dumps(metadata, sort_keys=True, separators=(",", ":")).encode("utf-8")
                + b"\r\n--" + boundary.encode("ascii") + b"\r\n"
                b"Content-Type: application/octet-stream\r\n\r\n"
                + data + b"\r\n--" + boundary.encode("ascii") + b"--\r\n")
        raw = self.client.request("upload/drive/v3/files", {
            "uploadType": "multipart",
            "fields": "id,name,mimeType,parents,trashed,size,md5Checksum,version,appProperties",
            "supportsAllDrives": "true",
        }, 65536, method="POST", data=body,
            content_type="multipart/related; boundary=" + boundary)
        return drive_adapter._safe_json(raw)


def _atomic_write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    fd, name = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    except Exception:
        try:
            os.unlink(name)
        except OSError:
            pass
        raise


@contextmanager
def _state_lock(path: Path):
    """Serialize updates to one project upload ledger across local processes."""
    lock_path = path.with_name(path.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    key = os.path.normcase(str(lock_path))
    with _LOCKS_GUARD:
        local_lock = _THREAD_LOCKS.setdefault(key, threading.Lock())
    local_lock.acquire()
    try:
        with lock_path.open("a+b") as stream:
            if os.name == "nt":
                import msvcrt
                if os.fstat(stream.fileno()).st_size == 0:
                    stream.write(b"0")
                    stream.flush()
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    yield
                finally:
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
    finally:
        local_lock.release()


def _load_state(path: Path, config: dict) -> dict:
    binding = {"schemaVersion": STATE_VERSION, "projectId": config["projectId"],
               "repository": config["repository"], "folderId": config["folderId"]}
    if not path.exists():
        return {**binding, "uploads": {}}
    try:
        state = drive_adapter._safe_json(path.read_bytes())
    except (OSError, drive_adapter.DriveError) as exc:
        raise OutboundError("cannot read outbound state") from exc
    if (set(state) != set(binding) | {"uploads"}
            or any(state.get(key) != value for key, value in binding.items())
            or not isinstance(state.get("uploads"), dict)):
        raise OutboundError("outbound state identity or structure mismatch")
    for upload_id, record in state["uploads"].items():
        _validate_record(upload_id, record, config)
    return state


def _validate_record(upload_id: str, record: dict, config: dict) -> None:
    keys = {"uploadId", "projectId", "repository", "folderId", "sourcePath", "sourceVersion",
            "sha256", "md5", "byteLength", "name", "remoteFileId", "remoteVersion", "status", "attempts"}
    if not isinstance(record, dict) or set(record) != keys or record.get("uploadId") != upload_id:
        raise OutboundError("invalid outbound state record")
    if any(record.get(key) != config[key] for key in ("projectId", "repository", "folderId")):
        raise OutboundError("outbound record belongs to another project or destination")
    if (not isinstance(upload_id, str) or not re.fullmatch(r"[0-9a-f]{64}", upload_id)
            or not isinstance(record.get("sourcePath"), str) or not record["sourcePath"]
            or record["sourcePath"].startswith("/") or "\\" in record["sourcePath"]
            or any(part in {"", ".", ".."} for part in record["sourcePath"].split("/"))
            or not isinstance(record.get("sourceVersion"), str) or not record["sourceVersion"]
            or not re.fullmatch(r"[0-9]+:[0-9]+:[0-9]+", record["sourceVersion"])
            or not re.fullmatch(r"[0-9a-f]{64}", str(record.get("sha256", "")))
            or not re.fullmatch(r"[0-9a-f]{32}", str(record.get("md5", "")))
            or type(record.get("byteLength")) is not int or record["byteLength"] < 0
            or not isinstance(record.get("name"), str) or not record["name"]
            or (record.get("remoteFileId") is not None and not re.fullmatch(r"[A-Za-z0-9_-]+", str(record["remoteFileId"])))
            or record.get("status") not in UPLOAD_STATES or type(record.get("attempts")) is not int
            or record["attempts"] < 0):
        raise OutboundError("invalid outbound state fields")
    identity = [record["projectId"], record["repository"], record["folderId"],
                record["sourcePath"], record["sourceVersion"], record["sha256"], record["byteLength"]]
    expected_id = hashlib.sha256(json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    if upload_id != expected_id or record["name"] != Path(record["sourcePath"]).name[:MAX_FILE_NAME]:
        raise OutboundError("outbound record identity is inconsistent")
    if record["status"] in {"PENDING", "ACKNOWLEDGED", "AMBIGUOUS"} and not record["remoteFileId"]:
        raise OutboundError("outbound state is missing its stable provider identity")
    if record["remoteVersion"] is not None and (not isinstance(record["remoteVersion"], str)
                                                or not re.fullmatch(r"[0-9]+", record["remoteVersion"])):
        raise OutboundError("outbound state has invalid provider version")
    if record["status"] == "ACKNOWLEDGED" and record["remoteVersion"] is None:
        raise OutboundError("acknowledged upload is missing its provider version")


def _source_snapshot(config: dict, artifact_path: Path) -> tuple[Path, str, bytes, str]:
    root = config["_workspace"].resolve()
    raw_path = Path(artifact_path)
    if raw_path.is_absolute():
        path = raw_path.resolve()
    else:
        path = (root / raw_path).resolve()
    try:
        relative = path.relative_to(root).as_posix()
    except ValueError as exc:
        raise OutboundError("outbound artifact is outside the configured project workspace") from exc
    if relative in {"", "."} or not path.is_file():
        raise OutboundError("outbound artifact is not a regular file")
    before = path.stat()
    if before.st_size > relay.MAX_BYTES:
        raise OutboundError("outbound artifact exceeds the 1 MiB limit")
    with path.open("rb") as stream:
        data = stream.read(relay.MAX_BYTES + 1)
    after = path.stat()
    if len(data) > relay.MAX_BYTES or (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino) or len(data) != after.st_size:
        raise OutboundError("outbound artifact changed while being read")
    source_version = f"{after.st_size}:{after.st_mtime_ns}:{after.st_ino}"
    return path, relative, data, source_version


def _identity(config: dict, relative: str, source_version: str, data: bytes) -> tuple[str, dict]:
    sha256 = hashlib.sha256(data).hexdigest()
    md5 = hashlib.md5(data, usedforsecurity=False).hexdigest()
    material = [config["projectId"], config["repository"], config["folderId"], relative,
                source_version, sha256, len(data)]
    upload_id = hashlib.sha256(json.dumps(material, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    record = {"uploadId": upload_id, "projectId": config["projectId"], "repository": config["repository"],
              "folderId": config["folderId"], "sourcePath": relative, "sourceVersion": source_version,
              "sha256": sha256, "md5": md5, "byteLength": len(data),
              "name": Path(relative).name[:MAX_FILE_NAME], "remoteFileId": None, "remoteVersion": None,
              "status": "PREPARED", "attempts": 0}
    return upload_id, record


def _properties(record: dict) -> dict[str, str]:
    project_key = hashlib.sha256(record["projectId"].encode("utf-8")).hexdigest()
    repository_key = hashlib.sha256(record["repository"].encode("utf-8")).hexdigest()
    version_key = hashlib.sha256(record["sourceVersion"].encode("utf-8")).hexdigest()
    return {"relayUploadId": record["uploadId"], "relayProjectKey": project_key,
            "relayRepositoryKey": repository_key, "relaySha256": record["sha256"],
            "relayByteLength": str(record["byteLength"]), "relaySourceVersionKey": version_key}


def _verified_remote(remote: dict, record: dict) -> bool:
    return (isinstance(remote, dict) and remote.get("id") == record["remoteFileId"]
            and remote.get("mimeType") == "application/octet-stream"
            and remote.get("trashed") is False
            and remote.get("parents") == [record["folderId"]]
            and remote.get("size") == str(record["byteLength"])
            and isinstance(remote.get("version"), str)
            and re.fullmatch(r"[0-9]+", remote["version"]) is not None
            and (record["remoteVersion"] is None or remote["version"] == record["remoteVersion"])
            and remote.get("md5Checksum") == record["md5"]
            and remote.get("appProperties") == _properties(record))


def _result(record: dict, result: str) -> dict:
    return {"uploadId": record["uploadId"], "result": result,
            "remoteFileId": record["remoteFileId"], "sha256": record["sha256"],
            "byteLength": record["byteLength"]}


def publish(config_path: Path, state_path: Path, artifact_path: Path,
            provider, *, expected_project_id: str | None = None,
            expected_repository: str | None = None,
            expected_folder_id: str | None = None) -> dict:
    """Publish one bounded raw artifact; `provider` is injectable for offline tests."""
    config = drive_adapter._load_drive_config(Path(config_path))
    expected = (("projectId", expected_project_id), ("repository", expected_repository),
                ("folderId", expected_folder_id))
    for key, value in expected:
        if value is not None and value != config[key]:
            raise OutboundError("configured project or destination identity mismatch")
    identity_path = config["_workspace"] / ".relay-project.json"
    try:
        identity = drive_adapter._safe_json(identity_path.read_bytes())
    except (OSError, drive_adapter.DriveError) as exc:
        raise OutboundError("local project identity is unavailable") from exc
    if identity != {"schemaVersion": 1, "projectId": config["projectId"], "repository": config["repository"]}:
        raise OutboundError("local project/repository identity mismatch")
    _path, relative, data, source_version = _source_snapshot(config, Path(artifact_path))
    upload_id, new_record = _identity(config, relative, source_version, data)
    state_file = Path(state_path).resolve()
    if state_file in {Path(config_path).resolve(), _path, identity_path.resolve()}:
        raise OutboundError("outbound state path aliases project configuration or artifact")

    with _state_lock(state_file):
        state = _load_state(state_file, config)
        record = state["uploads"].get(upload_id)
        if record is None:
            record = new_record
            state["uploads"][upload_id] = record
            _atomic_write(state_file, state)
        if record["status"] == "ACKNOWLEDGED":
            return _result(record, "deduplicated")
        if record["status"] in {"AMBIGUOUS", "BLOCKED", "RETRY_EXHAUSTED"}:
            return _result(record, record["status"].lower())

        if record["attempts"] >= MAX_ATTEMPTS:
            record["status"] = "RETRY_EXHAUSTED"
            _atomic_write(state_file, state)
            return _result(record, "retry_exhausted")
        record["attempts"] += 1
        _atomic_write(state_file, state)

        try:
            destination = provider.verify_destination(config)
        except Exception:
            return _result(record, "pending")
        if destination != {"folderId": config["folderId"], "projectId": config["projectId"],
                          "repository": config["repository"]}:
            record["status"] = "BLOCKED"
            _atomic_write(state_file, state)
            return _result(record, "blocked")

        if record["remoteFileId"] is None:
            try:
                remote_id = provider.generate_file_id()
            except Exception:
                return _result(record, "pending")
            if not isinstance(remote_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", remote_id):
                record["status"] = "AMBIGUOUS"
                _atomic_write(state_file, state)
                return _result(record, "ambiguous")
            record["remoteFileId"] = remote_id
            record["status"] = "PENDING"
            _atomic_write(state_file, state)

        try:
            remote = provider.get_file(record["remoteFileId"])
        except DriveNotFound:
            try:
                remote = provider.create_raw(record["remoteFileId"], config["folderId"],
                                             record["name"], data, _properties(record))
            except Exception:
                # The stable pre-generated Drive ID makes a later GET/retry safe.
                return _result(record, "pending")
        except Exception:
            return _result(record, "pending")

        if not _verified_remote(remote, record):
            record["status"] = "AMBIGUOUS"
            _atomic_write(state_file, state)
            return _result(record, "ambiguous")
        record["remoteVersion"] = remote["version"]
        record["status"] = "ACKNOWLEDGED"
        _atomic_write(state_file, state)
        return _result(record, "published")
