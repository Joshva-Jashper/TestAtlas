import copy
import io
import json
import zipfile
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError
from test_execution import pack
from test_source_analysis import plan

from testatlas.domain.api_workflow import ApiWorkflow, ApiWorkflowDocument, valid_api_stage
from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
from testatlas.domain.execution import TestOutcome as Outcome
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.sandbox.evidence import EvidenceRejected, revalidate_bundle, validate_evidence
from testatlas.services.failure_explanations import build_failure_report
from testatlas.services.smoke_suite import export_smoke_bundle
from testatlas.services.source_analysis import (
    analyze_sources,
    contract_proposals,
    select_source_files,
)
from testatlas.services.test_compilation import (
    CompilationBlocked,
    CompilationRequest,
    compile_case,
    compile_plan,
    proposal_digest,
)


def workflow():
    return json.loads((Path(__file__).parents[2] / "examples/testatlas.api.json").read_text())[
        "workflows"
    ][0]


def inputs(data=None):
    original = plan()
    document = {"version": 1, "workflows": [workflow()] if data is None else data}
    analysis = analyze_sources(
        original, ("testatlas.api.json",), 0, {"testatlas.api.json": json.dumps(document)}
    )
    batch = contract_proposals(analysis)
    return original, analysis, batch


def compiled(data=None):
    original, analysis, batch = inputs(data)
    return compile_plan(
        original,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=tuple(item.case_id for item in batch.proposals),
            reviewed=True,
        ),
    )


def test_pinned_api_workflow_intake_review_compilation_and_export():
    assert (
        select_source_files(plan(), ("testatlas.api.json", "README.md"))[0][0]
        == "testatlas.api.json"
    )
    original, analysis, batch = inputs()
    assert len(batch.proposals) == 1 and batch.proposals[0].kind == "api"
    assert batch.proposals[0].steps[0].startswith("POST /api/items")
    result = compiled()
    case = result.tests[0]
    assert case.api_workflow.path == "/api/items" and case.expected_http_status == 201
    assert case.provenance.locator == "/workflows/0" and case.expectation_basis == "documented"
    assert SavedRunPlan.model_validate_json(result.model_dump_json()) == result
    with zipfile.ZipFile(io.BytesIO(export_smoke_bundle(result))) as archive:
        assert (
            json.loads(archive.read("plan.json"))["tests"][0]["api_workflow"]["steps"][2]["method"]
            == "PUT"
        )
        compile(archive.read("test_smoke.py"), "owned-runtime", "exec")
    fact = analysis.facts[0]
    tampered = analysis.model_copy(
        update={"facts": (fact.model_copy(update={"requires_bearer": True}),)}
    )
    with pytest.raises(CompilationBlocked):
        compile_case(tampered, batch.proposals[0])
    with pytest.raises(ValidationError):
        SavedRunPlan.model_validate({**result.model_dump(), "suite_kind": "smoke"})
    assert original.run_id != result.run_id


@pytest.mark.parametrize(
    "change",
    [
        {"path": "https://outside.test/api"},
        {"path": "//outside.test"},
        {"path": "/../admin"},
        {"path": "/%2fadmin"},
        {"path": "/api?q=x"},
        {"path": "/api/{other}"},
        {"method": "TRACE"},
        {"expected_status": True},
        {"body": {"name": {"nested": "unsupported"}}},
        {"body": {"name": 1.5}},
        {"body": {"name": "x" * 201}},
        {"body": {"name": 2**60}},
        {"body": None},
        {"headers": {"Authorization": "not-supported"}},
        {"capture_id_from": None},
        {"expected_status": 500},
    ],
)
def test_invalid_create_data_and_unsafe_paths_fail_closed(change):
    data = workflow()
    data["steps"][0].update(change)
    with pytest.raises(ValidationError):
        ApiWorkflow.model_validate(data)
    _, analysis, batch = inputs([data])
    assert not batch.proposals and not analysis.facts


def test_resource_scope_budgets_cleanup_and_duplicate_ids():
    invalid = []
    for mutation in (
        {"path": "/api/other/{id}"},
        {"capture_id_from": "another_id"},
        {"method": "POST", "body": {}},
        {"body": {}},
    ):
        data = workflow()
        data["steps"][1].update(mutation)
        invalid.append(data)
    for cleanup in (
        {"path": "/api/items"},
        {"path": "/api/other/{id}"},
        {"expected_statuses": [500]},
        {"expected_statuses": [204, 204]},
        {"expected_statuses": ["204"]},
    ):
        data = workflow()
        data["cleanup"].update(cleanup)
        invalid.append(data)
    data = workflow()
    data["steps"] = data["steps"][:1]
    invalid.append(data)
    data = workflow()
    data["steps"] = data["steps"][:1] + data["steps"][1:2] * 8
    invalid.append(data)
    data = workflow()
    data["steps"][0]["body"] = {str(i): "v" for i in range(11)}
    invalid.append(data)
    huge = workflow()
    huge["steps"][0]["body"] = {str(i): "x" * 200 for i in range(10)}
    huge["steps"][2]["body"] = copy.deepcopy(huge["steps"][0]["body"])
    invalid.append(huge)
    for data in invalid:
        with pytest.raises(ValidationError):
            ApiWorkflow.model_validate(data)
    with pytest.raises(ValidationError):
        ApiWorkflowDocument.model_validate({"version": 1, "workflows": [workflow(), workflow()]})
    private = workflow()
    private["steps"][0]["body"]["name"] = "sk-" + "secret" * 8
    assert not inputs([private])[2].proposals


def observation():
    return {
        "actual_http_status": 201,
        "duration_ms": 5,
        "api_steps_completed": 6,
        "api_last_http_status": 404,
        "api_cleanup_status": "passed",
        "api_cleanup_http_status": 404,
    }


def evidence(plan, updates=None, *, status="passed", restricted=False):
    case = plan.tests[0]
    files = {
        "results.json": json.dumps(
            {
                "run_id": str(plan.run_id),
                "attempt_id": str(plan.run_id),
                "commit_sha": plan.inventory.commit_sha,
                "tests": [{"test_id": case.test_id, "status": status}],
            }
        ).encode(),
        f"{case.test_id}/observation.json": json.dumps(
            {**observation(), **(updates or {})}
        ).encode(),
    }
    return validate_evidence(
        pack(files), plan, int(status == "failed"), 1024**2, restricted=restricted
    )


def test_workflow_pass_requires_complete_steps_and_matching_cleanup_response():
    plan = compiled()
    bundle = evidence(plan)
    assert bundle.outcomes[0].api_steps_completed == 6
    assert revalidate_bundle(bundle, plan, 1024**2) == bundle
    assert evidence(plan, restricted=True).outcomes[0].api_cleanup_status == "passed"
    for updates in (
        {"api_steps_completed": 5},
        {"api_last_http_status": 200},
        {"api_failed_step": "step:2:GET:json"},
        {"api_cleanup_status": "failed"},
        {"api_cleanup_status": "unavailable"},
        {"api_cleanup_http_status": 500},
        {"api_failed_step": "step:8:GET:json"},
    ):
        with pytest.raises(EvidenceRejected):
            evidence(plan, updates)
    for updates in (
        {"api_failed_step": "step:2:GET:json", "api_steps_completed": 4},
        {"api_cleanup_status": "passed", "api_cleanup_http_status": 500},
        {"api_cleanup_status": "unavailable"},
        {"actual_http_status": 500},
    ):
        with pytest.raises(EvidenceRejected):
            evidence(plan, updates, status="failed")


def test_stage_binding_and_failure_report_keep_main_and_resource_cleanup_separate():
    plan = compiled()
    case = plan.tests[0]
    assert valid_api_stage(case, "step:1:POST:capture")
    assert valid_api_stage(case, "step:2:GET:json")
    for stage in (
        "step:2:POST:status",
        "step:2:GET:capture",
        "step:5:DELETE:json",
        "step:8:GET:status",
        "injected",
    ):
        assert not valid_api_stage(case, stage)
    outcome = Outcome(
        test_id=case.test_id,
        status="failed",
        actual_http_status=201,
        expected_http_status=201,
        duration_ms=5,
        api_steps_completed=1,
        api_failed_step="step:2:GET:json",
        api_last_http_status=200,
        api_cleanup_status="failed",
        api_cleanup_http_status=500,
        error_code="assertion_failed",
    )
    attempt = ExecutionAttempt(
        attempt_id=uuid4(),
        run_id=plan.run_id,
        commit_sha=plan.inventory.commit_sha,
        events=(ExecutionEvent(phase="collecting"),),
        status="failed",
        cleanup_confirmed=True,
        reason_code="tests_not_passed",
        outcomes=(outcome,),
    )
    report = build_failure_report(plan, attempt)
    assert not report.safety_hold
    assert "step:2:GET:json" in report.cases[0].summary and "HTTP 500" in report.cases[0].summary
    assert "api_resource_cleanup" in {option.hypothesis_id for option in report.cases[0].hypotheses}
