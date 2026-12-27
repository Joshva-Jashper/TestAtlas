import argparse
import json
import subprocess
import sys

import pytest
from pg_fixtures import owner_for, store_for
from test_execution import FixtureExecution, mixed_plan
from test_preflight_backend import request_for
from test_preflight_service import FixtureSource

from testatlas.sandbox import execution_worker as worker
from testatlas.services.execution import ExecutionService


@pytest.mark.asyncio
@pytest.mark.parametrize("with_credentials", [False, True])
async def test_worker_persists_verified_results_and_prints_summary(
    tmp_path, monkeypatch, capsys, with_credentials
):
    plan = mixed_plan()
    path = tmp_path / "workspace"
    store_for(path).save(plan)
    request = request_for()
    policy, runner = tmp_path / "app.json", tmp_path / "runner.json"
    policy.write_text(
        json.dumps(
            {"security": request.security.model_dump(), "limits": request.limits.model_dump()}
        )
    )
    runner.write_text(
        json.dumps(
            {
                "image_ref": request.security.image_ref,
                "seccomp_digest": request.security.seccomp_profile_digest,
                "apparmor_digest": request.security.mandatory_lsm_profile_digest,
            }
        )
    )
    backend = FixtureExecution()
    if with_credentials:
        from test_test_credentials import restricted_archive

        from testatlas.sandbox.evidence import validate_evidence

        class CredentialBackend:
            supports_credentials = True

            async def execute(self, request, source, plan, phase, *, credentials):
                return validate_evidence(
                    restricted_archive(plan, attempt_id=request.run_id),
                    plan,
                    0,
                    1024**2,
                    request.run_id,
                    restricted=True,
                )

        backend = CredentialBackend()
    monkeypatch.setattr(worker, "DockerExecutionBackend", lambda *args: backend)
    monkeypatch.setattr(
        worker,
        "ExecutionService",
        lambda *a, **kw: ExecutionService(*a, source=FixtureSource(), **kw),
    )
    args = argparse.Namespace(
        owner_id=owner_for(path),
        run_id=plan.run_id,
        policy=policy,
        runner_policy=runner,
        seccomp=tmp_path / "seccomp",
        apparmor=tmp_path / "apparmor",
        apparmor_name="test",
        runner_seccomp=tmp_path / "runner-seccomp",
        runner_apparmor=tmp_path / "runner-apparmor",
        runner_apparmor_name="test-runner",
        credentials_file=None,
    )
    if with_credentials:
        credential_path = tmp_path / "credentials.json"
        credential_path.write_text(
            json.dumps(
                {
                    "allow_test_credentials": True,
                    "api_bearer": {
                        next(
                            case.test_id for case in plan.tests if case.kind == "api"
                        ): "cli-test-credential"
                    },
                }
            )
        )
        args.credentials_file = credential_path
    assert await worker.run(args) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "succeeded" and output["artifacts"]
    assert output["restricted_evidence"] is with_credentials
    assert "cli-test-credential" not in json.dumps(output)
    if with_credentials:
        args.credentials_file.write_text(
            json.dumps(
                {
                    "allow_test_credentials": True,
                    "values": {"cli-test-credential": "invalid-map-key"},
                }
            )
        )
        with pytest.raises(ValueError, match="Invalid or unavailable") as error:
            await worker.run(args)
        assert "cli-test-credential" not in str(error.value)
    policy.write_text('{"bad":"policy"}')
    with pytest.raises(ValueError, match="exactly"):
        await worker.run(args)
    args.owner_id = owner_for(tmp_path / "missing-owner")
    with pytest.raises(ValueError, match="does not exist"):
        await worker.run(args)


def test_execution_worker_cli_help_does_not_require_docker():
    result = subprocess.run(
        [sys.executable, "-m", "testatlas.sandbox.execution_worker", "--help"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0 and "--runner-policy" in result.stdout


@pytest.mark.asyncio
async def test_worker_queue_mode_consumes_saved_job_and_rejects_credentials(tmp_path, monkeypatch):
    from testatlas.services.execution_jobs import ExecutionJobStore, ExecutionQueueWorker

    request = request_for()
    policy, runner = tmp_path / "policy.json", tmp_path / "runner.json"
    policy.write_text(
        json.dumps(
            {
                "security": request.security.model_dump(),
                "limits": request.limits.model_dump(),
            }
        )
    )
    runner.write_text(
        json.dumps(
            {
                "image_ref": request.security.image_ref,
                "seccomp_digest": request.security.seccomp_profile_digest,
                "apparmor_digest": request.security.mandatory_lsm_profile_digest,
            }
        )
    )
    path = tmp_path / "workspace"
    store = store_for(path)
    plan = mixed_plan()
    store.save(plan)
    job = ExecutionJobStore(store).enqueue(plan)
    backend = FixtureExecution()
    monkeypatch.setattr(worker, "DockerExecutionBackend", lambda *args: backend)
    monkeypatch.setattr(
        worker,
        "ExecutionService",
        lambda *a, **kw: ExecutionService(*a, source=FixtureSource(), **kw),
    )

    class Once(ExecutionQueueWorker):
        async def run(self, stop):
            await self.tick()
            await self.service.tasks[plan.run_id]
            stop.set()
            await super().run(stop)

    monkeypatch.setattr(worker, "ExecutionQueueWorker", Once)
    args = argparse.Namespace(
        owner_id=owner_for(path),
        run_id=None,
        queue=True,
        policy=policy,
        runner_policy=runner,
        seccomp=tmp_path / "seccomp",
        apparmor=tmp_path / "apparmor",
        apparmor_name="test",
        runner_seccomp=tmp_path / "runner-seccomp",
        runner_apparmor=tmp_path / "runner-apparmor",
        runner_apparmor_name="test-runner",
        credentials_file=None,
    )
    assert await worker.run(args) == 0 and backend.cleaned
    assert ExecutionJobStore(store).get(plan.run_id, job.job_id).status == "succeeded"
    args.credentials_file = tmp_path / "secret.json"
    with pytest.raises(ValueError, match="do not accept credential"):
        await worker.run(args)
