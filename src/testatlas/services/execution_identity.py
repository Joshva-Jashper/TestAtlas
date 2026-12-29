"""Bind saved execution observations to their exact plan and requested attempt."""


def validate_execution_identity(plan, attempt, expected_id):
    ids = [item.test_id for item in attempt.outcomes]
    known = {item.test_id: item for item in plan.tests}
    if (
        attempt.run_id != plan.run_id
        or attempt.attempt_id != expected_id
        or attempt.commit_sha != plan.inventory.commit_sha
        or len(ids) != len(set(ids))
        or not set(ids) <= known.keys()
        or (attempt.status == "succeeded" and set(ids) != known.keys())
        or any(
            item.expected_http_status != known[item.test_id].expected_http_status
            for item in attempt.outcomes
            if item.test_id in known
        )
        or len({a.artifact_id for a in attempt.artifacts}) != len(attempt.artifacts)
    ):
        raise ValueError("Saved execution identity is inconsistent.")
