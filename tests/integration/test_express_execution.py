"""Real Express dependency installation and UI/API execution using the offline worker."""

import asyncio
import io
import json
import os
import tarfile
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest
from test_docker_setup import assert_removed, fixture

from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.domain.setup import SetupSnapshot
from testatlas.sandbox.contracts import build_sandbox_run_request
from testatlas.sandbox.docker_execution import DockerExecutionBackend, RunnerPolicy
from testatlas.sandbox.docker_setup import SetupFailure
from testatlas.sandbox.evidence import revalidate_bundle
from testatlas.sandbox.source import SourceSnapshot
from testatlas.services.setup_inference import infer_repository_setup
from testatlas.services.smoke_suite import build_run_plan
from testatlas.services.source_analysis import analyze_sources, contract_proposals
from testatlas.services.test_compilation import CompilationRequest, compile_plan, proposal_digest

pytestmark = pytest.mark.skipif(
    not os.environ.get("TESTATLAS_EXPRESS_FIXTURE_IMAGE"),
    reason="Opt-in approved Express cache image required",
)


async def express_fixture(tmp_path, *, health="/health"):
    setup, original, _ = await fixture(tmp_path)
    image = os.environ["TESTATLAS_EXPRESS_FIXTURE_IMAGE"]
    result = await setup.cli.call(
        "run",
        "--rm",
        "--network=none",
        "--read-only",
        image,
        "node",
        "-e",
        "const fs=require('node:fs');const p='/opt/testatlas/express-fixture/';"
        "console.log(JSON.stringify({version:process.versions.node,"
        "manifest:fs.readFileSync(p+'package.json','utf8'),lock:fs.readFileSync(p+'package-lock.json','utf8')}))",
    )
    assert result.code == 0
    approved = json.loads(result.stdout)
    declaration = json.dumps(
        {"version": 1, "profile": "node-npm-express", "port": 3000, "health_check_path": health}
    )
    files = {
        "package.json": approved["manifest"],
        "package-lock.json": approved["lock"],
        ".nvmrc": approved["version"],
        "testatlas.setup.json": declaration,
        "server.cjs": """const express=require('express');const app=express();
          app.get('/health',(q,r)=>r.json({ready:true}));
          app.get('/api/items',(q,r)=>r.json({id:1}));
          app.get('/page',(q,r)=>r.send('<html><body><label>Name<input></label></body></html>'));
          app.listen(Number(process.env.PORT),'127.0.0.1');""",
    }
    plan = infer_repository_setup(
        SetupSnapshot(
            commit_sha=original.commit_sha,
            root_files=frozenset(files),
            package_json=files["package.json"],
            nvmrc=files[".nvmrc"],
            setup_config=declaration,
        )
    )
    assert plan.status == "ready" and plan.profile == "node-npm-express"
    request = build_sandbox_run_request(
        run_id=original.run_id,
        repository=original.repository,
        setup_plan=plan,
        security=original.security.model_copy(update={"image_ref": image}),
        limits=original.limits.model_copy(update={"pids_limit": 256, "wall_time_seconds": 120}),
    )
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        for name, text in files.items():
            data = text.encode()
            member = tarfile.TarInfo(name)
            member.size, member.mode = len(data), 0o644
            archive.addfile(member, io.BytesIO(data))
    return (
        setup,
        request,
        SourceSnapshot(request.repository, request.commit_sha, output.getvalue()),
        plan,
    )


@pytest.mark.asyncio
async def test_real_express_offline_dependencies_readiness_and_ui_api_tests(tmp_path):
    setup, request, source, setup_plan = await express_fixture(tmp_path)
    original = build_run_plan(
        uuid4(),
        discover_repository_modules(
            GitHubRepositoryRef("testatlas", "fixture"), request.commit_sha, ()
        ),
        setup_plan,
    )
    contents = {
        "openapi.json": json.dumps(
            {
                "openapi": "3.1.0",
                "paths": {"/api/items": {"get": {"responses": {"200": {"description": "OK"}}}}},
            }
        ),
        "testatlas.ui.json": json.dumps(
            {
                "version": 1,
                "flows": [
                    {
                        "id": "name",
                        "title": "Name input",
                        "path": "/page",
                        "actions": [
                            {
                                "action": "fill",
                                "locator": {"by": "label", "name": "Name"},
                                "value": "Tester",
                            }
                        ],
                        "assertions": [
                            {
                                "assertion": "value",
                                "locator": {"by": "label", "name": "Name"},
                                "value": "Tester",
                            }
                        ],
                    }
                ],
            }
        ),
    }
    analysis = analyze_sources(original, tuple(contents), 0, contents)
    batch = contract_proposals(analysis)
    plan = compile_plan(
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
    phases = []

    async def phase(name):
        phases.append(name)

    bundle = await backend.execute(request, source, plan, phase)
    assert (
        revalidate_bundle(bundle, plan, request.limits.total_artifact_bytes, request.run_id)
        == bundle
    )
    assert len(bundle.outcomes) == 2 and all(item.status == "passed" for item in bundle.outcomes)
    assert {case.kind for case in plan.tests} == {"ui", "api"}
    assert "install" in phases and "build" in phases and "readiness" in phases
    await assert_removed(setup, request)


@pytest.mark.asyncio
async def test_real_express_wrong_readiness_path_fails_and_cleans_up(tmp_path):
    setup, request, source, _ = await express_fixture(tmp_path, health="/missing")

    async def phase(name):
        pass

    with pytest.raises(SetupFailure, match="readiness_failed"):
        await setup.prepare(request, source, phase)
    await assert_removed(setup, request)
