"""Real Express dependency installation and UI/API execution using the offline worker."""

import asyncio
import base64
import io
import json
import os
import re
import tarfile
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from test_docker_setup import assert_removed, fixture

from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.domain.setup import SetupSnapshot
from testatlas.sandbox.contracts import build_sandbox_run_request
from testatlas.sandbox.docker_execution import DockerExecutionBackend, RunnerPolicy
from testatlas.sandbox.docker_setup import SetupFailure
from testatlas.sandbox.evidence import revalidate_bundle
from testatlas.sandbox.private_source import PrivateGitHubSource, object_sha
from testatlas.sandbox.source import SourceSnapshot
from testatlas.services.execution import ExecutionService
from testatlas.services.execution_jobs import ExecutionJobStore, ExecutionQueueWorker
from testatlas.services.preflight import WorkerPolicy
from testatlas.services.private_github import PrivateGitHubAccess
from testatlas.services.run_store import RunPlanStore
from testatlas.services.setup_inference import infer_repository_setup
from testatlas.services.smoke_suite import build_run_plan
from testatlas.services.source_analysis import analyze_sources, contract_proposals
from testatlas.services.test_compilation import CompilationRequest, compile_plan, proposal_digest

pytestmark = pytest.mark.skipif(
    not os.environ.get("TESTATLAS_EXPRESS_FIXTURE_IMAGE"),
    reason="Opt-in approved Express cache image required",
)


async def express_fixture(tmp_path, *, health="/health", redis=False, redis_version=None):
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
    services = []
    if redis:
        version = await setup.cli.call(
            "run", "--rm", "--network=none", "--read-only", image, "redis-server", "--version"
        )
        assert version.code == 0
        parsed = re.search(rb"v=(\d+\.\d+\.\d+)", version.stdout)
        assert parsed is not None
        services = [{"type": "redis", "version": redis_version or parsed.group(1).decode()}]
    declaration = json.dumps(
        {
            "version": 1,
            "profile": "node-npm-express",
            "port": 3000,
            "health_check_path": health,
            **({"services": services} if services else {}),
        }
    )
    files = {
        "package.json": approved["manifest"],
        "package-lock.json": approved["lock"],
        ".nvmrc": approved["version"],
        "testatlas.setup.json": declaration,
        "server.cjs": """const express=require('express');const app=express();
          app.get('/health',(q,r)=>r.json({ready:true}));
          app.get('/api/items/:id',(q,r)=>r.json({items:[{id:1,state:"ready",note:null}]}));
          app.get('/page',(q,r)=>r.send('<html><body><label>Name<input></label>'+
            '<label for="country">Country</label><select id="country">'+
            '<option value="">Choose</option>'+
            '<option value="in">India</option></select></body></html>'));
          app.listen(Number(process.env.PORT),'127.0.0.1');""",
    }
    if redis:
        files["server.cjs"] = """const express=require('express');const app=express();
          const cp=require('node:child_process');
          function command(...args){return cp.execFileSync('redis-cli',
            ['-u',process.env.REDIS_URL,'--raw',...args],{encoding:'utf8'}).trim()}
          if(command('GET','fixture_counter')!=='')process.exit(9);
          app.get('/health',(q,r)=>r.status(command('PING')==='PONG'?200:503).end());
          app.get('/api/items/:id',(q,r)=>{
            const count=Number(command('INCR','fixture_counter'));
            r.status(count===1?200:409).json({items:[{id:count,state:"ready",note:null}]});
          });
          app.get('/page',(q,r)=>r.send('<html><body><label>Name<input></label>'+
            '<label for="country">Country</label><select id="country">'+
            '<option value="">Choose</option>'+
            '<option value="in">India</option></select></body></html>'));
          app.listen(Number(process.env.PORT),'127.0.0.1');"""
    files["server.cjs"] = files["server.cjs"].replace(
        "const app=express();",
        "const app=express();app.use((q,r,n)=>{"
        "if(q.path.startsWith('/api/items')&&(q.path!=='/api/items/2'||"
        "q.query.limit!=='2'||q.headers['x-api-version']!=='2'))return r.sendStatus(400);n()});",
    )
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
@pytest.mark.parametrize("with_redis", [False, True])
@pytest.mark.parametrize("mode", ["direct", "queued", "private", "quota"])
async def test_real_express_offline_dependencies_readiness_and_ui_api_tests(
    tmp_path, with_redis, mode
):
    setup, request, source, setup_plan = await express_fixture(tmp_path, redis=with_redis)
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
                "paths": {
                    "/api/items/{id}": {
                        "get": {
                            "parameters": [
                                {
                                    "name": "X-API-Version",
                                    "in": "header",
                                    "required": True,
                                    "schema": {"type": "integer", "enum": [2]},
                                },
                                {
                                    "name": "id",
                                    "in": "path",
                                    "required": True,
                                    "schema": {"type": "integer", "enum": [2]},
                                },
                                {
                                    "name": "limit",
                                    "in": "query",
                                    "required": True,
                                    "schema": {"type": "integer", "minimum": 2, "maximum": 2},
                                },
                            ],
                            "responses": {
                                "200": {
                                    "description": "OK",
                                    "content": {
                                        "application/json": {
                                            "schema": {
                                                "type": "object",
                                                "additionalProperties": False,
                                                "minProperties": 1,
                                                "maxProperties": 1,
                                                "required": ["items"],
                                                "properties": {
                                                    "items": {
                                                        "type": "array",
                                                        "minItems": 1,
                                                        "maxItems": 2,
                                                        "items": {
                                                            "type": "object",
                                                            "additionalProperties": False,
                                                            "minProperties": 3,
                                                            "maxProperties": 3,
                                                            "required": ["id", "state", "note"],
                                                            "properties": {
                                                                "note": {
                                                                    "type": ["string", "null"],
                                                                    "enum": ["available", None],
                                                                    "maxLength": 32,
                                                                },
                                                                "id": {
                                                                    "type": "integer",
                                                                    "minimum": 1,
                                                                    "maximum": 1,
                                                                    "enum": [1],
                                                                    "const": 1,
                                                                },
                                                                "state": {
                                                                    "type": "string",
                                                                    "enum": ["ready"],
                                                                    "minLength": 5,
                                                                    "maxLength": 5,
                                                                },
                                                            },
                                                        },
                                                    }
                                                },
                                            }
                                        }
                                    },
                                }
                            },
                        }
                    }
                },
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
                            },
                            {
                                "action": "select_option",
                                "locator": {"by": "role", "role": "combobox", "name": "Country"},
                                "value": "in",
                            },
                        ],
                        "assertions": [
                            {
                                "assertion": "value",
                                "locator": {"by": "label", "name": "Name"},
                                "value": "Tester",
                            },
                            {
                                "assertion": "value",
                                "locator": {"by": "label", "name": "Country"},
                                "value": "in",
                            },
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

    if mode in {"queued", "private", "quota"}:

        class FixtureSource:
            async def fetch(self, incoming):
                assert incoming.repository == source.repository
                assert incoming.commit_sha == source.commit_sha
                return source

        if mode == "private":
            plan = plan.model_copy(update={"repository_access": "private"})
        store = RunPlanStore(tmp_path / "queued.sqlite3")
        store.save(plan)
        service = ExecutionService(
            store,
            backend=backend,
            policy=WorkerPolicy(request.security, request.limits),
            source=FixtureSource(),
        )
        consumer = ExecutionQueueWorker(service)
        jobs = ExecutionJobStore(store)
        try:
            if mode == "quota":
                from testatlas.domain.execution import (
                    ExecutionAttempt,
                    ExecutionEvent,
                    StoredArtifact,
                )
                from testatlas.services.evidence_storage import EvidenceStorage

                quota = EvidenceStorage(store)
                quota.update(1024**2, 0)
                filler_bytes = b'"' + b"x" * (1024**2 - 2) + b'"'
                filler = StoredArtifact(
                    artifact_id="f" * 32,
                    relative_path="quota-fixture.json",
                    media_type="application/json",
                    size_bytes=len(filler_bytes),
                    sha256=sha256(filler_bytes).hexdigest(),
                )
                store.save_execution(
                    ExecutionAttempt(
                        attempt_id=uuid4(),
                        run_id=plan.run_id,
                        commit_sha=plan.inventory.commit_sha,
                        status="blocked",
                        reason_code="quota_fixture",
                        cleanup_confirmed=True,
                        events=(ExecutionEvent(phase="queued"),),
                        artifacts=(filler,),
                    ),
                    ((filler, filler_bytes),),
                )
                blocked_job = jobs.enqueue(plan)
                await consumer.tick()
                await service.tasks[plan.run_id]
                blocked = jobs.get(plan.run_id, blocked_job.job_id)
                result = store.get_execution(plan.run_id, blocked.attempt_id)
                assert blocked.status == "blocked" and blocked.cleanup_confirmed
                assert result.reason_code == "evidence_storage_limit"
                assert not result.outcomes and not result.artifacts
                assert quota.snapshot()["used_bytes"] == 1024**2
                assert not store.has_unconfirmed_cleanup()
                await assert_removed(
                    setup, request.model_copy(update={"run_id": blocked.attempt_id})
                )
                quota.update(1024**2 + request.limits.total_artifact_bytes, 1)
            for _ in range(2 if with_redis and mode != "quota" else 1):
                if mode == "private":
                    private_source = credentialed_fixture(plan, source)
                    accepted = await service.start(plan, private_source=private_source)
                    await service.tasks[plan.run_id]
                    assert private_source._access is None
                    attempt = store.get_execution(plan.run_id, accepted.attempt_id)
                    assert attempt.status == "succeeded" and attempt.cleanup_confirmed
                    assert PRIVATE_TOKEN.encode() not in store.path.read_bytes()
                else:
                    job = jobs.enqueue(plan)
                    await consumer.tick()
                    assert consumer.health.snapshot().owner_contact == "recent"
                    assert consumer.health.snapshot().worker_slot == "reserved"
                    await service.tasks[plan.run_id]
                    result = jobs.get(plan.run_id, job.job_id)
                    assert result.status == "succeeded" and result.cleanup_confirmed
                    attempt = store.get_execution(plan.run_id, result.attempt_id)
                assert len(attempt.outcomes) == 2 and attempt.artifacts
                api_id = next(c.test_id for c in plan.tests if c.kind == "api")
                assert next(o for o in attempt.outcomes if o.test_id == api_id).json_shape_matches
                assert {case.kind for case in plan.tests} == {"ui", "api"}
                if with_redis:
                    assert "dependencies" in {event.phase for event in attempt.events}
                for artifact in attempt.artifacts:
                    assert store.read_artifact(attempt.attempt_id, artifact.artifact_id)
                await assert_removed(
                    setup, request.model_copy(update={"run_id": attempt.attempt_id})
                )
                await consumer.tick()
                assert consumer.health.snapshot().worker_slot == "free"
        finally:
            await service.close()
        return

    for _ in range(2 if with_redis else 1):
        bundle = await backend.execute(request, source, plan, phase)
        assert (
            revalidate_bundle(bundle, plan, request.limits.total_artifact_bytes, request.run_id)
            == bundle
        )
        assert len(bundle.outcomes) == 2 and all(
            item.status == "passed" for item in bundle.outcomes
        )
        api_id = next(c.test_id for c in plan.tests if c.kind == "api")
        assert next(o for o in bundle.outcomes if o.test_id == api_id).json_shape_matches
        assert {case.kind for case in plan.tests} == {"ui", "api"}
        assert "install" in phases and "build" in phases and "readiness" in phases
        await assert_removed(setup, request)
    if with_redis:
        assert "dependencies" in phases and setup_plan.services


@pytest.mark.asyncio
async def test_real_express_wrong_readiness_path_fails_and_cleans_up(tmp_path):
    setup, request, source, _ = await express_fixture(tmp_path, health="/missing")

    async def phase(name):
        pass

    with pytest.raises(SetupFailure, match="readiness_failed"):
        await setup.prepare(request, source, phase)
    await assert_removed(setup, request)


@pytest.mark.asyncio
async def test_real_redis_version_mismatch_fails_without_installing_or_starting_app(tmp_path):
    setup, request, source, _ = await express_fixture(tmp_path, redis=True, redis_version="0.0.1")
    phases = []

    async def phase(name):
        phases.append(name)

    with pytest.raises(SetupFailure, match="redis_version_mismatch"):
        await setup.prepare(request, source, phase)
    assert "dependencies" in phases and "install" not in phases and "starting" not in phases
    await assert_removed(setup, request)


PRIVATE_TOKEN = "github_pat_" + "fixture_only_" * 5


def credentialed_fixture(plan, source):
    """Mock only GitHub; the resulting source executes in the real Docker worker."""
    entries, blobs = [], {}
    with tarfile.open(fileobj=io.BytesIO(source.tar_bytes)) as archive:
        for entry in archive:
            assert entry.isfile() and "/" not in entry.name
            content = archive.extractfile(entry).read()
            sha = object_sha("blob", content)
            entries.append(
                dict(path=entry.name, type="blob", mode="100644", sha=sha, size=len(content))
            )
            blobs[sha] = dict(
                sha=sha,
                encoding="base64",
                size=len(content),
                content=base64.b64encode(content).decode(),
            )
    entries.sort(key=lambda e: e["path"].encode())
    root = object_sha(
        "tree",
        b"".join(
            b"100644 " + e["path"].encode() + b"\0" + bytes.fromhex(e["sha"]) for e in entries
        ),
    )

    def handle(request):
        assert request.url.host == "api.github.com"
        assert request.headers["authorization"] == "Bearer " + PRIVATE_TOKEN
        kind, sha = request.url.path.split("/")[-2:]
        if kind == "commits":
            payload = {"sha": plan.inventory.commit_sha, "tree": {"sha": root}}
        elif kind == "trees":
            payload = {"sha": root, "truncated": False, "tree": entries}
        else:
            payload = blobs[sha]
        return httpx.Response(200, json=payload)

    return PrivateGitHubSource(
        plan,
        PrivateGitHubAccess(github_token=PRIVATE_TOKEN, allow_private_source=True),
        transport=httpx.MockTransport(handle),
    )
