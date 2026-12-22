"""Private SQLite snapshots. No application bootstrap, secrets, worker or Docker access."""

import hashlib
import os
import re
import sqlite3
import stat
import tempfile
import time
from contextlib import closing
from pathlib import Path

# A current initialized store is required. Extra tables are copied too, never filtered.
_REQUIRED = {
    "run_plans": {"id", "payload"},
    "preflights": {"id", "status", "payload"},
    "executions": {"id", "payload"},
    "evidence": {"attempt_id", "artifact_id", "content"},
    "worker_lease": {"slot", "owner"},
    "execution_jobs": {"id", "status"},
    "sandbox_bindings": {"attempt_id", "daemon_id", "not_before"},
    "reconciliations": {"attempt_id", "payload"},
    "artifact_links": {"link_id", "revoked_at"},
}


class BackupError(ValueError):
    """A fixed reason code, never SQLite messages, paths or private row contents."""


def _deadline(timeout_seconds):
    if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 3600:
        raise BackupError("invalid_timeout")
    return time.monotonic() + timeout_seconds


def _check_time(deadline):
    if time.monotonic() >= deadline:
        raise BackupError("backup_timeout")


def _private_source(path):
    try:
        info = path.lstat()
    except OSError:
        raise BackupError("source_unavailable") from None
    if not stat.S_ISREG(info.st_mode):
        raise BackupError("source_not_regular")
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise BackupError("source_not_private")
    return path.absolute()


def _digest(path, deadline):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            _check_time(deadline)
            digest.update(chunk)
    return digest.hexdigest()


def _inspect(connection, deadline, *, snapshot=False):
    _check_time(deadline)
    connection.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
    if snapshot and connection.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
        raise BackupError("snapshot_not_standalone")
    if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise BackupError("database_invalid")
    tables = {
        row[0] for row in connection.execute("SELECT name FROM sqlite_schema WHERE type='table'")
    }
    for table, required in _REQUIRED.items():
        if table not in tables or not required <= {
            row[1] for row in connection.execute(f"PRAGMA table_info({table})")
        }:
            raise BackupError("unsupported_schema")
    counts = {
        table: connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        for table in ("run_plans", "executions", "evidence", "artifact_links", "reconciliations")
    }
    pending = connection.execute(
        "SELECT count(*) FROM execution_jobs WHERE status IN ('queued','running')"
    ).fetchone()[0]
    leases = connection.execute("SELECT count(*) FROM worker_lease").fetchone()[0]
    active = (
        connection.execute("SELECT count(*) FROM preflights WHERE status='running'").fetchone()[0]
        + connection.execute(
            "SELECT count(*) FROM executions WHERE json_extract(payload,'$.status')='running'"
        ).fetchone()[0]
    )
    cleanup = connection.execute(
        "SELECT count(*) FROM (SELECT payload FROM executions UNION ALL "
        "SELECT payload FROM preflights) WHERE json_extract(payload,'$.cleanup_confirmed')=0"
    ).fetchone()[0]
    _check_time(deadline)
    return {
        "counts": counts,
        "pending_jobs": pending,
        "held_worker_slots": leases,
        "active_attempts": active,
        "unconfirmed_cleanup": cleanup,
        "requires_operator_review": bool(pending or leases or active or cleanup),
    }


def _read_only(path):
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)


def verify_backup(source: Path, *, timeout_seconds=60):
    deadline = _deadline(timeout_seconds)
    source = _private_source(source)
    try:
        digest = _digest(source, deadline)
        with closing(_read_only(source)) as connection:
            report = _inspect(connection, deadline, snapshot=True)
        if _digest(source, deadline) != digest:
            raise BackupError("source_changed")
        return {"status": "verified", "sha256": digest, **report}
    except (OSError, sqlite3.Error):
        _check_time(deadline)
        raise BackupError("database_unavailable_or_invalid") from None


def copy_database(
    source: Path,
    destination: Path,
    *,
    workers_stopped=False,
    restore=False,
    expected_sha256=None,
    timeout_seconds=60,
):
    if workers_stopped is not True:
        raise BackupError("workers_stopped_required")
    deadline = _deadline(timeout_seconds)
    source = _private_source(source)
    temporary = None
    try:
        if restore:
            if not isinstance(expected_sha256, str) or not re.fullmatch(
                "[0-9a-f]{64}", expected_sha256
            ):
                raise BackupError("expected_sha256_required")
            if _digest(source, deadline) != expected_sha256:
                raise BackupError("snapshot_checksum_mismatch")
        # The operator controls all ancestors. Never change an existing directory's permissions.
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        parent = destination.parent.lstat()
        if (
            not stat.S_ISDIR(parent.st_mode)
            or parent.st_uid != os.getuid()
            or parent.st_mode & 0o077
        ):
            raise BackupError("destination_directory_not_private")
        if destination.exists() or destination.is_symlink():
            raise BackupError("destination_exists")
        descriptor, filename = tempfile.mkstemp(prefix=".testatlas-backup-", dir=destination.parent)
        temporary = Path(filename)
        os.close(descriptor)
        with closing(_read_only(source)) as original, closing(sqlite3.connect(temporary)) as output:
            _inspect(original, deadline, snapshot=restore)

            def progress(_status, _remaining, _total):
                _check_time(deadline)

            original.backup(output, pages=256, progress=progress, sleep=0.05)
            output.execute("PRAGMA journal_mode=DELETE")
            report = _inspect(output, deadline, snapshot=True)
        if restore and _digest(source, deadline) != expected_sha256:
            raise BackupError("source_changed")
        digest = _digest(temporary, deadline)
        with temporary.open("rb") as stream:
            os.fsync(stream.fileno())
        _check_time(deadline)
        # Atomic no-replace publication: another creator can never be overwritten.
        os.link(temporary, destination)
        directory = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        return {
            "status": "restored" if restore else "created",
            "sha256": digest,
            **report,
            "requires_operator_review": restore or report["requires_operator_review"],
        }
    except FileExistsError:
        raise BackupError("destination_exists") from None
    except (OSError, sqlite3.Error):
        _check_time(deadline)
        raise BackupError("database_unavailable_or_invalid") from None
    finally:
        if temporary is not None:
            for suffix in ("", "-journal", "-wal", "-shm"):
                try:
                    Path(str(temporary) + suffix).unlink(missing_ok=True)
                except OSError:
                    raise BackupError("temporary_cleanup_failed") from None
