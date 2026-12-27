"""Bounded read-only storage observations for authenticated API deployment probes."""

import psycopg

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


def storage_readable(store):
    """Bounded PostgreSQL snapshot; no DDL, repair, leases, BLOB reads or workers."""
    try:
        with store._connect(readonly=True) as db:
            db.execute("SET LOCAL statement_timeout = '250ms'")
            for table, columns in _SCHEMA.items():
                db.execute(f"SELECT {columns} FROM {table} LIMIT 0")
            policy = db.execute(
                "SELECT limit_bytes,revision FROM evidence_storage_policy WHERE slot=1"
            ).fetchone()
            return (
                policy is not None
                and all(type(x) is int for x in policy)
                and (
                    MIN_EVIDENCE_LIMIT_BYTES <= policy[0] <= MAX_EVIDENCE_LIMIT_BYTES
                    and policy[1] >= 0
                )
            )
    except (OSError, psycopg.Error, RuntimeError):
        return False
