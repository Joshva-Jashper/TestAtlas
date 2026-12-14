"""Exercise the real platform-owned checker and contract boundary for list responses."""

import ast
from decimal import Decimal

import pytest
from test_contract_compilation import compiled, inputs

from testatlas.domain.response_shape import ResponseShape
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.services.smoke_suite import _TEST_SOURCE
from testatlas.services.test_compilation import CompilationBlocked, compilation_preview

ITEM = {"type": "object", "required": ["id"], "properties": {"id": {"type": "integer"}}}


def checker():
    node = next(
        n
        for n in ast.parse(_TEST_SOURCE).body
        if isinstance(n, ast.FunctionDef) and n.name == "shape_error"
    )
    namespace = {"Decimal": Decimal}
    exec(compile(ast.Module(body=[node], type_ignores=[]), "platform_checker", "exec"), namespace)
    return namespace["shape_error"]


@pytest.mark.parametrize(
    "schema,body,error",
    [
        ({"type": "array", "items": ITEM}, [{"id": 1}, {}], "$/1/id:missing"),
        ({"type": "array", "items": ITEM}, [{"id": 1}, {"id": True}], "$/1/id:expected_integer"),
        ({"type": "array", "items": ITEM}, [{"id": Decimal("1.0")}, {"id": 2}], None),
        ({"type": "array", "items": ITEM}, [], None),
        ({"type": "array", "items": ITEM}, {}, "$:expected_array"),
        ({"type": "array", "minItems": 1}, [], "$:min_items"),
        ({"type": "array", "maxItems": 0}, [1], "$:max_items"),
        ({"type": "array", "minItems": 0, "maxItems": 0}, [], None),
        ({"type": "array", "minItems": 1, "maxItems": 2}, [1, 2], None),
        (
            {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
            [["ok"], [2]],
            "$/1/0:expected_string",
        ),
        (
            {"type": "object", "properties": {"a~/b": {"type": "array", "items": ITEM}}},
            {"a~/b": [{}]},
            "$/a~0~1b/0/id:missing",
        ),
        ({"type": "object", "properties": {"items": {"type": "array", "items": ITEM}}}, {}, None),
        (
            {"type": "array", "items": {"type": "null"}},
            [None, "secret-response-value"],
            "$/1:expected_null",
        ),
        ({"type": "array", "items": {"type": "number"}}, [True], "$/0:expected_number"),
    ],
)
def test_reviewed_array_checks_report_only_the_exact_failure_path(schema, body, error):
    plan = compiled(schema=schema)
    shape = plan.tests[0].response_shape
    assert checker()(body, shape.model_dump()) == error
    assert SavedRunPlan.model_validate_json(plan.model_dump_json()) == plan


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "array", "items": True},
        {"type": "array", "items": False},
        {"type": "array", "items": None},
        {"type": "array", "items": {}},
        {"type": "array", "items": [{"type": "string"}]},
        {"type": "array", "items": {"type": "string", "format": "email"}},
        {"type": "array", "prefixItems": [{"type": "string"}]},
        {"type": "array", "uniqueItems": True},
        {"type": "array", "contains": ITEM},
        {"type": "array", "minItems": -1},
        {"type": "array", "maxItems": 1001},
        {"type": "array", "minItems": True},
        {"type": "array", "maxItems": 1.0},
        {"type": "array", "minItems": None},
        {"type": "array", "minItems": 3, "maxItems": 2},
        {"type": "object", "items": ITEM},
        {"type": "string", "minItems": 1},
    ],
)
def test_unsupported_array_constraints_block_instead_of_being_dropped(schema):
    _, analysis, batch, _ = inputs(schema)
    assert not compilation_preview(analysis, batch)["cases"][0]["supported"]
    with pytest.raises(CompilationBlocked):
        compiled(schema=schema)


def test_item_edges_share_existing_depth_and_node_budgets():
    schema = {"type": "string"}
    for _ in range(4):
        schema = {"type": "array", "items": schema}
    assert (
        checker()([[[["ok"]]]], compiled(schema=schema).tests[0].response_shape.model_dump())
        is None
    )
    with pytest.raises(CompilationBlocked):
        compiled(schema={"type": "array", "items": schema})
    for count in (38, 39):
        schema = {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {str(i): {"type": "string"} for i in range(count)},
            },
        }
        if count == 38:
            assert compiled(schema=schema).tests[0].response_shape.items.type == "object"
        else:
            with pytest.raises(CompilationBlocked):
                compiled(schema=schema)
    with pytest.raises(ValueError):
        ResponseShape(type="array", min_items=5, max_items=4)
    with pytest.raises(ValueError):
        ResponseShape(type="object", items=ResponseShape(type="string"))


def test_type_only_legacy_shapes_serialize_unchanged_and_do_not_sample_items():
    shape = ResponseShape(type="array")
    assert shape.model_dump(mode="json") == {"type": "array", "properties": {}, "required": []}
    assert checker()([1, {}, None], shape.model_dump()) is None
    shape = compiled(schema={"type": "array", "items": ITEM}).tests[0].response_shape
    assert checker()([{"id": 1}] * 1000 + [{"id": "bad"}], shape.model_dump()) == (
        "$/1000/id:expected_integer"
    )


def test_changed_item_requirement_is_a_definition_change():
    from test_execution_comparisons import attempt

    from testatlas.services.execution_comparisons import compare_executions

    before = compiled(schema={"type": "array", "items": ITEM})
    after = compiled(schema={"type": "array", "items": {"type": "string"}})
    report = compare_executions(before, attempt(before), after, attempt(after))
    assert report.counts["definition_changed"] == 1
