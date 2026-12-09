from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID, uuid4

import pytest
from test_execution import mixed_plan

from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent, StoredArtifact
from testatlas.domain.execution import TestOutcome as Outcome
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.services.execution_comparisons import compare_executions
from testatlas.services.failure_explanations import build_failure_report
from testatlas.services.run_store import RunPlanStore
from testatlas.web.execution_comparisons import comparison_document, history_html


def attempt(plan, statuses=None, *, identity=None, **updates):
    statuses = statuses or {case.test_id: "passed" for case in plan.tests}
    outcomes = tuple(
        Outcome(
            test_id=case.test_id,
            status=statuses[case.test_id],
            actual_http_status=case.expected_http_status
            if statuses[case.test_id] == "passed"
            else 500,
            expected_http_status=case.expected_http_status,
            duration_ms=10,
            body_visible=case.kind == "ui",
        )
        for case in plan.tests
        if statuses.get(case.test_id) is not None
    )
    return ExecutionAttempt(
        attempt_id=identity or uuid4(),
        run_id=plan.run_id,
        commit_sha=plan.inventory.commit_sha,
        events=(ExecutionEvent(phase="collecting"),),
        status="failed",
        reason_code="tests_not_passed",
        cleanup_confirmed=True,
        outcomes=outcomes,
        **updates,
    )


def another(plan):
    data = plan.model_dump()
    data["run_id"] = uuid4()
    data["inventory"]["commit_sha"] = "b" * 40
    data["setup"]["commit_sha"] = "b" * 40
    for index, case in enumerate(data["tests"]):
        case["test_id"] = sha256(str(index).encode()).hexdigest()[:24]
        case["title"] = "Renamed display title"
    return SavedRunPlan.model_validate(data)


@pytest.mark.parametrize(
    "old,new,category",
    [
        ("passed", "failed", "new_failure"),
        ("failed", "passed", "recovered"),
        ("failed", "failed", "still_failing"),
        ("passed", "passed", "still_passing"),
        ("skipped", "passed", "inconclusive"),
        ("failed", "skipped", "inconclusive"),
        (None, "failed", "inconclusive"),
        ("passed", None, "inconclusive"),
    ],
)
def test_observed_status_changes_match_definitions_across_ids_and_commits(old, new, category):
    before = mixed_plan()
    after = another(before)
    left = attempt(before, {case.test_id: old for case in before.tests})
    right = attempt(after, {case.test_id: new for case in after.tests})
    report = compare_executions(before, left, after, right)
    assert report.counts[category] == 2
    assert not report.same_commit and not report.setup_changed
    assert all(row.change == category for row in report.cases)
    assert all(
        (row.duration_change_ms == 0) == (category != "inconclusive") for row in report.cases
    )
    assert report.baseline.snapshot_digest != report.current.snapshot_digest


def test_changed_added_removed_and_ambiguous_checks_never_become_regressions():
    before = mixed_plan()
    after = another(before)
    changed = after.tests[0].model_copy(update={"expectation": "A different reviewed expectation"})
    after = SavedRunPlan.model_validate({**after.model_dump(), "tests": [changed, after.tests[1]]})
    report = compare_executions(
        before,
        attempt(before),
        after,
        attempt(after, {case.test_id: "failed" for case in after.tests}),
    )
    assert report.counts["definition_changed"] == 1 and report.counts["new_failure"] == 1
    assert (
        next(row for row in report.cases if row.change == "definition_changed").duration_change_ms
        is None
    )
    added = after.tests[1].model_copy(
        update={"module_id": "new-module", "test_id": "f" * 24, "path": "/new"}
    )
    after = SavedRunPlan.model_validate({**after.model_dump(), "tests": [after.tests[1], added]})
    report = compare_executions(before, attempt(before), after, attempt(after))
    assert report.counts["added"] == 1 and report.counts["removed"] == 1
    duplicate = after.tests[0].model_copy(update={"test_id": "e" * 24})
    after = SavedRunPlan.model_validate({**after.model_dump(), "tests": [*after.tests, duplicate]})
    report = compare_executions(before, attempt(before), after, attempt(after))
    ambiguous = next(row for row in report.cases if row.change == "ambiguous")
    assert len(ambiguous.current) == 2 and ambiguous.duration_change_ms is None


def test_definition_signature_includes_request_programs_and_auth_but_ignores_display_ids():
    from test_api_workflows import compiled

    before = compiled()
    after = another(before)
    report = compare_executions(before, attempt(before), after, attempt(after))
    assert report.counts["still_passing"] == 1
    flow = after.tests[0].api_workflow.model_dump()
    flow["steps"][0]["body"]["name"] = "changed-synthetic-input"
    test = {**after.tests[0].model_dump(), "api_workflow": flow}
    after = SavedRunPlan.model_validate({**after.model_dump(), "tests": [test]})
    assert (
        compare_executions(before, attempt(before), after, attempt(after)).counts[
            "definition_changed"
        ]
        == 1
    )


def test_setup_and_credential_profile_changes_are_reported_without_claiming_causation():
    before = mixed_plan()
    after = another(before)
    after = SavedRunPlan.model_validate(
        {**after.model_dump(), "setup": {**after.setup.model_dump(), "runtime_version": "22"}}
    )
    report = compare_executions(
        before, attempt(before), after, attempt(after, restricted_evidence=True)
    )
    assert report.setup_changed and report.credential_profile_changed
    assert report.counts["still_passing"] == 2
    assert any("credential values" in note for note in report.notes)


def test_private_evidence_links_use_each_exact_attempt_and_html_escapes_untrusted_data():
    before = mixed_plan()
    after = another(before)
    after = after.model_copy(
        update={
            "tests": (
                after.tests[0].model_copy(update={"title": '<img src=x onerror="bad">'}),
                after.tests[1],
            )
        }
    )
    left, right = attempt(before), attempt(after)
    artifact = StoredArtifact(
        artifact_id="a" * 32,
        relative_path=after.tests[0].test_id + "/page.png",
        size_bytes=1,
        sha256="b" * 64,
        media_type="image/png",
    )
    right = right.model_copy(update={"artifacts": (artifact,)})
    report = compare_executions(before, left, after, right)
    url = next(row.current[0].artifacts[0].url for row in report.cases if row.current[0].artifacts)
    assert (
        str(right.attempt_id) in url
        and str(after.run_id) in url
        and str(left.attempt_id) not in url
    )
    html = comparison_document(after, right, build_failure_report(after, right), comparison=report)
    assert "<img src=x" not in html and "&lt;img src=x" in html and url in html
    assert "Saved check definition" in html and "Duration difference" in html


def test_invalid_or_unobserved_executions_do_not_turn_into_passing_results():
    before = mixed_plan()
    left, right = attempt(before), attempt(before)
    with pytest.raises(ValueError):
        compare_executions(before, left, before, left)
    for poison in (
        right.model_copy(update={"run_id": uuid4()}),
        right.model_copy(update={"commit_sha": "f" * 40}),
        right.model_copy(update={"status": "running"}),
        right.model_copy(
            update={
                "outcomes": (
                    right.outcomes[0].model_copy(update={"expected_http_status": 201}),
                    *right.outcomes[1:],
                )
            }
        ),
        right.model_copy(update={"outcomes": (right.outcomes[0], right.outcomes[0])}),
        right.model_copy(
            update={"outcomes": (right.outcomes[0].model_copy(update={"test_id": "f" * 24}),)}
        ),
    ):
        with pytest.raises(ValueError):
            compare_executions(before, left, before, poison)
    other = before.model_copy(
        update={"inventory": before.inventory.model_copy(update={"repository": "another/repo"})}
    )
    with pytest.raises(ValueError):
        compare_executions(before, left, other, right)
    with pytest.raises(ValueError):
        compare_executions(
            before, left, before.model_copy(update={"suite_kind": "discovery"}), right
        )
    large = before.model_copy(
        update={
            "tests": tuple(
                before.tests[0].model_copy(update={"test_id": f"{index:024x}"})
                for index in range(26)
            )
        }
    )
    with pytest.raises(ValueError):
        compare_executions(before, left, large, right)
    empty = before.model_copy(update={"tests": ()})
    with pytest.raises(ValueError):
        compare_executions(before, left, empty, right)
    missing = right.model_copy(update={"outcomes": (), "reason_code": "worker_error"})
    assert compare_executions(before, left, before, missing).counts["inconclusive"] == 2


def test_history_pagination_has_stable_tie_breaks_and_survives_restart(tmp_path):
    plan = mixed_plan()
    store = RunPlanStore(tmp_path / "runs.sqlite3")
    store.save(plan)
    store.initialize_executions()
    event = ExecutionEvent(phase="collecting", occurred_at=datetime(2026, 1, 1, tzinfo=UTC))
    entries = [
        attempt(plan, identity=UUID(int=index)).model_copy(update={"events": (event,)})
        for index in range(1, 5)
    ]
    for item in entries:
        store.save_execution(item)
    page = store.list_executions(plan.run_id, limit=2)
    assert [entry.attempt_id.int for entry in page] == [4, 3]
    restarted = RunPlanStore(store.path)
    assert [
        entry.attempt_id.int
        for entry in restarted.list_executions(plan.run_id, before=page[-1].attempt_id)
    ] == [2, 1]
    with pytest.raises(LookupError):
        restarted.list_executions(uuid4(), before=page[0].attempt_id)
    with pytest.raises(ValueError):
        store.list_executions(plan.run_id, limit=52)
    assert "Compare with previous execution" in history_html(plan, list(reversed(entries)))
    assert "No execution attempts" in history_html(plan, [])
