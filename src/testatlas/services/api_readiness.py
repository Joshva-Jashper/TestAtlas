"""Bounded read-only storage observations for authenticated API deployment probes."""

import os
import sqlite3
import stat
import time
from contextlib import closing

from testatlas.services.evidence_storage import MAX_EVIDENCE_LIMIT_BYTES, MIN_EVIDENCE_LIMIT_BYTES

# Constant schema projections; no dynamic user SQL and no evidence/payload values.
_SCHEMA = {
    "run_plans": "id,created_at,payload",
    "preflights": "id,run_id,created_at,payload,status",
    "executions": "id,run_id,created_at,payload",
    "execution_jobs": (
        "id,run_id,commit_sha,plan_sha256,created_at,status,attempt_id,cancel_requested"
    ),
    "evidence": "attempt_id,artifact_id,content",
    "evidence_retention_clocks": "attempt_id,saved_at",
    "evidence_purges": "attempt_id,payload",
    "evidence_storage_policy": "slot,limit_bytes,revision",
    "artifact_links": (
        "link_id,run_id,attempt_id,artifact_id,claims_sha256,issued_at,expires_at,revoked_at"
    ),
    "worker_lease": "slot,owner",
    "queue_worker_contacts": "worker_id,last_seen,attempt_id,stopped",
    "sandbox_bindings": "attempt_id,daemon_id,not_before",
    "reconciliations": "attempt_id,payload",
    "source_analysis": "run_id,payload",
    "source_proposals": "run_id,payload",
    "failure_rankings": "run_id,attempt_id,payload",
}


def storage_readable(path):
    """No store initialization, write probe, count/scan, BLOB or network access."""
    deadline = time.monotonic() + 1
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            return False
        connection = sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=0.25)
        with closing(connection) as db:
            db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 100)
            db.execute("BEGIN")
            for table, columns in _SCHEMA.items():
                row = db.execute("SELECT type FROM sqlite_schema WHERE name=?", (table,)).fetchone()
                if row != ("table",):
                    return False
                # LIMIT 0 checks required column availability without loading row values.
                db.execute(f"SELECT {columns} FROM {table} LIMIT 0")
            db.execute("SELECT id FROM run_plans ORDER BY id LIMIT 1").fetchone()
            policy = db.execute(
                "SELECT limit_bytes,revision FROM evidence_storage_policy WHERE slot=1"
            ).fetchone()
            return (
                time.monotonic() < deadline
                and policy is not None
                and all(type(item) is int for item in policy)
                and MIN_EVIDENCE_LIMIT_BYTES <= policy[0] <= MAX_EVIDENCE_LIMIT_BYTES
                and policy[1] >= 0
            )
    except (OSError, sqlite3.Error):
        return False
