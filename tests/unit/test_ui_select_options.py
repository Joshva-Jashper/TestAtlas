import ast
import json
from urllib.parse import urlsplit

import pytest
from test_execution import pack
from test_ui_flows import analyzed

from testatlas.domain.run_plan import SavedRunPlan
from testatlas.domain.ui_flow import UiAction, UiFlow, UiLocator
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


def selection(value="in", *, ordered=False):
    locator = {"by": "role", "role": "combobox", "name": "Country"}
    actions = [{"action": "select_option", "locator": locator, "value": value}]
    assertions = [{"assertion": "value", "locator": locator, "value": value}]
    return {
        "id": "country",
        "title": "Country choice",
        "path": "/",
        **(
            {"steps": actions + assertions}
            if ordered
            else {"actions": actions, "assertions": assertions}
        ),
    }


def selected_plan(ordered=False):
    original, analysis, batch = analyzed({"version": 1, "flows": [selection(ordered=ordered)]})
    return compile_plan(
        original,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=tuple(p.case_id for p in batch.proposals),
            reviewed=True,
        ),
    )


@pytest.mark.parametrize("value", ["", "in", "a&b", "日本", "x" * 200])
@pytest.mark.parametrize("ordered", [False, True])
def test_selection_compiles_as_bounded_reviewed_data_and_roundtrips(value, ordered):
    original, analysis, batch = analyzed(
        {"version": 1, "flows": [selection(value, ordered=ordered)]}
    )
    assert len(batch.proposals) == 1
    case, _ = compile_case(analysis, batch.proposals[0])
    assert case.ui_flow.action_count == 1 and case.ui_flow.assertion_count == 1
    steps = case.ui_flow.steps or case.ui_flow.actions
    assert steps[0].value == value and steps[0].locator.role == "combobox"
    assert valid_ui_stage(case, ("step" if ordered else "action") + ":1:select_option")
    plan = compile_plan(
        original,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=tuple(p.case_id for p in batch.proposals),
            reviewed=True,
        ),
    )
    assert SavedRunPlan.model_validate_json(plan.model_dump_json()) == plan


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"value": None},
        {"value": ["in"]},
        {"value": 1},
        {"value": "x" * 201},
        {"secret_ref": "choice"},
        {"value": "in", "secret_ref": "choice"},
        {"value": "in", "force": True},
        {"value": "in", "label": "India"},
        {"value": "in", "index": 1},
    ],
)
def test_selection_rejects_missing_multiple_or_credential_inputs(fields):
    with pytest.raises(ValueError):
        UiAction(action="select_option", locator={"by": "label", "name": "Country"}, **fields)


def test_changed_selection_cannot_bypass_pinned_ui_contract_evidence():
    _, analysis, batch = analyzed({"version": 1, "flows": [selection()]})
    fact = analysis.facts[0]
    evidence = next(e for e in analysis.evidence if e.evidence_id == fact.evidence_id)
    changed = json.loads(evidence.excerpt)
    changed["actions"][0]["value"] = "us"
    altered = analysis.model_copy(
        update={"evidence": (evidence.model_copy(update={"excerpt": json.dumps(changed)}),)}
    )
    with pytest.raises(CompilationBlocked):
        compile_case(altered, batch.proposals[0])


@pytest.mark.parametrize("multiple", ["", "true", "false"])
def test_multiple_select_is_rejected_before_any_action_is_counted(multiple):
    nodes = [
        n
        for n in ast.parse(_TEST_SOURCE).body
        if isinstance(n, ast.FunctionDef) and n.name in {"ui_origin", "ui_locator", "run_ui_flow"}
    ]

    class Locator:
        selected = False

        def get_attribute(self, name):
            assert name == "multiple"
            return multiple

        def select_option(self, **kwargs):
            self.selected = True

        def to_have_count(self, *args, **kwargs):
            pass

    locator = Locator()

    class Page:
        def get_by_role(self, *args, **kwargs):
            return locator

    scope = {"expect": lambda control: control, "urlsplit": urlsplit}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "owned-ui", "exec"), scope)
    observed = {"ui_actions_completed": 0, "ui_assertions_passed": 0}
    with pytest.raises(AssertionError, match="single-select"):
        scope["run_ui_flow"](
            Page(), UiFlow.model_validate(selection()).model_dump(mode="json"), observed
        )
    assert not locator.selected and observed["ui_actions_completed"] == 0
    assert observed["ui_failed_step"] == "action:1:select_option"


def test_select_passes_need_completed_action_assertion_and_capture_evidence():
    plan = selected_plan()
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
    for update in (
        {"ui_actions_completed": 0},
        {"ui_assertions_passed": 0},
        {"ui_failed_step": "action:1:select_option"},
    ):
        with pytest.raises(EvidenceRejected):
            validate({**observation, **update})


def test_selection_changes_compare_as_new_definitions_and_stage_is_explained():
    from test_execution_comparisons import attempt

    from testatlas.services.execution_comparisons import compare_executions

    before = selected_plan()
    case = before.tests[0]
    changed = case.ui_flow.model_copy(
        update={"actions": (case.ui_flow.actions[0].model_copy(update={"value": "us"}),)}
    )
    after = before.model_copy(update={"tests": (case.model_copy(update={"ui_flow": changed}),)})
    failed = attempt(after, {case.test_id: "failed"})
    failed = failed.model_copy(
        update={
            "outcomes": (
                failed.outcomes[0].model_copy(
                    update={"ui_failed_step": "action:1:select_option", "actual_http_status": 200}
                ),
            )
        }
    )
    assert (
        compare_executions(before, attempt(before), after, failed).counts["definition_changed"] == 1
    )
    report = build_failure_report(after, failed)
    assert "action:1:select_option" in report.model_dump_json()
    assert report.cases[0].category != "runner_metadata_mismatch"
    assert not valid_ui_stage(case, "action:1:click")
    assert UiLocator(by="role", role="combobox", name="Country").role == "combobox"
