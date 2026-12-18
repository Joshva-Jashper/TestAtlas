from decimal import Decimal

import pytest
from test_array_contracts import checker
from test_contract_compilation import compiled, inputs

from testatlas.domain.response_shape import ResponseShape
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.services.test_compilation import CompilationBlocked, compilation_preview


@pytest.mark.parametrize(
    "kind,value",
    [
        ("string", "ready"),
        ("number", 1),
        ("integer", 1),
        ("boolean", False),
        ("object", {}),
        ("array", []),
    ],
)
@pytest.mark.parametrize("notation", ["nullable", "type-union", "reversed-union"])
def test_nullable_forms_accept_null_and_concrete_type_without_changing_legacy(
    kind, value, notation
):
    raw = (
        {"type": kind, "nullable": True}
        if notation == "nullable"
        else {"type": [kind, "null"] if notation == "type-union" else ["null", kind]}
    )
    plan = compiled(schema=raw)
    shape = plan.tests[0].response_shape
    assert shape.type == kind and shape.nullable is True
    assert checker()(None, shape.model_dump(mode="json")) is None
    assert checker()(value, shape.model_dump(mode="json")) is None
    assert SavedRunPlan.model_validate_json(plan.model_dump_json()) == plan


@pytest.mark.parametrize(
    "schema,body,error",
    [
        ({"type": "string"}, None, "$:expected_string"),
        ({"type": "string", "nullable": False}, None, "$:expected_string"),
        ({"type": "null"}, None, None),
        ({"type": "null"}, "private-response-value", "$:expected_null"),
        ({"type": "string", "nullable": True}, 1, "$:expected_string"),
        ({"type": "integer", "nullable": True}, True, "$:expected_integer"),
        ({"type": "boolean", "nullable": True}, 0, "$:expected_boolean"),
        ({"type": "string", "nullable": True, "enum": ["ready", None], "minLength": 5}, None, None),
        ({"type": ["string", "null"], "enum": ["ready"]}, None, "$:enum"),
        ({"type": "string", "nullable": True, "enum": [None]}, None, None),
        ({"type": "string", "nullable": True, "enum": [None]}, "", "$:enum"),
        ({"type": ["integer", "null"], "enum": [1, None]}, 1, None),
        ({"type": ["integer", "null"], "enum": [1, None]}, 2, "$:enum"),
        ({"type": ["number", "null"], "enum": [0.1, None]}, Decimal("0.1"), None),
        ({"type": "integer", "nullable": True, "minimum": 2}, None, None),
        ({"type": "integer", "nullable": True, "minimum": 2}, 1, "$:minimum"),
        ({"type": ["array", "null"], "items": {"type": "string"}, "minItems": 1}, None, None),
        (
            {"type": ["array", "null"], "items": {"type": "string"}, "minItems": 1},
            [],
            "$:min_items",
        ),
        (
            {
                "type": ["object", "null"],
                "additionalProperties": False,
                "properties": {"id": {"type": "integer"}},
                "required": ["id"],
                "minProperties": 1,
            },
            None,
            None,
        ),
        (
            {
                "type": ["object", "null"],
                "properties": {"id": {"type": "integer"}},
                "required": ["id"],
            },
            {},
            "$/id:missing",
        ),
        (
            {
                "type": "object",
                "properties": {"note": {"type": "string", "nullable": True}},
                "required": ["note"],
            },
            {},
            "$/note:missing",
        ),
        (
            {
                "type": "object",
                "properties": {"note": {"type": "string", "nullable": True}},
                "required": ["note"],
            },
            {"note": None},
            None,
        ),
        (
            {"type": "object", "properties": {"note": {"type": "string", "nullable": True}}},
            {},
            None,
        ),
        (
            {"type": "array", "items": {"type": ["string", "null"], "maxLength": 2}},
            [None, "abc"],
            "$/1:max_length",
        ),
        (
            {"type": "object", "properties": {"a/b~c": {"type": ["integer", "null"]}}},
            {"a/b~c": "private-response-value"},
            "$/a~1b~0c:expected_integer",
        ),
        ({"type": ["boolean", "null"], "enum": [False, None]}, False, None),
        ({"type": ["boolean", "null"], "enum": [False, None]}, True, "$:enum"),
    ],
)
def test_nullable_rules_keep_enum_required_and_non_null_constraints(schema, body, error):
    shape = compiled(schema=schema).tests[0].response_shape.model_dump(mode="json")
    assert checker()(body, shape) == error
    if error:
        assert "private-response-value" not in error


@pytest.mark.parametrize(
    "schema",
    [
        {"nullable": True},
        {"type": "string", "nullable": "true"},
        {"type": "string", "nullable": 1},
        {"type": "string", "nullable": None},
        {"type": "null", "nullable": True},
        {"type": "null", "nullable": False},
        {"type": []},
        {"type": ["null"]},
        {"type": ["string"]},
        {"type": ["null", "null"]},
        {"type": ["string", "number"]},
        {"type": ["string", "number", "null"]},
        {"type": ["null", {}]},
        {"type": ["null", "unknown"]},
        {"type": ["string", "null"], "nullable": False},
        {"type": "string", "enum": [None]},
        {"type": "string", "nullable": False, "enum": [None]},
        {"type": "string", "nullable": True, "enum": [None, None]},
        {"type": "number", "nullable": True, "enum": [True, None]},
        {"type": "object", "nullable": True, "enum": [None]},
        {"type": "integer", "nullable": True, "minimum": 5, "maximum": 2},
        {"oneOf": [{"type": "string"}, {"type": "null"}]},
    ],
)
def test_unsupported_unions_and_inconsistent_nullable_schemas_block_compilation(schema):
    _, analysis, batch, _ = inputs(schema)
    assert not compilation_preview(analysis, batch)["cases"][0]["supported"]
    with pytest.raises(CompilationBlocked):
        compiled(schema=schema)


@pytest.mark.parametrize(
    "shape",
    [
        {"type": "string", "nullable": 1},
        {"type": "string", "nullable": "true"},
        {"type": "null", "nullable": True},
        {"type": "null", "nullable": False},
        {"type": "integer", "nullable": False, "enum": [None]},
        {"type": "array", "nullable": True, "enum": [None]},
    ],
)
def test_saved_shapes_enforce_strict_nullable_and_enum_rules(shape):
    with pytest.raises(ValueError):
        ResponseShape.model_validate(shape)


def test_normalized_notations_match_and_legacy_serialization_preserves_false():
    before = ResponseShape(type="string").model_dump(mode="json")
    assert "nullable" not in before
    assert ResponseShape(type="string", nullable=False).model_dump(mode="json") == {
        **before,
        "nullable": False,
    }
    flag = compiled(schema={"type": "string", "nullable": True}).tests[0].response_shape
    union = compiled(schema={"type": ["null", "string"]}).tests[0].response_shape
    assert flag.model_dump(mode="json") == union.model_dump(mode="json")


def test_nullable_requirement_is_a_definition_change_and_explanation_reports_missing_field():
    from test_execution_comparisons import attempt

    from testatlas.services.execution_comparisons import compare_executions
    from testatlas.services.failure_explanations import build_failure_report

    schema = {"type": "object", "properties": {"note": {"type": "string"}}, "required": ["note"]}
    before = compiled(schema=schema)
    after = compiled(
        schema={**schema, "properties": {"note": {"type": "string", "nullable": True}}}
    )
    failed = attempt(after, {after.tests[0].test_id: "failed"})
    failed = failed.model_copy(
        update={
            "outcomes": (
                failed.outcomes[0].model_copy(
                    update={
                        "actual_http_status": after.tests[0].expected_http_status,
                        "json_shape_matches": False,
                        "json_error_path": "$/note:missing",
                    }
                ),
            )
        }
    )
    assert (
        compare_executions(before, attempt(before), after, failed).counts["definition_changed"] == 1
    )
    assert "$/note:missing" in build_failure_report(after, failed).model_dump_json()
