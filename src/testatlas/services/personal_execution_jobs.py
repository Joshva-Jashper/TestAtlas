"""Read-only queue pages bound to one owned plan and PostgreSQL snapshot."""

from datetime import timedelta
from hashlib import sha256

from testatlas.domain.execution import ExecutionAttempt
from testatlas.domain.execution_job import ExecutionJob
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.services.execution_identity import validate_execution_identity


def execution_jobs(store, run_id, *, limit=20, before=None):
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("Job page size is unsupported.")
    with store._connect(readonly=True) as db:
        parent = db.execute(
            "SELECT id,created_at,payload FROM run_plans WHERE id=%s", (str(run_id),)
        ).fetchone()
        if parent is None:
            raise LookupError("Run not found.")
        plan = SavedRunPlan.model_validate_json(parent[2])
        if str(plan.run_id) != parent[0] or plan.created_at.isoformat() != parent[1]:
            raise ValueError("Stored plan identity mismatch.")
        digest = sha256(parent[2].encode()).hexdigest()
        select = (
            "SELECT j.id,j.run_id,j.commit_sha,j.created_at,j.status,j.attempt_id,"
            "j.cancel_requested,j.plan_sha256,e.id,e.created_at,e.payload "
            "FROM execution_jobs j LEFT JOIN executions e "
            "ON e.id=j.attempt_id AND e.run_id=j.run_id WHERE j.run_id=%s"
        )

        def decode(row):
            attempt = ExecutionAttempt.model_validate_json(row[10]) if row[10] else None
            job = ExecutionJob(
                job_id=row[0],
                run_id=row[1],
                commit_sha=row[2],
                created_at=row[3],
                status=row[4],
                attempt_id=row[5],
                cancel_requested=bool(row[6]),
                reason_code=attempt.reason_code
                if attempt
                else ("user_cancelled" if row[4] == "cancelled" else None),
                cleanup_confirmed=attempt.cleanup_confirmed if attempt else None,
            )
            if (
                str(job.job_id) != row[0]
                or job.run_id != plan.run_id
                or job.commit_sha != plan.inventory.commit_sha
                or row[7] != digest
                or job.created_at.utcoffset() != timedelta(0)
                or job.created_at.isoformat() != row[3]
                or row[6] not in (0, 1)
                or (job.status == "queued" and (job.attempt_id or job.cancel_requested))
                or (job.attempt_id is None and job.status not in ("queued", "cancelled"))
                or (job.status == "cancelled" and not job.cancel_requested and attempt is None)
            ):
                raise ValueError("Saved job identity is inconsistent.")
            if job.attempt_id is not None:
                if (
                    attempt is None
                    or str(job.attempt_id) != row[5]
                    or str(attempt.attempt_id) != row[8]
                    or attempt.events[0].occurred_at.isoformat() != row[9]
                    or attempt.status != job.status
                    or attempt.restricted_evidence
                    or job.status == "queued"
                ):
                    raise ValueError("Saved job execution is inconsistent.")
                validate_execution_identity(plan, attempt, job.attempt_id)
            return job

        values, cursor = [str(run_id)], ""
        if before is not None:
            anchor = db.execute(select + " AND j.id=%s", (str(run_id), str(before))).fetchone()
            if anchor is None:
                raise LookupError("Job cursor not found for this run.")
            decode(anchor)
            cursor = " AND (j.created_at < %s OR (j.created_at = %s AND j.id < %s))"
            values.extend((anchor[3], anchor[3], anchor[0]))
        values.append(limit + 1)
        rows = db.execute(
            select + cursor + " ORDER BY j.created_at DESC,j.id DESC LIMIT %s", values
        ).fetchall()
        jobs = [decode(row) for row in rows]
    return {
        "items": jobs[:limit],
        "next_before": jobs[limit - 1].job_id if len(jobs) > limit else None,
    }
