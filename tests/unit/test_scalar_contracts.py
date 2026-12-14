from decimal import Decimal

import pytest
from test_array_contracts import checker
from test_contract_compilation import compiled, inputs

from testatlas.domain.response_shape import ResponseShape
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.services.test_compilation import CompilationBlocked, compilation_preview


@pytest.mark.parametrize(
    "schema,body,error",
    [
        ({"type": "string", "enum": ["ready", "done"]}, "ready", None),
        ({"type": "string", "enum": ["ready", "done"]}, "private-wrong-value", "$:enum"),
        ({"type": "string", "minLength": 2, "maxLength": 4}, "a", "$:min_length"),
        ({"type": "string", "minLength": 2, "maxLength": 4}, "abcde", "$:max_length"),
        ({"type": "string", "minLength": 2, "maxLength": 4}, "ab", None),
        ({"type": "string", "minLength": 2, "maxLength": 4}, "abcd", None),
        ({"type": "string", "minLength": 0, "maxLength": 0, "enum": [""]}, "", None),
        ({"type": "string", "minLength": 1, "maxLength": 1}, "😀", None),
        ({"type": "number", "minimum": 0.1, "maximum": 0.3}, Decimal("0.1"), None),
        ({"type": "number", "minimum": 0.1, "maximum": 0.3}, Decimal("0.3"), None),
        ({"type": "number", "minimum": 0.1}, Decimal("0.099999999999"), "$:minimum"),
        ({"type": "number", "maximum": 0.3}, Decimal("0.300000000001"), "$:maximum"),
        ({"type": "number", "enum": [0.1, 0.3]}, Decimal("0.1"), None),
        ({"type": "number", "enum": [0.1, 0.3]}, Decimal("0.2"), "$:enum"),
        ({"type": "integer", "enum": [1.0, 2], "minimum": 1, "maximum": 2}, Decimal("1.0"), None),
        ({"type": "integer", "minimum": 0}, True, "$:expected_integer"),
        ({"type": "boolean", "enum": [True]}, False, "$:enum"),
        ({"type": "boolean", "enum": [True]}, 1, "$:expected_boolean"),
        ({"type": "null", "enum": [None]}, None, None),
        (
            {
                "type": "object",
                "properties": {
                    "items": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"state": {"type": "string", "enum": ["ready"]}},
                        },
                    }
                },
            },
            {"items": [{"state": "ready"}, {"state": "bad"}]},
            "$/items/1/state:enum",
        ),
    ],
)
def test_reviewed_constraints_check_boundaries_without_reporting_values(schema, body, error):
    plan = compiled(schema=schema)
    assert checker()(body, plan.tests[0].response_shape.model_dump()) == error
    assert SavedRunPlan.model_validate_json(plan.model_dump_json()) == plan


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "string", "enum": []},
        {"type": "integer", "enum": [True]},
        {"type": "boolean", "enum": [1]},
        {"type": "number", "enum": ["1"]},
        {"type": "integer", "enum": [1.1]},
        {"type": "null", "enum": [False]},
        {"type": "array", "enum": [1]},
        {"type": "object", "enum": [{}]},
        {"type": "string", "enum": ["x", "x"]},
        {"type": "number", "enum": [1, 1.0]},
        {"type": "string", "enum": [str(i) for i in range(17)]},
        {"type": "string", "enum": ["x" * 129]},
        {"type": "string", "enum": ["a\nb"]},
        {"type": "number", "enum": [float("nan")]},
        {"type": "number", "enum": [float("inf")]},
        {"type": "number", "enum": [10**1000]},
        {"type": "string", "enum": ["😀" * 100]},
        {"type": "string", "minLength": -1},
        {"type": "string", "maxLength": 10001},
        {"type": "string", "minLength": True},
        {"type": "string", "maxLength": 2.0},
        {"type": "string", "minLength": 3, "maxLength": 2},
        {"type": "number", "minLength": 1},
        {"type": "string", "minimum": 1},
        {"type": "integer", "minimum": 1.1, "maximum": 1.9},
        {"type": "number", "minimum": 3, "maximum": 2},
        {"type": "number", "minimum": True},
        {"type": "number", "maximum": "2"},
        {"type": "number", "minimum": float("nan")},
        {"type": "number", "maximum": float("inf")},
        {"type": "number", "minimum": 10**1000},
        {"type": "string", "enum": ["ab"], "minLength": 3},
        {"type": "integer", "enum": [1], "minimum": 2},
        {"type": "string", "enum": None},
        {"type": "string", "minLength": None},
        {"type": "number", "maximum": None},
        {"type": "number", "exclusiveMinimum": 1},
        {"type": "string", "pattern": "^a+$"},
        {"type": "string", "format": "email"},
    ],
)
def test_unsupported_or_inconsistent_scalar_constraints_block_compilation(schema):
    _, analysis, batch, _ = inputs(schema)
    assert not compilation_preview(analysis, batch)["cases"][0]["supported"]
    with pytest.raises(CompilationBlocked):
        compiled(schema=schema)


def test_saved_schema_rejects_coercion_and_legacy_serialization_stays_identical():
    for data in (
        {"type": "number", "minimum": True},
        {"type": "string", "min_length": "2"},
        {"type": "boolean", "enum": [0]},
    ):
        with pytest.raises(ValueError):
            ResponseShape.model_validate(data)
    assert ResponseShape(type="string").model_dump(mode="json") == {
        "type": "string",
        "properties": {},
        "required": [],
    }


def test_changed_scalar_rule_is_a_definition_change_and_explanation_cites_failure_path():
    from test_execution_comparisons import attempt

    from testatlas.services.execution_comparisons import compare_executions
    from testatlas.services.failure_explanations import build_failure_report

    before = compiled(schema={"type": "integer", "minimum": 0})
    after = compiled(schema={"type": "integer", "minimum": 1})
    failed = attempt(after, {after.tests[0].test_id: "failed"})
    failed = failed.model_copy(
        update={
            "outcomes": (
                failed.outcomes[0].model_copy(
                    update={
                        "actual_http_status": 201,
                        "json_shape_matches": False,
                        "json_error_path": "$:minimum",
                    }
                ),
            )
        }
    )
    assert (
        compare_executions(before, attempt(before), after, failed).counts["definition_changed"] == 1
    )
    assert "$:minimum" in build_failure_report(after, failed).model_dump_json()
