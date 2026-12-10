import json

import pytest
from test_source_analysis import contract, plan

from testatlas.domain.query_parameters import query_parameters, synthetic_scalar, validate_query
from testatlas.domain.run_plan import SmokeTest
from testatlas.services.source_analysis import analyze_sources, contract_proposals
from testatlas.services.test_compilation import CompilationBlocked, compile_case


def param(name="limit", schema=None, **overrides):
    return {
        "name": name,
        "in": "query",
        "required": True,
        "schema": schema or {"type": "integer", "minimum": 2, "maximum": 10},
        **overrides,
    }


def analyzed(parameters=None, path_parameters=None):
    text = contract(
        {
            "/users": {
                "parameters": path_parameters or [],
                "get": {
                    "parameters": parameters or [],
                    "responses": {"200": {"description": "OK"}},
                },
            }
        }
    )
    original = plan()
    analysis = analyze_sources(original, ("openapi.json",), 0, {"openapi.json": text})
    return original, analysis, contract_proposals(analysis)


def test_required_query_compiles_only_from_exact_evidence_and_stays_data():
    original, analysis, batch = analyzed(
        [param(), param("search", {"type": "string", "enum": ["a&b=#c ?"]})]
    )
    fact = analysis.facts[0]
    assert fact.automatic_proposal and fact.query_params == {"limit": 2, "search": "a&b=#c ?"}
    case, _ = compile_case(analysis, batch.proposals[0])
    assert case.query_params == fact.query_params and case.kind == "api"
    assert case.path == "/users" and "?" not in case.path
    assert "synthetic query inputs" in case.expectation
    from testatlas.web.source_planning import render_source_panel

    review = render_source_panel(original, analysis, batch, ("openai",))
    assert "Synthetic query inputs:" in review and "a&amp;b=#c ?" in review
    evidence = next(item for item in analysis.evidence if item.evidence_id == fact.evidence_id)
    fragment = json.loads(evidence.excerpt)
    fragment["query_parameters"]["operation"][0]["schema"]["minimum"] = 4
    altered = analysis.model_copy(
        update={"evidence": (evidence.model_copy(update={"excerpt": json.dumps(fragment)}),)}
    )
    with pytest.raises(CompilationBlocked, match="pinned contract fact"):
        compile_case(altered, batch.proposals[0])


def test_operation_overrides_path_parameters_and_duplicate_layer_is_rejected():
    inherited = param(schema={"type": "integer", "enum": [2]})
    override = param(schema={"type": "integer", "enum": [7]})
    assert query_parameters([inherited], [override]) == {"limit": 7}
    with pytest.raises(ValueError, match="Duplicate"):
        query_parameters([], [inherited, override])
    _, analysis, batch = analyzed([override], [inherited])
    assert compile_case(analysis, batch.proposals[0])[0].query_params == {"limit": 7}


@pytest.mark.parametrize(
    "schema,value",
    [
        ({"type": "boolean"}, True),
        ({"type": "integer", "minimum": 3.2, "maximum": 6}, 4),
        ({"type": "number", "minimum": 1.25, "maximum": 2}, 1.25),
        ({"type": "integer", "maximum": -3}, -3),
        ({"type": "string", "minLength": 12, "maxLength": 12}, "testatlastes"),
        ({"type": "string", "maxLength": 3}, "tes"),
        ({"type": "integer", "enum": [3, 5]}, 3),
        ({"type": "string", "default": "do-not-use-this", "example": "also-not-used"}, "testatlas"),
    ],
)
def test_synthetic_inputs_respect_supported_constraints_and_ignore_defaults(schema, value):
    result = synthetic_scalar(schema)
    if schema.get("minLength") == 12:
        assert len(result) == 12
    else:
        assert result == value and type(result) is type(value)


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "array", "items": {"type": "string"}},
        {"type": "object"},
        {"type": "null"},
        {"type": "string", "pattern": "^real$"},
        {"type": "string", "format": "email"},
        {"type": "integer", "exclusiveMinimum": 2},
        {"type": "number", "minimum": float("nan")},
        {"type": "number", "maximum": float("inf")},
        {"type": "integer", "minimum": 10**1000},
        {"type": "integer", "minimum": 4, "maximum": 2},
        {"type": "integer", "minimum": 2.2, "maximum": 2.8},
        {"type": "boolean", "enum": [1]},
        {"type": "string", "enum": []},
        {"type": "string", "enum": [""]},
        {"type": "string", "minLength": 81},
        {"type": "string", "maxLength": 0},
        {"type": "boolean", "minimum": 0},
        {"type": "integer", "minLength": 1},
    ],
)
def test_unsupported_or_impossible_schemas_do_not_generate_inputs(schema):
    with pytest.raises(ValueError):
        synthetic_scalar(schema)


@pytest.mark.parametrize(
    "parameter",
    [
        param("api_key"),
        param("access_token"),
        param("password"),
        param("key"),
        param(style="deepObject"),
        param(explode=False),
        param(allowReserved=True),
        param(required="yes"),
        param(schema={"type": "array"}),
        param(**{"$ref": "/somewhere"}),
        param(**{"in": "header"}),
        param(**{"in": "path"}),
    ],
)
def test_unsupported_prerequisites_remain_non_executable(parameter):
    _, analysis, batch = analyzed([parameter])
    assert not any(f.automatic_proposal for f in analysis.facts)
    assert not batch.proposals


@pytest.mark.parametrize(
    "value",
    [
        {"token": "synthetic"},
        {"q": "x" * 81},
        {"q": "a\nb"},
        {"q": []},
        {"q": None},
        {"limit": float("inf")},
        {"limit": 10**1000},
        {str(i): "a" for i in range(9)},
    ],
)
def test_untrusted_manifest_query_values_are_bounded(value):
    with pytest.raises(ValueError):
        validate_query(value)


def test_query_scope_and_legacy_serialization():
    base = dict(
        test_id="a" * 24,
        module_id="api",
        module_name="API",
        kind="api",
        path="/users",
        title="Users",
        expectation="HTTP 200",
    )
    assert "query_params" not in SmokeTest(**base).model_dump()
    with pytest.raises(ValueError):
        SmokeTest(**{**base, "kind": "ui"}, query_params={"limit": 2})
    with pytest.raises(ValueError):
        SmokeTest(**base, query_params={"secret": "value"})
    assert query_parameters([], [param("X", required=False, **{"in": "header"})]) == {}


def test_changed_query_inputs_are_changed_definitions_not_regressions():
    from test_execution_comparisons import another, attempt

    from testatlas.services.execution_comparisons import compare_executions
    from testatlas.services.test_compilation import (
        CompilationRequest,
        compile_plan,
        proposal_digest,
    )

    original, analysis, batch = analyzed([param()])
    before = compile_plan(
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
    after = another(before)
    after = after.model_copy(
        update={"tests": (after.tests[0].model_copy(update={"query_params": {"limit": 3}}),)}
    )
    report = compare_executions(before, attempt(before), after, attempt(after))
    assert report.cases[0].change == "definition_changed"
    assert report.counts["new_failure"] == 0


def test_failed_synthetic_query_check_requires_data_review_in_explanation():
    from test_execution_comparisons import attempt

    from testatlas.services.failure_explanations import build_failure_report
    from testatlas.services.test_compilation import (
        CompilationRequest,
        compile_plan,
        proposal_digest,
    )

    original, analysis, batch = analyzed([param()])
    compiled = compile_plan(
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
    result = attempt(compiled, {compiled.tests[0].test_id: "failed"})
    report = build_failure_report(compiled, result)
    assert "business validity needs review" in report.cases[0].summary
    assert "Synthetic query inputs" in [item.title for item in report.cases[0].hypotheses]


def test_schema_evidence_and_fact_preserve_boolean_type():
    _, analysis, batch = analyzed([param("enabled", {"type": "boolean"})])
    fact = analysis.facts[0]
    altered = analysis.model_copy(
        update={"facts": (fact.model_copy(update={"query_params": {"enabled": 1}}),)}
    )
    with pytest.raises(CompilationBlocked, match="pinned contract fact"):
        compile_case(altered, batch.proposals[0])


def test_credential_like_enum_value_is_not_copied_into_facts_or_model_context():
    from testatlas.ai.source_planning import source_context

    key = "sk-" + "x" * 20
    _, analysis, batch = analyzed([param("search", {"type": "string", "enum": [key]})])
    assert not batch.proposals and not analysis.facts[0].query_params
    assert key not in analysis.model_dump_json() and key not in source_context(analysis)
