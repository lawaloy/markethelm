"""Evidence archive: manifests, backends, chain integrity, and the CLI."""

from __future__ import annotations

import importlib.util
import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

import markethelm.evidence.archive as archive_module
from markethelm.evidence.archive import (
    MANIFEST_NAME,
    EvidenceArchive,
    EvidenceIntegrityError,
    LocalBackend,
    S3Backend,
    archive_from_env,
    build_manifest,
    configured_backend,
    load_manifest,
    manifest_digest,
    verify_directory,
    write_manifest,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _seed(data_dir: Path, bars: bytes = b"sqlite-bytes", report: str = "{}") -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "market_bars.sqlite").write_bytes(bars)
    (data_dir / "projection-assessment.json").write_text(report, encoding="utf-8")
    return data_dir


def _snapshot(data_dir: Path, *, parent=None, when=None, **seed):
    _seed(data_dir, **seed)
    manifest = build_manifest(data_dir, source="test", parent=parent, created_at=when)
    write_manifest(data_dir, manifest)
    return manifest


class FakeS3:
    """Enough of the boto3 S3 client surface for the backend."""

    class Missing(Exception):
        def __init__(self):
            self.response = {"Error": {"Code": "NoSuchKey"}}

    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.metadata: dict[str, dict] = {}

    def put_object(self, Bucket, Key, Body, Metadata=None):
        self.objects[Key] = Body if isinstance(Body, bytes) else Body.read()
        self.metadata[Key] = Metadata or {}

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise self.Missing()
        return {"Body": io.BytesIO(self.objects[Key])}

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise self.Missing()
        return {}

    def list_objects_v2(self, Bucket, Prefix, ContinuationToken=None):
        keys = sorted(key for key in self.objects if key.startswith(Prefix))
        start = int(ContinuationToken or 0)
        stop = start + 2
        page = keys[start:stop]
        truncated = stop < len(keys)
        response = {"Contents": [{"Key": key} for key in page], "IsTruncated": truncated}
        if truncated:
            response["NextContinuationToken"] = str(stop)
        return response


@pytest.fixture(params=["local", "s3"])
def archive(request, tmp_path) -> EvidenceArchive:
    if request.param == "local":
        return EvidenceArchive(LocalBackend(tmp_path / "store"), "evidence")
    return EvidenceArchive(S3Backend("bucket", client=FakeS3()), "evidence")


def test_manifest_hashes_present_files_and_requires_market_bars(tmp_path):
    data = _seed(tmp_path / "data")
    manifest = build_manifest(data, source="unit")
    assert [entry["name"] for entry in manifest["files"]] == [
        "market_bars.sqlite",
        "projection-assessment.json",
    ]
    assert manifest["parent"] is None
    with pytest.raises(EvidenceIntegrityError, match="market_bars.sqlite"):
        build_manifest(tmp_path / "empty", source="unit")


def test_verify_detects_tampering_and_tolerates_legacy_archives(tmp_path):
    data = tmp_path / "data"
    _snapshot(data)
    assert verify_directory(data)["snapshot_id"]
    (data / "market_bars.sqlite").write_bytes(b"tampered")
    with pytest.raises(EvidenceIntegrityError, match="Checksum mismatch"):
        verify_directory(data)

    legacy = _seed(tmp_path / "legacy")
    assert verify_directory(legacy) is None
    with pytest.raises(EvidenceIntegrityError):
        verify_directory(legacy, require_manifest=True)


def test_manifest_cannot_name_files_outside_the_evidence_set(tmp_path):
    data = tmp_path / "data"
    manifest = _snapshot(data)
    manifest["files"].append({"name": "../../etc/passwd", "sha256": "0" * 64, "size": 1})
    write_manifest(data, manifest)
    with pytest.raises(EvidenceIntegrityError, match="invalid file entry"):
        load_manifest(data)


def test_manifest_rejects_corrupt_schema_and_invalid_snapshot_ids(tmp_path):
    data = _seed(tmp_path / "data")
    (data / MANIFEST_NAME).write_text("{not-json", encoding="utf-8")
    with pytest.raises(EvidenceIntegrityError, match="not valid JSON"):
        load_manifest(data)

    write_manifest(
        data,
        {
            "schema_version": 2,
            "snapshot_id": "20261201T000000Z-aaaaaaaaaaaa",
            "files": [{"name": "market_bars.sqlite", "sha256": "ab"}],
        },
    )
    with pytest.raises(EvidenceIntegrityError, match="Unsupported"):
        load_manifest(data)

    write_manifest(
        data,
        {
            "schema_version": 1,
            "snapshot_id": "../evil",
            "files": [{"name": "market_bars.sqlite", "sha256": "ab"}],
        },
    )
    with pytest.raises(EvidenceIntegrityError, match="invalid snapshot id"):
        load_manifest(data)

    write_manifest(
        data,
        {
            "schema_version": 1,
            "snapshot_id": "20261201T000000Z-aaaaaaaaaaaa",
            "files": [],
        },
    )
    with pytest.raises(EvidenceIntegrityError, match="lists no files"):
        load_manifest(data)


def test_local_backend_rejects_keys_that_escape_the_store_root(tmp_path):
    backend = LocalBackend(tmp_path / "store")
    backend.put_bytes("ok.txt", b"inside")

    with pytest.raises(ValueError, match="escapes the archive root"):
        backend.put_bytes("../evil.txt", b"outside")
    with pytest.raises(ValueError, match="escapes the archive root"):
        backend.get_bytes("../../etc/passwd")
    with pytest.raises(ValueError, match="escapes the archive root"):
        backend.exists("..")

    assert not (tmp_path / "evil.txt").exists()
    assert (tmp_path / "store" / "ok.txt").read_bytes() == b"inside"


def test_publish_restore_round_trip_and_chain(archive, tmp_path):
    first = _snapshot(
        tmp_path / "run1", when=datetime(2026, 12, 1, 22, 30, tzinfo=timezone.utc), bars=b"day1"
    )
    archive.publish(tmp_path / "run1")
    assert archive.latest()["snapshot_id"] == first["snapshot_id"]

    restored = tmp_path / "work"
    assert archive.restore(restored)["snapshot_id"] == first["snapshot_id"]
    assert (restored / "market_bars.sqlite").read_bytes() == b"day1"

    (restored / "market_bars.sqlite").write_bytes(b"day1+day2")
    second = build_manifest(
        restored,
        source="test",
        parent=load_manifest(restored),
        created_at=datetime(2026, 12, 2, 22, 30, tzinfo=timezone.utc),
    )
    write_manifest(restored, second)
    archive.publish(restored)

    assert archive.list_snapshots() == [first["snapshot_id"], second["snapshot_id"]]
    assert archive.verify_chain() == [second["snapshot_id"], first["snapshot_id"]]


def test_publish_refuses_overwrite_and_forked_chains(archive, tmp_path):
    manifest = _snapshot(tmp_path / "a", bars=b"a")
    archive.publish(tmp_path / "a")
    with pytest.raises(EvidenceIntegrityError, match="already exists"):
        archive.publish(tmp_path / "a")

    _snapshot(tmp_path / "fork", bars=b"fork")  # no parent while the store has history
    with pytest.raises(EvidenceIntegrityError, match="not the archive's latest"):
        archive.publish(tmp_path / "fork")
    assert archive.latest()["snapshot_id"] == manifest["snapshot_id"]


def test_restore_fails_closed_on_corrupted_object(tmp_path):
    backend = LocalBackend(tmp_path / "store")
    archive = EvidenceArchive(backend, "evidence")
    manifest = _snapshot(tmp_path / "run", bars=b"good")
    archive.publish(tmp_path / "run")
    key = f"evidence/snapshots/{manifest['snapshot_id']}/market_bars.sqlite"
    (tmp_path / "store" / key).write_bytes(b"bit rot")

    work = _seed(tmp_path / "work", bars=b"previous")
    with pytest.raises(EvidenceIntegrityError):
        archive.restore(work)
    # The working copy is untouched when verification fails.
    assert (work / "market_bars.sqlite").read_bytes() == b"previous"


def test_latest_rejects_a_pointer_that_does_not_match_the_manifest(tmp_path):
    archive = EvidenceArchive(LocalBackend(tmp_path / "store"), "evidence")
    _snapshot(tmp_path / "run")
    archive.publish(tmp_path / "run")
    pointer_path = tmp_path / "store" / "evidence" / "LATEST"
    pointer = json.loads(pointer_path.read_text(encoding="utf-8"))
    pointer["manifest_sha256"] = "0" * 64
    pointer_path.write_text(json.dumps(pointer), encoding="utf-8")

    with pytest.raises(EvidenceIntegrityError, match="LATEST does not match"):
        archive.latest()


def test_verify_chain_detects_parent_hash_mismatch(tmp_path):
    archive = EvidenceArchive(LocalBackend(tmp_path / "store"), "evidence")
    _snapshot(
        tmp_path / "run1",
        bars=b"day1",
        when=datetime(2026, 12, 1, 22, 30, tzinfo=timezone.utc),
    )
    archive.publish(tmp_path / "run1")
    restored = tmp_path / "work"
    archive.restore(restored)
    (restored / "market_bars.sqlite").write_bytes(b"day2")
    second = build_manifest(
        restored,
        source="test",
        parent=load_manifest(restored),
        created_at=datetime(2026, 12, 2, 22, 30, tzinfo=timezone.utc),
    )
    write_manifest(restored, second)
    archive.publish(restored)

    child_path = (
        tmp_path / "store" / "evidence" / "snapshots" / second["snapshot_id"] / MANIFEST_NAME
    )
    child = json.loads(child_path.read_text(encoding="utf-8"))
    child["parent"]["manifest_sha256"] = "0" * 64
    child_path.write_text(json.dumps(child, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    pointer_path = tmp_path / "store" / "evidence" / "LATEST"
    pointer = json.loads(pointer_path.read_text(encoding="utf-8"))
    pointer["manifest_sha256"] = manifest_digest(child)
    pointer_path.write_text(json.dumps(pointer), encoding="utf-8")

    with pytest.raises(EvidenceIntegrityError, match="Parent hash mismatch"):
        archive.verify_chain()


def test_restore_by_snapshot_id_and_rejects_id_mismatch(tmp_path):
    archive = EvidenceArchive(LocalBackend(tmp_path / "store"), "evidence")
    first = _snapshot(
        tmp_path / "run1",
        bars=b"day1",
        when=datetime(2026, 12, 1, 22, 30, tzinfo=timezone.utc),
    )
    archive.publish(tmp_path / "run1")
    restored = tmp_path / "work"
    archive.restore(restored)
    (restored / "market_bars.sqlite").write_bytes(b"day2")
    second = build_manifest(
        restored,
        source="test",
        parent=load_manifest(restored),
        created_at=datetime(2026, 12, 2, 22, 30, tzinfo=timezone.utc),
    )
    write_manifest(restored, second)
    archive.publish(restored)

    older = tmp_path / "older"
    got = archive.restore(older, snapshot_id=first["snapshot_id"])
    assert got["snapshot_id"] == first["snapshot_id"]
    assert (older / "market_bars.sqlite").read_bytes() == b"day1"

    with pytest.raises(EvidenceIntegrityError, match="Invalid snapshot id"):
        archive.restore(tmp_path / "bad", snapshot_id="../evil")

    fake_id = "20261209T000000Z-bbbbbbbbbbbb"
    dest = tmp_path / "store" / "evidence" / "snapshots" / fake_id
    dest.mkdir()
    source_manifest = (
        tmp_path / "store" / "evidence" / "snapshots" / first["snapshot_id"] / MANIFEST_NAME
    )
    dest.joinpath(MANIFEST_NAME).write_bytes(source_manifest.read_bytes())
    with pytest.raises(EvidenceIntegrityError, match="does not match its location"):
        archive.manifest(fake_id)


def test_empty_store_restores_nothing(archive, tmp_path):
    assert archive.latest() is None
    assert archive.restore(tmp_path / "work") is None


def test_s3_backend_records_checksum_metadata(tmp_path):
    client = FakeS3()
    archive = EvidenceArchive(S3Backend("bucket", client=client), "")
    manifest = _snapshot(tmp_path / "run")
    archive.publish(tmp_path / "run")
    key = f"snapshots/{manifest['snapshot_id']}/market_bars.sqlite"
    assert client.metadata[key]["sha256"] == manifest["files"][0]["sha256"]
    assert "LATEST" in client.objects


def test_backend_selection_from_environment(tmp_path):
    assert configured_backend({}) == "artifact"
    assert archive_from_env({}) is None
    assert configured_backend({"MARKETHELM_EVIDENCE_BUCKET": "b"}) == "s3"
    local = archive_from_env(
        {"MARKETHELM_EVIDENCE_STORE": "local", "MARKETHELM_EVIDENCE_LOCAL_DIR": str(tmp_path)}
    )
    assert isinstance(local.backend, LocalBackend) and local.prefix == "projection-evidence"
    s3 = archive_from_env(
        {"MARKETHELM_EVIDENCE_BUCKET": "b", "MARKETHELM_EVIDENCE_PREFIX": "p"},
        s3_client=FakeS3(),
    )
    assert isinstance(s3.backend, S3Backend) and s3.prefix == "p"
    with pytest.raises(ValueError):
        configured_backend({"MARKETHELM_EVIDENCE_STORE": "ftp"})
    with pytest.raises(ValueError):
        archive_from_env({"MARKETHELM_EVIDENCE_STORE": "local"})
    with pytest.raises(ValueError, match="MARKETHELM_EVIDENCE_BUCKET"):
        archive_from_env({"MARKETHELM_EVIDENCE_STORE": "s3"})


def _cli():
    path = REPO_ROOT / "scripts" / "evidence_archive.py"
    spec = importlib.util.spec_from_file_location("evidence_archive_cli", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def local_store_env(tmp_path, monkeypatch):
    monkeypatch.setenv("MARKETHELM_EVIDENCE_STORE", "local")
    monkeypatch.setenv("MARKETHELM_EVIDENCE_LOCAL_DIR", str(tmp_path / "store"))
    monkeypatch.delenv("MARKETHELM_EVIDENCE_BUCKET", raising=False)
    return tmp_path / "store"


def test_cli_workflow_cycle(tmp_path, local_store_env, capsys):
    cli = _cli()
    data = _seed(tmp_path / "data")
    output = tmp_path / "gh-output"

    assert cli.main(["backend"]) == 0
    assert capsys.readouterr().out.strip() == "local"
    assert cli.main(["restore", "--data-dir", str(data), "--github-output", str(output)]) == 0
    assert output.read_text() == "restored=false\n"
    assert cli.main(["verify", "--data-dir", str(data)]) == 0
    assert cli.main(["manifest", "--data-dir", str(data), "--source", "run-1"]) == 0
    assert cli.main(["publish", "--data-dir", str(data)]) == 0

    work = tmp_path / "work"
    assert cli.main(["restore", "--data-dir", str(work), "--github-output", str(output)]) == 0
    assert output.read_text().endswith("restored=true\n")
    (work / "market_bars.sqlite").write_bytes(b"more")
    assert cli.main(["manifest", "--data-dir", str(work), "--source", "run-2"]) == 0
    assert load_manifest(work)["parent"]["snapshot_id"] == load_manifest(data)["snapshot_id"]
    assert cli.main(["publish", "--data-dir", str(work)]) == 0
    assert cli.main(["list"]) == 0

    (work / "market_bars.sqlite").write_bytes(b"tampered")
    assert cli.main(["verify", "--data-dir", str(work)]) == 2


def test_cli_import_dir_accepts_artifact_zip(tmp_path, local_store_env):
    cli = _cli()
    zip_path = tmp_path / "projection-forward-archive.zip"
    with zipfile.ZipFile(zip_path, "w") as bundle:
        bundle.writestr("market_bars.sqlite", b"legacy")
        bundle.writestr("projection-validation.json", "{}")
        bundle.writestr("../evil.txt", "ignored")
    assert cli.main(["import-dir", str(zip_path), "--source", "manual"]) == 0
    archive = archive_from_env()
    latest = archive.latest()
    assert latest["source"] == "manual"
    assert {entry["name"] for entry in latest["files"]} == {
        "market_bars.sqlite",
        "projection-validation.json",
    }
    assert not (tmp_path / "evil.txt").exists()


class _Response:
    def __init__(self, payload=None, content=b""):
        self._payload = payload
        self._content = content

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload

    def iter_content(self, chunk_size):
        yield self._content

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _artifact_zip(bars: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        bundle.writestr("market_bars.sqlite", bars)
    return buffer.getvalue()


def test_cli_import_github_imports_unexpired_chain_oldest_first(
    tmp_path, local_store_env, monkeypatch
):
    cli = _cli()
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    runs = {"workflow_runs": [{"id": 2}, {"id": 1}]}
    artifacts = {
        1: [
            {
                "id": 11,
                "name": "projection-forward-archive",
                "expired": False,
                "created_at": "2026-11-01T22:40:00Z",
                "archive_download_url": "https://api.github.test/a/11",
            }
        ],
        2: [
            {
                "id": 21,
                "name": "projection-forward-archive",
                "expired": False,
                "created_at": "2026-11-02T22:40:00Z",
                "archive_download_url": "https://api.github.test/a/21",
            },
            {"id": 22, "name": "projection-observed-baseline-2", "expired": False},
        ],
    }
    downloads = {"https://api.github.test/a/11": b"day1", "https://api.github.test/a/21": b"day2"}

    class Session:
        headers: dict = {}

        def get(self, url, params=None, timeout=None, stream=False):
            if url.endswith("/runs"):
                return _Response(runs)
            if "/actions/runs/" in url:
                return _Response({"artifacts": artifacts[int(url.split("/")[-2])]})
            return _Response(content=_artifact_zip(downloads[url]))

    monkeypatch.setattr(cli, "_github_session", lambda token: Session())
    assert cli.main(["import-github", "--repo", "owner/repo"]) == 0

    archive = archive_from_env()
    chain = archive.verify_chain()
    assert len(chain) == 2
    work = tmp_path / "work"
    archive.restore(work)
    assert (work / "market_bars.sqlite").read_bytes() == b"day2"
    assert archive.latest()["source"] == "github-actions:owner/repo/runs/2"

    # A second import must not silently fork or duplicate the chain.
    with pytest.raises(SystemExit):
        cli.main(["import-github", "--repo", "owner/repo"])


def test_restore_writes_manifest_used_as_next_parent(tmp_path):
    archive = EvidenceArchive(LocalBackend(tmp_path / "store"), "x")
    _snapshot(tmp_path / "run")
    archive.publish(tmp_path / "run")
    work = tmp_path / "work"
    archive.restore(work)
    assert json.loads((work / MANIFEST_NAME).read_text())["snapshot_id"]


def test_s3_backend_without_boto3_names_the_extra(monkeypatch):
    monkeypatch.setattr(archive_module, "boto3", None)

    with pytest.raises(RuntimeError, match=r"markethelm\[s3\]"):
        S3Backend("bucket")


def test_s3_non_missing_errors_propagate():
    class Denied(Exception):
        def __init__(self):
            self.response = {"Error": {"Code": "AccessDenied"}}

    class Client(FakeS3):
        def get_object(self, Bucket, Key):
            raise Denied()

        def head_object(self, Bucket, Key):
            raise Denied()

    backend = S3Backend("bucket", client=Client())
    with pytest.raises(Denied):
        backend.get_bytes("k")
    with pytest.raises(Denied):
        backend.exists("k")


def test_first_store_snapshot_from_an_artifact_starts_a_verifiable_root(
    tmp_path, local_store_env, capsys
):
    """An empty store seeded from an Actions artifact must not keep a parent it lacks."""
    cli = _cli()
    artifact = _seed(tmp_path / "artifact")
    assert cli.main(["manifest", "--data-dir", str(artifact), "--source", "artifact-run"]) == 0
    artifact_id = load_manifest(artifact)["snapshot_id"]

    (artifact / "market_bars.sqlite").write_bytes(b"next session")
    assert cli.main(["manifest", "--data-dir", str(artifact), "--source", "run-2"]) == 0
    capsys.readouterr()
    assert cli.main(["publish", "--data-dir", str(artifact)]) == 2
    captured = capsys.readouterr()
    assert "archive is empty" in captured.out + captured.err

    assert cli.main(["manifest", "--data-dir", str(artifact), "--source", "run-2b", "--root"]) == 0
    manifest = load_manifest(artifact)
    assert manifest["parent"] is None
    assert "seeded from snapshot" in manifest["source"]
    assert cli.main(["publish", "--data-dir", str(artifact)]) == 0
    capsys.readouterr()
    assert cli.main(["list"]) == 0
    assert manifest["snapshot_id"] in capsys.readouterr().out
    assert artifact_id not in manifest["snapshot_id"]
