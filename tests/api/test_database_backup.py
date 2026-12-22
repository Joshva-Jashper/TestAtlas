"""Offline snapshot interoperability with the actual owner APIs and stored evidence."""

import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from test_evidence_links import configured, saved
from test_runs import AUTH, handler

from testatlas.backup import main
from testatlas.config import Settings
from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
from testatlas.main import create_app
from testatlas.services.database_backup import BackupError, copy_database, verify_backup
from testatlas.services.execution_jobs import ExecutionJobStore


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def snapshot(source, target, **kwargs):
    return copy_database(source, target, workers_stopped=True, **kwargs)


def test_create_verify_restore_retains_private_evidence_links_and_owner_downloads(tmp_path):
    app = configured(tmp_path)
    with TestClient(app) as client:
        store, attempt, _, content, root = saved(client, app)
        link = client.post(root + "/link", json={}, auth=AUTH).json()
        client.post(root + "/links/" + link["link_id"] + "/revoke", auth=AUTH)
    backup = tmp_path / "backups" / "snapshot.sqlite3"
    before = digest(store.path)
    report = snapshot(store.path, backup)
    assert report["status"] == "created" and report["sha256"] == digest(backup)
    assert report["counts"] == dict(
        run_plans=1, executions=1, evidence=1, artifact_links=1, reconciliations=0
    )
    assert not report["requires_operator_review"]
    assert digest(store.path) == before
    assert backup.stat().st_mode & 0o777 == 0o600
    assert backup.parent.stat().st_mode & 0o777 == 0o700
    verified = verify_backup(backup)
    assert verified == {**report, "status": "verified"}
    restored = tmp_path / "restored" / "runs.sqlite3"
    recovered = snapshot(backup, restored, restore=True, expected_sha256=report["sha256"])
    assert recovered["status"] == "restored" and recovered["requires_operator_review"]
    assert not list(backup.parent.glob(".testatlas-backup-*"))
    assert not list(restored.parent.glob(".testatlas-backup-*"))
    recovery_app = create_app(
        settings=Settings(
            _env_file=None,
            run_access_token=AUTH[1],
            run_database_path=restored,
        ),
        github_transport=httpx.MockTransport(handler),
    )
    with TestClient(recovery_app) as client:
        assert client.get(f"/api/v1/runs/{attempt.run_id}", auth=AUTH).status_code == 200
        assert client.get(root, auth=AUTH).content == content
        history = client.get(root + "/links", auth=AUTH).json()["links"]
        assert len(history) == 1 and history[0]["status"] == "revoked"
        assert client.get("/dashboard/runs/" + str(attempt.run_id), auth=AUTH).status_code == 200
        assert client.get(root).status_code == 401


def test_wal_commit_and_unknown_audit_tables_are_copied_without_touching_source(tmp_path):
    app = configured(tmp_path)
    with TestClient(app) as client:
        store, _, _, _, _ = saved(client, app)
    with closing(sqlite3.connect(store.path)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("CREATE TABLE extra_audit (id INTEGER PRIMARY KEY, private_note TEXT)")
        writer.execute("INSERT INTO extra_audit VALUES (1,'private-note-do-not-print')")
        writer.commit()
        assert Path(str(store.path) + "-wal").stat().st_size > 0
        backup = tmp_path / "backup.sqlite3"
        report = snapshot(store.path, backup)
        assert report["counts"]["evidence"] == 1
        assert "private-note" not in json.dumps(report)
        with closing(sqlite3.connect(backup)) as reader:
            assert (
                reader.execute("SELECT private_note FROM extra_audit").fetchone()[0]
                == "private-note-do-not-print"
            )
            assert reader.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        assert writer.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert verify_backup(backup)["sha256"] == report["sha256"]


def test_worker_reservation_pending_jobs_and_cleanup_hold_survive_restore(tmp_path):
    app = configured(tmp_path)
    with TestClient(app) as client:
        store, terminal, _, _, _ = saved(client, app)
        plan = store.get(terminal.run_id)
        ExecutionJobStore(store).enqueue(plan)
        active = ExecutionAttempt(
            attempt_id=uuid4(),
            run_id=plan.run_id,
            commit_sha=plan.inventory.commit_sha,
            status="running",
            events=(ExecutionEvent(phase="queued"),),
        )
        store.save_execution(active)
        store.claim_worker(active.attempt_id)
        with store._connect() as db:
            db.execute(
                "INSERT INTO sandbox_bindings VALUES (?,?,?)",
                (str(active.attempt_id), "daemon-fixture", "2030-01-01T00:00:00+00:00"),
            )
    backup = tmp_path / "snapshot.sqlite3"
    report = snapshot(store.path, backup)
    assert report["requires_operator_review"]
    assert report["held_worker_slots"] == report["pending_jobs"] == report["active_attempts"] == 1
    assert report["unconfirmed_cleanup"] == 1
    restored = tmp_path / "recovery.sqlite3"
    snapshot(backup, restored, restore=True, expected_sha256=report["sha256"])
    with closing(sqlite3.connect(restored)) as db:
        assert db.execute("SELECT owner FROM worker_lease").fetchone()[0] == str(active.attempt_id)
        assert db.execute("SELECT status FROM execution_jobs").fetchone()[0] == "queued"
        assert (
            db.execute("SELECT daemon_id FROM sandbox_bindings").fetchone()[0] == "daemon-fixture"
        )
        assert (
            json.loads(
                db.execute(
                    "SELECT payload FROM executions WHERE id=?", (str(active.attempt_id),)
                ).fetchone()[0]
            )["cleanup_confirmed"]
            is False
        )


@pytest.mark.parametrize(
    "change,reason",
    [
        ("missing", "source_unavailable"),
        ("symlink", "source_not_regular"),
        ("directory", "source_not_regular"),
        ("public", "source_not_private"),
        ("corrupt", "database_unavailable_or_invalid"),
        ("foreign", "unsupported_schema"),
    ],
)
def test_invalid_sources_leave_no_destination_or_private_partial_files(tmp_path, change, reason):
    source = tmp_path / "source.sqlite3"
    if change == "symlink":
        source.symlink_to(tmp_path / "missing")
    elif change == "directory":
        source.mkdir()
    elif change != "missing":
        source.touch(mode=0o600)
        if change == "public":
            source.chmod(0o644)
        elif change == "corrupt":
            source.write_bytes(b"private-invalid-data-not-an-error-message")
        else:
            with closing(sqlite3.connect(source)) as db:
                db.execute("CREATE TABLE other (id TEXT)")
    target = tmp_path / "destination.sqlite3"
    with pytest.raises(BackupError, match="^" + reason + "$"):
        snapshot(source, target)
    assert not target.exists() and not list(tmp_path.glob(".testatlas-backup-*"))


def test_existing_destination_symlink_and_public_directory_are_refused(tmp_path):
    app = configured(tmp_path)
    with TestClient(app) as client:
        store, _, _, _, _ = saved(client, app)
    target = tmp_path / "keep.sqlite3"
    target.write_bytes(b"keep-this-file")
    with pytest.raises(BackupError, match="destination_exists"):
        snapshot(store.path, target)
    assert target.read_bytes() == b"keep-this-file"
    symlink = tmp_path / "link.sqlite3"
    symlink.symlink_to(target)
    with pytest.raises(BackupError, match="destination_exists"):
        snapshot(store.path, symlink)
    public = tmp_path / "public"
    public.mkdir(mode=0o755)
    with pytest.raises(BackupError, match="destination_directory_not_private"):
        snapshot(store.path, public / "not-created.sqlite3")
    assert not (public / "not-created.sqlite3").exists()


def test_restore_requires_reviewed_checksum_and_does_not_modify_any_source(tmp_path):
    app = configured(tmp_path)
    with TestClient(app) as client:
        store, _, _, _, _ = saved(client, app)
    backup = tmp_path / "snapshot.sqlite3"
    report = snapshot(store.path, backup)
    target = tmp_path / "restore.sqlite3"
    for value, reason in (
        (None, "expected_sha256_required"),
        ("bad", "expected_sha256_required"),
        ("0" * 64, "snapshot_checksum_mismatch"),
    ):
        with pytest.raises(BackupError, match=reason):
            snapshot(backup, target, restore=True, expected_sha256=value)
    assert not target.exists() and digest(backup) == report["sha256"]
    with pytest.raises(BackupError, match="workers_stopped_required"):
        copy_database(backup, target)


def test_cli_errors_are_fixed_and_do_not_load_dotenv_or_echo_inputs(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("TESTATLAS_RUN_ACCESS_TOKEN=too-short\n")
    assert main(["verify", "--database", str(tmp_path / "private-path-not-to-echo")]) == 2
    assert json.loads(capsys.readouterr().out) == {
        "status": "blocked",
        "reason_code": "source_unavailable",
    }
    with pytest.raises(SystemExit) as error:
        main(["verify", "--unexpected-private-value"])
    assert error.value.code == 2
    output = capsys.readouterr()
    assert "unexpected-private" not in output.out + output.err
    assert json.loads(output.out)["reason_code"] == "invalid_arguments"


@pytest.mark.parametrize("timeout", [0, -1, 3601, True, 1.5])
def test_invalid_time_limits_are_rejected_before_io(tmp_path, timeout):
    with pytest.raises(BackupError, match="invalid_timeout"):
        verify_backup(tmp_path / "missing", timeout_seconds=timeout)


def test_module_cli_round_trip_and_sanitized_argument_failures(tmp_path):
    app = configured(tmp_path)
    with TestClient(app) as client:
        store, _, _, _, _ = saved(client, app)
    backup = tmp_path / "snapshot.sqlite3"

    def run(*arguments):
        process = subprocess.run(
            [sys.executable, "-m", "testatlas.backup", *arguments],
            capture_output=True,
            text=True,
            check=False,
            cwd=tmp_path,
        )
        assert process.stderr == ""
        return process.returncode, json.loads(process.stdout)

    code, report = run(
        "create", "--database", str(store.path), "--output", str(backup), "--workers-stopped"
    )
    assert code == 0 and report["status"] == "created"
    code, checked = run("verify", "--database", str(backup))
    assert code == 0 and checked["sha256"] == report["sha256"]
    restored = tmp_path / "recovery.sqlite3"
    code, recovered = run(
        "restore",
        "--database",
        str(backup),
        "--output",
        str(restored),
        "--expected-sha256",
        checked["sha256"],
        "--workers-stopped",
    )
    assert code == 0 and recovered["requires_operator_review"]
    for arguments in (
        ("verify", "--database", str(backup), "--output", "do-not-echo"),
        ("create", "--database", str(backup)),
        (
            "create",
            "--database",
            str(backup),
            "--output",
            "do-not-echo",
            "--expected-sha256",
            "do-not-echo",
        ),
    ):
        code, error = run(*arguments)
        assert code == 2 and error == {"status": "blocked", "reason_code": "invalid_arguments"}


def test_mid_copy_database_failure_and_deadline_discard_partial_outputs(tmp_path, monkeypatch):
    from testatlas.services import database_backup as module

    app = configured(tmp_path)
    with TestClient(app) as client:
        store, _, _, _, _ = saved(client, app)
    original = digest(store.path)

    class InterruptedConnection(sqlite3.Connection):
        def backup(self, target, **kwargs):
            super().backup(target, **kwargs)
            raise sqlite3.OperationalError("private-error-payload")

    target = tmp_path / "partial.sqlite3"
    with monkeypatch.context() as scoped:
        scoped.setattr(
            module,
            "_read_only",
            lambda path: sqlite3.connect(
                path.as_uri() + "?mode=ro", uri=True, factory=InterruptedConnection
            ),
        )
        with pytest.raises(BackupError, match="^database_unavailable_or_invalid$"):
            snapshot(store.path, target)
    assert not target.exists() and not list(tmp_path.glob(".testatlas-backup-*"))
    assert digest(store.path) == original
    ticks = iter((0, 100))
    monkeypatch.setattr(module.time, "monotonic", lambda: next(ticks))
    with pytest.raises(BackupError, match="^backup_timeout$"):
        snapshot(store.path, target)
    assert not target.exists() and not list(tmp_path.glob(".testatlas-backup-*"))


def test_atomic_publication_does_not_overwrite_a_racing_creator(tmp_path, monkeypatch):
    from testatlas.services import database_backup as module

    app = configured(tmp_path)
    with TestClient(app) as client:
        store, _, _, _, _ = saved(client, app)
    target = tmp_path / "racing.sqlite3"
    original_link = module.os.link

    def race(source, destination):
        destination.write_bytes(b"created-by-another-operator")
        original_link(source, destination)

    monkeypatch.setattr(module.os, "link", race)
    with pytest.raises(BackupError, match="^destination_exists$"):
        snapshot(store.path, target)
    assert target.read_bytes() == b"created-by-another-operator"
    assert not list(tmp_path.glob(".testatlas-backup-*"))


def test_snapshot_verification_rejects_wal_and_changed_inputs(tmp_path, monkeypatch):
    from testatlas.services import database_backup as module

    app = configured(tmp_path)
    with TestClient(app) as client:
        store, _, _, _, _ = saved(client, app)
    with closing(sqlite3.connect(store.path)) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        with pytest.raises(BackupError, match="snapshot_not_standalone"):
            verify_backup(store.path)
    target = tmp_path / "snapshot.sqlite3"
    snapshot(store.path, target)
    original_digest = module._digest
    calls = 0

    def changed(path, deadline):
        nonlocal calls
        calls += 1
        return original_digest(path, deadline) if calls == 1 else "0" * 64

    monkeypatch.setattr(module, "_digest", changed)
    with pytest.raises(BackupError, match="source_changed"):
        verify_backup(target)
    calls = 0
    with pytest.raises(BackupError, match="source_changed"):
        snapshot(
            target,
            tmp_path / "not-restored.sqlite3",
            restore=True,
            expected_sha256=original_digest(target, module._deadline(60)),
        )
    assert not (tmp_path / "not-restored.sqlite3").exists()


def test_cli_interruption_has_fixed_output_and_no_traceback(tmp_path, capsys, monkeypatch):
    import testatlas.backup as cli

    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "verify_backup", interrupt)
    assert main(["verify", "--database", str(tmp_path / "do-not-echo")]) == 130
    output = capsys.readouterr()
    assert output.err == ""
    assert json.loads(output.out) == {"status": "blocked", "reason_code": "interrupted"}
