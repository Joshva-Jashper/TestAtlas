import asyncio
from uuid import uuid4

import pytest
from pydantic_ai.models.test import TestModel
from test_execution import mixed_plan
from test_ui_flows import compiled_ui

from testatlas.ai.failure_planning import build_failure_agent, failure_context, prioritize_failures
from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
from testatlas.domain.execution import TestOutcome as Outcome
from testatlas.domain.failure_explanation import FailureSelection, HypothesisRanking, bind_rankings
from testatlas.services.failure_explanations import build_failure_report, compatible_ranking
from testatlas.services.run_store import RunPlanStore


def failed_attempt(plan=None, **updates):
    plan = plan or mixed_plan()
    attempt = ExecutionAttempt(
        attempt_id=uuid4(),
        run_id=plan.run_id,
        commit_sha=plan.inventory.commit_sha,
        status="failed",
        reason_code="tests_not_passed",
        cleanup_confirmed=True,
        events=(ExecutionEvent(phase="queued"), ExecutionEvent(phase="testing")),
        outcomes=(
            Outcome(
                test_id=plan.tests[0].test_id,
                status="failed",
                actual_http_status=500,
                error_code="assertion_failed",
                duration_ms=10,
            ),
        ),
    )
    return plan, attempt.model_copy(update=updates)


def report_and_choice():
    plan, attempt = failed_attempt()
    report = build_failure_report(plan, attempt)
    case = report.cases[0]
    observed = next(
        f.fact_id for f in report.facts if f.test_id == case.test_id and f.kind == "observation"
    )
    selection = FailureSelection(
        rankings=(
            HypothesisRanking(
                test_id=case.test_id,
                hypothesis_ids=(case.hypotheses[0].hypothesis_id,),
                evidence_ids=(observed,),
            ),
        )
    )
    return plan, attempt, report, selection


def test_failed_assumption_is_not_a_confirmed_defect_and_facts_have_valid_scope():
    plan, attempt = failed_attempt()
    report = build_failure_report(plan, attempt)
    case = report.cases[0]
    assert case.category == "unverified_expectation" and "HTTP 500" in case.summary
    assert "Confirm this assumption" in case.summary
    assert {h.certainty for h in case.hypotheses} == {"unconfirmed"}
    assert report.cases[1].status == "not_run"
    refs = {fact.fact_id for fact in report.facts}
    assert all(set(item.evidence_ids) <= refs for item in report.cases)
    assert build_failure_report(plan, attempt).digest == report.digest
    changed = attempt.model_copy(update={"reason_code": "other_reason"})
    assert build_failure_report(plan, changed).digest != report.digest


@pytest.mark.parametrize(
    "status,reason,words",
    [
        ("blocked", "execution_not_configured", "blocked"),
        ("timed_out", "execution_deadline", "deadline"),
        ("cancelled", "user_cancelled", "cancelled"),
        ("running", None, "still running"),
        ("failed", "runner_output_rejected", "No verified"),
        ("failed", "build_failed", "No verified"),
    ],
)
def test_setup_execution_and_interruption_are_not_application_verdicts(status, reason, words):
    plan, attempt = failed_attempt(status=status, reason_code=reason, outcomes=())
    report = build_failure_report(plan, attempt)
    assert words in report.summary
    assert all(case.status == "not_run" for case in report.cases)


def test_cleanup_failure_does_not_turn_passed_checks_into_app_failures():
    plan, attempt = failed_attempt()
    passed = Outcome(
        test_id=plan.tests[0].test_id, status="passed", actual_http_status=200, duration_ms=1
    )
    attempt = attempt.model_copy(
        update={
            "outcomes": (passed,),
            "cleanup_confirmed": False,
            "reason_code": "cleanup_unconfirmed",
        }
    )
    report = build_failure_report(plan, attempt)
    assert report.safety_hold and "Recorded checks passed" in report.summary
    assert report.cases[0].category == "matched_expectation"
    assert report.run_hypotheses[0].hypothesis_id == "cleanup_reconciliation"


@pytest.mark.parametrize(
    "updates,words",
    [
        ({"json_shape_matches": False, "json_error_path": "$/id:missing"}, "JSON response"),
        (
            {
                "ui_failed_step": "assertion:2:text",
                "ui_actions_completed": 4,
                "ui_assertions_passed": 1,
            },
            "assertion:2:text",
        ),
        ({"body_visible": False}, "not reported visible"),
        ({"error_code": "browser_or_request_error", "body_visible": None}, "request/browser"),
        ({"error_code": "assertion_failed", "body_visible": None}, "without a more specific"),
    ],
)
def test_structured_failure_details_are_reported_without_reading_artifact_content(updates, words):
    from test_contract_compilation import compiled

    plan = compiled() if "json_shape_matches" in updates else compiled_ui()
    outcome = Outcome(
        test_id=plan.tests[0].test_id,
        status="failed",
        actual_http_status=plan.tests[0].expected_http_status,
        duration_ms=1,
        **{"error_code": "assertion_failed", **updates},
    )
    _, attempt = failed_attempt(plan, outcomes=(outcome,))
    report = build_failure_report(plan, attempt)
    assert report.cases[0].category == (
        "request_or_runner_error"
        if updates.get("error_code") == "browser_or_request_error"
        else "documented_mismatch"
    )
    assert words in report.cases[0].summary
    assert (
        "artifact contents" not in failure_context(report).lower()
    )  # Raw artifacts are not included.
    if plan.tests[0].ui_flow is not None:
        assert plan.tests[0].ui_flow.actions[0].value not in failure_context(report)


def test_discovery_and_skipped_outcomes_are_not_functional_coverage():
    from test_browser_discovery import browser_bundle

    plan, attempt, _, _ = browser_bundle()
    report = build_failure_report(plan, attempt)
    assert "not functional" in report.summary and not report.cases[0].hypotheses
    plan, attempt = failed_attempt()
    outcome = attempt.outcomes[0].model_copy(update={"status": "skipped"})
    report = build_failure_report(plan, attempt.model_copy(update={"outcomes": (outcome,)}))
    assert report.cases[0].category == "skipped"
    with pytest.raises(ValueError):
        build_failure_report(plan, attempt.model_copy(update={"run_id": uuid4()}))
    with pytest.raises(ValueError):
        build_failure_report(plan, attempt.model_copy(update={"outcomes": attempt.outcomes * 2}))


def test_model_can_only_prioritize_included_hypotheses_with_observation_evidence():
    _, _, report, selection = report_and_choice()
    agent = build_failure_agent(TestModel(custom_output_args=selection.model_dump(mode="json")))
    ranking = asyncio.run(
        prioritize_failures(report, agent, provider="custom", model="any-exact-id")
    )
    assert ranking.rankings == selection.rankings and ranking.report_digest == report.digest
    assert compatible_ranking(report, ranking) == ranking
    assert (
        compatible_ranking(report, ranking.model_copy(update={"report_digest": "0" * 64})) is None
    )
    assert compatible_ranking(report, None) is None
    item = selection.rankings[0]
    for changes in (
        {"hypothesis_ids": ("invented_root_cause",)},
        {"evidence_ids": ("0" * 24,)},
        {"test_id": "0" * 24},
        {"evidence_ids": (report.cases[0].evidence_ids[0],)},
    ):
        invalid = FailureSelection(rankings=(item.model_copy(update=changes),))
        with pytest.raises(ValueError):
            bind_rankings(report, invalid, provider="test", model="test")
    with pytest.raises(ValueError):
        bind_rankings(
            report, FailureSelection(rankings=selection.rankings * 2), provider="x", model="x"
        )


def test_context_cap_privacy_and_atomic_stale_ranking_rejection(tmp_path):
    plan, attempt, report, selection = report_and_choice()
    ranking = bind_rankings(report, selection, provider="test", model="test")
    store = RunPlanStore(tmp_path / "runs.sqlite3")
    store.initialize_executions()
    store.initialize_failure_rankings()
    with pytest.raises(ValueError):
        store.save_failure_ranking(ranking)
    store.save(plan)
    store.save_execution(attempt)
    store.save_failure_ranking(ranking)
    assert store.get_failure_ranking(plan.run_id, attempt.attempt_id) == ranking
    store.save_execution(attempt.model_copy(update={"reason_code": "changed"}))
    with pytest.raises(ValueError):
        store.save_failure_ranking(ranking)
    assert store.get_failure_ranking(plan.run_id, uuid4()) is None
    oversized = report.model_copy(update={"facts": report.facts * 300})
    with pytest.raises(ValueError):
        failure_context(oversized)
    secret = report.facts[0].model_copy(update={"text": "sk-" + "private" * 10})
    with pytest.raises(ValueError):
        failure_context(report.model_copy(update={"facts": (secret,)}))


def test_unexpected_runner_metadata_is_not_reported_as_application_behavior():
    plan = compiled_ui()
    for changes in (
        {"json_shape_matches": False},
        {"ui_failed_step": "action:99:fill"},
        {"ui_failed_step": "action:1:click"},
    ):
        outcome = Outcome(
            test_id=plan.tests[0].test_id,
            status="failed",
            actual_http_status=200,
            duration_ms=1,
            error_code="assertion_failed",
            **changes,
        )
        _, attempt = failed_attempt(plan, outcomes=(outcome,))
        report = build_failure_report(plan, attempt)
        assert report.cases[0].category == "runner_metadata_mismatch"
    from testatlas.services.failure_explanations import valid_ui_stage

    assert valid_ui_stage(plan.tests[0], "action:1:fill")
    assert valid_ui_stage(plan.tests[0], "navigation")
    assert not valid_ui_stage(plan.tests[0], "unknown")
    assert not valid_ui_stage(
        next(case for case in mixed_plan().tests if case.kind == "api"), "navigation"
    )


def test_explanation_html_escapes_metadata_and_links_actual_private_artifacts():

    from test_execution import bundle_for

    from testatlas.web.failure_explanations import render_failure_explanation

    plan, attempt = failed_attempt()
    plan = plan.model_copy(
        update={
            "tests": (
                plan.tests[0].model_copy(update={"title": "<script>bad</script>"}),
                *plan.tests[1:],
            )
        }
    )
    bundle = bundle_for(plan, failed=True)
    attempt = attempt.model_copy(
        update={
            "outcomes": bundle.outcomes,
            "artifacts": tuple(metadata for metadata, _ in bundle.artifacts),
        }
    )
    report = build_failure_report(plan, attempt)
    html = render_failure_explanation(report, None, {"openai": None})
    assert "<script>bad</script>" not in html and "&lt;script&gt;bad&lt;/script&gt;" in html
    assert "#fact-" in html and "/artifacts/" in html and "unconfirmed" in html


def test_real_provider_adapter_accepts_failure_agent_without_key_in_model_context():
    import httpx
    from pydantic_ai.exceptions import ModelHTTPError

    from testatlas.ai.byok import provider_registry, source_agent_for
    from testatlas.ai.failure_planning import FailurePlanningRequest

    _, _, report, _ = report_and_choice()
    key = "dummy-failure-provider-key"
    seen = []

    def handle(request):
        seen.append(request)
        return httpx.Response(401, json={"error": {"message": "mock denial"}})

    request = FailurePlanningRequest(
        provider="openai",
        model="any-model",
        api_key=key,
        report_digest=report.digest,
        share_evidence_with_ai=True,
    )

    async def run():
        async with source_agent_for(
            request,
            provider_registry(),
            transport=httpx.MockTransport(handle),
            agent_builder=build_failure_agent,
        ) as agent:
            with pytest.raises(ModelHTTPError):
                await prioritize_failures(report, agent, provider="openai", model="any-model")

    asyncio.run(run())
    assert len(seen) == 1 and key in seen[0].headers["authorization"]
    assert key.encode() not in seen[0].content


@pytest.mark.parametrize(
    "reason,key",
    [
        ("private_source_unauthorized", "private_source_access"),
        ("private_source_rate_limited", "private_source_rate_limit"),
        ("private_source_deadline", "source_checkout"),
        ("private_source_unavailable", "source_checkout"),
        ("private_source_commit_invalid", "source_integrity"),
        ("private_source_tree_invalid", "source_integrity"),
        ("private_source_blob_invalid", "source_integrity"),
        ("private_source_binding_invalid", "source_integrity"),
        ("private_source_invalid", "source_integrity"),
        ("source_entry_limit", "source_profile"),
        ("source_size_limit", "source_profile"),
        ("source_path_invalid", "source_profile"),
        ("source_special_file", "source_profile"),
    ],
)
def test_private_checkout_blockers_explain_prerequisites_without_claiming_app_defects(reason, key):
    parent, _ = failed_attempt()
    parent = parent.model_copy(update={"repository_access": "private"})
    plan, attempt = failed_attempt(
        parent,
        status="blocked",
        reason_code=reason,
        outcomes=(),
        events=(ExecutionEvent(phase="checkout"),),
    )
    report = build_failure_report(plan, attempt)
    assert "application checks did not run" in report.summary
    assert [h.hypothesis_id for h in report.run_hypotheses] == [key]
    assert all(c.status == "not_run" for c in report.cases)
    assert all(h.evidence_ids and h.certainty == "unconfirmed" for h in report.run_hypotheses)
    assert not report.safety_hold
