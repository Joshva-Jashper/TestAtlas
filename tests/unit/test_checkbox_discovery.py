import json
from uuid import uuid4

import pytest
from pydantic import ValidationError
from test_browser_discovery import browser_plan, dom_artifacts
from test_execution import pack
from test_html_discovery import discovered

from testatlas.domain.dom_discovery import DomControl
from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.sandbox.evidence import EvidenceRejected, validate_evidence
from testatlas.services.browser_discovery import import_browser_evidence
from testatlas.services.html_discovery import checkbox_flow, discover_html_inputs
from testatlas.services.test_compilation import (
    CompilationBlocked,
    CompilationRequest,
    compile_case,
    compile_plan,
    proposal_digest,
)

CONTROL = {
    "input_type": "checkbox",
    "initial_checked": False,
    "locator": {"by": "label", "name": "Updates"},
}


def live_observation():
    plan, attempt_id = browser_plan(), uuid4()
    entries = dom_artifacts(
        plan, attempt_id, controls=[CONTROL], override={"profile": "live-dom-control-v3"}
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
    content = {m.artifact_id: raw for m, raw in bundle.artifacts}
    analysis, batch = import_browser_evidence(plan, attempt, lambda aid, key: content.get(key))
    return plan, analysis, batch


@pytest.mark.parametrize(
    "source,by,name",
    [
        ('<label>Updates<input type="checkbox"></label>', "label", "Updates"),
        ('<label for="u">Updates</label><input type="checkbox" id="u">', "label", "Updates"),
        ('<input type="CHECKBOX" aria-label="Updates">', "label", "Updates"),
        ('<input type="checkbox" data-testid="updates">', "test_id", "updates"),
        (
            '<input type="checkbox" aria-label="Updates" value="do-not-copy-payload">',
            "label",
            "Updates",
        ),
    ],
)
def test_static_checkbox_drafts_canonical_assumptions_without_copying_values(source, by, name):
    flows, notes = discover_html_inputs("index.html", source)
    assert len(flows) == 1 and "assumptions" in notes[0]
    flow = flows[0][0]
    assert flow == checkbox_flow(flow.id, flow.title, "/", {"by": by, "name": name})
    assert flow.action_count == 2 and flow.assertion_count == 3 and len(flow.steps) == 5
    assert [s.checked for s in flow.steps if hasattr(s, "checked")] == [False, True, False]
    assert "do-not-copy-payload" not in flow.model_dump_json()
    plan, analysis, batch = discovered(source)
    assert analysis.evidence[-1].locator == "line:1:checkbox"
    assert json.loads(analysis.evidence[-1].excerpt)["profile"] == "static-html-checkbox-v1"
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
    assert compiled.tests[0].expectation_basis == "assumption"
    assert SavedRunPlan.model_validate_json(compiled.model_dump_json()) == compiled


@pytest.mark.parametrize(
    "attrs",
    [
        "checked",
        'checked="false"',
        "required",
        'required="false"',
        "disabled",
        "readonly",
        "hidden",
        "inert",
        'aria-hidden="true"',
        'aria-disabled="true"',
        'aria-readonly="true"',
        'role="checkbox"',
        'aria-checked="false"',
        "indeterminate",
        'onclick="save()"',
        'v-model="updates"',
        'aria-labelledby="name"',
        'name="secret"',
    ],
)
def test_unsupported_checkbox_state_identity_or_handlers_are_excluded(attrs):
    assert not discover_html_inputs(
        "index.html", f'<input type="checkbox" aria-label="Updates" {attrs}>'
    )[0]


def test_shared_budgets_ambiguity_and_other_checkable_types():
    for source in (
        '<input type="radio" aria-label="Updates">',
        '<input type="checkbox" aria-label="API key" data-testid="ordinary">',
        '<input type="checkbox" aria-label="Updates">' * 2,
        '<template><input type="checkbox" aria-label="Updates"></template>',
        '<fieldset disabled><input type="checkbox" aria-label="Updates"></fieldset>',
    ):
        assert not discover_html_inputs("index.html", source)[0]
    html = "".join(f'<input type="checkbox" aria-label="Updates {i}">' for i in range(11))
    flows, notes = discover_html_inputs("index.html", html + '<input aria-label="Name">')
    assert len(flows) == 10 and "2 eligible controls omitted" in notes[1]


@pytest.mark.parametrize(
    "changes",
    [
        {"initial_checked": True},
        {"initial_checked": None},
        {"initial_checked": "false"},
        {"initial_checked": 0},
        {"initial_checked": 1},
        {"option_value": "on"},
        {"value": "on"},
        {"indeterminate": True},
        {"input_type": "text"},
    ],
)
def test_checkbox_metadata_requires_a_strict_unchecked_state_and_no_values(changes):
    with pytest.raises(ValidationError):
        DomControl.model_validate({**CONTROL, **changes})
    with pytest.raises(ValidationError):
        DomControl(input_type="checkbox", locator=CONTROL["locator"])


@pytest.mark.parametrize("profile", ["live-dom-input-v1", "live-dom-control-v2"])
def test_older_report_profiles_cannot_carry_checkbox_observations(profile):
    plan, attempt_id = browser_plan(), uuid4()
    with pytest.raises(EvidenceRejected):
        validate_evidence(
            pack(
                dom_artifacts(plan, attempt_id, controls=[CONTROL], override={"profile": profile})
            ),
            plan,
            0,
            1024**2,
            attempt_id,
        )


def test_v3_report_import_is_bound_and_legacy_control_serialization_stays_stable():
    original, analysis, batch = live_observation()
    assert json.loads(analysis.evidence[0].excerpt)["profile"] == "live-dom-checkbox-v1"
    assert "/artifacts/" in analysis.evidence[0].source_url
    case, _ = compile_case(analysis, batch.proposals[0])
    assert case.ui_flow.action_count == 2 and case.ui_flow.assertion_count == 3
    assert len(case.ui_flow.steps) == 5 and case.expectation_basis == "assumption"
    for raw in (
        {"input_type": "text", "locator": CONTROL["locator"]},
        {"input_type": "select", "locator": CONTROL["locator"], "option_value": "in"},
    ):
        assert "initial_checked" not in DomControl.model_validate(raw).model_dump_json()
    assert original.suite_kind == "discovery"


@pytest.mark.parametrize(
    "live,mutation",
    [
        (live, mutation)
        for live in (False, True)
        for mutation in ("initial", "final", "action", "extra", "url")
        if live or mutation != "url"
    ],
)
def test_checkbox_compiler_rejects_noncanonical_or_unbound_programs_even_with_matching_facts(
    live, mutation
):
    if live:
        _, analysis, batch = live_observation()
    else:
        _, analysis, batch = discovered('<input type="checkbox" aria-label="Updates">')
    evidence = analysis.evidence[-1]
    fragment = json.loads(evidence.excerpt)
    flow = fragment["flow"]
    if mutation == "initial":
        flow["steps"][0]["checked"] = True
    elif mutation == "final":
        flow["steps"][-1]["checked"] = True
    elif mutation == "action":
        flow["steps"][1]["action"] = "click"
    elif mutation == "extra":
        flow["steps"].append({"action": "click", "locator": CONTROL["locator"]})
    from testatlas.domain.ui_flow import UiFlow

    fact = analysis.facts[0].model_copy(update={"ui_flow": UiFlow.model_validate(flow)})
    changed = evidence.model_copy(
        update={
            "excerpt": json.dumps(fragment),
            "source_url": "https://external.invalid/report"
            if mutation == "url"
            else evidence.source_url,
        }
    )
    altered = analysis.model_copy(
        update={
            "facts": (fact,),
            "evidence": tuple(changed if e == evidence else e for e in analysis.evidence),
        }
    )
    with pytest.raises(CompilationBlocked):
        compile_case(altered, batch.proposals[0])


def test_oversized_checkbox_journeys_are_excluded_with_a_budget_warning():
    name = "😀" * 120
    path = "public/" + "a" * 394 + ".html"
    source = '<input type="checkbox" aria-label="' + name + '">'
    flows, warnings = discover_html_inputs(path, source)
    assert not flows and any("normalized-flow budget" in note for note in warnings)
    flows, warnings = discover_html_inputs(path, source + '<input aria-label="Name">')
    assert len(flows) == 1 and flows[0][0].actions[0].action == "fill"
    assert any("1 controls excluded" in note for note in warnings)
