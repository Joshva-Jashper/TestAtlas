"""Documented scalar constants become exact, bounded reviewed expectations."""

from decimal import Decimal

import pytest
from test_array_contracts import checker
from test_contract_compilation import compiled, inputs

from testatlas.domain.run_plan import SavedRunPlan
from testatlas.services.test_compilation import CompilationBlocked, compilation_preview


@pytest.mark.parametrize(
    "schema,value,other",
    [
        ({"type": "integer", "const": 42}, 42, 41),
        ({"type": "integer", "const": 1.0}, Decimal("1"), 2),
        ({"type": "number", "const": 0.1}, Decimal("0.1"), Decimal("0.2")),
        ({"type": "boolean", "const": False}, False, True),
        ({"type": "string", "const": ""}, "", "other"),
        ({"type": "string", "const": "ready", "enum": ["ready", "done"]}, "ready", "done"),
        ({"type": "string", "nullable": True, "const": None}, None, "other"),
        ({"type": ["number", "null"], "const": 0}, 0, None),
    ],
)
def test_constant_checks_exact_values_and_roundtrips(schema, value, other):
    plan = compiled(schema=schema)
    shape = plan.tests[0].response_shape
    assert shape.enum == (schema["const"],)
    assert checker()(value, shape.model_dump()) is None
    assert checker()(other, shape.model_dump()) == "$:enum"
    assert SavedRunPlan.model_validate_json(plan.model_dump_json()) == plan
    assert plan.tests[0].expectation_basis == "documented"
    assert plan.tests[0].provenance.evidence_id


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "integer", "const": True},
        {"type": "boolean", "const": 0},
        {"type": "string", "const": None},
        {"type": "integer", "const": 1.1},
        {"type": "number", "const": float("inf")},
        {"type": "number", "const": float("nan")},
        {"type": "number", "const": 1e13},
        {"type": "object", "const": {}},
        {"type": "array", "const": []},
        {"const": 42},
        {"type": "string", "const": "x" * 129},
        {"type": "string", "const": "line\nbreak"},
        {"type": "integer", "const": 42, "enum": [41]},
        {"type": "integer", "const": 42, "enum": [42, True]},
        {"type": "integer", "const": 42, "enum": [42, 42]},
        {"type": "integer", "const": 42, "enum": None},
        {"type": "integer", "const": 42, "minimum": 43},
        {"type": "string", "const": "x", "minLength": 2},
        {"type": "string", "const": "x", "pattern": "x"},
    ],
)
def test_invalid_or_conflicting_constant_blocks_preview_and_compilation(schema):
    _, analysis, batch, _ = inputs(schema)
    assert not compilation_preview(analysis, batch)["cases"][0]["supported"]
    with pytest.raises(CompilationBlocked):
        compiled(schema=schema)


def test_nested_constant_reports_only_path_and_missing_remains_distinct():
    schema = {
        "type": "array",
        "items": {
            "type": "object",
            "required": ["total"],
            "properties": {"total": {"type": "integer", "const": 42}},
        },
    }
    shape = compiled(schema=schema).tests[0].response_shape.model_dump()
    assert checker()([{"total": 42}, {"total": 41}], shape) == "$/1/total:enum"
    assert checker()([{}], shape) == "$/0/total:missing"
    assert checker()([{"total": True}], shape) == "$/0/total:expected_integer"


def test_constant_changes_are_definition_changes_and_equivalent_enums_are_stable():
    from test_execution_comparisons import attempt

    from testatlas.services.execution_comparisons import compare_executions

    before = compiled(schema={"type": "integer", "const": 42})
    after = compiled(schema={"type": "integer", "const": 41})
    assert (
        compare_executions(before, attempt(before), after, attempt(after)).counts[
            "definition_changed"
        ]
        == 1
    )
    equivalent = compiled(schema={"type": "integer", "enum": [42]})
    assert before.tests[0].response_shape == equivalent.tests[0].response_shape
