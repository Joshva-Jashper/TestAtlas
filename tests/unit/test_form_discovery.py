import json

import pytest
from pydantic import ValidationError
from test_html_discovery import discovered

from testatlas.domain.form_discovery import FormControl
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.services.html_discovery import (
    discover_html_inputs,
    discover_html_tests,
    form_journey,
)
from testatlas.services.test_compilation import CompilationBlocked, compile_case

FIELDS = '<label>Name<input></label><label>Email<input type="email"></label>'
FORM = "<form>" + FIELDS + "<button>Save</button></form>"


def forms(source=FORM, path="index.html"):
    observations, notes = discover_html_tests(path, source)
    return [item for item in observations if item[2]], notes


@pytest.mark.parametrize(
    "extra",
    [
        "",
        '<label>Country<select><option value="">Choose</option>'
        '<option value="in">India</option></select></label>',
        '<label>Updates<input type="checkbox" value="do-not-copy"></label>',
    ],
)
def test_related_fields_become_a_reviewed_non_submitting_retention_journey(extra):
    # A wrapped select needs a test ID for its exact locator.
    extra = extra.replace("<select>", '<select data-testid="country">')
    source = "<form>" + FIELDS + extra + '<button type="submit">Save</button></form>'
    grouped, notes = forms(source)
    assert len(grouped) == 1
    flow, line, controls = grouped[0]
    assert line == 1 and len(controls) == (3 if extra else 2)
    assert all(
        getattr(step, "action", None) in {None, "fill", "select_option", "check", "uncheck"}
        for step in flow.steps
    )
    assert flow.steps[-len(controls) :] == tuple(
        next(
            step
            for step in reversed(flow.steps[: -len(controls)])
            if step.locator == control.locator
        )
        for control in controls
    )
    assert "do-not-copy" not in flow.model_dump_json()
    assert any("1 form journeys drafted" in note for note in notes)
    original, analysis, batch = discovered(source)
    proposal = next(p for p in batch.proposals if p.module_id.endswith(flow.id))
    case, _ = compile_case(analysis, proposal)
    assert case.ui_flow == flow and case.expectation_basis == "assumption"
    assert case.provenance.locator == "line:1:form:" + flow.id
    evidence = next(e for e in analysis.evidence if e.evidence_id == analysis.facts[0].evidence_id)
    assert json.loads(evidence.excerpt)["profile"] == "static-html-form-v1"
    assert "flow" not in json.loads(
        evidence.excerpt
    )  # Program is rebuilt from compact observations.
    from testatlas.services.test_compilation import (
        CompilationRequest,
        compile_plan,
        proposal_digest,
    )

    plan = compile_plan(
        original,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=(proposal.case_id,),
            reviewed=True,
        ),
    )
    assert SavedRunPlan.model_validate_json(plan.model_dump_json()) == plan


@pytest.mark.parametrize(
    "source",
    [
        "<form><label>Name<input></label></form>",
        "<form>" + FIELDS + '<input type="password" aria-label="Password"></form>',
        "<form>" + FIELDS + '<input type="hidden" value="csrf-value"></form>',
        "<form>" + FIELDS + '<input type="file" aria-label="Upload"></form>',
        "<form>" + FIELDS + '<input aria-label="Readonly" readonly></form>',
        "<form>" + FIELDS + '<input aria-label="Prefilled" value="existing"></form>',
        "<form>" + FIELDS + '<input aria-label="Extra"><input aria-label="Fourth"></form>',
        "<form>" + FIELDS + '<form><input aria-label="Nested"></form></form>',
        '<form><input aria-label="Name" form="other"><input aria-label="Email"></form>',
        '<form id="f">' + FIELDS + '</form><input aria-label="External" form="f">',
        '<form id="f">' + FIELDS + '</form><div id="f"></div>',
        "<form hidden>" + FIELDS + "</form>",
        '<form><input aria-label="Duplicate"><input aria-label="Duplicate"></form>',
    ],
)
def test_incomplete_ambiguous_nested_external_or_unsupported_forms_are_not_grouped(source):
    assert not forms(source)[0]


def test_form_boundaries_and_budget_are_explicit_and_individual_drafts_remain():
    html = "".join(
        f'<form><input aria-label="First {i}"><input aria-label="Second {i}"></form>'
        for i in range(6)
    )
    observations, notes = discover_html_tests("index.html", html)
    assert len(observations) == 10 and sum(item[2] is not None for item in observations) == 6
    assert any("8 eligible controls omitted" in note for note in notes)
    assert len(discover_html_inputs("index.html", html)[0]) == 10
    assert not forms('<form><input aria-label="A"></form><form><input aria-label="B"></form>')[0]
    # Three checkbox programs plus final checks exceed the assertion budget.
    source = (
        "<form>"
        + "".join(f'<input type="checkbox" aria-label="Box {i}">' for i in range(3))
        + "</form>"
    )
    grouped, notes = forms(source)
    assert not grouped and any("1 forms excluded" in note for note in notes)
    assert len(discover_html_inputs("index.html", source)[0]) == 3


@pytest.mark.parametrize(
    "fields",
    [
        {"kind": "click"},
        {"kind": "navigate", "value": "/outside"},
        {"kind": "fill", "value": None},
        {"kind": "fill", "value": 1},
        {"kind": "fill", "value": "x" * 201},
        {"kind": "checkbox", "value": "on"},
        {"kind": "fill", "value": "Tester", "secret_ref": "name"},
        {
            "kind": "fill",
            "value": "Tester",
            "locator": {"by": "role", "role": "textbox", "name": "Name"},
        },
    ],
)
def test_form_observations_cannot_carry_programs_secrets_or_unbounded_values(fields):
    with pytest.raises(ValidationError):
        FormControl.model_validate({"locator": {"by": "label", "name": "Name"}, **fields})


def test_form_builder_enforces_count_distinct_locators_and_normalized_flow_budget():
    control = {"kind": "fill", "locator": {"by": "label", "name": "Name"}, "value": "Tester"}
    for controls in ([control], [control] * 4, [control, control], "program"):
        with pytest.raises(ValueError):
            form_journey("form", "Form", "/", controls)
    oversized = [
        {**control, "locator": {"by": "label", "name": "😀" * 119 + str(i)}} for i in range(3)
    ]
    with pytest.raises(ValueError):
        form_journey("form", "Form", "/", oversized)


@pytest.mark.parametrize("mutation", ["value", "path", "kind", "extra", "count", "program", "line"])
def test_form_fragment_cannot_change_the_pinned_program_or_inject_extra_steps(mutation):
    _, analysis, batch = discovered(FORM)
    fact = next(f for f in analysis.facts if f.ui_flow.id.startswith("auto-form-"))
    evidence = next(e for e in analysis.evidence if e.evidence_id == fact.evidence_id)
    proposal = next(p for p in batch.proposals if p.module_id == fact.module_id)
    fragment = json.loads(evidence.excerpt)
    if mutation == "value":
        fragment["controls"][0]["value"] = "Other"
    elif mutation == "path":
        fragment["path"] = "/other"
    elif mutation == "kind":
        fragment["controls"][0]["kind"] = "click"
    elif mutation == "extra":
        fragment["controls"][0]["script"] = "submit()"
    elif mutation == "count":
        fragment["controls"] *= 2
    elif mutation == "program":
        fragment["steps"] = [{"action": "click"}]
    else:
        fragment["line"] = 999
    altered = analysis.model_copy(
        update={
            "evidence": tuple(
                e.model_copy(update={"excerpt": json.dumps(fragment)}) if e == evidence else e
                for e in analysis.evidence
            )
        }
    )
    with pytest.raises(CompilationBlocked):
        compile_case(altered, proposal)


def test_minified_controls_and_same_line_forms_keep_distinct_evidence_references():
    source = FORM + '<form><input aria-label="City"><input aria-label="Country"></form>'
    _, analysis, batch = discovered(source)
    assert len(analysis.evidence) == len({item.evidence_id for item in analysis.evidence})
    assert len(batch.proposals) == 6
    assert sum(f.ui_flow.id.startswith("auto-form-") for f in analysis.facts) == 2
    for proposal in batch.proposals:
        assert compile_case(analysis, proposal)[0].ui_flow
    # Minified fields also work when no form surrounds them.
    _, analysis, batch = discovered(FIELDS)
    assert len(batch.proposals) == 2
    assert len({item.evidence_id for item in analysis.evidence}) == len(analysis.evidence)


def test_a_form_cannot_pass_without_its_final_retention_checks():
    from test_execution import pack

    from testatlas.sandbox.evidence import EvidenceRejected, validate_evidence
    from testatlas.services.test_compilation import (
        CompilationRequest,
        compile_plan,
        proposal_digest,
    )

    original, analysis, batch = discovered(FORM)
    proposal = next(p for p in batch.proposals if "auto-form-" in p.module_id)
    plan = compile_plan(
        original,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=(proposal.case_id,),
            reviewed=True,
        ),
    )
    case = plan.tests[0]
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
    observation = {
        "actual_http_status": 200,
        "body_visible": True,
        "duration_ms": 1,
        "ui_actions_completed": 2,
        "ui_assertions_passed": 4,
        "ui_steps_completed": 6,
    }

    def validate(values):
        return validate_evidence(
            pack({**files, f"{case.test_id}/observation.json": json.dumps(values).encode()}),
            plan,
            0,
            1024**2,
        )

    assert validate(observation).outcomes[0].status == "passed"
    with pytest.raises(EvidenceRejected):
        validate({**observation, "ui_assertions_passed": 2, "ui_steps_completed": 4})
