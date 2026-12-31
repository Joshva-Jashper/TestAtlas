"""Review and atomically admit an immediate attempt without persisting its inputs."""

from hashlib import sha256

from testatlas.domain.execution import ExecutionAttempt
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.services.execution_identity import validate_execution_identity


class ExecutionReviewChanged(ValueError):
    pass


def read_execution_review(store, run_id):
    with store._connect(readonly=True) as db:
        row = db.execute(
            "SELECT id,created_at,payload FROM run_plans WHERE id=%s", (str(run_id),)
        ).fetchone()
        if row is None:
            raise LookupError("Run not found.")
        plan = SavedRunPlan.model_validate_json(row[2])
        if str(plan.run_id) != row[0] or plan.created_at.isoformat() != row[1]:
            raise ValueError("Saved plan identity is inconsistent.")
        latest = db.execute(
            "SELECT id,created_at,payload FROM executions WHERE run_id=%s "
            "ORDER BY created_at DESC,id DESC LIMIT 1",
            (str(run_id),),
        ).fetchone()
        attempt = ExecutionAttempt.model_validate_json(latest[2]) if latest else None
        if attempt is not None:
            if (
                str(attempt.attempt_id) != latest[0]
                or attempt.events[0].occurred_at.isoformat() != latest[1]
            ):
                raise ValueError("Saved attempt identity is inconsistent.")
            validate_execution_identity(plan, attempt, attempt.attempt_id)
        return plan, sha256(row[2].encode()).hexdigest(), attempt


def claim_reviewed_execution(store, plan, attempt, digest, latest_attempt_id):
    """A repeated or competing request cannot overwrite or replay a reviewed baseline."""
    if (
        attempt.run_id != plan.run_id
        or attempt.commit_sha != plan.inventory.commit_sha
        or attempt.status != "running"
        or sha256(plan.model_dump_json().encode()).hexdigest() != digest
    ):
        raise ExecutionReviewChanged("Execution review changed.")
    with store._connect() as db:
        saved = db.execute(
            "SELECT payload FROM run_plans WHERE id=%s", (str(plan.run_id),)
        ).fetchone()
        latest = db.execute(
            "SELECT id FROM executions WHERE run_id=%s ORDER BY created_at DESC,id DESC LIMIT 1",
            (str(plan.run_id),),
        ).fetchone()
        if (
            saved is None
            or sha256(saved[0].encode()).hexdigest() != digest
            or (latest[0] if latest else None)
            != (str(latest_attempt_id) if latest_attempt_id else None)
        ):
            raise ExecutionReviewChanged("Execution review changed.")
        db.execute("INSERT INTO worker_lease VALUES (1,%s)", (str(attempt.attempt_id),))
        db.execute(
            "INSERT INTO executions VALUES (%s,%s,%s,%s)",
            (
                str(attempt.attempt_id),
                str(plan.run_id),
                attempt.events[0].occurred_at.isoformat(),
                attempt.model_dump_json(),
            ),
        )
