"""Read-only, owner-scoped execution pages from a consistent PostgreSQL snapshot."""

from collections import Counter

from testatlas.domain.execution import ExecutionAttempt
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.services.execution_identity import validate_execution_identity


def execution_history(store, run_id, *, limit=20, before=None):
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("Execution page size is unsupported.")
    with store._connect(readonly=True) as db:
        row = db.execute(
            "SELECT id,created_at,payload FROM run_plans WHERE id=%s", (str(run_id),)
        ).fetchone()
        if row is None:
            raise LookupError("Run not found.")
        plan = SavedRunPlan.model_validate_json(row[2])
        if str(plan.run_id) != row[0] or plan.created_at.isoformat() != row[1]:
            raise ValueError("Stored plan identity mismatch.")

        def decode(row):
            attempt = ExecutionAttempt.model_validate_json(row[2])
            if (
                str(attempt.attempt_id) != row[0]
                or attempt.events[0].occurred_at.isoformat() != row[1]
            ):
                raise ValueError("Execution cursor identity mismatch.")
            validate_execution_identity(plan, attempt, attempt.attempt_id)
            return attempt

        values, cursor = [str(run_id)], ""
        if before is not None:
            anchor = db.execute(
                "SELECT id,created_at,payload FROM executions WHERE run_id=%s AND id=%s",
                (str(run_id), str(before)),
            ).fetchone()
            if anchor is None:
                raise LookupError("Execution cursor not found for this run.")
            decode(anchor)
            cursor = " AND (e.created_at < %s OR (e.created_at = %s AND e.id < %s))"
            values.extend((anchor[1], anchor[1], anchor[0]))
        values.append(limit + 1)
        rows = db.execute(
            "SELECT e.id,e.created_at,e.payload,p.attempt_id FROM executions e "
            "LEFT JOIN evidence_purges p ON p.attempt_id=e.id WHERE e.run_id=%s"
            + cursor
            + " ORDER BY e.created_at DESC,e.id DESC LIMIT %s",
            values,
        ).fetchall()
        attempts = [decode(row) for row in rows]
    items = []
    for row, attempt in zip(rows[:limit], attempts[:limit], strict=True):
        counts = Counter(outcome.status for outcome in attempt.outcomes)
        items.append(
            {
                "run_id": attempt.run_id,
                "attempt_id": attempt.attempt_id,
                "commit_sha": attempt.commit_sha,
                "started_at": attempt.events[0].occurred_at,
                "status": attempt.status,
                "reason_code": attempt.reason_code,
                "cleanup_confirmed": attempt.cleanup_confirmed,
                "evidence_expired": row[3] is not None,
                "counts": {
                    **{status: counts[status] for status in ("passed", "failed", "skipped")},
                    "not_recorded": len(plan.tests) - len(attempt.outcomes),
                },
            }
        )
    return {
        "items": items,
        "next_before": attempts[limit - 1].attempt_id if len(attempts) > limit else None,
    }
