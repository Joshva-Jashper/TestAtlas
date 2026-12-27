"""Fresh-wheel HTTP planning, real queued Docker execution and verified evidence.

Only GitHub metadata/archive transport is synthetic. Workloads remain offline.
Run with python -I in a runtime-only wheel environment on the dedicated CI host.
"""

import argparse
import asyncio
import importlib.util
import io
import json
import os
import platform
import socket
import tempfile
import threading
import time
import zipfile
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from uuid import UUID


def support(filename="installed_wheel.py"):
    spec = importlib.util.spec_from_file_location(
        "acceptance_" + Path(filename).stem, Path(__file__).with_name(filename)
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fixture_files(approved):
    schema = {"type": "object", "required": ["id"], "properties": {"id": {"type": "integer"}}}
    return {
        "package.json": approved["manifest"],
        "package-lock.json": approved["lock"],
        ".nvmrc": approved["version"],
        "testatlas.setup.json": json.dumps(
            {
                "version": 1,
                "profile": "node-npm-express",
                "port": 3000,
                "health_check_path": "/health",
            }
        ),
        "server.cjs": """const express=require('express');const app=express();
          app.get('/health',(q,r)=>r.json({ready:true}));
          app.get('/api/items',(q,r)=>r.json({id:1}));
          app.get('/api/broken',(q,r)=>r.json({id:'deliberate-type-defect'}));
          app.get('/page',(q,r)=>r.send('<html><body><label for="name">Name</label>'+
            '<input id="name"></body></html>'));
          app.listen(Number(process.env.PORT),'127.0.0.1');""",
        "openapi.json": json.dumps(
            {
                "openapi": "3.1.0",
                "paths": {
                    path: {
                        "get": {
                            "responses": {
                                "200": {
                                    "description": "Fixture",
                                    "content": {"application/json": {"schema": schema}},
                                }
                            }
                        }
                    }
                    for path in ("/api/items", "/api/broken")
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


def source_archive(files, commit):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name, content in files.items():
            entry = zipfile.ZipInfo(f"fixture-{commit}/{name}")
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, content.encode())
    return data.getvalue()


@contextmanager
def api_server(app, probe, *, label="packaged_http"):
    import uvicorn

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    base = f"http://127.0.0.1:{listener.getsockname()[1]}"
    server = uvicorn.Server(uvicorn.Config(app, log_level="critical"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    failed_phase = None
    try:
        deadline = time.monotonic() + 15
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.02)
        probe.check(label + "_startup", server.started and thread.is_alive())
        yield base
    except BaseException:
        failed_phase = probe.current
        raise
    finally:
        server.should_exit = True
        thread.join(timeout=15)
        listener.close()
        probe.check(label + "_shutdown", not thread.is_alive())
        if failed_phase is not None:
            probe.phase(failed_phase)


async def worker_configuration(args, probe):
    from testatlas.sandbox.contracts import SandboxLimits, SandboxSecurityPolicy
    from testatlas.sandbox.docker_execution import DockerExecutionBackend, RunnerPolicy
    from testatlas.sandbox.docker_setup import DockerProfiles, DockerSetupBackend
    from testatlas.sandbox.process import DockerCLI
    from testatlas.services.preflight import WorkerPolicy

    cli = DockerCLI()
    security = SandboxSecurityPolicy(
        image_ref=args.app_image,
        platform="linux/amd64",
        run_uid=10001,
        seccomp_profile_digest="sha256:" + sha256(args.app_seccomp.read_bytes()).hexdigest(),
        mandatory_lsm_profile_digest="sha256:" + sha256(args.app_apparmor.read_bytes()).hexdigest(),
    )
    runner = RunnerPolicy(
        image_ref=args.runner_image,
        seccomp_digest="sha256:" + sha256(args.runner_seccomp.read_bytes()).hexdigest(),
        apparmor_digest="sha256:" + sha256(args.runner_apparmor.read_bytes()).hexdigest(),
    )
    setup = DockerSetupBackend(
        DockerProfiles(args.app_seccomp, args.app_apparmor, "testatlas-preflight-fixture"), cli
    )
    backend = DockerExecutionBackend(
        setup, runner, args.runner_seccomp, args.runner_apparmor, "testatlas-runner-fixture"
    )
    policy = WorkerPolicy(security, SandboxLimits(pids_limit=256, wall_time_seconds=120))
    # This is trusted fixture provisioning, before any repository workload is selected.
    approved = await cli.call(
        "run",
        "--rm",
        "--network=none",
        "--read-only",
        "--pull=never",
        args.app_image,
        "node",
        "-e",
        "const fs=require('node:fs');const p='/opt/testatlas/express-fixture/';"
        "console.log(JSON.stringify({version:process.versions.node,"
        "manifest:fs.readFileSync(p+'package.json','utf8'),"
        "lock:fs.readFileSync(p+'package-lock.json','utf8')}))",
    )
    probe.check("approved_offline_cache_metadata", approved.code == 0)
    return backend, policy, fixture_files(json.loads(approved.stdout))


async def consume_one(database, backend, policy, source, run_id, probe):
    from testatlas.services.execution import ExecutionService
    from testatlas.services.execution_jobs import ExecutionQueueWorker
    from testatlas.services.run_store import RunPlanStore

    service = ExecutionService(
        RunPlanStore(database), backend=backend, policy=policy, source=source
    )
    worker = ExecutionQueueWorker(service)
    try:
        await worker.tick()
        probe.check(
            "queued_attempt_claimed", worker.active is not None and worker.active[0] == run_id
        )
        async with asyncio.timeout(135):
            await service.tasks[run_id]
        await worker.tick()
        probe.check("queue_consumer_idle_after_attempt", worker.active is None)
    finally:
        await service.close()
        await worker.heartbeat(stopped=True)


def reviewed_plans(client, helper, probe):
    from testatlas.domain.source_analysis import SourceAnalysis, SourceProposalBatch
    from testatlas.services.test_compilation import compilation_preview, proposal_digest

    created = client.post(
        "/api/v1/runs", json={"repository_url": "https://github.com/example/fixture"}
    )
    probe.check("http_repository_intake", created.status_code == 201)
    parent = created.json()
    probe.check(
        "pinned_express_setup",
        parent["inventory"]["commit_sha"] == helper.SHA
        and parent["setup"]["status"] == "ready"
        and parent["setup"]["profile"] == "node-npm-express",
    )
    root = "/api/v1/runs/" + parent["run_id"]
    response = client.post(root + "/analysis")
    probe.check("http_source_analysis", response.status_code == 201)
    analysis = SourceAnalysis.model_validate(response.json())
    response = client.get(root + "/candidates")
    probe.check("http_deterministic_candidates", response.status_code == 200)
    batch = SourceProposalBatch.model_validate(response.json())
    selected = {}
    for case in compilation_preview(analysis, batch)["cases"]:
        if case["supported"]:
            selected.setdefault((case["test"]["kind"], case["test"]["path"]), case["case_id"])
    wanted = [("ui", "/page"), ("api", "/api/items"), ("api", "/api/broken")]
    probe.check("ui_and_both_api_checks_reviewable", set(wanted) <= selected.keys())
    plans = []
    for name, keys in (("healthy", wanted[:2]), ("known_defect", wanted)):
        response = client.post(
            root + "/compile",
            json={
                "analysis_id": str(analysis.analysis_id),
                "proposal_digest": proposal_digest(batch),
                "case_ids": [selected[key] for key in keys],
                "reviewed": True,
            },
        )
        probe.check(name + "_reviewed_compilation", response.status_code == 201)
        plans.append((name, response.json()))
    return plans


def verify_results(client, plan, name, job, output, probe):
    root = "/api/v1/runs/" + plan["run_id"]
    response = client.get(root + "/jobs/" + job["job_id"])
    probe.check(name + "_saved_job", response.status_code == 200)
    saved_job = response.json()
    response = client.get(root + "/executions/latest")
    probe.check(name + "_saved_execution", response.status_code == 200)
    attempt = response.json()
    expected_status = "succeeded" if name == "healthy" else "failed"
    probe.check(
        name + "_terminal_identity_and_cleanup",
        attempt["status"] == saved_job["status"] == expected_status
        and attempt["attempt_id"] == saved_job["attempt_id"]
        and attempt["run_id"] == plan["run_id"]
        and attempt["commit_sha"] == plan["inventory"]["commit_sha"]
        and attempt["cleanup_confirmed"]
        and saved_job["cleanup_confirmed"],
    )
    outcomes = {item["test_id"]: item for item in attempt["outcomes"]}
    probe.check(
        name + "_complete_verified_outcomes",
        set(outcomes) == {case["test_id"] for case in plan["tests"]},
    )
    for case in plan["tests"]:
        outcome = outcomes[case["test_id"]]
        broken = case["path"] == "/api/broken"
        probe.check(
            name + "_" + case["test_id"] + "_observation",
            outcome["status"] == ("failed" if broken else "passed")
            and outcome["actual_http_status"] == 200
            and (
                not broken
                or (
                    outcome["json_shape_matches"] is False
                    and outcome["error_code"] == "assertion_failed"
                )
            ),
        )
        if case["kind"] == "ui":
            probe.check(
                name + "_reviewed_ui_actions_and_assertions",
                outcome["ui_actions_completed"] == 1 and outcome["ui_assertions_passed"] == 1,
            )
        elif not broken:
            probe.check(name + "_healthy_api_shape", outcome["json_shape_matches"] is True)
    health = client.get("/api/v1/runs/queue/status")
    probe.check(
        name + "_worker_slot_released",
        health.status_code == 200
        and health.json()["worker_slot"] == "free"
        and health.json()["running_jobs"] == 0,
    )
    page = client.get("/dashboard/runs/" + plan["run_id"])
    probe.check(
        name + "_dashboard",
        page.status_code == 200
        and "Test execution: " + expected_status in page.text
        and page.headers["cache-control"] == "no-store",
    )
    readiness = client.get("/health/ready")
    probe.check(
        name + "_storage_readiness_after_execution",
        readiness.status_code == 200
        and readiness.json()["status"] == "ready"
        and readiness.json()["execution_verified"] is False
        and client.get("/health/ready", auth=None).status_code == 401,
    )
    selected = root + "/executions/" + attempt["attempt_id"]
    exported = client.get(selected + "/report")
    probe.check(
        name + "_offline_execution_report",
        exported.status_code == 200
        and exported.headers["content-disposition"].startswith("attachment;")
        and exported.headers["cache-control"] == "no-store"
        and attempt["attempt_id"] in exported.text
        and expected_status in exported.text
        and all(item["sha256"] in exported.text for item in attempt["artifacts"])
        and "grant=" not in exported.text
        and "<script" not in exported.text,
    )
    probe.check(
        name + "_private_execution_report",
        client.get(selected + "/report", auth=None).status_code == 401,
    )
    if name == "known_defect":
        probe.check(
            "known_defect_in_offline_report",
            "The JSON response did not satisfy the selected shape/response check." in exported.text,
        )
    explanation = client.get(selected + "/explanation")
    probe.check(
        name + "_explanation",
        explanation.status_code == 200
        and explanation.json()["report"]["attempt_id"] == attempt["attempt_id"],
    )
    if name == "known_defect":
        probe.check(
            "known_defect_explained",
            any(
                case["status"] == "failed" and "JSON response" in case["summary"]
                for case in explanation.json()["report"]["cases"]
            ),
        )
    probe.check(
        name + "_private_explanation",
        client.get(selected + "/explanation", auth=None).status_code == 401,
    )
    probe.check(name + "_recorded_artifacts", bool(attempt["artifacts"]))
    saved = output / name
    saved.mkdir(mode=0o700)
    for artifact in attempt["artifacts"]:
        path = selected + "/artifacts/" + artifact["artifact_id"]
        probe.check(
            name + "_private_artifact_" + artifact["artifact_id"],
            client.get(path, auth=None).status_code == 401,
        )
        response = client.get(path)
        probe.check(
            name + "_verified_artifact_" + artifact["artifact_id"],
            response.status_code == 200
            and len(response.content) == artifact["size_bytes"]
            and sha256(response.content).hexdigest() == artifact["sha256"]
            and response.headers["cache-control"] == "no-store",
        )
        suffix = {
            "image/png": ".png",
            "application/zip": ".zip",
            "application/json": ".json",
            "application/xml": ".xml",
        }[artifact["media_type"]]
        (saved / (artifact["artifact_id"] + suffix)).write_bytes(response.content)
    probe.check(
        name + "_screenshot_and_trace",
        {"image/png", "application/zip"} <= {item["media_type"] for item in attempt["artifacts"]},
    )
    return {
        "scenario": name,
        "plan": plan,
        "job": saved_job,
        "execution": attempt,
        "explanation": explanation.json()["report"],
    }


def workflow(args, helper, probe, work, output, report):
    import httpx

    from testatlas.config import Settings
    from testatlas.domain.run_plan import SavedRunPlan
    from testatlas.main import create_app
    from testatlas.sandbox.contracts import build_sandbox_run_request
    from testatlas.sandbox.source import GitHubSource, normalize_archive

    recovery = support("packaged_recovery.py")
    backend, policy, files = asyncio.run(worker_configuration(args, probe))
    archive = source_archive(files, helper.SHA)
    (output / "fixture-source.zip").write_bytes(archive)
    report["fixture_archive_sha256"] = sha256(archive).hexdigest()
    report["configuration"] = {
        "security": policy.security.model_dump(mode="json"),
        "limits": policy.limits.model_dump(mode="json"),
        "runner": backend.runner.model_dump(mode="json"),
    }
    source_calls = []

    def checkout(request):
        if (
            str(request.url) != f"https://codeload.github.com/example/fixture/zip/{helper.SHA}"
            or request.method != "GET"
        ):
            raise helper.AcceptanceFailure("unexpected_source_request")
        source_calls.append(str(request.url))
        return httpx.Response(200, content=archive)

    source = GitHubSource(httpx.MockTransport(checkout))
    database = helper.test_store(work / "workspace")
    app = create_app(
        settings=Settings(
            _env_file=None,
            run_access_token=helper.OWNER[1],
            workspace_owner_id=database.owner_id,
            artifact_link_secret=recovery.ORIGINAL_KEY,
        ),
        workspace_connection_factory=database.connection_factory,
        github_transport=helper.fixture_transport(files),
    )
    with (
        api_server(app, probe) as base,
        httpx.Client(base_url=base, auth=helper.OWNER, trust_env=False, timeout=20) as client,
    ):
        probe.check("api_has_no_execution_backend", app.state.execution_service.backend is None)
        probe.check(
            "owner_authentication", client.get("/dashboard/runs", auth=None).status_code == 401
        )
        plans = reviewed_plans(client, helper, probe)
        report["scenarios"] = []
        for name, plan in plans:
            response = client.post("/api/v1/runs/" + plan["run_id"] + "/jobs")
            probe.check(name + "_http_queue_admission", response.status_code == 202)
            job = response.json()
            asyncio.run(consume_one(database, backend, policy, source, UUID(plan["run_id"]), probe))
            result = verify_results(client, plan, name, job, output, probe)
            report["scenarios"].append(result)
            attempt_id = result["execution"]["attempt_id"]
            saved = SavedRunPlan.model_validate(plan)
            request = build_sandbox_run_request(
                run_id=UUID(attempt_id),
                repository=saved.inventory.repository,
                setup_plan=saved.setup,
                security=policy.security,
                limits=policy.limits,
            )
            probe.check(
                name + "_canonical_source_binding",
                result["execution"]["source_sha256"] == normalize_archive(archive, request).sha256,
            )
            remaining = asyncio.run(
                backend.setup.cli.call(
                    "ps",
                    "--all",
                    "--filter",
                    f"label=testatlas.attempt={attempt_id}",
                    "--format",
                    "{{.Names}}",
                )
            )
            probe.check(
                name + "_no_attempt_containers",
                remaining.code == 0 and not remaining.stdout.strip(),
            )
        probe.check("exact_pinned_checkout_requests", len(source_calls) == 2)
        recovery_fixture = recovery.prepare_fixture(client, report["scenarios"], probe)
    restarted = create_app(
        settings=Settings(
            _env_file=None,
            run_access_token=helper.OWNER[1],
            workspace_owner_id=database.owner_id,
            artifact_link_secret=recovery.ORIGINAL_KEY,
        ),
        workspace_connection_factory=database.connection_factory,
        github_transport=helper.fixture_transport(files),
    )
    with (
        api_server(restarted, probe, label="restarted_http") as base,
        httpx.Client(base_url=base, auth=helper.OWNER, trust_env=False, timeout=20) as client,
    ):
        probe.check(
            "storage_readiness_after_restart",
            client.get("/health/ready").status_code == 200
            and client.get("/health/ready").json()["execution_verified"] is False,
        )
        for result in report["scenarios"]:
            name, attempt = result["scenario"], result["execution"]
            root = "/api/v1/runs/" + attempt["run_id"]
            probe.check(
                name + "_persisted_execution_after_restart",
                client.get(root + "/executions/latest").json() == attempt,
            )
            page = client.get(
                "/dashboard/runs/" + attempt["run_id"] + "/executions/" + attempt["attempt_id"]
            )
            probe.check(
                name + "_historical_inventory_after_restart",
                page.status_code == 200 and "data-evidence-inventory" in page.text,
            )
            artifact = attempt["artifacts"][0]
            path = (
                root
                + "/executions/"
                + attempt["attempt_id"]
                + "/artifacts/"
                + artifact["artifact_id"]
            )
            response = client.get(path)
            probe.check(
                name + "_persisted_evidence_after_restart",
                response.status_code == 200
                and sha256(response.content).hexdigest() == artifact["sha256"]
                and client.get(path, auth=None).status_code == 401,
            )
    report["recovery"] = recovery.verify_recovery(
        database, report["scenarios"], recovery_fixture, helper, probe, work, api_server
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source-commit", required=True)
    for name in ("app-seccomp", "app-apparmor", "runner-seccomp", "runner-apparmor"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--app-image", required=True)
    parser.add_argument("--runner-image", required=True)
    args = parser.parse_args()
    for key, value in vars(args).items():
        if isinstance(value, Path):
            setattr(args, key, value.resolve())
    helper = support()
    probe = helper.Probe()
    report = {
        "status": "failed",
        "scope": "installed_wheel_container_acceptance",
        "python": platform.python_version(),
        "source_commit": args.source_commit,
        "metadata_source": "controlled_fixture",
        "archive_source": "controlled_transport",
        "production_security_acceptance": False,
        "checks": probe.checks,
    }
    for key in tuple(os.environ):
        if key.startswith("TESTATLAS_"):
            del os.environ[key]
    args.output.mkdir(parents=True, mode=0o700, exist_ok=False)
    try:
        with tempfile.TemporaryDirectory(prefix="testatlas-packaged-container-") as directory:
            work = Path(directory)
            os.chdir(work)
            report["wheel_sha256"] = sha256(args.wheel.read_bytes()).hexdigest()
            report["package_files_verified"] = helper.package_origin(probe, args.wheel)
            workflow(args, helper, probe, work, args.output, report)
        report["status"] = "passed"
    except Exception as error:
        report["failed_check"] = (
            str(error) if isinstance(error, helper.AcceptanceFailure) else probe.current
        )
        report["failure_type"] = type(error).__name__
    (args.output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({key: value for key, value in report.items() if key != "scenarios"}))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
