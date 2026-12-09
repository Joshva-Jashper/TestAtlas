"""Real sandboxed Chromium/API execution, with no application code in the runner container."""

import asyncio
import os
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest
from test_docker_setup import assert_removed, fixture

from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.domain.setup import RepositorySetupPlan
from testatlas.sandbox.docker_execution import DockerExecutionBackend, RunnerPolicy
from testatlas.sandbox.evidence import revalidate_bundle
from testatlas.services.smoke_suite import build_run_plan

pytestmark = pytest.mark.skipif(
    not os.environ.get("TESTATLAS_RUNNER_FIXTURE_IMAGE"),
    reason="Opt-in dedicated Docker browser worker required",
)


async def execution_fixture(tmp_path, server_source=None):
    server = (
        server_source
        or """require('node:http').createServer((q,r)=>{
      r.writeHead(q.url.includes('fail') ? 500 : 200, {'Content-Type':'text/html'});
      r.end('<html><body>TestAtlas controlled fixture</body></html>');
    }).listen(3000,'127.0.0.1')"""
    )
    setup, request, source = await fixture(tmp_path, server_source=server)
    seccomp = Path(os.environ["TESTATLAS_RUNNER_SECCOMP"])
    apparmor = Path(__file__).parents[1] / "fixtures/runner.apparmor"
    sc, aa = await asyncio.gather(
        asyncio.to_thread(seccomp.read_bytes), asyncio.to_thread(apparmor.read_bytes)
    )
    runner = RunnerPolicy(
        image_ref=os.environ["TESTATLAS_RUNNER_FIXTURE_IMAGE"],
        seccomp_digest="sha256:" + sha256(sc).hexdigest(),
        apparmor_digest="sha256:" + sha256(aa).hexdigest(),
    )
    backend = DockerExecutionBackend(setup, runner, seccomp, apparmor, "testatlas-runner-fixture")
    inventory = discover_repository_modules(
        GitHubRepositoryRef("testatlas", "fixture"),
        request.commit_sha,
        ("app/page.tsx", "app/fail/page.tsx", "app/api/users/route.ts", "app/api/fail/route.ts"),
    )
    plan = build_run_plan(
        uuid4(), inventory, RepositorySetupPlan(status="ready", commit_sha=request.commit_sha)
    )
    # Browser processes need a larger bounded PID allowance than the setup-only fixture.
    request = request.model_copy(
        update={"limits": request.limits.model_copy(update={"pids_limit": 256})}
    )
    return backend, request, source, plan


@pytest.mark.asyncio
async def test_real_ui_api_outcomes_and_private_screenshot_trace_evidence(tmp_path):
    backend, request, source, plan = await execution_fixture(tmp_path)
    phases = []

    async def phase(name):
        phases.append(name)

    bundle = await backend.execute(request, source, plan, phase)
    assert (
        revalidate_bundle(bundle, plan, request.limits.total_artifact_bytes, request.run_id)
        == bundle
    )
    outcomes = {item.test_id: item for item in bundle.outcomes}
    for test in plan.tests:
        outcome = outcomes[test.test_id]
        assert outcome.actual_http_status == (500 if "fail" in test.path else 200)
        assert outcome.status == ("failed" if "fail" in test.path else "passed")
        if test.kind == "ui":
            files = {metadata.relative_path for metadata, _ in bundle.artifacts}
            assert f"{test.test_id}/page.png" in files
            assert f"{test.test_id}/trace.zip" in files
    assert phases[-2:] == ["testing", "collecting"]
    await assert_removed(backend.setup, request)
    result = await backend.setup.cli.call(
        "ps",
        "--all",
        "--filter",
        f"name=^/testatlas-tests-{request.run_id.hex}$",
        "--format",
        "{{.Names}}",
    )
    assert result.code == 0 and not result.stdout.strip()

    # Persist the actual container results, then verify dashboard rendering and private download.
    from fastapi.testclient import TestClient

    from testatlas.config import Settings
    from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
    from testatlas.main import create_app
    from testatlas.services.run_store import RunPlanStore

    database = tmp_path / "results.sqlite3"
    store = RunPlanStore(database)
    store.save(plan)
    store.initialize_executions()
    attempt = ExecutionAttempt(
        attempt_id=request.run_id,
        run_id=plan.run_id,
        commit_sha=request.commit_sha,
        status="failed",
        reason_code="tests_not_passed",
        cleanup_confirmed=True,
        events=(ExecutionEvent(phase="queued"), ExecutionEvent(phase="collecting")),
        outcomes=bundle.outcomes,
        artifacts=tuple(metadata for metadata, _ in bundle.artifacts),
    )
    store.save_execution(attempt, bundle.artifacts)
    token = "controlled-fixture-access-token-123456789"
    with TestClient(
        create_app(settings=Settings(run_database_path=database, run_access_token=token))
    ) as client:
        auth = ("testatlas", token)
        page = client.get(f"/dashboard/runs/{plan.run_id}", auth=auth)
        assert page.status_code == 200
        assert "Test execution: failed" in page.text and "Actual HTTP status: 500" in page.text
        png = next(
            metadata
            for metadata, _ in bundle.artifacts
            if metadata.relative_path.endswith("/page.png")
        )
        url = (
            f"/api/v1/runs/{plan.run_id}/executions/{attempt.attempt_id}/artifacts/"
            f"{png.artifact_id}"
        )
        assert client.get(url).status_code == 401
        response = client.get(url, auth=auth)
        assert response.status_code == 200 and response.content.startswith(b"\x89PNG")
        assert response.headers["content-disposition"].startswith("attachment;")


@pytest.mark.asyncio
async def test_real_compiled_contract_status_and_json_failures(tmp_path):
    import json

    from testatlas.services.source_analysis import analyze_sources, contract_proposals
    from testatlas.services.test_compilation import (
        CompilationRequest,
        compile_plan,
        proposal_digest,
    )

    server = """require('node:http').createServer((q,r)=>{
      if(q.url==='/'){r.writeHead(200);r.end('ready');return;}
      r.writeHead(q.url==='/wrong-status' ? 200 : 201, {'Content-Type':'application/json'});
      r.end(JSON.stringify(q.url==='/bad-shape' ? {private:'do-not-store-body'} : {id:1}));
    }).listen(3000,'127.0.0.1')"""
    backend, request, source, original = await execution_fixture(tmp_path, server_source=server)
    schema = {"type": "object", "required": ["id"], "properties": {"id": {"type": "integer"}}}
    document = json.dumps(
        {
            "openapi": "3.1.0",
            "paths": {
                path: {
                    "get": {
                        "responses": {"201": {"content": {"application/json": {"schema": schema}}}}
                    }
                }
                for path in ("/created", "/bad-shape", "/wrong-status")
            },
        }
    )
    analysis = analyze_sources(original, ("openapi.json",), 0, {"openapi.json": document})
    batch = contract_proposals(analysis)
    plan = compile_plan(
        original,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=tuple(p.case_id for p in batch.proposals),
            reviewed=True,
        ),
    )

    async def phase(name):
        pass

    bundle = await backend.execute(request, source, plan, phase)
    assert (
        revalidate_bundle(bundle, plan, request.limits.total_artifact_bytes, request.run_id)
        == bundle
    )
    outcomes = {outcome.test_id: outcome for outcome in bundle.outcomes}
    for test in plan.tests:
        outcome = outcomes[test.test_id]
        assert outcome.expected_http_status == 201
        assert outcome.status == ("passed" if test.path == "/created" else "failed")
        if test.path == "/created":
            assert outcome.actual_http_status == 201 and outcome.json_shape_matches
        if test.path == "/bad-shape":
            assert outcome.actual_http_status == 201 and outcome.json_error_path == "$/id:missing"
            assert outcome.json_shape_matches is False
    assert all(b"do-not-store-body" not in body for _, body in bundle.artifacts)
    await assert_removed(backend.setup, request)
    remaining = await backend.setup.cli.call(
        "ps",
        "--all",
        "--filter",
        f"name=^/testatlas-tests-{request.run_id.hex}$",
        "--format",
        "{{.Names}}",
    )
    assert remaining.code == 0 and not remaining.stdout.strip()


@pytest.mark.asyncio
async def test_real_reviewed_ui_interactions_and_exact_failure_steps(tmp_path):
    import copy
    import json

    from testatlas.services.source_analysis import analyze_sources, contract_proposals
    from testatlas.services.test_compilation import (
        CompilationRequest,
        compile_plan,
        proposal_digest,
    )

    server = """require('node:http').createServer((q,r)=>{
      r.writeHead(200, {'Content-Type':'text/html'});
      r.end(`<html><body><label>Name<input id="name"></label>
        <label><input type="checkbox">Agree</label>
        <button onclick="document.getElementById('message').textContent=
          'Hello, '+document.getElementById('name').value">
          ${q.url==='/missing' ? 'Other' : 'Save'}</button>
        <p id="message" data-testid="message">Waiting</p></body></html>`);
    }).listen(3000,'127.0.0.1')"""
    backend, request, source, original = await execution_fixture(tmp_path, server_source=server)
    example = json.loads((Path(__file__).parents[2] / "examples/testatlas.ui.json").read_text())
    flows = []
    for identifier in ("good", "wrong", "missing"):
        flow = copy.deepcopy(example["flows"][0])
        flow.update(id=identifier, path="/" + identifier)
        if identifier == "wrong":
            flow["assertions"][1]["value"] = "Wrong expected greeting"
        flows.append(flow)
    document = json.dumps({"version": 1, "flows": flows})
    analysis = analyze_sources(original, ("testatlas.ui.json",), 0, {"testatlas.ui.json": document})
    batch = contract_proposals(analysis)
    plan = compile_plan(
        original,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=tuple(p.case_id for p in batch.proposals),
            reviewed=True,
        ),
    )

    async def phase(name):
        pass

    bundle = await backend.execute(request, source, plan, phase)
    assert (
        revalidate_bundle(bundle, plan, request.limits.total_artifact_bytes, request.run_id)
        == bundle
    )
    outcomes = {result.test_id: result for result in bundle.outcomes}
    files = {metadata.relative_path for metadata, _ in bundle.artifacts}
    for test in plan.tests:
        outcome = outcomes[test.test_id]
        assert outcome.actual_http_status == 200
        assert outcome.status == ("passed" if test.path == "/good" else "failed")
        if test.path == "/good":
            assert outcome.ui_actions_completed == 4 and outcome.ui_assertions_passed == 3
            assert outcome.ui_failed_step is None
        elif test.path == "/wrong":
            assert (
                outcome.ui_actions_completed == 4 and outcome.ui_failed_step == "assertion:2:text"
            )
        else:
            assert outcome.ui_actions_completed == 3 and outcome.ui_failed_step == "action:4:click"
        assert f"{test.test_id}/page.png" in files
        assert f"{test.test_id}/trace.zip" in files
    await assert_removed(backend.setup, request)
    remaining = await backend.setup.cli.call(
        "ps",
        "--all",
        "--filter",
        f"name=^/testatlas-tests-{request.run_id.hex}$",
        "--format",
        "{{.Names}}",
    )
    assert remaining.code == 0 and not remaining.stdout.strip()


@pytest.mark.asyncio
async def test_real_automatically_discovered_inputs_without_ui_contract(tmp_path):
    from testatlas.services.source_analysis import analyze_sources, contract_proposals
    from testatlas.services.test_compilation import (
        CompilationRequest,
        compile_plan,
        proposal_digest,
    )

    html = "<html><body><label>Name<input></label></body></html>"
    server = """require('node:http').createServer((q,r)=>{
      r.writeHead(200, {'Content-Type':'text/html'});
      let body='<html><body><label>Name<input></label></body></html>';
      if(q.url==='/blocked.html') body=body.replace('<input>', '<input readonly>');
      r.end(body);
    }).listen(3000,'127.0.0.1')"""
    backend, request, source, original = await execution_fixture(tmp_path, server_source=server)
    paths = ("public/good.html", "public/blocked.html")
    analysis = analyze_sources(original, paths, 0, dict.fromkeys(paths, html))
    batch = contract_proposals(analysis)
    assert len(batch.proposals) == 2 and all(
        p.expectation_basis == "assumption" for p in batch.proposals
    )
    plan = compile_plan(
        original,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=tuple(p.case_id for p in batch.proposals),
            reviewed=True,
        ),
    )
    assert plan.suite_kind == "interaction"

    async def phase(name):
        pass

    bundle = await backend.execute(request, source, plan, phase)
    assert (
        revalidate_bundle(bundle, plan, request.limits.total_artifact_bytes, request.run_id)
        == bundle
    )
    outcomes = {outcome.test_id: outcome for outcome in bundle.outcomes}
    for test in plan.tests:
        outcome = outcomes[test.test_id]
        assert outcome.status == ("passed" if test.path == "/good.html" else "failed")
        if test.path == "/good.html":
            assert outcome.ui_actions_completed == 1 and outcome.ui_assertions_passed == 1
        else:
            assert outcome.ui_failed_step == "action:1:fill" and outcome.ui_actions_completed == 0
    await assert_removed(backend.setup, request)
    remaining = await backend.setup.cli.call(
        "ps",
        "--all",
        "--filter",
        f"name=^/testatlas-tests-{request.run_id.hex}$",
        "--format",
        "{{.Names}}",
    )
    assert remaining.code == 0 and not remaining.stdout.strip()
