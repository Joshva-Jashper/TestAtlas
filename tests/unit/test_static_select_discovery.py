import json

import pytest
from test_html_discovery import discovered

from testatlas.services.html_discovery import discover_html_inputs
from testatlas.services.test_compilation import CompilationBlocked, compile_case

OPTIONS = '<option value="">Choose</option><option value="in">India</option>'


def select(options=OPTIONS, attrs='aria-label="Country"'):
    return f"<select {attrs}>{options}</select>"


@pytest.mark.parametrize(
    "source,by,name,value",
    [
        (select(), "label", "Country", "in"),
        (
            "<label>Country" + select(attrs='data-testid="country"') + "</label>",
            "test_id",
            "country",
            "in",
        ),
        ('<label for="c">Country</label>' + select(attrs='id="c"'), "label", "Country", "in"),
        (select(attrs='data-testid="country"'), "test_id", "country", "in"),
        (select(OPTIONS.replace('value="in"', 'value="i&amp;n"')), "label", "Country", "i&n"),
        (select(OPTIONS.replace('value="in"', 'value="日本"')), "label", "Country", "日本"),
        (
            select(OPTIONS.replace('value="in"', 'value="' + "x" * 200 + '"')),
            "label",
            "Country",
            "x" * 200,
        ),
        (
            select(OPTIONS.replace('value=""', 'value="" disabled selected')),
            "label",
            "Country",
            "in",
        ),
        (
            select(
                '<option value="">Choose</option><option value="us" disabled>USA</option>'
                '<option value="in">India</option>'
            ),
            "label",
            "Country",
            "in",
        ),
    ],
)
def test_simple_static_select_drafts_exact_reviewed_value(source, by, name, value):
    flows, notes = discover_html_inputs("index.html", source)
    assert len(flows) == 1 and "assumptions" in notes[0]
    flow = flows[0][0]
    assert flow.actions[0].action == "select_option"
    assert flow.actions[0].locator.by == by and flow.actions[0].locator.name == name
    assert flow.actions[0].value == flow.assertions[0].value == value
    _, analysis, batch = discovered(source)
    assert batch.proposals[0].expectation_basis == "assumption"
    assert not batch.proposals[0].expectation_evidence
    case, _ = compile_case(analysis, batch.proposals[0])
    assert case.ui_flow == flow and case.provenance.locator == "line:1:select"
    assert case.expectation_basis == "assumption"
    evidence = next(e for e in analysis.evidence if e.evidence_id == analysis.facts[0].evidence_id)
    assert json.loads(evidence.excerpt)["profile"] == "static-html-select-v1"
    assert "reviewed option value" in analysis.facts[0].expected_behavior


@pytest.mark.parametrize(
    "attrs",
    [
        "multiple",
        'multiple="false"',
        'size="1"',
        'role="combobox"',
        "disabled",
        "readonly",
        "hidden",
        "inert",
        'aria-hidden="true"',
        'aria-disabled="true"',
        'aria-readonly="true"',
        'style="display:none"',
        'onchange="save()"',
        ':value="choice"',
        'aria-labelledby="c"',
        'name="api_key"',
        'autocomplete="one-time-code"',
        'id="secret"',
    ],
)
def test_unsupported_select_controls_are_excluded(attrs):
    assert not discover_html_inputs("index.html", select(attrs='aria-label="Country" ' + attrs))[0]


@pytest.mark.parametrize(
    "options",
    [
        "",
        '<option value="in">India</option>',
        '<option>Choose</option><option value="in">India</option>',
        OPTIONS.replace('value="in"', ""),
        OPTIONS.replace('value="in"', 'value=""'),
        OPTIONS.replace('value="in"', 'value="in" selected'),
        OPTIONS.replace('value=""', 'value="" disabled'),
        OPTIONS.replace('value="in"', 'value="in" disabled'),
        OPTIONS.replace('value="in"', 'value="in" aria-disabled="true"'),
        OPTIONS.replace('value="in"', 'value="in" hidden'),
        OPTIONS.replace('value="in"', 'value="in" onchange="save()"'),
        OPTIONS.replace('value="in"', 'value="{choice}"'),
        OPTIONS.replace('value="in"', 'value="' + "x" * 201 + '"'),
        OPTIONS.replace('value="in"', 'value="in&#10;x"'),
        OPTIONS.replace('value="in"', 'value="api_key"'),
        OPTIONS.replace("India", "Secret"),
        OPTIONS.replace("India", ""),
        OPTIONS.replace("India", '<input aria-label="Nested">'),
        OPTIONS.replace("India", "<span>India</span>"),
        OPTIONS.replace("India", '<img alt="India">'),
        '<option value="">Choose</option><optgroup label="Countries">'
        '<option value="in">India</option></optgroup>',
        '<option value="">Choose</option>'
        + "".join(f'<option value="v{i}">Choice {i}</option>' for i in range(20)),
    ],
)
def test_ambiguous_dynamic_sensitive_or_unbounded_choices_are_excluded(options):
    assert not discover_html_inputs("index.html", select(options))[0]


def test_ambiguity_sensitive_identity_context_and_shared_budget():
    for source in (
        "<label>Country" + select(attrs="") + "</label>",
        select() + select(),
        select(attrs='aria-label="Secret" data-testid="country"'),
        "<template>" + select() + "</template>",
        "<fieldset disabled>" + select() + "</fieldset>",
        "<label>Shared<input>" + select(attrs="") + "</label>",
        "<select>" + select() + "</select>",
    ):
        assert not discover_html_inputs("index.html", source)[0]
    source = "".join(select(attrs=f'aria-label="Country {i}"') for i in range(11))
    flows, notes = discover_html_inputs("index.html", source + '<input aria-label="Name">')
    assert len(flows) == 10 and "2 eligible controls omitted" in notes[1]
    assert all(flow.actions[0].action == "select_option" for flow, _ in flows)


def test_source_option_changes_and_profile_mismatches_cannot_bypass_review():
    _, analysis, batch = discovered(select())
    proposal = batch.proposals[0]
    evidence = next(e for e in analysis.evidence if e.evidence_id == analysis.facts[0].evidence_id)
    for changes in ("value", "profile", "action", "assertion"):
        fragment = json.loads(evidence.excerpt)
        if changes == "value":
            fragment["flow"]["actions"][0]["value"] = "us"
        elif changes == "profile":
            fragment["profile"] = "unknown"
        elif changes == "action":
            fragment["flow"]["actions"][0]["action"] = "fill"
        else:
            fragment["flow"]["assertions"][0]["value"] = "us"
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
