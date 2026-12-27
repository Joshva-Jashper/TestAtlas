"""Snapshots preserve all owner data and restore atomically into an empty workspace."""

import json
from uuid import uuid4

import pytest
from pg_fixtures import dump_store, store_for
from test_runs import SHA, inventory

from testatlas.domain.setup import RepositorySetupPlan
from testatlas.services.smoke_suite import build_run_plan


def make_plan():
    return build_run_plan(
        uuid4(), inventory(("index.html",)), RepositorySetupPlan(status="ready", commit_sha=SHA)
    )


from testatlas.services.database_backup import BackupError, copy_database, verify_backup


def test_owner_scoped_roundtrip_and_private_atomic_publication(tmp_path):
    own, other = store_for(tmp_path / "a"), store_for(tmp_path / "b")
    plan = make_plan()
    own.save(plan)
    own.initialize_executions()
    other.save(plan.model_copy(update={"run_id": uuid4()}))
    before = dump_store(own)
    path = tmp_path / "snapshots" / "workspace.json"
    report = copy_database(own, path, workers_stopped=True)
    assert report["counts"]["run_plans"] == 1 and report["requires_operator_review"]
    assert path.stat().st_mode & 0o777 == 0o600
    assert b"Other workspace" not in path.read_bytes()
    assert verify_backup(path)["sha256"] == report["sha256"]
    restored = store_for(tmp_path / "restored")
    result = copy_database(
        path, restored, workers_stopped=True, restore=True, expected_sha256=report["sha256"]
    )
    assert result["status"] == "restored" and restored.get(plan.run_id) == plan
    assert dump_store(own) == before
    with pytest.raises(BackupError, match="destination_exists"):
        copy_database(own, path, workers_stopped=True)
    with pytest.raises(BackupError, match="destination_not_empty"):
        copy_database(
            path, restored, workers_stopped=True, restore=True, expected_sha256=report["sha256"]
        )


def test_restore_checks_checksum_and_rolls_back_invalid_schema(tmp_path):
    source = store_for(tmp_path / "a")
    source.save(make_plan())
    path = tmp_path / "snapshots" / "workspace.json"
    report = copy_database(source, path, workers_stopped=True)
    dest = store_for(tmp_path / "b")
    with pytest.raises(BackupError, match="checksum"):
        copy_database(path, dest, restore=True, workers_stopped=True, expected_sha256="0" * 64)
    payload = json.loads(path.read_bytes())
    payload["tables"]["evidence"]["columns"] = ["private-column"]
    path.write_text(json.dumps(payload))
    import hashlib

    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(BackupError, match="unsupported_schema"):
        copy_database(path, dest, restore=True, workers_stopped=True, expected_sha256=digest)
    assert dest.list_recent() == []
    assert report["status"] == "created"


@pytest.mark.parametrize("timeout", [0, True, 3601])
def test_invalid_timeout_and_missing_operator_assertion_are_blocked(tmp_path, timeout):
    source = store_for(tmp_path / "a")
    with pytest.raises(BackupError, match="workers_stopped"):
        copy_database(source, tmp_path / "never.json")
    with pytest.raises(BackupError, match="invalid_timeout"):
        copy_database(
            source, tmp_path / "never.json", workers_stopped=True, timeout_seconds=timeout
        )


def test_public_or_symlink_snapshots_are_not_trusted(tmp_path):
    source = store_for(tmp_path / "a")
    path = tmp_path / "snapshots" / "workspace.json"
    copy_database(source, path, workers_stopped=True)
    link = path.with_name("link.json")
    link.symlink_to(path)
    with pytest.raises(BackupError, match="source_not_private"):
        verify_backup(link)
    path.chmod(0o644)
    with pytest.raises(BackupError, match="source_not_private"):
        verify_backup(path)
