"""Offline operator recovery. The existing lease remains held until verified cleanup commits."""

import json
import re
from datetime import UTC, datetime, timedelta

from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
from testatlas.domain.preflight import PreflightAttempt, PreflightEvent


class ReconciliationRejected(ValueError):
    pass


class ReconciliationStore:
    def __init__(self, store):
        self.store = store
        store.initialize_executions()

    def bind(self, attempt_id, daemon_id, wall_seconds):
        if (
            not re.fullmatch(r"[A-Za-z0-9:_-]{1,200}", daemon_id)
            or type(wall_seconds) is not int
            or not 30 <= wall_seconds <= 1800
        ):
            raise ReconciliationRejected("daemon_identity_invalid")
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            lease = db.execute("SELECT owner FROM worker_lease WHERE slot=1").fetchone()
            if lease != (str(attempt_id),):
                raise ReconciliationRejected("worker_owner_changed")
            db.execute(
                "INSERT INTO sandbox_bindings VALUES (?, ?, ?)",
                (
                    str(attempt_id),
                    daemon_id,
                    (datetime.now(UTC) + timedelta(seconds=wall_seconds + 30)).isoformat(),
                ),
            )

    def target(self, attempt_id):
        with self.store._connect() as db:
            db.execute("BEGIN")
            lease = db.execute("SELECT owner FROM worker_lease WHERE slot=1").fetchone()
            binding = db.execute(
                "SELECT daemon_id,not_before FROM sandbox_bindings WHERE attempt_id=?",
                (str(attempt_id),),
            ).fetchone()
            execution = db.execute(
                "SELECT payload FROM executions WHERE id=?", (str(attempt_id),)
            ).fetchone()
            preflight = db.execute(
                "SELECT payload FROM preflights WHERE id=?", (str(attempt_id),)
            ).fetchone()
        if lease != (str(attempt_id),) or binding is None or bool(execution) == bool(preflight):
            raise ReconciliationRejected("recovery_target_unavailable")
        kind, payload = ("execution", execution[0]) if execution else ("preflight", preflight[0])
        attempt = (ExecutionAttempt if execution else PreflightAttempt).model_validate_json(payload)
        if (
            attempt.attempt_id != attempt_id
            or attempt.cleanup_confirmed
            or attempt.status in {"succeeded", "ready"}
        ):
            raise ReconciliationRejected("recovery_target_not_held")
        return dict(kind=kind, payload=payload, daemon_id=binding[0], not_before=binding[1])

    def finalize(self, attempt_id, target, digest, container_ids):
        model, event = (
            (ExecutionAttempt, ExecutionEvent)
            if target["kind"] == "execution"
            else (PreflightAttempt, PreflightEvent)
        )
        previous = model.model_validate_json(target["payload"])
        updated = model.model_validate(
            {
                **previous.model_dump(),
                "cleanup_confirmed": True,
                "status": "failed" if previous.status == "running" else previous.status,
                "reason_code": "worker_interrupted"
                if previous.status == "running"
                else previous.reason_code,
                "events": (*previous.events, event(phase="reconciled")),
            }
        )
        table = "executions" if target["kind"] == "execution" else "preflights"
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                f"SELECT payload FROM {table} WHERE id=?", (str(attempt_id),)
            ).fetchone()
            contacts = db.execute(
                "SELECT last_seen FROM queue_worker_contacts WHERE stopped=0"
            ).fetchall()
            if any(
                (datetime.now(UTC) - datetime.fromisoformat(contact[0])).total_seconds() <= 15
                for contact in contacts
            ):
                raise ReconciliationRejected("worker_contact_still_recent")
            lease = db.execute("SELECT owner FROM worker_lease WHERE slot=1").fetchone()
            binding = db.execute(
                "SELECT daemon_id,not_before FROM sandbox_bindings WHERE attempt_id=?",
                (str(attempt_id),),
            ).fetchone()
            if (
                row != (target["payload"],)
                or lease != (str(attempt_id),)
                or binding != (target["daemon_id"], target["not_before"])
            ):
                raise ReconciliationRejected("recovery_state_changed")
            db.execute(
                f"UPDATE {table} SET payload=? WHERE id=?",
                (updated.model_dump_json(), str(attempt_id)),
            )
            if table == "preflights":
                db.execute(
                    "UPDATE preflights SET status=? WHERE id=?", (updated.status, str(attempt_id))
                )
            else:
                db.execute(
                    "INSERT INTO evidence_retention_clocks VALUES (?, ?) "
                    "ON CONFLICT(attempt_id) DO UPDATE SET saved_at = excluded.saved_at",
                    (str(attempt_id), datetime.now(UTC).isoformat()),
                )
                db.execute(
                    "UPDATE execution_jobs SET status=? WHERE attempt_id=?",
                    (updated.status, str(attempt_id)),
                )
            audit = dict(
                attempt_id=str(attempt_id),
                kind=target["kind"],
                occurred_at=datetime.now(UTC).isoformat(),
                proof_digest=digest,
                previous_status=previous.status,
                previous_reason=previous.reason_code,
                removed_container_ids=container_ids,
                reason="orphan_cleanup_verified",
            )
            db.execute(
                "INSERT INTO reconciliations VALUES (?, ?)",
                (str(attempt_id), json.dumps(audit, sort_keys=True)),
            )
            db.execute("DELETE FROM worker_lease WHERE slot=1 AND owner=?", (str(attempt_id),))
        return audit
