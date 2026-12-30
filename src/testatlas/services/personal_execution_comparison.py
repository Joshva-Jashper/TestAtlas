"""Compare two owned attempts and retention flags in one read-only snapshot."""

from testatlas.domain.execution import ExecutionAttempt
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.services.execution_comparisons import compare_executions
from testatlas.services.execution_identity import validate_execution_identity


def execution_comparison(store, run_id, attempt_id, baseline_attempt_id, *, baseline_run_id=None):
    with store._connect(readonly=True) as db:
        plans = {}

        def snapshot(parent_id, selected_id):
            if parent_id not in plans:
                row = db.execute(
                    "SELECT id,created_at,payload FROM run_plans WHERE id=%s", (str(parent_id),)
                ).fetchone()
                if row is None:
                    raise LookupError("Run not found.")
                plan = SavedRunPlan.model_validate_json(row[2])
                if (
                    plan.run_id != parent_id
                    or str(plan.run_id) != row[0]
                    or plan.created_at.isoformat() != row[1]
                ):
                    raise ValueError("Stored plan identity mismatch.")
                plans[parent_id] = plan
            plan = plans[parent_id]
            row = db.execute(
                "SELECT e.id,e.created_at,e.payload,p.attempt_id FROM executions e "
                "LEFT JOIN evidence_purges p ON p.attempt_id=e.id "
                "WHERE e.run_id=%s AND e.id=%s",
                (str(parent_id), str(selected_id)),
            ).fetchone()
            if row is None:
                raise LookupError("Execution not found.")
            attempt = ExecutionAttempt.model_validate_json(row[2])
            if (
                str(attempt.attempt_id) != row[0]
                or attempt.events[0].occurred_at.isoformat() != row[1]
            ):
                raise ValueError("Stored execution identity mismatch.")
            validate_execution_identity(plan, attempt, selected_id)
            return plan, attempt, row[3] is not None

        current_plan, current, current_expired = snapshot(run_id, attempt_id)
        before_plan, before, before_expired = snapshot(
            baseline_run_id or run_id, baseline_attempt_id
        )

    comparison = compare_executions(before_plan, before, current_plan, current)

    def personal_reference(item):
        return item.model_copy(
            update={
                "explanation_url": f"/api/v2/runs/{item.run_id}/executions/"
                f"{item.attempt_id}/explanation"
            }
        )

    def personal_tests(items, parent, attempt, expired):
        return tuple(
            item.model_copy(
                update={
                    "artifacts": ()
                    if expired
                    else tuple(
                        link.model_copy(
                            update={
                                "url": f"/api/v2/runs/{parent.run_id}/executions/"
                                f"{attempt.attempt_id}/artifacts/{link.artifact_id}"
                            }
                        )
                        for link in item.artifacts
                    )
                }
            )
            for item in items
        )

    return {
        "comparison": comparison.model_copy(
            update={
                "baseline": personal_reference(comparison.baseline),
                "current": personal_reference(comparison.current),
                "cases": tuple(
                    case.model_copy(
                        update={
                            "baseline": personal_tests(
                                case.baseline, before_plan, before, before_expired
                            ),
                            "current": personal_tests(
                                case.current, current_plan, current, current_expired
                            ),
                        }
                    )
                    for case in comparison.cases
                ),
            }
        ),
        "baseline_evidence_expired": before_expired,
        "current_evidence_expired": current_expired,
    }
