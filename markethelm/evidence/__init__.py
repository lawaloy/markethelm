"""Durable storage for the projection evidence archive.

The scheduled collection used to keep its cumulative evidence only in GitHub
Actions artifacts, which expire after 90 days. This package stores immutable,
checksummed snapshots in a pluggable backend (local filesystem or S3-compatible
object storage), chained by parent manifest hashes so gaps or tampering are
detectable. With no backend configured the workflow keeps using artifacts.
"""

from markethelm.evidence.archive import (
    EVIDENCE_FILES,
    MANIFEST_NAME,
    EvidenceArchive,
    EvidenceIntegrityError,
    LocalBackend,
    S3Backend,
    archive_from_env,
    build_manifest,
    configured_backend,
    load_manifest,
    verify_directory,
    write_manifest,
)

__all__ = [
    "EVIDENCE_FILES",
    "MANIFEST_NAME",
    "EvidenceArchive",
    "EvidenceIntegrityError",
    "LocalBackend",
    "S3Backend",
    "archive_from_env",
    "build_manifest",
    "configured_backend",
    "load_manifest",
    "verify_directory",
    "write_manifest",
]
