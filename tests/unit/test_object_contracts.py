import pytest
from test_array_contracts import checker
from test_contract_compilation import compiled, inputs

from testatlas.domain.response_shape import ResponseShape
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.services.test_compilation import CompilationBlocked, compilation_preview

SCHEMA = {
    "type": "object",
    "properties": {"id": {"type": "integer"}},
    "required": ["id"],
    "additionalProperties": False,
}


@pytest.mark.parametrize(
    "schema,body,error",
    [
        (SCHEMA, {"id": 1}, None),
        (
            SCHEMA,
            {"id": 1, "private-response-key": "private-response-value"},
            "$:additional_properties",
        ),
        (SCHEMA, {}, "$/id:missing"),
        (SCHEMA, {"id": True}, "$/id:expected_integer"),
        (SCHEMA, [], "$:expected_object"),
        ({"type": "object", "additionalProperties": False}, {}, None),
        (
            {"type": "object", "additionalProperties": False},
            {"private-response-key": 1},
            "$:additional_properties",
        ),
        ({"type": "object", "additionalProperties": True}, {"extra": 1}, None),
        ({"type": "object"}, {"extra": 1}, None),
        ({"type": "object", "minProperties": 1}, {}, "$:min_properties"),
        ({"type": "object", "minProperties": 1}, {"a": 1}, None),
        ({"type": "object", "maxProperties": 1}, {"a": 1}, None),
        ({"type": "object", "maxProperties": 1}, {"a": 1, "b": 2}, "$:max_properties"),
        ({"type": "object", "minProperties": 0, "maxProperties": 0}, {}, None),
        ({"type": "object", "maxProperties": 0}, {"extra": 1}, "$:max_properties"),
        ({"type": "object", "minProperties": 1000}, {str(i): i for i in range(1000)}, None),
        (
            {"type": "object", "properties": {"a/b~c": {"type": "array", "items": SCHEMA}}},
            {"a/b~c": [{"id": 1}, {"id": 2, "private-response-key": 3}]},
            "$/a~1b~0c/1:additional_properties",
        ),
        (
            {"type": "array", "items": {"type": "object", "minProperties": 1}},
            [{}, {"a": 1}],
            "$/0:min_properties",
        ),
        (
            {
                "type": "object",
                "additionalProperties": True,
                "properties": {"id": {"type": "integer"}},
            },
            {"id": False, "extra": 1},
            "$/id:expected_integer",
        ),
    ],
)
def test_object_rules_check_real_platform_checker_without_echoing_unknown_keys(schema, body, error):
    plan = compiled(schema=schema)
    shape = plan.tests[0].response_shape
    assert checker()(body, shape.model_dump(mode="json")) == error
    assert SavedRunPlan.model_validate_json(plan.model_dump_json()) == plan
    if error:
        assert "private-response-" not in error


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "string", "additionalProperties": False},
        {"type": "array", "minProperties": 0},
        {"type": "integer", "maxProperties": 1},
        {"type": "object", "additionalProperties": 0},
        {"type": "object", "additionalProperties": "false"},
        {"type": "object", "additionalProperties": None},
        {"type": "object", "additionalProperties": {"type": "string"}},
        {"type": "object", "minProperties": None},
        {"type": "object", "minProperties": -1},
        {"type": "object", "minProperties": True},
        {"type": "object", "maxProperties": 1.0},
        {"type": "object", "maxProperties": "2"},
        {"type": "object", "maxProperties": 1001},
        {"type": "object", "minProperties": 2, "maxProperties": 1},
        {"type": "object", "additionalProperties": False, "minProperties": 1},
        {**SCHEMA, "minProperties": 2},
        {**SCHEMA, "maxProperties": 0},
        {"type": "object", "patternProperties": {"^a": {"type": "string"}}},
        {"type": "object", "unevaluatedProperties": False},
        {"type": "object", "propertyNames": {"minLength": 1}},
    ],
)
def test_unsupported_object_rules_are_blocked_before_execution(schema):
    _, analysis, batch, _ = inputs(schema)
    assert not compilation_preview(analysis, batch)["cases"][0]["supported"]
    with pytest.raises(CompilationBlocked):
        compiled(schema=schema)


@pytest.mark.parametrize(
    "shape",
    [
        {"type": "object", "additional_properties": 0},
        {"type": "object", "additional_properties": "false"},
        {"type": "object", "min_properties": True},
        {"type": "object", "max_properties": "2"},
        {"type": "array", "additional_properties": False},
        {"type": "object", "additional_properties": False, "min_properties": 1},
        {"type": "object", "min_properties": 3, "max_properties": 2},
        {
            "type": "object",
            "max_properties": 0,
            "properties": {"id": {"type": "integer"}},
            "required": ["id"],
        },
    ],
)
def test_saved_shape_validation_cannot_bypass_object_contract_rules(shape):
    with pytest.raises(ValueError):
        ResponseShape.model_validate(shape)


def test_zero_and_false_are_preserved_and_legacy_shapes_serialize_identically():
    legacy = {"type": "object", "properties": {}, "required": []}
    assert ResponseShape(type="object").model_dump(mode="json") == legacy
    shape = (
        compiled(
            schema={
                "type": "object",
                "additionalProperties": False,
                "minProperties": 0,
                "maxProperties": 0,
            }
        )
        .tests[0]
        .response_shape
    )
    assert shape.model_dump(mode="json") == {
        **legacy,
        "additional_properties": False,
        "min_properties": 0,
        "max_properties": 0,
    }


@pytest.mark.parametrize(
    "rule", [{"additionalProperties": False}, {"minProperties": 1}, {"maxProperties": 1}]
)
def test_new_object_rule_changes_test_definition_and_failure_explanation(rule):
    from test_execution_comparisons import attempt

    from testatlas.services.execution_comparisons import compare_executions
    from testatlas.services.failure_explanations import build_failure_report

    schema = {"type": "object", "properties": {"id": {"type": "integer"}}}
    before, after = compiled(schema=schema), compiled(schema={**schema, **rule})
    error = (
        "$:"
        + {
            "additionalProperties": "additional_properties",
            "minProperties": "min_properties",
            "maxProperties": "max_properties",
        }[next(iter(rule))]
    )
    failed = attempt(after, {after.tests[0].test_id: "failed"})
    failed = failed.model_copy(
        update={
            "outcomes": (
                failed.outcomes[0].model_copy(
                    update={
                        "actual_http_status": after.tests[0].expected_http_status,
                        "json_shape_matches": False,
                        "json_error_path": error,
                    }
                ),
            )
        }
    )
    assert (
        compare_executions(before, attempt(before), after, failed).counts["definition_changed"] == 1
    )
    assert error in build_failure_report(after, failed).model_dump_json()
