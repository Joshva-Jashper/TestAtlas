import json

import pytest
from test_query_parameters import analyzed, param

from testatlas.domain.header_parameters import ALLOWED_HEADERS, validate_headers
from testatlas.domain.query_parameters import request_parameters
from testatlas.domain.run_plan import SavedRunPlan, SmokeTest
from testatlas.services.test_compilation import CompilationBlocked, compile_case


def header(name="X-API-Version", schema=None, **overrides):
    return param(name, schema or {"type": "integer", "enum": [2]}, **{"in": "header", **overrides})


def test_headers_compile_from_exact_evidence_and_appear_in_review(tmp_path):
    original, analysis, batch = analyzed(
        [
            header(),
            header("Accept-Language", {"type": "string", "enum": ["en<GB>"]}),
        ]
    )
    case, _ = compile_case(analysis, batch.proposals[0])
    assert case.header_params == {"x-api-version": "2", "accept-language": "en<GB>"}
    assert analysis.facts[0].header_params == case.header_params
    assert "synthetic header inputs" in case.expectation
    from testatlas.web.source_planning import render_source_panel

    rendered = render_source_panel(original, analysis, batch, ("openai",))
    assert "Synthetic header inputs:" in rendered and "en&lt;GB&gt;" in rendered
    assert "en<GB>" not in rendered
    evidence = next(e for e in analysis.evidence if e.evidence_id == analysis.facts[0].evidence_id)
    fragment = json.loads(evidence.excerpt)
    fragment["query_parameters"]["operation"][0]["schema"]["enum"] = [3]
    altered = analysis.model_copy(
        update={"evidence": (evidence.model_copy(update={"excerpt": json.dumps(fragment)}),)}
    )
    with pytest.raises(CompilationBlocked, match="pinned contract fact"):
        compile_case(altered, batch.proposals[0])


def test_header_identity_is_case_insensitive_and_operation_overrides_inherited_value():
    _, analysis, batch = analyzed(
        [header("x-api-version")], [header(schema={"type": "integer", "enum": [1]})]
    )
    assert compile_case(analysis, batch.proposals[0])[0].header_params == {"x-api-version": "2"}
    with pytest.raises(ValueError, match="Duplicate"):
        request_parameters("/users", [], [header(), header("x-api-version")], include_headers=True)


@pytest.mark.parametrize(
    "schema,expected",
    [
        ({"type": "boolean", "enum": [False]}, "false"),
        ({"type": "boolean"}, "true"),
        ({"type": "integer", "minimum": 3, "maximum": 5}, "3"),
        ({"type": "number", "enum": [0.5]}, "0.5"),
        ({"type": "string", "minLength": 3, "maxLength": 3}, "tes"),
        ({"type": "string", "enum": ["a&b=#c"]}, "a&b=#c"),
    ],
)
def test_header_scalars_are_bounded_and_use_simple_string_serialization(schema, expected):
    values = request_parameters("/users", [], [header(schema=schema)], include_headers=True)
    assert values[2] == {"x-api-version": expected}


@pytest.mark.parametrize(
    "name",
    [
        "Authorization",
        "authorization",
        "Cookie",
        "Host",
        "Content-Type",
        "Content-Length",
        "Transfer-Encoding",
        "Connection",
        "Accept",
        "Origin",
        "Referer",
        "X-Forwarded-Host",
        "X-Rewrite-URL",
        "X-API-Key",
        "X-Unknown",
        "X-API-Version\nBad",
    ],
)
@pytest.mark.parametrize("required", [True, False])
def test_unsupported_security_routing_and_unreviewed_header_names_block_operations(name, required):
    _, analysis, batch = analyzed([header(name, required=required)])
    assert analysis.warnings and not analysis.facts[0].automatic_proposal and not batch.proposals
    assert analysis.facts[0].header_params == {}


@pytest.mark.parametrize(
    "value",
    [
        "",
        " ",
        " leading",
        "trailing ",
        "line\nbreak",
        "line\rbreak",
        "a\tb",
        "é",
        "x" * 81,
        "Bearer value",
        "Basic value",
        "sk-" + "a" * 30,
    ],
)
def test_invalid_header_values_are_never_executable(value):
    with pytest.raises(ValueError):
        validate_headers({"X-API-Version": value})
    _, analysis, batch = analyzed([header(schema={"type": "string", "enum": [value]})])
    assert not analysis.facts[0].automatic_proposal and not batch.proposals


@pytest.mark.parametrize(
    "override",
    [
        {"style": "form"},
        {"explode": True},
        {"deprecated": True},
        {"required": "true"},
        {"allowReserved": False},
        {"schema": {"type": "array"}},
        {"$ref": "#/parameters/version"},
    ],
)
def test_unsupported_header_serialization_and_shapes_fail_closed(override):
    _, analysis, batch = analyzed([header(**override)])
    assert not batch.proposals and all(not f.automatic_proposal for f in analysis.facts)


def test_parameter_locations_remain_distinct_and_query_path_headers_combine():
    query, path, headers, concrete = request_parameters(
        "/users/{id}",
        [],
        [
            param("X-API-Version", {"type": "integer", "enum": [9]}),
            header(),
            param("id", {"type": "string", "enum": ["user_2"]}, **{"in": "path"}),
        ],
        include_headers=True,
    )
    assert query == {"X-API-Version": 9} and path == {"id": "user_2"}
    assert headers == {"x-api-version": "2"} and concrete == "/users/user_2"


def test_header_models_preserve_legacy_serialization_and_enforce_scope_and_budgets():
    base = dict(
        test_id="a" * 24,
        module_id="api",
        module_name="API",
        kind="api",
        path="/users",
        title="Users",
        expectation="HTTP 200",
    )
    assert "header_params" not in SmokeTest(**base).model_dump()
    assert validate_headers({"X-API-Version": "2"}) == {"x-api-version": "2"}
    for values in (
        {"Authorization": "value"},
        {"x-api-version": 2},
        {"X-API-Version": "2", "x-api-version": "3"},
        {key: '"' * 80 for key in ALLOWED_HEADERS},
        {**{key: "a" for key in ALLOWED_HEADERS}, "X-extra": "a"},
    ):
        with pytest.raises(ValueError):
            SmokeTest(**base, header_params=values)
    with pytest.raises(ValueError, match="standalone"):
        SmokeTest(**{**base, "kind": "ui"}, header_params={"x-api-version": "2"})


def test_saved_plan_roundtrip_definition_changes_and_failure_context():
    from test_contract_compilation import compiled
    from test_execution_comparisons import attempt

    from testatlas.services.execution_comparisons import compare_executions
    from testatlas.services.failure_explanations import build_failure_report

    before = compiled()
    case = before.tests[0].model_copy(update={"header_params": {"x-api-version": "2"}})
    after = before.model_copy(update={"tests": (case,)})
    assert SavedRunPlan.model_validate_json(after.model_dump_json()) == after
    failed = attempt(after, {case.test_id: "failed"})
    assert (
        compare_executions(before, attempt(before), after, failed).counts["definition_changed"] == 1
    )
    report = build_failure_report(after, failed)
    assert "synthetic_header_inputs" in {h.hypothesis_id for h in report.cases[0].hypotheses}
