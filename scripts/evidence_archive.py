"""Projection evidence archive: manifests, verification, object storage, and import.

Used by .github/workflows/schedule.yml and by the owner to migrate the existing
GitHub Actions artifact chain into durable storage. Configuration comes from the
MARKETHELM_EVIDENCE_* environment variables (see docs/DEPLOYMENT.md).

    python scripts/evidence_archive.py backend
    python scripts/evidence_archive.py manifest --data-dir data --source "..."
    python scripts/evidence_archive.py verify --data-dir data
    python scripts/evidence_archive.py restore --data-dir data
    python scripts/evidence_archive.py publish --data-dir data
    python scripts/evidence_archive.py import-dir PATH_OR_ZIP --source "..."
    python scripts/evidence_archive.py import-github --repo OWNER/REPO [--latest-only]
    python scripts/evidence_archive.py list
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from scripts import _repo_path
except ImportError:  # run as ``python scripts/<name>.py``: repo root not on sys.path yet
    import _repo_path

import requests

from markethelm.evidence.archive import (
    EVIDENCE_FILES,
    EvidenceArchive,
    EvidenceIntegrityError,
    archive_from_env,
    build_manifest,
    configured_backend,
    load_manifest,
    verify_directory,
    write_manifest,
)

# Referencing the helper keeps the import that puts the repository root on sys.path.
REPO_ROOT = _repo_path.ROOT

ARTIFACT_NAME = "projection-forward-archive"
GITHUB_API = "https://api.github.com"


def _require_archive() -> EvidenceArchive:
    archive = archive_from_env()
    if archive is None:
        raise SystemExit(
            "No evidence store is configured (set MARKETHELM_EVIDENCE_BUCKET or "
            "MARKETHELM_EVIDENCE_STORE=local with MARKETHELM_EVIDENCE_LOCAL_DIR)."
        )
    return archive


def cmd_backend(_args: argparse.Namespace) -> int:
    print(configured_backend())
    return 0


def cmd_manifest(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    # The manifest restored with the evidence (if any) becomes this snapshot's parent.
    parent = load_manifest(data_dir)
    source = args.source
    if args.root:
        # First snapshot in an empty store: start a self-contained chain and keep
        # the artifact it grew from as provenance only.
        if parent is not None:
            source = f"{source} (seeded from snapshot {parent['snapshot_id']})"
        parent = None
    manifest = build_manifest(data_dir, source=source, parent=parent)
    write_manifest(data_dir, manifest)
    print(json.dumps({"snapshot_id": manifest["snapshot_id"], "parent": manifest["parent"]}))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    manifest = verify_directory(Path(args.data_dir), require_manifest=args.require_manifest)
    if manifest is None:
        print("No evidence manifest (archive predates manifests); nothing to verify.")
    else:
        print(f"Verified evidence snapshot {manifest['snapshot_id']}.")
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    manifest = _require_archive().restore(Path(args.data_dir), args.snapshot)
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as handle:
            handle.write(f"restored={'true' if manifest else 'false'}\n")
    if manifest is None:
        print("The evidence store has no snapshot yet; starting a new chain.")
    else:
        print(f"Restored evidence snapshot {manifest['snapshot_id']}.")
    return 0


def cmd_publish(args: argparse.Namespace) -> int:
    manifest = _require_archive().publish(Path(args.data_dir))
    print(f"Published evidence snapshot {manifest['snapshot_id']}.")
    return 0


def cmd_list(_args: argparse.Namespace) -> int:
    archive = _require_archive()
    for snapshot_id in archive.list_snapshots():
        print(snapshot_id)
    chain = archive.verify_chain()
    print(f"Chain from LATEST verified: {len(chain)} snapshot(s).", file=sys.stderr)
    return 0


def _extract(source: Path, dest: Path) -> Path:
    """Copy an artifact directory or zip into *dest* (known evidence files only)."""
    dest.mkdir(parents=True, exist_ok=True)
    if source.is_file() and zipfile.is_zipfile(source):
        with zipfile.ZipFile(source) as bundle:
            for info in bundle.infolist():
                name = Path(info.filename).name
                # Ignore anything unexpected; never trust archive paths.
                if name in EVIDENCE_FILES or name == "evidence-manifest.json":
                    with bundle.open(info) as src, open(dest / name, "wb") as out:
                        shutil.copyfileobj(src, out)
    elif source.is_dir():
        for name in (*EVIDENCE_FILES, "evidence-manifest.json"):
            if (source / name).is_file():
                shutil.copyfile(source / name, dest / name)
    else:
        raise SystemExit(f"{source} is neither a directory nor a zip file.")
    return dest


def import_snapshot(
    archive: EvidenceArchive,
    source: Path,
    *,
    label: str,
    created_at: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Import one artifact as the next snapshot in the archive's chain."""
    with tempfile.TemporaryDirectory(prefix="evidence-import-") as tmp:
        staging = _extract(source, Path(tmp) / "snapshot")
        original = load_manifest(staging)
        if original is not None:
            verify_directory(staging, require_manifest=True)
        # Re-chain onto the store; the original manifest's id is kept in source.
        if original is not None:
            label = f"{label} (original snapshot {original['snapshot_id']})"
        manifest = build_manifest(
            staging, source=label, parent=archive.latest(), created_at=created_at
        )
        write_manifest(staging, manifest)
        return archive.publish(staging)


def cmd_import_dir(args: argparse.Namespace) -> int:
    manifest = import_snapshot(_require_archive(), Path(args.path), label=args.source)
    print(f"Imported {args.path} as {manifest['snapshot_id']}.")
    return 0


def _github_session(token: str) -> requests.Session:
    session = requests.Session()
    session.headers.update(
        {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
        }
    )
    return session


def list_github_artifacts(
    session: requests.Session, repo: str, branch: str = "main"
) -> List[Dict[str, Any]]:
    """Unexpired evidence artifacts from successful scheduled runs, oldest first."""
    artifacts: List[Dict[str, Any]] = []
    page = 1
    while True:
        runs = session.get(
            f"{GITHUB_API}/repos/{repo}/actions/workflows/schedule.yml/runs",
            params={"branch": branch, "status": "success", "per_page": 100, "page": page},
            timeout=30,
        )
        runs.raise_for_status()
        batch = runs.json().get("workflow_runs", [])
        for run in batch:
            listed = session.get(
                f"{GITHUB_API}/repos/{repo}/actions/runs/{run['id']}/artifacts",
                params={"per_page": 100},
                timeout=30,
            )
            listed.raise_for_status()
            for artifact in listed.json().get("artifacts", []):
                if artifact.get("name") == ARTIFACT_NAME and not artifact.get("expired"):
                    artifacts.append({**artifact, "run_id": run["id"]})
        if len(batch) < 100:
            break
        page += 1
    return sorted(artifacts, key=lambda item: item.get("created_at") or "")


def cmd_import_github(args: argparse.Namespace) -> int:
    token = os.environ.get(args.token_env, "").strip()
    if not token:
        raise SystemExit(f"Set {args.token_env} to a token that can read Actions artifacts.")
    archive = _require_archive()
    session = _github_session(token)
    artifacts = list_github_artifacts(session, args.repo, args.branch)
    if args.latest_only:
        artifacts = artifacts[-1:]
    latest = archive.latest()
    if latest is not None and not args.allow_existing:
        raise SystemExit(
            f"The store already has snapshot {latest['snapshot_id']}; pass --allow-existing "
            "to append the artifact chain after it."
        )
    if not artifacts:
        print("No unexpired evidence artifacts found.")
        return 0
    with tempfile.TemporaryDirectory(prefix="evidence-artifacts-") as tmp:
        for artifact in artifacts:
            zip_path = Path(tmp) / f"{artifact['id']}.zip"
            # GitHub redirects to a signed URL; requests drops the auth header cross-host.
            with session.get(
                artifact["archive_download_url"], timeout=300, stream=True
            ) as response:
                response.raise_for_status()
                with open(zip_path, "wb") as handle:
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        handle.write(chunk)
            created = artifact.get("created_at")
            manifest = import_snapshot(
                archive,
                zip_path,
                label=f"github-actions:{args.repo}/runs/{artifact['run_id']}",
                created_at=(
                    datetime.fromisoformat(created.replace("Z", "+00:00")) if created else None
                ),
            )
            zip_path.unlink()
            print(f"Imported run {artifact['run_id']} as {manifest['snapshot_id']}.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("backend", help="Print the configured store: artifact, local or s3.")

    manifest = sub.add_parser("manifest", help="Write evidence-manifest.json for data-dir.")
    manifest.add_argument("--data-dir", default="data")
    manifest.add_argument("--source", required=True, help="Where this snapshot came from.")
    manifest.add_argument(
        "--root",
        action="store_true",
        help="Start a new chain (no parent), e.g. the first snapshot in an empty store.",
    )

    verify = sub.add_parser("verify", help="Check data-dir files against their manifest.")
    verify.add_argument("--data-dir", default="data")
    verify.add_argument("--require-manifest", action="store_true")

    restore = sub.add_parser("restore", help="Download the latest snapshot into data-dir.")
    restore.add_argument("--data-dir", default="data")
    restore.add_argument("--snapshot", default=None)
    restore.add_argument(
        "--github-output", default=None, help="Append restored=true|false to this file."
    )

    publish = sub.add_parser("publish", help="Upload data-dir as the next snapshot.")
    publish.add_argument("--data-dir", default="data")

    sub.add_parser("list", help="List snapshots and verify the chain from LATEST.")

    import_dir = sub.add_parser("import-dir", help="Import a downloaded artifact dir or zip.")
    import_dir.add_argument("path")
    import_dir.add_argument("--source", required=True)

    import_github = sub.add_parser("import-github", help="Import unexpired workflow artifacts.")
    import_github.add_argument("--repo", required=True, help="OWNER/REPO")
    import_github.add_argument("--branch", default="main")
    import_github.add_argument("--token-env", default="GITHUB_TOKEN")
    import_github.add_argument("--latest-only", action="store_true")
    import_github.add_argument("--allow-existing", action="store_true")
    return parser


COMMANDS = {
    "backend": cmd_backend,
    "manifest": cmd_manifest,
    "verify": cmd_verify,
    "restore": cmd_restore,
    "publish": cmd_publish,
    "list": cmd_list,
    "import-dir": cmd_import_dir,
    "import-github": cmd_import_github,
}


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return COMMANDS[args.command](args)
    except (EvidenceIntegrityError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
