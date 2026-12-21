import ast
import json
from urllib.parse import urlsplit

import pytest
from test_execution import pack
from test_ui_flows import analyzed

from testatlas.domain.run_plan import SavedRunPlan
from testatlas.domain.ui_flow import UiAssertion
from testatlas.sandbox.evidence import EvidenceRejected, validate_evidence
from testatlas.services.failure_explanations import build_failure_report, valid_ui_stage
from testatlas.services.smoke_suite import _TEST_SOURCE
from testatlas.services.test_compilation import (
    CompilationBlocked,
    CompilationRequest,
    compile_case,
    compile_plan,
    proposal_digest,
)

LOCATOR = {"by": "role", "role": "checkbox", "name": "Agree"}


def checked_flow(state=True, ordered=False):
    action = {"action": "check" if state else "uncheck", "locator": LOCATOR}
    assertion = {"assertion": "checked", "locator": LOCATOR, "checked": state}
    return {
        "id": "agreement",
        "title": "Verify checkbox state",
        "path": "/",
        **(
            {"steps": [action, assertion]}
            if ordered
            else {"actions": [action], "assertions": [assertion]}
        ),
    }


def checked_plan(state=True, ordered=False):
    original, analysis, batch = analyzed({"version": 1, "flows": [checked_flow(state, ordered)]})
    return compile_plan(
        original,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=(batch.proposals[0].case_id,),
            reviewed=True,
        ),
    )


@pytest.mark.parametrize("state", [True, False])
@pytest.mark.parametrize("ordered", [True, False])
def test_boolean_state_survives_source_compilation_persistence_and_stage_validation(state, ordered):
    plan = checked_plan(state, ordered)
    case = plan.tests[0]
    assertion = (case.ui_flow.steps or case.ui_flow.assertions)[-1]
    assert assertion.checked is state and assertion.value is None
    assert case.ui_flow.action_count == case.ui_flow.assertion_count == 1
    assert SavedRunPlan.model_validate_json(plan.model_dump_json()) == plan
    assert valid_ui_stage(case, "step:2:checked" if ordered else "assertion:1:checked")
    assert not valid_ui_stage(case, "step:2:value" if ordered else "assertion:1:value")


@pytest.mark.parametrize("state", [None, "true", "false", 0, 1, [], {}, 3.14])
def test_checked_state_is_a_required_strict_boolean(state):
    with pytest.raises(ValueError):
        UiAssertion(assertion="checked", locator=LOCATOR, checked=state)
    with pytest.raises(ValueError):
        UiAssertion(assertion="checked", locator=LOCATOR)


@pytest.mark.parametrize(
    "fields",
    [
        {"assertion": "checked", "checked": True, "value": "on"},
        {"assertion": "checked", "checked": False, "secret_ref": "state"},
        {"assertion": "visible", "checked": False},
        {"assertion": "text", "checked": True, "value": "Agree"},
        {"assertion": "value", "checked": False, "value": "on"},
    ],
)
def test_state_fields_cannot_mix_with_other_assertion_inputs(fields):
    with pytest.raises(ValueError):
        UiAssertion(locator=LOCATOR, **fields)


@pytest.mark.parametrize("kind,value", [("visible", None), ("text", "Agree"), ("value", "on")])
def test_legacy_assertions_keep_their_serialization(kind, value):
    assertion = UiAssertion(assertion=kind, locator=LOCATOR, value=value)
    assert "checked" not in assertion.model_dump_json()
    assert "checked" not in assertion.model_dump()


def test_pinned_checkbox_expectation_cannot_be_changed_during_compilation():
    _, analysis, batch = analyzed({"version": 1, "flows": [checked_flow()]})
    evidence = next(e for e in analysis.evidence if e.evidence_id == analysis.facts[0].evidence_id)
    changed = json.loads(evidence.excerpt)
    changed["assertions"][0]["checked"] = False
    altered = analysis.model_copy(
        update={
            "evidence": tuple(
                e.model_copy(update={"excerpt": json.dumps(changed)}) if e == evidence else e
                for e in analysis.evidence
            )
        }
    )
    with pytest.raises(CompilationBlocked):
        compile_case(altered, batch.proposals[0])


@pytest.mark.parametrize("state", [True, False])
@pytest.mark.parametrize("ordered", [False, True])
@pytest.mark.parametrize("fails", [False, True])
def test_owned_runner_counts_only_completed_state_assertions(state, ordered, fails):
    calls = []

    class Locator:
        def to_have_count(self, *args, **kwargs):
            pass

        def check(self, **kwargs):
            calls.append("check")

        def uncheck(self, **kwargs):
            calls.append("uncheck")

        def to_be_checked(self, **kwargs):
            calls.append(True)
            if fails:
                raise AssertionError("state mismatch")

        def not_to_be_checked(self, **kwargs):
            calls.append(False)
            if fails:
                raise AssertionError("state mismatch")

    class Page:
        url = "http://localhost/"

        def get_by_role(self, *args, **kwargs):
            return Locator()

    nodes = [
        n
        for n in ast.parse(_TEST_SOURCE).body
        if isinstance(n, ast.FunctionDef) and n.name in {"ui_origin", "ui_locator", "run_ui_flow"}
    ]
    scope = {"expect": lambda locator: locator, "urlsplit": urlsplit}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "owned-ui", "exec"), scope)
    observed = {"ui_actions_completed": 0, "ui_assertions_passed": 0}
    flow = checked_plan(state, ordered).tests[0].ui_flow.model_dump(mode="json")
    if fails:
        with pytest.raises(AssertionError, match="state mismatch"):
            scope["run_ui_flow"](Page(), flow, observed)
        assert observed["ui_assertions_passed"] == 0
        assert observed["ui_failed_step"] == (
            "step:2:checked" if ordered else "assertion:1:checked"
        )
        if ordered:
            assert observed["ui_steps_completed"] == 1
    else:
        scope["run_ui_flow"](Page(), flow, observed)
        assert observed["ui_assertions_passed"] == 1 and observed["ui_failed_step"] is None
        if ordered:
            assert observed["ui_steps_completed"] == 2
    assert observed["ui_actions_completed"] == 1
    assert calls == ["check" if state else "uncheck", state]


def test_checked_pass_requires_assertion_completion_and_failed_state_is_explained():
    plan = checked_plan()
    case = plan.tests[0]
    observation = {
        "actual_http_status": 200,
        "body_visible": True,
        "duration_ms": 1,
        "ui_actions_completed": 1,
        "ui_assertions_passed": 1,
    }
    files = {
        "results.json": json.dumps(
            {
                "run_id": str(plan.run_id),
                "attempt_id": str(plan.run_id),
                "commit_sha": plan.inventory.commit_sha,
                "tests": [{"test_id": case.test_id, "status": "passed"}],
            }
        ).encode(),
        f"{case.test_id}/page.png": b"\x89PNG\r\n\x1a\nfixture",
        f"{case.test_id}/trace.zip": b"PK\x03\x04fixture",
    }

    def validate(values):
        return validate_evidence(
            pack({**files, f"{case.test_id}/observation.json": json.dumps(values).encode()}),
            plan,
            0,
            1024**2,
        )

    assert validate(observation).outcomes[0].status == "passed"
    for update in ({"ui_assertions_passed": 0}, {"ui_failed_step": "assertion:1:checked"}):
        with pytest.raises(EvidenceRejected):
            validate({**observation, **update})
    from test_execution_comparisons import attempt

    from testatlas.services.execution_comparisons import compare_executions

    changed_flow = case.ui_flow.model_copy(
        update={"assertions": (case.ui_flow.assertions[0].model_copy(update={"checked": False}),)}
    )
    changed_case = case.model_copy(update={"ui_flow": changed_flow})
    changed_plan = plan.model_copy(update={"tests": (changed_case,)})
    assert (
        compare_executions(plan, attempt(plan), changed_plan, attempt(changed_plan)).counts[
            "definition_changed"
        ]
        == 1
    )
    failed = attempt(plan, {case.test_id: "failed"})
    failed = failed.model_copy(
        update={
            "outcomes": (
                failed.outcomes[0].model_copy(
                    update={
                        "ui_failed_step": "assertion:1:checked",
                        "actual_http_status": 200,
                    }
                ),
            )
        }
    )
    report = build_failure_report(plan, failed)
    assert "assertion:1:checked" in report.model_dump_json()
    assert report.cases[0].category != "runner_metadata_mismatch"
