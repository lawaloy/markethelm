"""Checksummed evidence snapshots on local disk or S3-compatible object storage.

Layout under the configured prefix::

    <prefix>/snapshots/<snapshot_id>/<file>             evidence files
    <prefix>/snapshots/<snapshot_id>/evidence-manifest.json
    <prefix>/LATEST                                     {"snapshot_id", "manifest_sha256"}

Files are written before their manifest, and the manifest before ``LATEST``, so a
reader never sees a snapshot whose files are missing. Snapshots are immutable.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from markethelm.core.logger import get_logger

try:  # Optional: pip install "markethelm[s3]"
    import boto3
except ImportError:  # pragma: no cover - depends on the installed extras
    boto3 = None

logger = get_logger(__name__)

MANIFEST_NAME = "evidence-manifest.json"
MANIFEST_SCHEMA_VERSION = 1
# The cumulative archive the scheduled workflow restores and preserves.
EVIDENCE_FILES = (
    "market_bars.sqlite",
    "projection-assessment.json",
    "projection-validation.json",
    "forward-forecast-report.json",
)
REQUIRED_FILES = ("market_bars.sqlite",)
DEFAULT_PREFIX = "projection-evidence"
_SNAPSHOT_ID = re.compile(r"^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}$")
_CHUNK = 1024 * 1024


class EvidenceIntegrityError(RuntimeError):
    """Raised when evidence files do not match their manifest."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical(manifest: Dict[str, Any]) -> bytes:
    return json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")


def manifest_digest(manifest: Dict[str, Any]) -> str:
    return hashlib.sha256(_canonical(manifest)).hexdigest()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def build_manifest(
    data_dir: Path,
    *,
    source: str,
    parent: Optional[Dict[str, Any]] = None,
    files: Iterable[str] = EVIDENCE_FILES,
    created_at: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Hash the evidence files present in *data_dir* into a new manifest."""
    data_dir = Path(data_dir)
    entries = []
    for name in files:
        path = data_dir / name
        if path.is_file():
            entries.append({"name": name, "sha256": sha256_file(path), "size": path.stat().st_size})
    present = {entry["name"] for entry in entries}
    missing = [name for name in REQUIRED_FILES if name not in present]
    if missing:
        raise EvidenceIntegrityError(f"Missing required evidence files: {', '.join(missing)}")
    when = (created_at or _utc_now()).astimezone(timezone.utc)
    content = hashlib.sha256(
        "".join(f"{entry['name']}:{entry['sha256']};" for entry in entries).encode()
    ).hexdigest()
    manifest: Dict[str, Any] = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "snapshot_id": f"{when.strftime('%Y%m%dT%H%M%SZ')}-{content[:12]}",
        "created_at": when.isoformat(),
        "source": source,
        "parent": None,
        "files": entries,
    }
    if parent:
        manifest["parent"] = {
            "snapshot_id": parent["snapshot_id"],
            "manifest_sha256": manifest_digest(parent),
        }
    return manifest


def write_manifest(data_dir: Path, manifest: Dict[str, Any]) -> Path:
    path = Path(data_dir) / MANIFEST_NAME
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def load_manifest(data_dir: Path) -> Optional[Dict[str, Any]]:
    path = Path(data_dir) / MANIFEST_NAME
    if not path.is_file():
        return None
    return _parse_manifest(path.read_bytes())


def _parse_manifest(raw: bytes) -> Dict[str, Any]:
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise EvidenceIntegrityError("Evidence manifest is not valid JSON.") from exc
    if not isinstance(manifest, dict) or manifest.get("schema_version") != 1:
        raise EvidenceIntegrityError("Unsupported evidence manifest schema.")
    snapshot_id = manifest.get("snapshot_id")
    if not isinstance(snapshot_id, str) or not _SNAPSHOT_ID.match(snapshot_id):
        raise EvidenceIntegrityError("Evidence manifest has an invalid snapshot id.")
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        raise EvidenceIntegrityError("Evidence manifest lists no files.")
    for entry in files:
        name = entry.get("name") if isinstance(entry, dict) else None
        # Only known file names: a manifest must never steer writes outside data_dir.
        if name not in EVIDENCE_FILES or not isinstance(entry.get("sha256"), str):
            raise EvidenceIntegrityError(f"Evidence manifest has an invalid file entry: {name!r}")
    return manifest


def verify_directory(data_dir: Path, *, require_manifest: bool = False) -> Optional[Dict[str, Any]]:
    """Check every file in the manifest; return the manifest, or None when absent.

    Archives written before manifests existed have none; callers decide whether
    that is acceptable via *require_manifest*.
    """
    manifest = load_manifest(data_dir)
    if manifest is None:
        if require_manifest:
            raise EvidenceIntegrityError(f"No {MANIFEST_NAME} in {data_dir}.")
        return None
    for entry in manifest["files"]:
        path = Path(data_dir) / entry["name"]
        if not path.is_file():
            raise EvidenceIntegrityError(f"Evidence file missing: {entry['name']}")
        actual = sha256_file(path)
        if actual != entry["sha256"]:
            raise EvidenceIntegrityError(
                f"Checksum mismatch for {entry['name']}: expected {entry['sha256']}, got {actual}"
            )
    return manifest


class Backend(ABC):
    """Minimal object-store operations the archive needs."""

    name = "backend"

    @abstractmethod
    def put_file(self, key: str, path: Path, sha256: str) -> None: ...

    @abstractmethod
    def put_bytes(self, key: str, data: bytes) -> None: ...

    @abstractmethod
    def get_bytes(self, key: str) -> Optional[bytes]: ...

    @abstractmethod
    def download(self, key: str, path: Path) -> None: ...

    @abstractmethod
    def exists(self, key: str) -> bool: ...

    @abstractmethod
    def list_keys(self, prefix: str) -> List[str]: ...


class LocalBackend(Backend):
    """Filesystem backend, e.g. a mounted volume or for tests."""

    name = "local"

    def __init__(self, root: Path):
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root.resolve() not in path.parents:
            raise ValueError(f"Key escapes the archive root: {key}")
        return path

    def _atomic_write(self, path: Path, writer) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as handle:
                writer(handle)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def put_file(self, key: str, path: Path, sha256: str) -> None:
        with open(path, "rb") as source:
            self._atomic_write(self._path(key), lambda handle: shutil.copyfileobj(source, handle))

    def put_bytes(self, key: str, data: bytes) -> None:
        self._atomic_write(self._path(key), lambda handle: handle.write(data))

    def get_bytes(self, key: str) -> Optional[bytes]:
        path = self._path(key)
        return path.read_bytes() if path.is_file() else None

    def download(self, key: str, path: Path) -> None:
        shutil.copyfile(self._path(key), path)

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def list_keys(self, prefix: str) -> List[str]:
        base = self.root / prefix
        if not base.is_dir():
            return []
        return sorted(
            str(path.relative_to(self.root)).replace(os.sep, "/")
            for path in base.rglob("*")
            if path.is_file() and not path.name.startswith(".")
        )


class S3Backend(Backend):
    """S3-compatible object storage (AWS S3, Cloudflare R2, Backblaze B2, MinIO, ...).

    Credentials come from the standard AWS environment/config chain
    (``AWS_ACCESS_KEY_ID``/``AWS_SECRET_ACCESS_KEY``); nothing is stored here.
    """

    name = "s3"

    def __init__(
        self,
        bucket: str,
        *,
        endpoint_url: Optional[str] = None,
        region: Optional[str] = None,
        client: Any = None,
    ):
        self.bucket = bucket
        if client is None:
            if boto3 is None:
                raise RuntimeError("S3 evidence storage needs boto3: pip install 'markethelm[s3]'")
            client = boto3.client("s3", endpoint_url=endpoint_url or None, region_name=region)
        self.client = client

    def _missing(self, exc: Exception) -> bool:
        response = getattr(exc, "response", None) or {}
        code = str((response.get("Error") or {}).get("Code", ""))
        return code in {"404", "NoSuchKey", "NotFound"}

    def put_file(self, key: str, path: Path, sha256: str) -> None:
        with open(path, "rb") as body:
            self.client.put_object(
                Bucket=self.bucket, Key=key, Body=body, Metadata={"sha256": sha256}
            )

    def put_bytes(self, key: str, data: bytes) -> None:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data)

    def get_bytes(self, key: str) -> Optional[bytes]:
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=key)
        except Exception as exc:
            if self._missing(exc):
                return None
            raise
        return response["Body"].read()

    def download(self, key: str, path: Path) -> None:
        response = self.client.get_object(Bucket=self.bucket, Key=key)
        with open(path, "wb") as handle:
            for chunk in iter(lambda: response["Body"].read(_CHUNK), b""):
                handle.write(chunk)

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
        except Exception as exc:
            if self._missing(exc):
                return False
            raise
        return True

    def list_keys(self, prefix: str) -> List[str]:
        keys: List[str] = []
        token = None
        while True:
            kwargs = {"Bucket": self.bucket, "Prefix": prefix}
            if token:
                kwargs["ContinuationToken"] = token
            response = self.client.list_objects_v2(**kwargs)
            keys.extend(item["Key"] for item in response.get("Contents", []))
            if not response.get("IsTruncated"):
                return sorted(keys)
            token = response.get("NextContinuationToken")


@dataclass
class EvidenceArchive:
    backend: Backend
    prefix: str = DEFAULT_PREFIX

    def _key(self, *parts: str) -> str:
        return (
            "/".join([self.prefix.strip("/"), *parts])
            if self.prefix.strip("/")
            else "/".join(parts)
        )

    def latest(self) -> Optional[Dict[str, Any]]:
        raw = self.backend.get_bytes(self._key("LATEST"))
        if raw is None:
            return None
        pointer = json.loads(raw.decode("utf-8"))
        manifest = self.manifest(pointer["snapshot_id"])
        if manifest_digest(manifest) != pointer.get("manifest_sha256"):
            raise EvidenceIntegrityError("LATEST does not match the snapshot manifest.")
        return manifest

    def manifest(self, snapshot_id: str) -> Dict[str, Any]:
        if not _SNAPSHOT_ID.match(snapshot_id):
            raise EvidenceIntegrityError(f"Invalid snapshot id: {snapshot_id!r}")
        raw = self.backend.get_bytes(self._key("snapshots", snapshot_id, MANIFEST_NAME))
        if raw is None:
            raise EvidenceIntegrityError(f"Snapshot {snapshot_id} has no manifest.")
        manifest = _parse_manifest(raw)
        if manifest["snapshot_id"] != snapshot_id:
            raise EvidenceIntegrityError("Snapshot manifest id does not match its location.")
        return manifest

    def list_snapshots(self) -> List[str]:
        suffix = f"/{MANIFEST_NAME}"
        prefix = self._key("snapshots") + "/"
        return sorted(
            key.removeprefix(prefix).removesuffix(suffix)
            for key in self.backend.list_keys(prefix)
            if key.endswith(suffix)
        )

    def publish(self, data_dir: Path) -> Dict[str, Any]:
        """Upload the verified snapshot in *data_dir* and move LATEST to it."""
        manifest = verify_directory(data_dir, require_manifest=True)
        assert manifest is not None
        snapshot_id = manifest["snapshot_id"]
        manifest_key = self._key("snapshots", snapshot_id, MANIFEST_NAME)
        if self.backend.exists(manifest_key):
            raise EvidenceIntegrityError(
                f"Snapshot {snapshot_id} already exists; refusing to overwrite."
            )
        current = self.latest()
        parent = manifest.get("parent")
        if current is None and parent:
            # The parent would be missing from the store and verify_chain would fail.
            raise EvidenceIntegrityError(
                f"The archive is empty but snapshot {snapshot_id} has parent "
                f"{parent.get('snapshot_id')!r}; import that history first or write a root "
                "manifest (evidence_archive.py manifest --root)."
            )
        if current and (not parent or parent.get("snapshot_id") != current["snapshot_id"]):
            # A broken chain means evidence was restored from somewhere else; keep
            # history linear so the archive stays auditable.
            raise EvidenceIntegrityError(
                f"Snapshot parent {parent and parent.get('snapshot_id')!r} is not the archive's "
                f"latest snapshot {current['snapshot_id']!r}."
            )
        for entry in manifest["files"]:
            self.backend.put_file(
                self._key("snapshots", snapshot_id, entry["name"]),
                Path(data_dir) / entry["name"],
                entry["sha256"],
            )
        self.backend.put_bytes(manifest_key, _canonical_pretty(manifest))
        pointer = {"snapshot_id": snapshot_id, "manifest_sha256": manifest_digest(manifest)}
        self.backend.put_bytes(self._key("LATEST"), json.dumps(pointer).encode("utf-8"))
        logger.info("Published evidence snapshot %s via %s", snapshot_id, self.backend.name)
        return manifest

    def restore(
        self, data_dir: Path, snapshot_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """Download a snapshot (default: latest) into *data_dir* and verify it."""
        manifest = self.manifest(snapshot_id) if snapshot_id else self.latest()
        if manifest is None:
            return None
        data_dir = Path(data_dir)
        data_dir.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(dir=data_dir, prefix=".evidence-restore-"))
        try:
            for entry in manifest["files"]:
                self.backend.download(
                    self._key("snapshots", manifest["snapshot_id"], entry["name"]),
                    staging / entry["name"],
                )
            write_manifest(staging, manifest)
            verify_directory(staging, require_manifest=True)
            # Only replace the working copy once every checksum matched.
            for entry in manifest["files"]:
                os.replace(staging / entry["name"], data_dir / entry["name"])
            write_manifest(data_dir, manifest)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        return manifest

    def verify_chain(self) -> List[str]:
        """Walk LATEST back through parents; return snapshot ids newest first."""
        chain: List[str] = []
        manifest = self.latest()
        while manifest is not None:
            chain.append(manifest["snapshot_id"])
            parent = manifest.get("parent")
            if not parent:
                break
            parent_manifest = self.manifest(parent["snapshot_id"])
            if manifest_digest(parent_manifest) != parent["manifest_sha256"]:
                raise EvidenceIntegrityError(
                    f"Parent hash mismatch between {manifest['snapshot_id']} and "
                    f"{parent['snapshot_id']}."
                )
            manifest = parent_manifest
        return chain


def _canonical_pretty(manifest: Dict[str, Any]) -> bytes:
    return (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")


def configured_backend(env: Optional[Dict[str, str]] = None) -> str:
    """``artifact`` (default), ``local`` or ``s3`` from MARKETHELM_EVIDENCE_* settings."""
    env = os.environ if env is None else env
    explicit = (env.get("MARKETHELM_EVIDENCE_STORE") or "").strip().lower()
    if explicit:
        if explicit not in {"artifact", "local", "s3"}:
            raise ValueError("MARKETHELM_EVIDENCE_STORE must be artifact, local or s3.")
        return explicit
    return "s3" if (env.get("MARKETHELM_EVIDENCE_BUCKET") or "").strip() else "artifact"


def archive_from_env(
    env: Optional[Dict[str, str]] = None, *, s3_client: Any = None
) -> Optional[EvidenceArchive]:
    """The configured archive, or None when the workflow should use Actions artifacts."""
    env = os.environ if env is None else env
    backend_name = configured_backend(env)
    prefix = (env.get("MARKETHELM_EVIDENCE_PREFIX") or DEFAULT_PREFIX).strip()
    if backend_name == "artifact":
        return None
    if backend_name == "local":
        root = (env.get("MARKETHELM_EVIDENCE_LOCAL_DIR") or "").strip()
        if not root:
            raise ValueError("MARKETHELM_EVIDENCE_LOCAL_DIR is required for the local store.")
        return EvidenceArchive(LocalBackend(Path(root)), prefix)
    bucket = (env.get("MARKETHELM_EVIDENCE_BUCKET") or "").strip()
    if not bucket:
        raise ValueError("MARKETHELM_EVIDENCE_BUCKET is required for the s3 store.")
    backend = S3Backend(
        bucket,
        endpoint_url=(env.get("MARKETHELM_EVIDENCE_ENDPOINT_URL") or "").strip() or None,
        region=(env.get("MARKETHELM_EVIDENCE_REGION") or "").strip() or None,
        client=s3_client,
    )
    return EvidenceArchive(backend, prefix)
