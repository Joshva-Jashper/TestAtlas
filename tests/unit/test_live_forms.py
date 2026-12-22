import json
from uuid import uuid4

import pytest
from pydantic import ValidationError
from test_browser_discovery import browser_plan, dom_artifacts
from test_execution import pack

from testatlas.domain.dom_discovery import DomForm, DomPageReport
from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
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

CONTROLS = [
    {"input_type": "text", "locator": {"by": "label", "name": "Name"}},
    {"input_type": "email", "locator": {"by": "label", "name": "Email"}},
    {
        "input_type": "checkbox",
        "initial_checked": False,
        "locator": {"by": "label", "name": "Updates"},
    },
]


def observation(controls=None, forms=None, private=False):
    plan, attempt_id = browser_plan(), uuid4()
    if private:
        plan = plan.model_copy(update={"repository_access": "private"})
    entries = dom_artifacts(
        plan,
        attempt_id,
        controls=CONTROLS if controls is None else controls,
        override={
            "profile": "live-dom-control-v4",
            "forms": [{"control_indices": [0, 1, 2]}] if forms is None else forms,
        },
    )
    bundle = validate_evidence(pack(entries), plan, 0, 1024**2, attempt_id)
    attempt = ExecutionAttempt(
        attempt_id=attempt_id,
        run_id=plan.run_id,
        commit_sha=plan.inventory.commit_sha,
        status="succeeded",
        cleanup_confirmed=True,
        events=(ExecutionEvent(phase="collecting"),),
        outcomes=bundle.outcomes,
        artifacts=tuple(m for m, _ in bundle.artifacts),
    )
    data = {m.artifact_id: raw for m, raw in bundle.artifacts}
    return plan, attempt, lambda aid, key: data.get(key)


@pytest.mark.parametrize("private", [False, True])
def test_verified_live_membership_becomes_reviewed_retention_journey_with_private_provenance(
    private,
):
    plan, attempt, read = observation(private=private)
    analysis, batch = import_browser_evidence(plan, attempt, read)
    assert len(batch.proposals) == 4
    fact = analysis.facts[0]
    evidence = analysis.evidence[0]
    assert fact.ui_flow.id.startswith("live-form-")
    assert evidence.locator == "form:0" and "/artifacts/" in evidence.source_url
    assert json.loads(evidence.excerpt)["profile"] == "live-dom-form-v1"
    assert "flow" not in json.loads(evidence.excerpt)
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
    assert case.ui_flow.action_count == 4 and case.ui_flow.assertion_count == 8
    assert len(case.ui_flow.steps) == 12 and case.expectation_basis == "assumption"
    assert case.provenance.source_url == evidence.source_url
    assert compiled.repository_access == ("private" if private else "public")
    assert SavedRunPlan.model_validate_json(compiled.model_dump_json()) == compiled


@pytest.mark.parametrize(
    "indices", [[], [0], [0, 0], [1, 0], [-1, 0], [0, 10], [0, "1"], [False, 1], [0, 1, 2, 3]]
)
def test_membership_references_are_bounded_strict_distinct_and_ordered(indices):
    with pytest.raises(ValidationError):
        DomForm(control_indices=indices)


@pytest.mark.parametrize(
    "forms",
    [
        [{"control_indices": [0, 3]}],
        [{"control_indices": [0, 1]}, {"control_indices": [1, 2]}],
        [{"control_indices": [0, 1], "script": "submit()"}],
        [{"control_indices": [0, 1]}] * 6,
    ],
)
def test_reports_reject_unknown_shared_or_unbounded_memberships(forms):
    with pytest.raises(EvidenceRejected):
        observation(forms=forms)


@pytest.mark.parametrize(
    "profile", ["live-dom-input-v1", "live-dom-control-v2", "live-dom-control-v3"]
)
def test_older_profiles_remain_readable_but_cannot_carry_form_groups(profile):
    plan, attempt_id = browser_plan(), uuid4()
    data = dom_artifacts(plan, attempt_id, controls=CONTROLS[:2], override={"profile": profile})
    raw = next(value for path, value in data.items() if path.endswith("dom.json"))
    parsed = DomPageReport.model_validate_json(raw)
    assert "forms" not in parsed.model_dump_json()
    data = dom_artifacts(
        plan,
        attempt_id,
        controls=CONTROLS[:2],
        override={"profile": profile, "forms": [{"control_indices": [0, 1]}]},
    )
    with pytest.raises(EvidenceRejected):
        validate_evidence(pack(data), plan, 0, 1024**2, attempt_id)


def test_group_priority_shares_the_ten_draft_budget_and_reports_omissions():
    controls = [
        {"input_type": "text", "locator": {"by": "label", "name": f"Field {i}"}} for i in range(10)
    ]
    forms = [{"control_indices": [i, i + 1]} for i in range(0, 10, 2)]
    plan, attempt, read = observation(controls=controls, forms=forms)
    analysis, batch = import_browser_evidence(plan, attempt, read)
    assert len(batch.proposals) == 10
    assert sum(f.ui_flow.id.startswith("live-form-") for f in analysis.facts) == 5
    assert any("5 drafts omitted" in note for note in analysis.warnings)


def test_oversized_groups_are_excluded_with_a_warning_without_losing_individual_drafts():
    controls = [
        {
            "input_type": "checkbox",
            "initial_checked": False,
            "locator": {"by": "label", "name": f"Box {i}"},
        }
        for i in range(3)
    ]
    plan, attempt, read = observation(controls=controls)
    analysis, batch = import_browser_evidence(plan, attempt, read)
    assert len(batch.proposals) == 3 and all(
        not f.ui_flow.id.startswith("live-form-") for f in analysis.facts
    )
    assert any("reviewed flow profile/budget" in note for note in analysis.warnings)


@pytest.mark.parametrize("mutation", ["url", "index", "path", "value", "kind", "program"])
def test_live_form_compilation_requires_matching_artifact_metadata_and_canonical_controls(mutation):
    plan, attempt, read = observation()
    analysis, batch = import_browser_evidence(plan, attempt, read)
    evidence = analysis.evidence[0]
    fragment = json.loads(evidence.excerpt)
    if mutation == "index":
        fragment["form_index"] = 1
    elif mutation == "path":
        fragment["path"] = "/other"
    elif mutation == "value":
        fragment["controls"][0]["value"] = "Other"
    elif mutation == "kind":
        fragment["controls"][0]["kind"] = "click"
    elif mutation == "program":
        fragment["steps"] = [{"action": "click"}]
    changed = evidence.model_copy(
        update={
            "excerpt": json.dumps(fragment),
            "source_url": "https://external.invalid/report"
            if mutation == "url"
            else evidence.source_url,
        }
    )
    altered = analysis.model_copy(update={"evidence": (changed,) + analysis.evidence[1:]})
    with pytest.raises(CompilationBlocked):
        compile_case(altered, batch.proposals[0])
