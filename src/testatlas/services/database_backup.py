"""Owner-scoped, portable PostgreSQL snapshots; no local database backend."""

import base64
import hashlib
import json
import os
import stat
import tempfile
import time
from pathlib import Path

import psycopg
from psycopg import sql

TABLES = (
    "run_plans",
    "preflights",
    "evidence_storage_policy",
    "sandbox_bindings",
    "reconciliations",
    "queue_worker_contacts",
    "execution_jobs",
    "worker_lease",
    "executions",
    "evidence",
    "evidence_retention_clocks",
    "evidence_purges",
    "source_analysis",
    "source_proposals",
    "failure_rankings",
    "artifact_links",
)
MAX_SNAPSHOT_BYTES = 2 * 1024**3


class BackupError(ValueError):
    pass


def _deadline(timeout_seconds):
    if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 3600:
        raise BackupError("invalid_timeout")
    return time.monotonic() + timeout_seconds


def _check(deadline):
    if time.monotonic() >= deadline:
        raise BackupError("backup_timeout")


def _read(source, deadline):
    info = source.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise BackupError("source_not_private")
    if info.st_size > MAX_SNAPSHOT_BYTES:
        raise BackupError("snapshot_too_large")
    raw = source.read_bytes()
    _check(deadline)
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("version") != 1:
        raise BackupError("unsupported_schema")
    if not isinstance(data.get("tables"), dict) or set(data["tables"]) != set(TABLES):
        raise BackupError("unsupported_schema")
    for entry in data["tables"].values():
        if not isinstance(entry, dict) or set(entry) != {"columns", "rows"}:
            raise BackupError("unsupported_schema")
        columns = entry["columns"]
        if (
            not isinstance(columns, list)
            or "owner_id" in columns
            or len(set(columns)) != len(columns)
        ):
            raise BackupError("unsupported_schema")
        if not all(isinstance(row, list) and len(row) == len(columns) for row in entry["rows"]):
            raise BackupError("unsupported_schema")
    return data, hashlib.sha256(raw).hexdigest()


def _report(data, digest):
    return {
        "status": "verified",
        "sha256": digest,
        "counts": {t: len(data["tables"][t]["rows"]) for t in TABLES},
        "requires_operator_review": True,
    }


def verify_backup(source: Path, *, timeout_seconds=60):
    try:
        data, digest = _read(source, _deadline(timeout_seconds))
        return _report(data, digest)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        if isinstance(exc, BackupError):
            raise
        raise BackupError("snapshot_unavailable_or_invalid") from None


def copy_database(
    source,
    destination,
    *,
    workers_stopped=False,
    restore=False,
    expected_sha256=None,
    timeout_seconds=60,
):
    if workers_stopped is not True:
        raise BackupError("workers_stopped_required")
    deadline = _deadline(timeout_seconds)
    temporary = None
    try:
        if restore:
            data, digest = _read(source, deadline)
            if not isinstance(expected_sha256, str) or digest != expected_sha256:
                raise BackupError("snapshot_checksum_mismatch")
            with destination._connect() as db:
                if any(
                    db.execute(
                        sql.SQL("SELECT 1 FROM {} LIMIT 1").format(sql.Identifier(t))
                    ).fetchone()
                    for t in TABLES
                ):
                    raise BackupError("destination_not_empty")
                for table in TABLES:
                    entry = data["tables"][table]
                    # Compare the real schema before admitting any untrusted snapshot columns.
                    actual = [
                        c.name
                        for c in db.execute(
                            sql.SQL("SELECT * FROM {} LIMIT 0").format(sql.Identifier(table))
                        ).description
                        if c.name != "owner_id"
                    ]
                    if entry["columns"] != actual:
                        raise BackupError("unsupported_schema")
                    query = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                        sql.Identifier(table),
                        sql.SQL(",").join(map(sql.Identifier, actual)),
                        sql.SQL(",").join(sql.Placeholder() for _ in actual),
                    )
                    for row in entry["rows"]:
                        _check(deadline)
                        if table == "evidence":
                            row = list(row)
                            row[actual.index("content")] = base64.b64decode(
                                row[actual.index("content")], validate=True
                            )
                        db.execute(query, row)
            return {**_report(data, digest), "status": "restored"}
        data = {"version": 1, "tables": {}}
        with source._connect(readonly=True) as db:
            for table in TABLES:
                _check(deadline)
                cursor = db.execute(sql.SQL("SELECT * FROM {}").format(sql.Identifier(table)))
                columns = [c.name for c in cursor.description if c.name != "owner_id"]
                rows = []
                for row in cursor:
                    _check(deadline)
                    values = list(row[:-1])
                    if table == "evidence":
                        values[columns.index("content")] = base64.b64encode(
                            values[columns.index("content")]
                        ).decode("ascii")
                    rows.append(values)
                data["tables"][table] = {"columns": columns, "rows": rows}
        raw = json.dumps(data, separators=(",", ":")).encode()
        if len(raw) > MAX_SNAPSHOT_BYTES:
            raise BackupError("snapshot_too_large")
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = destination.parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise BackupError("destination_directory_not_private")
        descriptor, name = tempfile.mkstemp(dir=destination.parent, prefix=".testatlas-backup-")
        temporary = Path(name)
        with os.fdopen(descriptor, "wb") as output:
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
        _check(deadline)
        os.link(temporary, destination)
        return {**_report(data, hashlib.sha256(raw).hexdigest()), "status": "created"}
    except FileExistsError:
        raise BackupError("destination_exists") from None
    except (OSError, psycopg.Error, ValueError, TypeError, KeyError) as exc:
        if isinstance(exc, BackupError):
            raise
        raise BackupError("database_unavailable_or_invalid") from None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
