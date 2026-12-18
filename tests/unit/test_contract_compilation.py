import io
import json
import zipfile
from uuid import uuid4

import pytest
from pydantic import ValidationError
from test_source_analysis import contract, plan

from testatlas.domain.execution import TestOutcome as Outcome
from testatlas.domain.response_shape import ResponseShape
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.services.run_store import RunPlanStore
from testatlas.services.smoke_suite import export_smoke_bundle
from testatlas.services.source_analysis import analyze_sources, contract_proposals
from testatlas.services.test_compilation import (
    CompilationBlocked,
    CompilationRequest,
    compilation_preview,
    compile_case,
    compile_plan,
    proposal_digest,
)

SHAPE = {
    "type": "object",
    "required": ["id"],
    "properties": {"id": {"type": "integer"}, "name": {"type": "string"}},
}


def inputs(schema=SHAPE, *, route="/users", status="201", **response):
    if schema is not None:
        response["content"] = {"application/json": {"schema": schema}}
    content = contract({route: {"get": {"responses": {status: response}}}})
    original = plan()
    analysis = analyze_sources(original, ("openapi.json",), 0, {"openapi.json": content})
    batch = contract_proposals(analysis)
    selection = CompilationRequest(
        analysis_id=analysis.analysis_id,
        proposal_digest=proposal_digest(batch),
        case_ids=tuple(p.case_id for p in batch.proposals),
        reviewed=True,
    )
    return original, analysis, batch, selection


def compiled(**kwargs):
    return compile_plan(*inputs(**kwargs))


def test_compilation_creates_immutable_plan_with_review_and_exact_provenance():
    original, analysis, batch, selection = inputs()
    saved = original.model_dump_json()
    result = compile_plan(original, analysis, batch, selection)
    assert result.run_id != original.run_id and result.suite_kind == "contract"
    assert result.compilation.source_run_id == original.run_id
    assert original.model_dump_json() == saved
    assert result.inventory.commit_sha == original.inventory.commit_sha
    test = result.tests[0]
    assert test.expected_http_status == 201 and test.response_shape.required == ("id",)
    assert test.expectation_basis == "documented" and test.status == "blocked"
    assert test.provenance.evidence_id == analysis.facts[0].evidence_id
    assert test.module_id in {m.module_id for m in result.inventory.modules}
    with zipfile.ZipFile(io.BytesIO(export_smoke_bundle(result))) as bundle:
        manifest = json.loads(bundle.read("plan.json"))
        assert manifest["tests"][0]["expected_http_status"] == 201
        compile(bundle.read("test_smoke.py"), "test_smoke.py", "exec")
        assert "pw.request.new_context" in bundle.read("test_smoke.py").decode()
        assert "limited JSON" in bundle.read("README.md").decode()
    assert compilation_preview(analysis, batch)["cases"][0]["supported"]


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "string", "pattern": "^x$"},
        {"$ref": "https://evil.test"},
        {"type": ["string", "integer"]},
        {"type": "array", "items": [{"type": "string"}]},
        {"type": "object", "properties": []},
        {"properties": {"x": {"type": "string"}}},
        {"type": "object", "required": ["missing"]},
        {"type": "string", "required": ["x"]},
    ],
)
def test_unsupported_shapes_never_silently_drop_constraints(schema):
    # Source analysis itself omits referenced operations.
    if "$ref" in schema:
        original = plan()
        value = analyze_sources(
            original,
            ("openapi.json",),
            0,
            {
                "openapi.json": contract(
                    {
                        "/users": {
                            "get": {
                                "responses": {
                                    "201": {"content": {"application/json": {"schema": schema}}}
                                }
                            }
                        }
                    }
                )
            },
        )
        assert not contract_proposals(value).proposals
        return
    original, analysis, batch, selection = inputs(schema)
    assert not compilation_preview(analysis, batch)["cases"][0]["supported"]
    with pytest.raises(CompilationBlocked):
        compile_plan(original, analysis, batch, selection)


@pytest.mark.parametrize("route", ["/../admin", "/a/./b", "/%2fadmin", "/users;delete"])
def test_executable_routes_reject_ambiguous_url_forms(route):
    original = plan()
    analysis = analyze_sources(
        original,
        ("openapi.json",),
        0,
        {"openapi.json": contract({route: {"get": {"responses": {"200": {}}}}})},
    )
    assert not contract_proposals(analysis).proposals


@pytest.mark.parametrize(
    "response",
    [
        {"content": {"text/html": {"schema": {"type": "string"}}}},
        {"content": {"application/json": {}}},
        {"content": []},
    ],
)
def test_unsupported_media_or_missing_schema_block_compilation(response):
    with pytest.raises(CompilationBlocked):
        compiled(schema=None, **response)


def test_status_only_schema_bounds_and_optional_property_types():
    assert compiled(schema=None).tests[0].response_shape is None
    for raw in (
        {"type": "object", "required": ["x", "x"], "properties": {"x": {"type": "string"}}},
        {"type": "object", "properties": {"x" * 101: {"type": "string"}}},
        {"type": "object", "properties": {str(i): {"type": "string"} for i in range(41)}},
    ):
        with pytest.raises(ValidationError):
            ResponseShape.model_validate(raw)
    deep = {"type": "string"}
    for _ in range(6):
        deep = {"type": "object", "properties": {"x": deep}}
    with pytest.raises(ValidationError):
        ResponseShape.model_validate(deep)


@pytest.mark.parametrize(
    "changes",
    [
        {"reviewed": False},
        {"analysis_id": uuid4()},
        {"proposal_digest": "0" * 64},
        {"case_ids": ("unknown",)},
    ],
)
def test_compile_requires_current_reviewed_selection(changes):
    original, analysis, batch, selection = inputs()
    with pytest.raises(CompilationBlocked):
        compile_plan(original, analysis, batch, selection.model_copy(update=changes))
    with pytest.raises(CompilationBlocked, match="only once"):
        compile_plan(
            original,
            analysis,
            batch,
            selection.model_copy(update={"case_ids": selection.case_ids * 2}),
        )


def test_no_model_text_execution_and_redacted_incomplete_or_changed_evidence_blocks():
    original, analysis, batch, selection = inputs()
    proposal = batch.proposals[0].model_copy(
        update={"steps": ("__import__('os').system('never')",)}
    )
    test, _ = compile_case(analysis, proposal)
    assert "__import__" not in test.model_dump_json()
    for changes in (
        {"redacted": True},
        {"excerpt": "truncated"},
        {"kind": "context"},
        {"excerpt": analysis.evidence[1].excerpt.replace('"201"', '"202"')},
    ):
        altered = analysis.model_copy(
            update={
                "evidence": (analysis.evidence[0], analysis.evidence[1].model_copy(update=changes))
            }
        )
        with pytest.raises(CompilationBlocked):
            compile_case(altered, proposal)
    assumed = proposal.model_copy(
        update={
            "expectation_basis": "assumption",
            "contract_fact_id": None,
            "expectation_evidence": (),
        }
    )
    with pytest.raises(CompilationBlocked):
        compile_case(analysis, assumed)


def test_compiled_plan_and_outcome_invariants_preserve_legacy_default():
    value = compiled()
    for changes in (
        {"compilation": None},
        {"suite_kind": "smoke"},
        {"tests": (value.tests[0], value.tests[0])},
    ):
        with pytest.raises(ValidationError):
            SavedRunPlan.model_validate({**value.model_dump(), **changes})
    outcome = Outcome(
        test_id="a" * 24,
        status="passed",
        actual_http_status=201,
        expected_http_status=201,
        duration_ms=1,
        json_shape_matches=True,
    )
    assert outcome.actual_http_status == 201
    for changes in (
        {"expected_http_status": 200},
        {"json_shape_matches": False},
        {"json_error_path": "$/id:missing"},
    ):
        with pytest.raises(ValidationError):
            Outcome.model_validate({**outcome.model_dump(), **changes})


def test_save_compiled_plan_is_atomic_and_old_reviews_cannot_overwrite(tmp_path):
    original, analysis, batch, selection = inputs()
    value = compile_plan(original, analysis, batch, selection)
    store = RunPlanStore(tmp_path / "runs.sqlite3")
    store.initialize_analysis()
    store.save(original)
    with pytest.raises(ValueError):
        store.save_compiled_plan(original)
    with pytest.raises(ValueError):
        store.save_compiled_plan(value)
    assert store.get(value.run_id) is None
    store.save_analysis(analysis, batch)
    store.save_compiled_plan(value)
    store.save_analysis(analysis.model_copy(update={"analysis_id": uuid4()}))
    assert store.get(value.run_id) == value
    with pytest.raises(ValueError):
        store.save_compiled_plan(value.model_copy(update={"run_id": uuid4()}))


def test_evidence_requires_the_compiled_expected_status_and_json_shape_observation():
    from test_execution import pack

    from testatlas.sandbox.evidence import EvidenceRejected, validate_evidence

    value = compiled()
    test = value.tests[0]
    report = {
        "run_id": str(value.run_id),
        "attempt_id": str(value.run_id),
        "commit_sha": value.inventory.commit_sha,
        "tests": [{"test_id": test.test_id, "status": "passed"}],
    }
    observation = {
        "actual_http_status": 201,
        "error_code": None,
        "duration_ms": 1,
        "json_shape_matches": True,
        "json_error_path": None,
    }

    def evidence(observed):
        return pack(
            {
                "results.json": json.dumps(report).encode(),
                f"{test.test_id}/observation.json": json.dumps(observed).encode(),
            }
        )

    bundle = validate_evidence(evidence(observation), value, 0, 1024**2)
    assert bundle.outcomes[0].expected_http_status == 201
    for changes in (
        {"actual_http_status": 200},
        {"json_shape_matches": None},
        {"json_shape_matches": False},
        {"json_error_path": "$/id:missing"},
    ):
        with pytest.raises(EvidenceRejected, match="observation_mismatch"):
            validate_evidence(evidence({**observation, **changes}), value, 0, 1024**2)
