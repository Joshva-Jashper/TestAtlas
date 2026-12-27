"""Real sandboxed Chromium/API execution, with no application code in the runner container."""

import argparse
import asyncio
import json
import os
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest
from pg_fixtures import owner_for, store_for
from test_docker_setup import assert_removed, fixture

from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.domain.setup import RepositorySetupPlan
from testatlas.sandbox.docker_execution import DockerExecutionBackend, RunnerPolicy
from testatlas.sandbox.doctor import inspect_worker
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
async def test_worker_doctor_inspects_preloaded_images_without_workload_creation(tmp_path):
    backend, request, _, _ = await execution_fixture(tmp_path)
    policy, runner = tmp_path / "app-policy.json", tmp_path / "runner-policy.json"
    policy.write_text(
        json.dumps(
            {
                "security": request.security.model_dump(),
                "limits": request.limits.model_dump(),
            }
        )
    )
    runner.write_text(backend.runner.model_dump_json())
    args = argparse.Namespace(
        policy=policy,
        runner_policy=runner,
        seccomp=backend.setup.profiles.seccomp_path,
        apparmor=backend.setup.profiles.apparmor_path,
        apparmor_name=backend.setup.profiles.apparmor_name,
        runner_seccomp=backend.seccomp,
        runner_apparmor=backend.apparmor,
        runner_apparmor_name=backend.apparmor_name,
    )
    calls = []

    class InspectionOnly:
        async def call(self, *argv, **kwargs):
            assert argv[0] == "info" or argv[:2] == ("image", "inspect")
            calls.append(argv)
            return await backend.setup.cli.call(*argv, **kwargs)

    before = await backend.setup.cli.call("ps", "--all", "--quiet", "--no-trunc")
    assert before.code == 0
    report = await inspect_worker(args, cli=InspectionOnly())
    assert report["status"] == "observed", report
    assert report["runtime_verified"] is report["admission_guaranteed"] is False
    assert len(calls) == 3 and len(report["checks"]) == 6
    after = await backend.setup.cli.call("ps", "--all", "--quiet", "--no-trunc")
    assert after.code == 0 and before.stdout == after.stdout
    assert not list(tmp_path.rglob("*.sqlite3"))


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

    database = tmp_path / "results-workspace"
    store = store_for(database)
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
        create_app(
            settings=Settings(workspace_owner_id=owner_for(database), run_access_token=token)
        )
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
        explanation_url = f"/api/v1/runs/{plan.run_id}/executions/{attempt.attempt_id}/explanation"
        assert client.get(explanation_url).status_code == 401
        explained = client.get(explanation_url, auth=auth).json()["report"]
        assert explained["attempt_id"] == str(attempt.attempt_id)
        assert any("HTTP 500" in case["summary"] for case in explained["cases"])
        assert all(
            hypothesis["certainty"] == "unconfirmed"
            for case in explained["cases"]
            for hypothesis in case["hypotheses"]
        )
        assert any(case["artifacts"] for case in explained["cases"])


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
    for identifier in ("good", "wrong", "missing", "state"):
        flow = copy.deepcopy(example["flows"][0])
        flow.update(id=identifier, path="/" + identifier)
        flow["assertions"].append(
            {
                "assertion": "checked",
                "checked": identifier == "state",
                "locator": {"by": "role", "role": "checkbox", "name": "Agree"},
            }
        )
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
            assert outcome.ui_actions_completed == 4 and outcome.ui_assertions_passed == 4
            assert outcome.ui_failed_step is None
        elif test.path == "/wrong":
            assert (
                outcome.ui_actions_completed == 4 and outcome.ui_failed_step == "assertion:2:text"
            )
        elif test.path == "/state":
            assert outcome.ui_actions_completed == 4 and outcome.ui_assertions_passed == 3
            assert outcome.ui_failed_step == "assertion:4:checked"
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
async def test_real_reviewed_api_workflows_mutate_chain_and_cleanup_with_bearer_credentials(
    tmp_path,
):
    import copy
    import json

    from testatlas.domain.test_credentials import TestCredentials
    from testatlas.services.source_analysis import analyze_sources, contract_proposals
    from testatlas.services.test_compilation import (
        CompilationRequest,
        compile_plan,
        proposal_digest,
    )

    server = """let next=0;const items=new Map();
    require('node:http').createServer((q,r)=>{
      const parts=q.url.split('/').filter(Boolean), mode=parts[1], id=parts[2];
      if(parts[0]!=='api') {r.writeHead(200);r.end('<html><body>Ready</body></html>');return;}
      if(q.headers.authorization!=='Bearer fixture-flow-token') {r.writeHead(401);r.end();return;}
      function send(status, body) {
        r.writeHead(status, {'Content-Type':'application/json'});
        r.end(body===undefined ? '' : JSON.stringify(body));
      }
      const key=mode+'/'+id;
      if(q.method==='DELETE') {
        if(mode==='cleanup') {send(500);return;}
        send(items.delete(key) ? 204 : 404);return;
      }
      if(q.method==='GET') {
        if(!items.has(key)) {send(404);return;}
        const body={...items.get(key)};
        if(mode==='wrong') body.name='private-response-never-store';
        send(200,body);return;
      }
      let body='';q.on('data',v=>body+=v);q.on('end',()=>{
        const data=JSON.parse(body);
        if(q.method==='POST') {
          const created=String(++next);const value={id:created,...data};
          items.set(mode+'/'+created,value);send(201,value);
        } else {
          const value={...items.get(key),...data};items.set(key,value);send(200,value);
        }
      });
    }).listen(3000,'127.0.0.1')"""
    backend, request, source, original = await execution_fixture(tmp_path, server_source=server)
    example = json.loads((Path(__file__).parents[2] / "examples/testatlas.api.json").read_text())[
        "workflows"
    ][0]
    flows = []
    for mode in ("good", "wrong", "cleanup"):
        flow = copy.deepcopy(example)
        flow.update(id=mode, requires_bearer=True)
        for step in flow["steps"]:
            step["path"] = step["path"].replace("/api/items", "/api/" + mode)
        flow["cleanup"]["path"] = "/api/" + mode + "/{id}"
        if mode == "cleanup":
            flow["steps"] = flow["steps"][:2]
        flows.append(flow)
    analysis = analyze_sources(
        original,
        ("testatlas.api.json",),
        0,
        {"testatlas.api.json": json.dumps({"version": 1, "workflows": flows})},
    )
    batch = contract_proposals(analysis)
    assert len(batch.proposals) == 3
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
    credentials = TestCredentials(
        allow_test_credentials=True,
        api_bearer={case.test_id: "fixture-flow-token" for case in plan.tests},
    )

    async def phase(name):
        pass

    bundle = await backend.execute(request, source, plan, phase, credentials=credentials)
    assert (
        revalidate_bundle(
            bundle, plan, request.limits.total_artifact_bytes, request.run_id, restricted=True
        )
        == bundle
    )
    outcomes = {outcome.test_id: outcome for outcome in bundle.outcomes}
    for case in plan.tests:
        outcome = outcomes[case.test_id]
        if case.api_workflow.id == "good":
            assert outcome.status == "passed" and outcome.api_steps_completed == 6
            assert outcome.api_cleanup_status == "passed" and outcome.api_cleanup_http_status == 404
        elif case.api_workflow.id == "wrong":
            assert outcome.status == "failed" and outcome.api_steps_completed == 1
            assert outcome.api_failed_step == "step:2:GET:json"
            assert outcome.api_cleanup_status == "passed" and outcome.api_cleanup_http_status == 204
        else:
            assert outcome.status == "failed" and outcome.api_steps_completed == 2
            assert outcome.api_failed_step is None
            assert outcome.api_cleanup_status == "failed" and outcome.api_cleanup_http_status == 500
    for metadata, body in bundle.artifacts:
        assert metadata.relative_path.endswith((".json", ".xml"))
        assert b"fixture-flow-token" not in body and b"private-response-never-store" not in body
    await assert_removed(backend.setup, request)


@pytest.mark.asyncio
async def test_real_authenticated_ui_and_api_keep_credentials_out_of_evidence(tmp_path):
    import copy
    import json

    from testatlas.domain.test_credentials import TestCredentials
    from testatlas.services.source_analysis import analyze_sources, contract_proposals
    from testatlas.services.test_compilation import (
        CompilationRequest,
        compile_plan,
        proposal_digest,
    )

    password = "fixture-password-872154"
    token = "fixture-bearer-872154"
    server = """require('node:http').createServer((q,r)=>{
      if(q.url==='/login' && q.method==='POST') {
        let body='';q.on('data',v=>body+=v);q.on('end',()=>{
          const data=new URLSearchParams(body);
          if(data.get('username')==='fixture-user' &&
            data.get('password')==='fixture-password-872154') {
            r.writeHead(303, {'Location':'/account','Set-Cookie':'session=test; Path=/; HttpOnly'});
          } else r.writeHead(401);
          r.end();
        });return;
      }
      if(q.url.startsWith('/api/')) {
        if(q.headers['x-api-version']!=='2') {r.writeHead(400);r.end();return;}
        if(q.url==='/api/public') {
          r.writeHead(q.headers.authorization ? 400 : 200);r.end('public');return;
        }
        if(q.headers.authorization!=='Bearer fixture-bearer-872154') {
          r.writeHead(401);r.end(q.headers.authorization||'missing');return;
        }
        if(q.url==='/api/redirect') {
          r.writeHead(302, {'Location':'http://outside.invalid/never'});r.end();return;
        }
        r.writeHead(200);r.end('fixture-bearer-872154');return;
      }
      if(q.url==='/account') {
        if(!(q.headers.cookie||'').includes('session=test')) {r.writeHead(401);r.end();return;}
        r.writeHead(200, {'Content-Type':'text/html'});
        r.end('<html><body><h1>Account</h1><p data-testid="private">'
          +'fixture-password-872154</p></body></html>');
        return;
      }
      r.writeHead(200, {'Content-Type':'text/html'});
      r.end(`<html><body><form method="post" action="/login">
        <label>Username<input name="username"></label>
        <label>Password<input name="password" type="password"></label>
        <button>Sign in</button></form></body></html>`);
    }).listen(3000,'127.0.0.1')"""
    backend, request, source, original = await execution_fixture(tmp_path, server_source=server)
    example = Path(__file__).parents[2] / "examples/testatlas.auth.ui.json"
    flow = json.loads(example.read_text())["flows"][0]
    wrong = copy.deepcopy(flow)
    wrong["id"] = "wrong"
    wrong["steps"][-1] = {
        "assertion": "text",
        "locator": {"by": "test_id", "name": "private"},
        "value": "Not the private value",
    }
    document = {
        "openapi": "3.1.0",
        "security": [{"session": []}],
        "components": {"securitySchemes": {"session": {"type": "http", "scheme": "bearer"}}},
        "paths": {
            "/api/" + route: {
                "get": {
                    "responses": {"200": {"description": "OK"}},
                    "parameters": [
                        {
                            "name": "X-API-Version",
                            "in": "header",
                            "required": True,
                            "schema": {"type": "integer", "enum": [2]},
                        }
                    ],
                    **({"security": []} if route == "public" else {}),
                }
            }
            for route in ("private", "public", "rejected", "redirect")
        },
    }
    contents = {
        "testatlas.ui.json": json.dumps({"version": 1, "flows": [flow, wrong]}),
        "openapi.json": json.dumps(document),
    }
    analysis = analyze_sources(original, tuple(contents), 0, contents)
    batch = contract_proposals(analysis)
    assert len(batch.proposals) == 6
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
    credentials = TestCredentials(
        allow_test_credentials=True,
        values={"login_user": "fixture-user", "login_password": password},
        api_bearer={
            case.test_id: ("wrong-token" if case.path == "/api/rejected" else token)
            for case in plan.tests
            if case.requires_bearer
        },
    )

    async def phase(name):
        pass

    bundle = await backend.execute(request, source, plan, phase, credentials=credentials)
    assert (
        revalidate_bundle(
            bundle, plan, request.limits.total_artifact_bytes, request.run_id, restricted=True
        )
        == bundle
    )
    outcomes = {outcome.test_id: outcome for outcome in bundle.outcomes}
    for case in plan.tests:
        outcome = outcomes[case.test_id]
        if case.ui_flow:
            assert outcome.status == ("passed" if case.ui_flow.id == "login" else "failed")
            assert outcome.ui_actions_completed == 3
            if case.ui_flow.id == "wrong":
                assert outcome.ui_failed_step == "step:5:text" and outcome.ui_steps_completed == 4
        elif case.path == "/api/rejected":
            assert outcome.status == "failed" and outcome.actual_http_status == 401
        elif case.path == "/api/redirect":
            assert outcome.status == "failed" and outcome.actual_http_status == 302
        else:
            assert outcome.status == "passed" and outcome.actual_http_status == 200
    assert all(meta.relative_path.endswith((".json", ".xml")) for meta, _ in bundle.artifacts)
    for _, body in bundle.artifacts:
        assert password.encode() not in body and token.encode() not in body
        assert b"fixture-user" not in body and b"wrong-token" not in body
    await assert_removed(backend.setup, request)


@pytest.mark.asyncio
async def test_real_ordered_journeys_keep_session_and_stop_at_failed_step(tmp_path):
    import copy
    import json

    from testatlas.services.failure_explanations import valid_ui_stage
    from testatlas.services.source_analysis import analyze_sources, contract_proposals
    from testatlas.services.test_compilation import (
        CompilationRequest,
        compile_plan,
        proposal_digest,
    )

    server = """require('node:http').createServer((q,r)=>{
      if(q.url==='/external') {
        r.writeHead(302, {'Location':'http://outside.invalid/never'});r.end();return;
      }
      r.writeHead(q.url==='/missing' ? 404 : 200, {'Content-Type':'text/html'});
      if(q.url==='/start') r.end(`<html><body><label>Name<input id="name"></label>
        <p data-testid="state" id="state"></p>
        <script>document.getElementById('state').textContent=
          sessionStorage.getItem('name')||'Empty';</script>
        <button onclick="sessionStorage.setItem('name',document.getElementById('name').value);
          document.cookie='fixture=ready; Path=/';location.href='/review'">Save</button>
          </body></html>`);
      else r.end(`<html><body><p data-testid="state" id="state"></p>
        <script>document.getElementById('state').textContent=document.cookie.includes('fixture=ready')
          ? sessionStorage.getItem('name') : 'Missing';</script>
        <button onclick="sessionStorage.clear();document.cookie='fixture=; Max-Age=0; Path=/';
          location.href='/start'">Clear session</button></body></html>`);
    }).listen(3000,'127.0.0.1')"""
    backend, request, source, original = await execution_fixture(tmp_path, server_source=server)
    flows = []
    for identifier in ("good", "wrong", "missing", "external"):
        example = Path(__file__).parents[2] / "examples/testatlas.journey.ui.json"
        flow = copy.deepcopy(json.loads(example.read_text())["flows"][0])
        flow["id"] = identifier
        if identifier == "good":
            flow["steps"].extend(
                [
                    {
                        "action": "click",
                        "locator": {"by": "role", "role": "button", "name": "Clear session"},
                    },
                    {"assertion": "url", "path": "/start"},
                    {
                        "assertion": "text",
                        "locator": {"by": "test_id", "name": "state"},
                        "value": "Empty",
                    },
                ]
            )
        elif identifier == "wrong":
            flow["steps"][4]["value"] = "Incorrect expected value"
        else:
            flow["steps"][5]["path"] = "/" + identifier
        flows.append(flow)
    analysis = analyze_sources(
        original,
        ("testatlas.ui.json",),
        0,
        {"testatlas.ui.json": json.dumps({"version": 1, "flows": flows})},
    )
    batch = contract_proposals(analysis)
    assert len(batch.proposals) == 4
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
    files = {metadata.relative_path for metadata, _ in bundle.artifacts}
    for case in plan.tests:
        outcome = outcomes[case.test_id]
        if case.ui_flow.id == "good":
            assert outcome.status == "passed"
            assert outcome.ui_steps_completed == 10
            assert outcome.ui_actions_completed == 3 and outcome.ui_assertions_passed == 6
            assert outcome.ui_failed_step is None
        else:
            assert outcome.status == "failed"
            assert outcome.ui_steps_completed == (4 if case.ui_flow.id == "wrong" else 5)
            assert outcome.ui_failed_step == (
                "step:5:text" if case.ui_flow.id == "wrong" else "step:6:navigate"
            )
            assert valid_ui_stage(case, outcome.ui_failed_step)
        assert f"{case.test_id}/page.png" in files
        assert f"{case.test_id}/trace.zip" in files
    await assert_removed(backend.setup, request)


@pytest.mark.asyncio
async def test_real_automatically_discovered_inputs_without_ui_contract(tmp_path):
    from testatlas.services.source_analysis import analyze_sources, contract_proposals
    from testatlas.services.test_compilation import (
        CompilationRequest,
        compile_plan,
        proposal_digest,
    )

    html = (
        "<html><body><label>Name<input></label>"
        '<label>Updates<input type="checkbox"></label></body></html>'
    )
    server = """require('node:http').createServer((q,r)=>{
      r.writeHead(200, {'Content-Type':'text/html'});
      let body='<html><body><label>Name<input></label>' +
        '<label>Updates<input type="checkbox"></label></body></html>';
      if(q.url==='/blocked.html') body=body.replace('<input>', '<input readonly>')
        .replace('type="checkbox"', 'type="checkbox" checked');
      r.end(body);
    }).listen(3000,'127.0.0.1')"""
    backend, request, source, original = await execution_fixture(tmp_path, server_source=server)
    paths = ("public/good.html", "public/blocked.html")
    analysis = analyze_sources(original, paths, 0, dict.fromkeys(paths, html))
    batch = contract_proposals(analysis)
    assert len(batch.proposals) == 4 and all(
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
        checkbox = bool(test.ui_flow.steps)
        if test.path == "/good.html":
            assert outcome.ui_actions_completed == (2 if checkbox else 1)
            assert outcome.ui_assertions_passed == (3 if checkbox else 1)
            if checkbox:
                assert outcome.ui_steps_completed == 5
        else:
            assert outcome.ui_failed_step == ("step:1:checked" if checkbox else "action:1:fill")
            assert outcome.ui_actions_completed == 0
            if checkbox:
                assert outcome.ui_assertions_passed == outcome.ui_steps_completed == 0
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
@pytest.mark.parametrize("private", [False, True])
async def test_real_live_javascript_dom_discovery_then_execute_imported_drafts(tmp_path, private):
    from testatlas.domain.dom_discovery import BrowserDiscoveryRequest
    from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
    from testatlas.services.browser_discovery import discovery_plan, import_browser_evidence
    from testatlas.services.html_discovery import discover_html_inputs
    from testatlas.services.test_compilation import (
        CompilationRequest,
        compile_plan,
        proposal_digest,
    )

    html = """<html><body><h1>App</h1><main id="app"></main><script>
      setTimeout(()=>{document.getElementById('app').innerHTML=
        '<label>Hydrated name<input></label>' +
        '<label>Password<input type="password"></label>' +
        '<label>Prefilled<input value="private-value-do-not-report"></label>' +
        '<label>Readonly<input readonly></label>' +
        '<label>Hidden<input type="hidden"></label>' +
        '<label>API key<input data-testid="ordinary"></label>' +
        '<label>Duplicate<input></label>' +
        '<label>Duplicate<input data-testid="unique-field"></label>' +
        '<input>' +
        '<label>Updates<input type="checkbox" value="checkbox-payload-not-report"></label>' +
        '<select aria-label="Country"><option value="">Choose</option>' +
        '<option value="in">India</option></select>' +
        '<select aria-label="Multiple" multiple><option value="">Choose</option>' +
        '<option value="in">India</option></select>';
      },200);
    </script></body></html>"""
    assert not discover_html_inputs("index.html", html)[0]
    import json

    server = (
        "require('node:http').createServer((q,r)=>{r.writeHead(200,"
        "{'Content-Type':'text/html'});r.end(" + json.dumps(html) + ");}).listen(3000,'127.0.0.1')"
    )
    backend, request, source, original = await execution_fixture(tmp_path, server_source=server)
    if private:
        original = original.model_copy(update={"repository_access": "private"})
    plan = discovery_plan(original, BrowserDiscoveryRequest())
    if private:
        from test_express_execution import PRIVATE_TOKEN, credentialed_fixture

        checkout = credentialed_fixture(plan, source)
        source = await checkout.fetch(request)
        assert checkout._access is None and PRIVATE_TOKEN.encode() not in source.tar_bytes

    async def phase(name):
        pass

    bundle = await backend.execute(request, source, plan, phase)
    assert (
        revalidate_bundle(bundle, plan, request.limits.total_artifact_bytes, request.run_id)
        == bundle
    )
    assert bundle.outcomes[0].status == "passed" and bundle.outcomes[0].dom_controls_found == 4
    report_raw = next(
        raw for metadata, raw in bundle.artifacts if metadata.relative_path.endswith("/dom.json")
    )
    report = json.loads(report_raw)
    assert {control["locator"]["name"] for control in report["controls"]} == {
        "Hydrated name",
        "unique-field",
        "Country",
        "Updates",
    }
    assert report["profile"] == "live-dom-control-v4"
    assert (
        next(c for c in report["controls"] if c["input_type"] == "select")["option_value"] == "in"
    )
    assert b"checkbox-payload-not-report" not in report_raw
    assert b"private-value-do-not-report" not in report_raw
    assert report["total_controls"] == 12 and report["excluded_controls"] == 8
    attempt = ExecutionAttempt(
        attempt_id=request.run_id,
        run_id=plan.run_id,
        commit_sha=request.commit_sha,
        status="succeeded",
        cleanup_confirmed=True,
        events=(ExecutionEvent(phase="collecting"),),
        outcomes=bundle.outcomes,
        artifacts=tuple(metadata for metadata, _ in bundle.artifacts),
    )
    artifacts = {metadata.artifact_id: raw for metadata, raw in bundle.artifacts}
    analysis, batch = import_browser_evidence(plan, attempt, lambda aid, key: artifacts[key])
    assert len(batch.proposals) == 4 and all(
        p.expectation_basis == "assumption" for p in batch.proposals
    )
    executable = compile_plan(
        plan,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=tuple(p.case_id for p in batch.proposals),
            reviewed=True,
        ),
    )
    followup = request.model_copy(update={"run_id": uuid4()})
    if private:
        assert executable.repository_access == "private"
        checkout = credentialed_fixture(executable, source)
        source = await checkout.fetch(followup)
        assert checkout._access is None and PRIVATE_TOKEN.encode() not in source.tar_bytes
    tested = await backend.execute(followup, source, executable, phase)
    assert (
        revalidate_bundle(tested, executable, request.limits.total_artifact_bytes, followup.run_id)
        == tested
    )
    cases = {case.test_id: case for case in executable.tests}
    for result in tested.outcomes:
        checkbox = bool(cases[result.test_id].ui_flow.steps)
        assert result.status == "passed"
        assert result.ui_actions_completed == (2 if checkbox else 1)
        assert result.ui_assertions_passed == (3 if checkbox else 1)
        if checkbox:
            assert result.ui_steps_completed == 5
    await assert_removed(backend.setup, request)
    await assert_removed(backend.setup, followup)
    for identity in (request.run_id, followup.run_id):
        remaining = await backend.setup.cli.call(
            "ps",
            "--all",
            "--filter",
            f"name=^/testatlas-tests-{identity.hex}$",
            "--format",
            "{{.Names}}",
        )
        assert remaining.code == 0 and not remaining.stdout.strip()


@pytest.mark.asyncio
async def test_real_grouped_form_journeys_detect_cross_field_reset_without_submission(tmp_path):
    import json

    from testatlas.services.source_analysis import analyze_sources, contract_proposals
    from testatlas.services.test_compilation import (
        CompilationRequest,
        compile_plan,
        proposal_digest,
    )

    html = (Path(__file__).parents[1] / "fixtures/form-page.html").read_text()
    server = (
        "require('node:http').createServer((q,r)=>{"
        "r.writeHead(200,{'Content-Type':'text/html'});r.end("
        + json.dumps(html)
        + ");}).listen(3000,'127.0.0.1')"
    )
    backend, request, source, original = await execution_fixture(tmp_path, server_source=server)
    paths = ("public/good.html", "public/reset.html")
    analysis = analyze_sources(original, paths, 0, dict.fromkeys(paths, html))
    batch = contract_proposals(analysis)
    selected = tuple(p.case_id for p in batch.proposals if "auto-form-" in p.module_id)
    assert len(selected) == 2
    plan = compile_plan(
        original,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=selected,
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
    cases = {case.test_id: case for case in plan.tests}
    for outcome in bundle.outcomes:
        case = cases[outcome.test_id]
        assert case.expectation_basis == "assumption" and outcome.ui_actions_completed == 4
        if case.path == "/good.html":
            assert outcome.status == "passed" and outcome.ui_assertions_passed == 8
            assert outcome.ui_steps_completed == 12 and outcome.ui_failed_step is None
        else:
            assert outcome.status == "failed" and outcome.ui_assertions_passed == 5
            assert outcome.ui_steps_completed == 9 and outcome.ui_failed_step == "step:10:value"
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
@pytest.mark.parametrize("private", [False, True])
async def test_real_rendered_form_discovery_then_reviewed_retention_execution(tmp_path, private):
    import json

    from form_fixture import rendered_form_html

    from testatlas.domain.dom_discovery import BrowserDiscoveryRequest
    from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
    from testatlas.services.browser_discovery import discovery_plan, import_browser_evidence
    from testatlas.services.html_discovery import discover_html_inputs
    from testatlas.services.test_compilation import (
        CompilationRequest,
        compile_plan,
        proposal_digest,
    )

    html = rendered_form_html()
    assert not discover_html_inputs("index.html", html)[0]
    server = (
        "require('node:http').createServer((q,r)=>{r.writeHead(200,"
        "{'Content-Type':'text/html'});r.end(" + json.dumps(html) + ");}).listen(3000,'127.0.0.1')"
    )
    backend, request, source, original = await execution_fixture(tmp_path, server_source=server)
    if private:
        original = original.model_copy(update={"repository_access": "private"})
    plan = discovery_plan(original, BrowserDiscoveryRequest(paths=("/good.html", "/reset.html")))
    if private:
        from test_express_execution import PRIVATE_TOKEN, credentialed_fixture

        checkout = credentialed_fixture(plan, source)
        source = await checkout.fetch(request)
        assert checkout._access is None and PRIVATE_TOKEN.encode() not in source.tar_bytes

    async def phase(name):
        pass

    bundle = await backend.execute(request, source, plan, phase)
    assert (
        revalidate_bundle(bundle, plan, request.limits.total_artifact_bytes, request.run_id)
        == bundle
    )
    assert all(
        outcome.status == "passed" and outcome.dom_controls_found == 4
        for outcome in bundle.outcomes
    )
    for metadata, raw in bundle.artifacts:
        if metadata.relative_path.endswith("dom.json"):
            report = json.loads(raw)
            assert report["profile"] == "live-dom-control-v4"
            assert report["forms"] == [{"control_indices": [0, 1, 2]}]
            assert b"private-form-value" not in raw and b"not-copied" not in raw
    attempt = ExecutionAttempt(
        attempt_id=request.run_id,
        run_id=plan.run_id,
        commit_sha=request.commit_sha,
        status="succeeded",
        cleanup_confirmed=True,
        events=(ExecutionEvent(phase="collecting"),),
        outcomes=bundle.outcomes,
        artifacts=tuple(m for m, _ in bundle.artifacts),
    )
    data = {m.artifact_id: raw for m, raw in bundle.artifacts}
    analysis, batch = import_browser_evidence(plan, attempt, lambda aid, key: data[key])
    modules = {
        fact.module_id for fact in analysis.facts if fact.ui_flow.id.startswith("live-form-")
    }
    selected = tuple(p.case_id for p in batch.proposals if p.module_id in modules)
    assert len(selected) == 2
    compiled = compile_plan(
        plan,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=selected,
            reviewed=True,
        ),
    )
    followup = request.model_copy(update={"run_id": uuid4()})
    if private:
        assert compiled.repository_access == "private"
        checkout = credentialed_fixture(compiled, source)
        source = await checkout.fetch(followup)
        assert checkout._access is None and PRIVATE_TOKEN.encode() not in source.tar_bytes
    tested = await backend.execute(followup, source, compiled, phase)
    assert (
        revalidate_bundle(tested, compiled, request.limits.total_artifact_bytes, followup.run_id)
        == tested
    )
    cases = {case.test_id: case for case in compiled.tests}
    for outcome in tested.outcomes:
        path = cases[outcome.test_id].path
        assert outcome.ui_actions_completed == 4
        assert outcome.status == ("passed" if path == "/good.html" else "failed")
        assert outcome.ui_assertions_passed == (8 if path == "/good.html" else 5)
        assert outcome.ui_steps_completed == (12 if path == "/good.html" else 9)
        assert outcome.ui_failed_step == (None if path == "/good.html" else "step:10:value")
    for active in (request, followup):
        await assert_removed(backend.setup, active)
        remaining = await backend.setup.cli.call(
            "ps",
            "--all",
            "--filter",
            f"name=^/testatlas-tests-{active.run_id.hex}$",
            "--format",
            "{{.Names}}",
        )
        assert remaining.code == 0 and not remaining.stdout.strip()
