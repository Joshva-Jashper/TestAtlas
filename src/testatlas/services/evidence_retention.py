"""Explicit, exact-attempt evidence expiry with a reviewed proof and atomic audit."""

import json
import re
import secrets
from datetime import UTC, datetime, timedelta
from hashlib import sha256

from testatlas.domain.execution import ExecutionAttempt
from testatlas.domain.run_plan import SavedRunPlan


class RetentionRejected(ValueError):
    pass


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class EvidenceRetention:
    def __init__(self, store, *, clock=None):
        self.store = store
        self.clock = clock or (lambda: datetime.now(UTC))

    def _preview(self, db, attempt_id, days):
        if type(days) is not int or not 1 <= days <= 3650:
            raise RetentionRejected("retention_days_outside_profile")
        identity = str(attempt_id)
        if db.execute("SELECT 1 FROM evidence_purges WHERE attempt_id=?", (identity,)).fetchone():
            raise RetentionRejected("evidence_already_purged")
        row = db.execute("SELECT run_id,payload FROM executions WHERE id=?", (identity,)).fetchone()
        if row is None:
            raise RetentionRejected("execution_not_found")
        attempt = ExecutionAttempt.model_validate_json(row[1])
        if str(attempt.attempt_id) != identity or str(attempt.run_id) != row[0]:
            raise RetentionRejected("execution_identity_mismatch")
        if attempt.status == "running" or not attempt.cleanup_confirmed:
            raise RetentionRejected("terminal_cleanup_required")
        plan_row = db.execute("SELECT payload FROM run_plans WHERE id=?", (row[0],)).fetchone()
        plan = SavedRunPlan.model_validate_json(plan_row[0]) if plan_row else None
        if (
            plan is None
            or plan.run_id != attempt.run_id
            or plan.inventory.commit_sha != attempt.commit_sha
        ):
            raise RetentionRejected("saved_plan_mismatch")
        if (
            db.execute("SELECT 1 FROM worker_lease WHERE owner=?", (identity,)).fetchone()
            or db.execute(
                "SELECT 1 FROM execution_jobs WHERE attempt_id=? "
                "AND status IN ('queued','running')",
                (identity,),
            ).fetchone()
        ):
            raise RetentionRejected("execution_still_owned")
        stamp = db.execute(
            "SELECT saved_at FROM evidence_retention_clocks WHERE attempt_id=?", (identity,)
        ).fetchone()
        if stamp is None:
            raise RetentionRejected("retention_clock_unavailable")
        saved = datetime.fromisoformat(stamp[0])
        now = self.clock()
        dates = [saved, now, *(event.occurred_at for event in attempt.events)]
        if any(d.tzinfo is None or d.utcoffset() is None for d in dates):
            raise RetentionRejected("retention_clock_uncertain")
        if saved > now or any(e.occurred_at > saved for e in attempt.events):
            raise RetentionRejected("retention_clock_uncertain")
        if saved > now - timedelta(days=days):
            raise RetentionRejected("evidence_too_recent")
        metadata = {a.artifact_id: a for a in attempt.artifacts}
        rows = db.execute(
            "SELECT artifact_id,length(content) FROM evidence WHERE attempt_id=? "
            "ORDER BY artifact_id LIMIT 101",
            (identity,),
        ).fetchall()
        if not rows or len(metadata) != len(attempt.artifacts) or len(rows) != len(metadata):
            raise RetentionRejected("artifact_inventory_mismatch")
        for artifact_id, size in rows:
            artifact = metadata.get(artifact_id)
            if artifact is None or artifact.size_bytes != size:
                raise RetentionRejected("artifact_inventory_mismatch")
            content = db.execute(
                "SELECT content FROM evidence WHERE attempt_id=? AND artifact_id=?",
                (identity, artifact_id),
            ).fetchone()[0]
            if sha256(content).hexdigest() != artifact.sha256:
                raise RetentionRejected("artifact_integrity_mismatch")
        proof = dict(
            attempt_sha256=sha256(row[1].encode()).hexdigest(),
            saved_at=stamp[0],
            minimum_age_days=days,
            artifacts=[a.model_dump(mode="json") for a in attempt.artifacts],
        )
        return dict(
            attempt_id=identity,
            run_id=row[0],
            status="eligible",
            checked_at=now.isoformat(),
            minimum_age_days=days,
            terminal_saved_at=stamp[0],
            artifact_count=len(rows),
            bytes_to_remove=sum(r[1] for r in rows),
            proof_digest=digest(proof),
        )

    def preview(self, attempt_id, *, minimum_age_days=30):
        with self.store._connect() as db:
            db.execute("BEGIN")
            return self._preview(db, attempt_id, minimum_age_days)

    def apply(self, attempt_id, expected_digest, *, minimum_age_days=30):
        if not re.fullmatch(r"[0-9a-f]{64}", expected_digest or ""):
            raise RetentionRejected("reviewed_digest_required")
        with self.store._connect() as db:
            # Overwrite freed cells in the live SQLite database; backups are outside this operation.
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE")
            preview = self._preview(db, attempt_id, minimum_age_days)
            if not secrets.compare_digest(preview["proof_digest"], expected_digest):
                raise RetentionRejected("retention_preview_changed")
            removed = db.execute("DELETE FROM evidence WHERE attempt_id=?", (str(attempt_id),))
            if removed.rowcount != preview["artifact_count"]:
                raise RetentionRejected("artifact_inventory_changed")
            audit = {**preview, "status": "purged", "purged_at": preview["checked_at"]}
            db.execute(
                "INSERT INTO evidence_purges VALUES (?, ?)",
                (str(attempt_id), json.dumps(audit, sort_keys=True)),
            )
        return audit
