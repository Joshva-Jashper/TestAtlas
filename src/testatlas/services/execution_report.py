"""Read a single SQLite snapshot and project only offline-report metadata."""

import sqlite3
from collections import Counter
from contextlib import closing
from datetime import UTC
from pathlib import Path

from testatlas.domain.execution import ExecutionAttempt
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.services.failure_explanations import build_failure_report


def execution_report(path: Path, run_id, attempt_id):
    # One read transaction keeps plan, outcomes and retention observation consistent.
    # Do not initialize/migrate the database or read evidence BLOBs/grants here.
    connection = sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=5)
    with closing(connection) as db:
        db.execute("BEGIN")
        row = db.execute("SELECT payload FROM run_plans WHERE id=?", (str(run_id),)).fetchone()
        if row is None:
            raise LookupError("Run not found.")
        plan = SavedRunPlan.model_validate_json(row[0])
        row = db.execute(
            "SELECT payload FROM executions WHERE run_id=? AND id=?",
            (str(run_id), str(attempt_id)),
        ).fetchone()
        if row is None:
            raise LookupError("Execution not found.")
        attempt = ExecutionAttempt.model_validate_json(row[0])
        purged = (
            db.execute(
                "SELECT 1 FROM evidence_purges WHERE attempt_id=?", (str(attempt_id),)
            ).fetchone()
            is not None
        )
    if plan.run_id != run_id or attempt.attempt_id != attempt_id:
        raise ValueError("Snapshot identity mismatch")
    explanation = build_failure_report(plan, attempt)
    counts = Counter(outcome.status for outcome in attempt.outcomes)
    outcomes = {outcome.test_id: outcome for outcome in attempt.outcomes}
    cases = []
    for case, definition in zip(explanation.cases, plan.tests, strict=True):
        outcome = outcomes.get(case.test_id)
        if outcome and outcome.expected_http_status != definition.expected_http_status:
            raise ValueError("Stored expectation mismatch")
        cases.append(
            {
                "Check": case.title,
                "Test ID": case.test_id,
                "Kind": definition.kind,
                "Expectation basis": case.expectation_basis,
                "Recorded outcome": outcome.status if outcome else "not recorded",
                "Observation": case.summary,
                "Category": case.category,
                "Expected HTTP": definition.expected_http_status,
                "Actual HTTP": outcome.actual_http_status if outcome else None,
                "Duration (ms)": outcome.duration_ms if outcome else None,
            }
        )
    return {
        "identity": {
            "Repository": plan.inventory.repository,
            "Repository access": plan.repository_access,
            "Run": plan.run_id,
            "Attempt": attempt.attempt_id,
            "Commit": attempt.commit_sha,
            "Suite": plan.suite_kind,
            "Started at (UTC)": attempt.events[0].occurred_at.astimezone(UTC).isoformat(),
            "Status": attempt.status,
            "Reason": attempt.reason_code,
            "Container cleanup confirmed": attempt.cleanup_confirmed,
            "Safety hold": explanation.safety_hold,
            "Restricted evidence": attempt.restricted_evidence,
            "Source SHA-256": attempt.source_sha256,
            "Snapshot digest": explanation.digest,
            "Evidence retention": "purged" if purged else "no purge recorded",
        },
        "summary": explanation.summary,
        "counts": {
            **{key: counts[key] for key in ("passed", "failed", "skipped")},
            "not recorded": len(plan.tests) - len(attempt.outcomes),
        },
        "cases": cases,
        "artifacts": [
            {
                "Artifact ID": artifact.artifact_id,
                "Recorded path": artifact.relative_path,
                "Media type": artifact.media_type,
                "Recorded bytes": artifact.size_bytes,
                "Original SHA-256": artifact.sha256,
                "Retention": "purged" if purged else "no purge recorded",
            }
            for artifact in attempt.artifacts
        ],
    }
