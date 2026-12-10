import json

import pytest
from test_query_parameters import param
from test_source_analysis import contract, plan

from testatlas.domain.query_parameters import request_parameters, validate_path
from testatlas.domain.run_plan import SmokeTest
from testatlas.services.source_analysis import analyze_sources, contract_proposals
from testatlas.services.test_compilation import CompilationBlocked, compile_case


def path_param(value=2, **overrides):
    return param(
        "id",
        overrides.pop("schema", {"type": "integer", "enum": [value]}),
        **{"in": "path", **overrides},
    )


def analyzed(parameters=None, route="/users/{id}", inherited=None):
    original = plan()
    source = contract(
        {
            route: {
                "parameters": inherited or [],
                "get": {
                    "parameters": parameters if parameters is not None else [path_param()],
                    "responses": {"200": {"description": "OK"}},
                },
            }
        }
    )
    analysis = analyze_sources(original, ("openapi.json",), 0, {"openapi.json": source})
    return original, analysis, contract_proposals(analysis)


def test_compilation_preserves_template_and_binds_values_to_evidence():
    original, analysis, batch = analyzed([path_param(), param()])
    case, _ = compile_case(analysis, batch.proposals[0])
    assert case.path == "/users/2" and case.path_template == "/users/{id}"
    assert case.path_params == {"id": 2} and case.query_params == {"limit": 2}
    assert "synthetic path inputs" in case.expectation
    from testatlas.web.source_planning import render_source_panel

    assert "Synthetic path inputs" in render_source_panel(original, analysis, batch, ("openai",))
    fact = analysis.facts[0]
    evidence = next(e for e in analysis.evidence if e.evidence_id == fact.evidence_id)
    fragment = json.loads(evidence.excerpt)
    fragment["query_parameters"]["operation"][0]["schema"]["enum"] = [3]
    altered = analysis.model_copy(
        update={"evidence": (evidence.model_copy(update={"excerpt": json.dumps(fragment)}),)}
    )
    with pytest.raises(CompilationBlocked, match="pinned contract fact"):
        compile_case(altered, batch.proposals[0])
    with pytest.raises(ValueError, match="template"):
        SmokeTest.model_validate({**case.model_dump(), "path": "/users/3"})


@pytest.mark.parametrize(
    "value",
    [
        "a/b",
        "..",
        ".",
        "%2f",
        "%252e",
        "a?b",
        "a#b",
        "a b",
        "é",
        "a\\b",
        "https:example",
        "",
        True,
        1.5,
    ],
)
def test_unsafe_path_segments_are_rejected(value):
    with pytest.raises(ValueError):
        validate_path({"id": value})


@pytest.mark.parametrize(
    "route,parameters",
    [
        ("/users/{id}", []),
        ("/users", [path_param()]),
        ("/users/prefix-{id}", [path_param()]),
        ("//{id}", [path_param()]),
        ("/users/{id}/..", [path_param()]),
        ("/users/{bad}", [path_param()]),
        ("/users/{id}", [path_param(required=False)]),
        ("/users/{id}", [path_param(style="label")]),
        ("/users/{id}", [path_param(explode=True)]),
        ("/users/{id}", [path_param(schema={"type": "boolean"})]),
        ("/users/{id}", [path_param(schema={"type": "string", "enum": ["../admin"]})]),
        ("/users/{id}", [path_param(schema={"type": "string", "format": "uuid"})]),
        ("/users/{token}", [param("token", {"type": "string"}, **{"in": "path"})]),
    ],
)
def test_unsupported_prerequisites_never_become_proposals(route, parameters):
    _, analysis, batch = analyzed(parameters, route)
    assert not batch.proposals and not any(f.automatic_proposal for f in analysis.facts)


def test_inherited_path_values_can_be_overridden_and_repeated_placeholders_are_consistent():
    query, paths, concrete = request_parameters(
        "/users/{id}/{id}", [path_param(3)], [path_param(4)]
    )
    assert query == {} and paths == {"id": 4} and concrete == "/users/4/4"
    _, analysis, batch = analyzed([], inherited=[path_param(3)])
    assert compile_case(analysis, batch.proposals[0])[0].path == "/users/3"


def test_compared_resource_values_are_definition_changes_and_failures_explain_assumptions():
    from test_execution_comparisons import attempt

    from testatlas.services.execution_comparisons import compare_executions
    from testatlas.services.failure_explanations import build_failure_report
    from testatlas.services.test_compilation import (
        CompilationRequest,
        compile_plan,
        proposal_digest,
    )

    plans = []
    for value in (2, 3):
        original, analysis, batch = analyzed([path_param(value)])
        plans.append(
            compile_plan(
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
        )
    left, right = plans
    failed = attempt(right, {right.tests[0].test_id: "failed"})
    report = compare_executions(left, attempt(left), right, failed)
    assert report.counts["definition_changed"] == 1
    explanation = build_failure_report(right, failed)
    assert "synthetic_path_inputs" in explanation.model_dump_json()


@pytest.mark.parametrize(
    "schema,value",
    [
        ({"type": "string"}, "testatlas"),
        ({"type": "string", "enum": ["item-2_a"]}, "item-2_a"),
        ({"type": "integer", "maximum": -2}, -2),
    ],
)
def test_safe_identifier_synthesis(schema, value):
    _, analysis, batch = analyzed([path_param(schema=schema)])
    case, _ = compile_case(analysis, batch.proposals[0])
    assert case.path == f"/users/{value}" and case.path_params == {"id": value}
    assert SmokeTest.model_validate(case.model_dump()).path == case.path


def test_manifest_scope_template_and_secret_path_values():
    _, analysis, batch = analyzed()
    case, _ = compile_case(analysis, batch.proposals[0])
    for changes in (
        {"kind": "ui"},
        {"path_template": None},
        {"path_params": {}},
        {"path_template": "/users/prefix-{id}", "path": "/users/prefix-2"},
    ):
        with pytest.raises(ValueError):
            SmokeTest.model_validate({**case.model_dump(), **changes})
    value = "ghp_" + "a" * 36
    _, analysis, batch = analyzed([path_param(schema={"type": "string", "enum": [value]})])
    assert not batch.proposals and not analysis.facts[0].path_params
    assert value not in analysis.model_dump_json()
