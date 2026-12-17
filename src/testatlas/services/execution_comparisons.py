"""Match exact reviewed checks without treating changed requirements as regressions."""

import json
from collections import defaultdict
from hashlib import sha256
from typing import get_args

from testatlas.domain.execution import MAX_EXECUTION_TESTS
from testatlas.domain.execution_comparison import (
    CaseComparison,
    Change,
    ComparedTest,
    ExecutionComparison,
    ExecutionReference,
)
from testatlas.domain.failure_explanation import EvidenceLink
from testatlas.services.failure_explanations import build_failure_report, explanation_digest

_DEFINITION_FIELDS = {
    "kind",
    "path",
    "expectation",
    "expectation_basis",
    "expected_http_status",
    "requires_bearer",
    "response_shape",
    "query_params",
    "header_params",
    "path_params",
    "path_template",
    "ui_flow",
    "api_workflow",
    "discover_dom",
}


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def reference(plan, attempt):
    return ExecutionReference(
        run_id=plan.run_id,
        attempt_id=attempt.attempt_id,
        commit_sha=attempt.commit_sha,
        status=attempt.status,
        started_at=attempt.events[0].occurred_at,
        cleanup_confirmed=attempt.cleanup_confirmed,
        restricted_evidence=attempt.restricted_evidence,
        explanation_url=f"/api/v1/runs/{plan.run_id}/executions/{attempt.attempt_id}/explanation",
        snapshot_digest=explanation_digest(plan, attempt),
    )


def compare_executions(baseline_plan, baseline, current_plan, current):
    if (
        baseline_plan.inventory.repository.casefold()
        != current_plan.inventory.repository.casefold()
    ):
        raise ValueError("Comparisons require the same repository.")
    if baseline.attempt_id == current.attempt_id:
        raise ValueError("Choose two different executions.")
    for plan, attempt in ((baseline_plan, baseline), (current_plan, current)):
        if plan.suite_kind == "discovery" or attempt.status == "running":
            raise ValueError("Compare terminal functional executions only.")
        if not 1 <= len(plan.tests) <= MAX_EXECUTION_TESTS:
            raise ValueError("Comparison exceeds the supported functional suite size.")
        # Reuse the exact saved run/commit and unique included outcome-ID checks.
        build_failure_report(plan, attempt)
        definitions = {case.test_id: case for case in plan.tests}
        if any(
            outcome.expected_http_status != definitions[outcome.test_id].expected_http_status
            for outcome in attempt.outcomes
        ):
            raise ValueError("Stored outcome expectation does not match its saved check.")

    def group(plan, attempt):
        rows = defaultdict(list)
        outcomes = {outcome.test_id: outcome for outcome in attempt.outcomes}
        for case in plan.tests:
            definition = {
                "suite_kind": plan.suite_kind,
                **case.model_dump(mode="json", include=_DEFINITION_FIELDS),
            }
            links = tuple(
                EvidenceLink(
                    artifact_id=item.artifact_id,
                    path=item.relative_path,
                    url=f"/api/v1/runs/{plan.run_id}/executions/{attempt.attempt_id}/artifacts/{item.artifact_id}",
                    sha256=item.sha256,
                )
                for item in attempt.artifacts
                if item.relative_path.startswith(case.test_id + "/")
            )
            rows[(case.kind, case.module_id, case.path_template or case.path)].append(
                ComparedTest(
                    test_id=case.test_id,
                    title=case.title,
                    definition=definition,
                    definition_digest=digest(definition),
                    outcome=outcomes.get(case.test_id),
                    artifacts=links,
                )
            )
        return rows

    before, after = group(baseline_plan, baseline), group(current_plan, current)
    counts = dict.fromkeys(get_args(Change), 0)
    cases = []
    for key in sorted(before.keys() | after.keys()):
        left, right = tuple(before[key]), tuple(after[key])
        duration = None
        if len(left) > 1 or len(right) > 1:
            change = "ambiguous"
        elif not left:
            change = "added"
        elif not right:
            change = "removed"
        elif left[0].definition_digest != right[0].definition_digest:
            change = "definition_changed"
        elif (
            left[0].outcome is None
            or right[0].outcome is None
            or left[0].outcome.status == "skipped"
            or right[0].outcome.status == "skipped"
        ):
            change = "inconclusive"
        else:
            old, new = left[0].outcome, right[0].outcome
            change = {
                ("passed", "failed"): "new_failure",
                ("failed", "passed"): "recovered",
                ("passed", "passed"): "still_passing",
                ("failed", "failed"): "still_failing",
            }[(old.status, new.status)]
            duration = new.duration_ms - old.duration_ms
        counts[change] += 1
        cases.append(
            CaseComparison(
                kind=key[0],
                module_id=key[1],
                path=key[2],
                change=change,
                baseline=left,
                current=right,
                duration_change_ms=duration,
            )
        )

    def setup(plan):
        return plan.setup.model_dump(mode="json", exclude={"commit_sha", "evidence", "blockers"})

    return ExecutionComparison(
        repository=current_plan.inventory.repository,
        baseline=reference(baseline_plan, baseline),
        current=reference(current_plan, current),
        same_commit=baseline.commit_sha == current.commit_sha,
        setup_changed=setup(baseline_plan) != setup(current_plan),
        credential_profile_changed=baseline.restricted_evidence != current.restricted_evidence,
        counts=counts,
        cases=tuple(cases),
    )
