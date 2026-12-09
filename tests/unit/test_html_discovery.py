import pytest
from pydantic import ValidationError
from test_source_analysis import plan

from testatlas.domain.run_plan import SavedRunPlan
from testatlas.services.html_discovery import discover_html_inputs, html_route
from testatlas.services.source_analysis import (
    analyze_sources,
    contract_proposals,
    select_source_files,
)
from testatlas.services.test_compilation import (
    CompilationBlocked,
    CompilationRequest,
    compilation_preview,
    compile_case,
    compile_plan,
    proposal_digest,
)

HTML = '<html><body><label for="name">Name</label><input id="name"></body></html>'


def discovered(source=HTML):
    original = plan()
    analysis = analyze_sources(original, ("index.html",), 0, {"index.html": source})
    batch = contract_proposals(analysis)
    return original, analysis, batch


def test_automatic_discovery_without_ui_manifest_is_reviewable_assumption():
    flows, notes = discover_html_inputs("index.html", HTML)
    assert len(flows) == 1 and flows[0][1] == 1
    assert flows[0][0].actions[0].locator.by == "label"
    assert flows[0][0].assertions[0].assertion == "value"
    assert "assumptions" in notes[0]
    original, analysis, batch = discovered()
    assert analysis.facts[0].kind == "ui_observation"
    assert batch.proposals[0].expectation_basis == "assumption"
    assert batch.proposals[0].contract_fact_id is None
    assert not batch.proposals[0].expectation_evidence
    preview = compilation_preview(analysis, batch)
    assert preview["cases"][0]["supported"]
    value = compile_plan(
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
    assert value.suite_kind == "interaction"
    assert value.tests[0].expectation_basis == "assumption"
    assert value.tests[0].provenance.locator == "line:1:input"
    with pytest.raises(ValidationError):
        SavedRunPlan.model_validate({**value.model_dump(), "suite_kind": "contract"})
    with pytest.raises(ValidationError):
        SavedRunPlan.model_validate(
            {**value.model_dump(), "tests": [value.tests[0].model_copy(update={"kind": "api"})]}
        )


@pytest.mark.parametrize(
    "source",
    [
        '<input type="password" aria-label="Password">',
        '<input type="hidden" data-testid="x">',
        '<input aria-label="Name" disabled>',
        '<input aria-label="Name" readonly>',
        '<input aria-label="Name" value="existing">',
        '<input aria-label="Name" maxlength="10">',
        '<input aria-label="Name" pattern="[a-z]+">',
        '<input aria-label="API key">',
        '<input aria-label="API key" data-testid="ordinary">',
        '<input aria-label="Name" autocomplete="one-time-code">',
        '<input type="number" aria-label="Age">',
        '<input aria-labelledby="dynamic-label" data-testid="x">',
        '<input aria-label="Name" onclick="run()">',
        '<input aria-label="Name" v-model="name">',
        '<input aria-label="{dynamic}">',
        '<input aria-label="Name" aria-label="Other">',
        '<textarea aria-label="Bio">existing</textarea>',
        '<div hidden><input aria-label="Name"></div>',
        '<div inert><input aria-label="Name"></div>',
        '<div aria-hidden="true"><input aria-label="Name"></div>',
        '<div style="display: none"><input aria-label="Name"></div>',
        '<fieldset disabled><input aria-label="Name"></fieldset>',
        '<template><input aria-label="Name"></template>',
        '<script>"<input aria-label=Name>"</script>',
        '<textarea aria-label="Bio"><input aria-label="Name"></textarea>',
        '<head><title><input aria-label="Name"></title></head>',
        '<select><option><input aria-label="Name"></option></select>',
        '<input aria-label="Name" aria-disabled="true">',
        '<input aria-label="Name" aria-readonly="true">',
        "<input>",
        "<label>Name<input><input></label>",
        '<label><img alt="Icon">Name<input></label>',
        '<input aria-label="Name"><input aria-label="Name">',
        '<input data-testid="x"><span data-testid="x"></span>',
        '<label for="x">Name</label><input id="x"><div id="x"></div>',
    ],
)
def test_unsupported_hidden_sensitive_or_ambiguous_controls_are_not_drafted(source):
    flows, notes = discover_html_inputs("index.html", source)
    assert not flows
    assert notes


@pytest.mark.parametrize(
    "source,by,name",
    [
        ("<label>Name <span>&amp; surname</span><input></label>", "label", "Name & surname"),
        ('<label for="x">Name</label><input id="x"/>', "label", "Name"),
        ('<textarea aria-label="Biography"></textarea>', "label", "Biography"),
        ('<input data-testid="search">', "test_id", "search"),
        (
            '<input aria-label="Same" data-testid="one">'
            '<input aria-label="Same" data-testid="two">',
            "test_id",
            "one",
        ),
    ],
)
def test_literal_locators_and_fallbacks(source, by, name):
    flows, _ = discover_html_inputs("index.html", source)
    assert flows[0][0].actions[0].locator.by == by
    assert flows[0][0].actions[0].locator.name == name


@pytest.mark.parametrize(
    "kind,value",
    [
        ("email", "qa@example.invalid"),
        ("tel", "5550100"),
        ("url", "https://example.invalid"),
        ("search", "TestAtlas sample"),
    ],
)
def test_synthetic_values_are_fixed_and_do_not_copy_source_data(kind, value):
    flows, _ = discover_html_inputs("index.html", f'<input type="{kind}" aria-label="Contact">')
    assert flows[0][0].actions[0].value == value


def test_budgets_malformed_markup_routes_and_unknown_dynamic_ui_are_explicit():
    for source in ("<label>Name<input>", "<div><span></div>", "<i></i>" * 501, "<div>" * 41):
        flows, notes = discover_html_inputs("index.html", source)
        assert (
            not flows and "profile" in notes[0] or not flows and "unsupported nesting" in notes[0]
        )
    assert html_route("index.html") == "/"
    assert html_route("other.html") == "/other.html"
    assert html_route("public/forms/contact.html") == "/forms/contact.html"
    assert html_route("templates/form.html") is None
    assert html_route("public/a%20b.html") is None
    assert not discover_html_inputs("templates/form.html", HTML)[0]
    flows, notes = discover_html_inputs("index.html", '<input data-testid="x">' * 20)
    assert not flows  # Duplicate test IDs cannot disambiguate the control.
    many = "".join(f'<input aria-label="Name {i}">' for i in range(12))
    flows, notes = discover_html_inputs("index.html", many)
    assert len(flows) == 10 and "2 eligible controls omitted" in notes[1]
    assert not discover_html_inputs("index.html", '<div id="root"></div>')[0]
    selected, _ = select_source_files(
        plan(), ("index.html", "public/contact.html", "templates/x.html")
    )
    assert set(selected) == {"index.html", "public/contact.html"}


def test_inferred_cases_cannot_be_rewritten_or_upgraded_to_documented():
    _, analysis, batch = discovered()
    proposal = batch.proposals[0]
    for change in (
        {"expected_behavior": "Invented business behavior"},
        {"assertions": ("Other",)},
        {"evidence_ids": (analysis.evidence[0].evidence_id,)},
        {
            "expectation_basis": "documented",
            "contract_fact_id": analysis.facts[0].fact_id,
            "expectation_evidence": (analysis.facts[0].evidence_id,),
        },
    ):
        with pytest.raises(ValueError):
            compile_case(analysis, proposal.model_copy(update=change))
    for raw in ("[]", "{}", '{"profile":"wrong"}', '{"profile":"static-html-input-v1"}'):
        altered = analysis.model_copy(
            update={
                "evidence": (
                    analysis.evidence[0],
                    analysis.evidence[1].model_copy(update={"excerpt": raw}),
                )
            }
        )
        with pytest.raises(CompilationBlocked):
            compile_case(altered, proposal)
