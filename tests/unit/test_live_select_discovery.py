import json
from uuid import uuid4

import pytest
from pydantic import ValidationError
from test_browser_discovery import browser_bundle, browser_plan, dom_artifacts
from test_execution import pack

from testatlas.domain.dom_discovery import DomControl, DomPageReport
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.sandbox.evidence import EvidenceRejected, validate_evidence
from testatlas.services.browser_discovery import import_browser_evidence
from testatlas.services.test_compilation import (
    CompilationBlocked,
    CompilationRequest,
    compile_case,
    compile_plan,
    proposal_digest,
)

CONTROL = {
    "input_type": "select",
    "locator": {"by": "label", "name": "Country"},
    "option_value": "in",
}


def select_bundle(value="in"):
    plan = browser_plan()
    attempt_id = uuid4()
    entries = dom_artifacts(
        plan,
        attempt_id,
        controls=[{**CONTROL, "option_value": value}],
        override={"profile": "live-dom-control-v2"},
    )
    bundle = validate_evidence(pack(entries), plan, 0, 1024**2, attempt_id)
    from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent

    attempt = ExecutionAttempt(
        attempt_id=attempt_id,
        run_id=plan.run_id,
        commit_sha=plan.inventory.commit_sha,
        status="succeeded",
        cleanup_confirmed=True,
        events=(ExecutionEvent(phase="collecting"),),
        outcomes=bundle.outcomes,
        artifacts=tuple(metadata for metadata, raw in bundle.artifacts),
    )
    artifacts = {metadata.artifact_id: raw for metadata, raw in bundle.artifacts}
    return plan, attempt, lambda aid, key: artifacts.get(key)


@pytest.mark.parametrize("value", ["in", "i&n", "日本", "x" * 200])
def test_v2_verified_choices_compile_and_persist_as_reviewed_assumptions(value):
    plan, attempt, read = select_bundle(value)
    analysis, batch = import_browser_evidence(plan, attempt, read)
    assert json.loads(analysis.evidence[0].excerpt)["profile"] == "live-dom-select-v1"
    assert batch.proposals[0].expectation_basis == "assumption"
    compiled = compile_plan(
        plan,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=(batch.proposals[0].case_id,),
            reviewed=True,
        ),
    )
    case = compiled.tests[0]
    assert case.ui_flow.actions[0].action == "select_option"
    assert case.ui_flow.actions[0].value == case.ui_flow.assertions[0].value == value
    assert "reviewed option value" in case.expectation
    assert case.provenance.source_url == analysis.evidence[0].source_url
    assert SavedRunPlan.model_validate_json(compiled.model_dump_json()) == compiled


@pytest.mark.parametrize(
    "changes",
    [
        {"option_value": None},
        {"option_value": ""},
        {"option_value": " "},
        {"option_value": 1},
        {"option_value": ["in"]},
        {"option_value": "x" * 201},
        {"option_value": "in\n"},
        {"option_value": "in\x7f"},
        {"option_value": "api_key"},
        {"option_value": "secret"},
        {"value": "in"},
        {"options": ["in"]},
        {"input_type": "text"},
        {"input_type": "email"},
        {"locator": {"by": "role", "role": "combobox", "name": "Country"}},
    ],
)
def test_selection_metadata_rejects_unbounded_or_mixed_input_data(changes):
    with pytest.raises(ValidationError):
        DomControl.model_validate({**CONTROL, **changes})


def test_v1_does_not_accept_choices_and_v2_preserves_legacy_input_serialization():
    control = DomControl(input_type="text", locator={"by": "label", "name": "Name"})
    assert "option_value" not in control.model_dump_json()
    plan, attempt, bundle, read = browser_bundle()
    assert import_browser_evidence(plan, attempt, read)[1].proposals
    report = json.loads(
        next(
            raw for metadata, raw in bundle.artifacts if metadata.relative_path.endswith("dom.json")
        )
    )
    report["controls"] = [CONTROL]
    with pytest.raises(ValidationError, match="v2"):
        DomPageReport.model_validate_json(json.dumps(report))
    report["profile"] = "live-dom-control-v2"
    assert DomPageReport.model_validate_json(json.dumps(report)).controls[0].option_value == "in"
    report["controls"] = [control.model_dump()]
    assert DomPageReport.model_validate_json(json.dumps(report)).profile == "live-dom-control-v2"


@pytest.mark.parametrize(
    "override",
    [
        {"profile": "live-dom-input-v1"},
        {"attempt_id": str(uuid4())},
        {"total_controls": 2},
        {"controls": [{**CONTROL, "option_value": "sk-" + "s" * 40}]},
        {"controls": [CONTROL, CONTROL], "total_controls": 2, "scanned_controls": 2},
    ],
)
def test_v2_evidence_rejects_identity_counts_duplicates_and_credentials(override):
    plan, attempt_id = browser_plan(), uuid4()
    with pytest.raises(EvidenceRejected):
        validate_evidence(
            pack(
                dom_artifacts(
                    plan,
                    attempt_id,
                    controls=[CONTROL],
                    override={"profile": "live-dom-control-v2", **override},
                )
            ),
            plan,
            0,
            1024**2,
            attempt_id,
        )


def test_live_selection_compilation_requires_private_artifact_and_matching_value_check():
    plan, attempt, read = select_bundle()
    analysis, batch = import_browser_evidence(plan, attempt, read)
    evidence = analysis.evidence[0]
    for change in ("url", "profile", "action", "value"):
        fragment = json.loads(evidence.excerpt)
        if change == "profile":
            fragment["profile"] = "unknown"
        elif change == "action":
            fragment["flow"]["actions"][0]["action"] = "fill"
        elif change == "value":
            fragment["flow"]["assertions"][0]["value"] = "us"
        changed = evidence.model_copy(
            update={
                "excerpt": json.dumps(fragment),
                "source_url": "https://external.invalid/report"
                if change == "url"
                else evidence.source_url,
            }
        )
        with pytest.raises(CompilationBlocked):
            compile_case(analysis.model_copy(update={"evidence": (changed,)}), batch.proposals[0])
