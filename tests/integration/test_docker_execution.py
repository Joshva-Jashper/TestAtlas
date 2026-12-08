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


async def execution_fixture(tmp_path):
    server = """require('node:http').createServer((q,r)=>{
      r.writeHead(q.url.includes('fail') ? 500 : 200, {'Content-Type':'text/html'});
      r.end('<html><body>TestAtlas controlled fixture</body></html>');
    }).listen(3000,'127.0.0.1')"""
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
