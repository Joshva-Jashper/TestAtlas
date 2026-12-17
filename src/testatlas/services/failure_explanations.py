"""Explain structured execution evidence without reading artifact contents."""

import json
import re
from hashlib import sha256

from testatlas.domain.api_workflow import valid_api_stage
from testatlas.domain.failure_explanation import (
    CaseExplanation,
    EvidenceFact,
    EvidenceLink,
    FailureReport,
    Hypothesis,
)

_OPTIONS = {
    "synthetic_header_inputs": (
        "Synthetic header inputs",
        "Schema-valid header values may not identify a supported API version "
        "or application context.",
        (
            "Review the saved non-credential headers and application requirements before "
            "treating the response mismatch as an application defect.",
        ),
    ),
    "evidence_storage": (
        "Evidence storage quota",
        "The verified result bundle could not be committed within the stored-evidence quota.",
        (
            "Review stored evidence usage, raise the owner-configured limit or use the reviewed "
            "retention procedure for eligible old evidence, then request a new execution. "
            "No partial artifact bundle or verified test verdict was saved for this attempt.",
        ),
    ),
    "private_source_access": (
        "Private source access",
        "GitHub did not authorize access to the pinned source; application checks did not run.",
        (
            "Retry with a fresh token restricted to this repository and Contents read access; "
            "confirm that the pinned commit is still accessible. A missing repository or commit "
            "can produce the same response as insufficient permissions.",
        ),
    ),
    "private_source_rate_limit": (
        "GitHub source rate limit",
        "GitHub limited the checkout requests; application checks did not run.",
        ("Wait for GitHub's rate limit to reset before retrying with request-only access.",),
    ),
    "source_checkout": (
        "Source checkout unavailable",
        "The worker could not finish a verified source checkout; application checks did not run.",
        (
            "Check GitHub availability and the pinned commit, then retry. The private checkout "
            "deadline is 30 seconds; a retry requires fresh request-only credentials.",
        ),
    ),
    "source_integrity": (
        "Source verification failed",
        "The source response did not pass identity, tree or file verification.",
        (
            "Inspect the saved reason code and retry from the pinned commit. Do not bypass "
            "verification or treat this as an application test failure.",
        ),
    ),
    "source_profile": (
        "Unsupported source snapshot",
        "Checkout exceeded source limits or contained unsupported paths or special files.",
        (
            "Review the checkout size limits and repository tree. Private checkout supports 256 "
            "regular files, 2 MiB per file and 16 MiB total; symlinks and submodules are rejected.",
        ),
    ),
    "synthetic_path_inputs": (
        "Synthetic path inputs",
        "Schema-valid identifiers may not exist in the target application.",
        (
            "Review saved path values and target data before treating this "
            "as an application defect.",
        ),
    ),
    "synthetic_query_inputs": (
        "Synthetic query inputs",
        "Schema-valid synthetic values may not identify valid application data or state.",
        (
            "Review the saved query values and target data before treating this "
            "as an application defect.",
        ),
    ),
    "worker_interruption": (
        "Worker interruption",
        "The interrupted worker did not commit verified test outcomes.",
        ("Review the recovery audit and worker health before requesting a new execution.",),
    ),
    "redis_dependency": (
        "Redis dependency readiness",
        "The declared Redis runtime or readiness could not be verified.",
        (
            "Check the exact Redis version in the declaration and approved worker image; "
            "review loopback readiness and available sandbox resources.",
        ),
    ),
    "api_resource_cleanup": (
        "Resource cleanup response",
        "The declared DELETE cleanup response did not meet its selected expectation.",
        (
            "Review the resource endpoint, authorization and expected DELETE statuses; "
            "confirm remaining state in the disposable application.",
        ),
    ),
    "worker_configuration": (
        "Worker configuration",
        "The run is blocked by execution prerequisites.",
        ("Review the recorded blocker and configure a dedicated worker or supported setup.",),
    ),
    "setup_or_dependencies": (
        "Application setup or dependencies",
        "Setup did not produce verified test results.",
        ("Review the last setup phase, declared scripts and offline dependency availability.",),
    ),
    "runner_or_evidence": (
        "Runner or evidence problem",
        "Execution infrastructure or result validation needs investigation.",
        (
            "Inspect worker health and recorded phase history before "
            "interpreting application behavior.",
        ),
    ),
    "cleanup_reconciliation": (
        "Cleanup must be reconciled",
        "The worker has not confirmed cleanup; this is not an application verdict.",
        ("Reconcile leftover resources and the worker lease before attempting another execution.",),
    ),
    "deadline_or_environment": (
        "Deadline or environment",
        "The run exceeded its recorded wall-clock limit.",
        (
            "Review readiness, resource limits and the last recorded phase; "
            "do not assume flakiness.",
        ),
    ),
    "test_assumption": (
        "Unverified expectation or test definition",
        "The failing expectation is an assumption rather than a documented requirement.",
        (
            "Confirm the intended behavior, served path, test data and "
            "locator before reporting a defect.",
        ),
    ),
    "application_difference": (
        "Possible application behavior difference",
        "Application behavior may differ from the selected expectation; the cause is unconfirmed.",
        ("Reproduce in the same application state and compare with the reviewed requirement.",),
    ),
    "contract_or_test_definition": (
        "Contract or test definition",
        "The contract, selected operation, schema or locator may not match this deployed state.",
        ("Check the pinned contract version, route prefix, fixtures and exact test definition.",),
    ),
    "state_or_timing": (
        "Page state or timing",
        "The control may be absent, ambiguous, not editable, or in a different render state.",
        (
            "Open the private trace and screenshot at the recorded failed "
            "step; compare the locator and page state.",
        ),
    ),
    "request_or_browser": (
        "Request or browser environment",
        "The runner reported a request/browser error without a verified underlying cause.",
        ("Review app readiness, route accessibility, browser dependencies and the private trace.",),
    ),
}


def explanation_digest(plan, attempt):
    data = {
        "version": "1",
        "plan": plan.model_dump(mode="json"),
        "attempt": attempt.model_dump(mode="json"),
    }
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def build_failure_report(plan, attempt):
    if attempt.run_id != plan.run_id or attempt.commit_sha != plan.inventory.commit_sha:
        raise ValueError("Explanation requires the exact saved run and commit.")
    definitions = {test.test_id: test for test in plan.tests}
    ids = [outcome.test_id for outcome in attempt.outcomes]
    if len(ids) != len(set(ids)) or not set(ids) <= definitions.keys():
        raise ValueError("Explanation outcome identity mismatch.")
    digest, facts = explanation_digest(plan, attempt), []

    def fact(key, kind, pointer, text, test_id=None):
        identity = sha256((digest + key).encode()).hexdigest()[:24]
        facts.append(
            EvidenceFact(fact_id=identity, test_id=test_id, kind=kind, pointer=pointer, text=text)
        )
        return identity

    def options(keys, evidence_ids):
        return tuple(
            Hypothesis(
                hypothesis_id=key,
                title=_OPTIONS[key][0],
                description=_OPTIONS[key][1],
                checks=_OPTIONS[key][2],
                evidence_ids=evidence_ids,
            )
            for key in keys
        )

    phase = attempt.events[-1].phase
    execution = fact(
        "execution",
        "execution",
        "/status",
        f"Status {attempt.status}; reason {attempt.reason_code or 'none'}; "
        f"last recorded phase {phase}.",
    )
    cleanup = fact(
        "cleanup",
        "execution",
        "/cleanup_confirmed",
        f"Cleanup confirmed: {str(attempt.cleanup_confirmed).lower()}.",
    )
    hold = attempt.status not in {"running"} and not attempt.cleanup_confirmed
    root_keys = []
    if hold:
        root_keys.append("cleanup_reconciliation")
    if attempt.status == "blocked":
        summary = "Execution was blocked; no application defect can be inferred."
        checkout_key = (
            {
                "private_source_unauthorized": "private_source_access",
                "private_source_rate_limited": "private_source_rate_limit",
                "private_source_deadline": "source_checkout",
                "private_source_unavailable": "source_checkout",
                "private_source_invalid": "source_integrity",
                "private_source_binding_invalid": "source_integrity",
                "private_source_commit_invalid": "source_integrity",
                "private_source_tree_invalid": "source_integrity",
                "private_source_blob_invalid": "source_integrity",
                "source_entry_limit": "source_profile",
                "source_size_limit": "source_profile",
                "source_path_invalid": "source_profile",
                "source_special_file": "source_profile",
            }.get(attempt.reason_code)
            if plan.repository_access == "private" and phase == "checkout"
            else None
        )
        if attempt.reason_code == "evidence_storage_limit":
            root_keys.append("evidence_storage")
            summary = (
                "Evidence storage quota blocked result persistence; no verified verdict was saved."
            )
        else:
            root_keys.append(checkout_key or "worker_configuration")
        if checkout_key:
            summary = "Source checkout was blocked; application checks did not run."
    elif attempt.status == "timed_out":
        summary = "The execution deadline was exceeded; unfinished checks are not verified."
        root_keys.append("deadline_or_environment")
    elif attempt.status == "cancelled":
        summary = "Execution was cancelled; unfinished checks are not verified."
    elif attempt.status == "running":
        summary = "Execution is still running; this explanation is a changing snapshot."
    elif (
        attempt.reason_code == "worker_interrupted"
        and not attempt.outcomes
        and attempt.cleanup_confirmed
    ):
        summary = (
            "Worker interruption left no verified test outcomes. "
            "Cleanup was reconciled; no application defect can be inferred."
        )
        root_keys.append("worker_interruption")
    elif (
        attempt.status == "failed"
        and not attempt.outcomes
        and attempt.reason_code
        in {
            "redis_runtime_unavailable",
            "redis_version_mismatch",
            "redis_start_failed",
            "redis_readiness_failed",
        }
    ):
        summary = (
            "The worker could not verify the declared Redis dependency; "
            "application checks did not run."
        )
        root_keys.append("redis_dependency")
    elif attempt.status == "failed" and not attempt.outcomes:
        summary = "No verified test outcomes were recorded for the failed execution."
        root_keys.append(
            "runner_or_evidence"
            if attempt.reason_code
            in {"runner_output_rejected", "worker_error", "cleanup_unconfirmed"}
            else "setup_or_dependencies"
        )
    elif (
        attempt.status == "failed"
        and attempt.outcomes
        and all(outcome.status == "passed" for outcome in attempt.outcomes)
    ):
        summary = "Recorded checks passed, but execution did not finish successfully."
        root_keys.append("runner_or_evidence")
    elif plan.suite_kind == "discovery":
        summary = (
            "Browser inspection recorded page observations; these are not functional test passes."
        )
    elif attempt.status == "succeeded":
        summary = (
            "The recorded checks met their expectations; this does not establish complete coverage."
        )
    else:
        summary = (
            "Recorded checks did not all pass; inspect each observation and expectation basis."
        )
    if attempt.restricted_evidence:
        summary += " Credential-protected execution: raw captures are omitted."
    if hold:
        summary += " Cleanup requires reconciliation before retrying."
    outcomes = {outcome.test_id: (index, outcome) for index, outcome in enumerate(attempt.outcomes)}
    cases = []
    for index, case in enumerate(plan.tests):
        refs = [
            fact(
                case.test_id + "expected",
                "expectation",
                f"/tests/{index}",
                f"Expected HTTP {case.expected_http_status}; basis "
                f"{case.expectation_basis}. {case.expectation[:600]}",
                case.test_id,
            )
        ]
        category, text, keys, status = (
            "not_run",
            "No verified outcome was recorded for this check.",
            [],
            "not_run",
        )
        if case.test_id in outcomes:
            position, outcome = outcomes[case.test_id]
            status = outcome.status
            refs.append(
                fact(
                    case.test_id + "observed",
                    "observation",
                    f"/outcomes/{position}",
                    f"Reported {status}; HTTP {outcome.actual_http_status}; "
                    f"visible body {outcome.body_visible}; "
                    f"error category {outcome.error_code or 'none'}; duration "
                    f"{outcome.duration_ms} ms.",
                    case.test_id,
                )
            )
            if plan.suite_kind == "discovery":
                category = "inspection_observation"
                text = (
                    f"Browser inspection {status}; captured controls: "
                    f"{outcome.dom_controls_found}. "
                    "No functional input behavior was tested."
                )
                if status == "failed":
                    keys = ["request_or_browser", "state_or_timing"]
            elif status == "passed":
                category, text = "matched_expectation", "This check met its recorded expectation."
            elif status == "skipped":
                category, text = (
                    "skipped",
                    "The runner skipped this check; behavior was not verified.",
                )
            else:
                category = (
                    "unverified_expectation"
                    if case.expectation_basis == "assumption"
                    else "documented_mismatch"
                )
                keys = (
                    ["test_assumption"]
                    if case.expectation_basis == "assumption"
                    else ["contract_or_test_definition"]
                )
                if case.api_workflow is not None:
                    stopped = outcome.api_failed_step or (
                        "cleanup"
                        if outcome.api_cleanup_status == "failed"
                        else "an unrecorded step"
                    )
                    text = (
                        f"API workflow stopped at {stopped}; "
                        f"completed {outcome.api_steps_completed} steps; "
                        f"last request HTTP {outcome.api_last_http_status}; "
                        f"cleanup response {outcome.api_cleanup_status} "
                        f"(HTTP {outcome.api_cleanup_http_status})."
                    )
                    refs.append(
                        fact(
                            case.test_id + "workflow",
                            "observation",
                            f"/outcomes/{position}",
                            text + " Response bodies and captured resource IDs "
                            "are not structured evidence.",
                            case.test_id,
                        )
                    )
                    if outcome.api_failed_step is not None and not valid_api_stage(
                        case, outcome.api_failed_step
                    ):
                        category = "runner_metadata_mismatch"
                        keys.append("runner_or_evidence")
                    else:
                        keys.append("application_difference")
                    if outcome.api_cleanup_status == "failed":
                        keys.append("api_resource_cleanup")
                elif (
                    outcome.actual_http_status is not None
                    and outcome.actual_http_status != case.expected_http_status
                ):
                    text = (
                        f"Observed HTTP {outcome.actual_http_status}; "
                        f"expected HTTP {case.expected_http_status}."
                    )
                    keys.append("application_difference")
                elif outcome.json_shape_matches is False:
                    text = "The JSON response did not satisfy the selected shape/response check."
                    if case.response_shape is None:
                        category = "runner_metadata_mismatch"
                        text = (
                            "The runner reported a JSON-shape failure "
                            "for a check without a JSON shape."
                        )
                    refs.append(
                        fact(
                            case.test_id + "json",
                            "observation",
                            f"/outcomes/{position}/json_error_path",
                            "Recorded JSON failure path: "
                            + (outcome.json_error_path or "unavailable")
                            + ".",
                            case.test_id,
                        )
                    )
                    keys.append(
                        "application_difference"
                        if case.response_shape is not None
                        else "runner_or_evidence"
                    )
                elif outcome.ui_failed_step:
                    text = f"UI execution did not complete at {outcome.ui_failed_step}."
                    refs.append(
                        fact(
                            case.test_id + "ui",
                            "observation",
                            f"/outcomes/{position}/ui_failed_step",
                            f"Failed step {outcome.ui_failed_step}; completed "
                            f"{outcome.ui_steps_completed} journey steps; "
                            f"{outcome.ui_actions_completed} actions; "
                            f"passed {outcome.ui_assertions_passed} assertions. Actual "
                            f"text/values are not in structured evidence.",
                            case.test_id,
                        )
                    )
                    if not valid_ui_stage(case, outcome.ui_failed_step):
                        category = "runner_metadata_mismatch"
                        text = "The recorded UI stage does not match the saved test definition."
                        keys.append("runner_or_evidence")
                    else:
                        keys.append("state_or_timing")
                elif case.kind == "ui" and outcome.body_visible is False:
                    text = "The page body was not reported visible."
                    keys.append("state_or_timing")
                elif outcome.error_code in {"browser_or_request_error", "runner_error"}:
                    category, text = (
                        "request_or_runner_error",
                        "The request/browser or runner reported an error; the underlying "
                        "cause is unverified.",
                    )
                    keys.append("request_or_browser")
                else:
                    text = (
                        "The runner reported a failed check "
                        "without a more specific structured mismatch."
                    )
                    keys.append("runner_or_evidence")
                if case.header_params:
                    keys.append("synthetic_header_inputs")
                    text += " Header inputs are synthetic; their business validity needs review."
                if case.path_params:
                    keys.append("synthetic_path_inputs")
                    text += " Path inputs are synthetic; the selected resource may not exist."
                if case.query_params:
                    keys.append("synthetic_query_inputs")
                    text += " Query inputs are synthetic; their business validity needs review."
                if case.expectation_basis == "assumption":
                    text += " Confirm this assumption before treating the mismatch as a defect."
        artifacts = tuple(
            EvidenceLink(
                artifact_id=item.artifact_id,
                path=item.relative_path,
                url=f"/api/v1/runs/{plan.run_id}/executions/{attempt.attempt_id}/artifacts/{item.artifact_id}",
                sha256=item.sha256,
            )
            for item in attempt.artifacts
            if item.relative_path.startswith(case.test_id + "/")
        )
        if artifacts:
            refs.append(
                fact(
                    case.test_id + "artifacts",
                    "artifact",
                    "/artifacts",
                    "Private artifacts were recorded; their contents have not been analyzed.",
                    case.test_id,
                )
            )
        cases.append(
            CaseExplanation(
                test_id=case.test_id,
                title=case.title,
                status=status,
                category=category,
                summary=text,
                expectation_basis=case.expectation_basis,
                evidence_ids=tuple(refs),
                hypotheses=options(keys, tuple(refs)),
                artifacts=artifacts,
            )
        )
    return FailureReport(
        run_id=plan.run_id,
        attempt_id=attempt.attempt_id,
        commit_sha=attempt.commit_sha,
        digest=digest,
        status=attempt.status,
        summary=summary,
        safety_hold=hold,
        facts=tuple(facts),
        run_hypotheses=options(root_keys, (execution, cleanup)),
        cases=tuple(cases),
    )


def compatible_ranking(report, ranking):
    from testatlas.domain.failure_explanation import FailureSelection, bind_rankings

    if ranking is None or ranking.report_digest != report.digest:
        return None
    try:
        bind_rankings(
            report,
            FailureSelection(rankings=ranking.rankings),
            provider=ranking.provider,
            model=ranking.model,
        )
    except ValueError:
        return None
    return ranking


def valid_ui_stage(case, stage):
    if case.kind != "ui":
        return False
    if stage == "navigation":
        return True
    match = re.fullmatch(r"(action|assertion|step):([1-9][0-9]?):([a-z_]+)", stage)
    if match is None or case.ui_flow is None:
        return False
    kind, index, operation = match.groups()
    if kind == "step":
        items = case.ui_flow.steps
        return (
            int(index) <= len(items)
            and (
                getattr(items[int(index) - 1], "action", None)
                or getattr(items[int(index) - 1], "assertion", None)
            )
            == operation
        )
    if case.ui_flow.steps:
        return False
    items = case.ui_flow.actions if kind == "action" else case.ui_flow.assertions
    return int(index) <= len(items) and getattr(items[int(index) - 1], kind) == operation
