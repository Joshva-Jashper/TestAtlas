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
    assert "--serve" in result.stdout and "--browser-origin" in result.stdout


@pytest.mark.parametrize("value", ["0", "65536", "not-a-port"])
def test_control_port_is_bounded(value):
    with pytest.raises(argparse.ArgumentTypeError):
        worker.gateway_port(value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"credentials_file": "private-input-file"},
        {"queue": True},
        {"run_id": "saved-run"},
        {"host": "0.0.0.0"},
        {"browser_origin": None},
        {},
    ],
)
async def test_control_gateway_configuration_fails_before_storage_or_docker(change):
    args = argparse.Namespace(
        owner_id=None,
        run_id=None,
        queue=False,
        serve=True,
        credentials_file=None,
        host="127.0.0.1",
        browser_origin="https://account.example",
    )
    for k, v in change.items():
        setattr(args, k, v)
    with pytest.raises(ValueError):
        await worker.run(args)


@pytest.mark.asyncio
@pytest.mark.parametrize("flag", ["browser_origin", "allow_immediate_execution"])
async def test_immediate_control_options_cannot_enable_other_worker_modes(flag):
    args = argparse.Namespace(owner_id=None, queue=True, serve=False, credentials_file=None)
    setattr(args, flag, "https://account.example" if flag == "browser_origin" else True)
    with pytest.raises(ValueError, match="require gateway mode"):
        await worker.run(args)


@pytest.mark.asyncio
async def test_gateway_worker_uses_loopback_and_closes_service(tmp_path, monkeypatch):
    from pydantic import SecretStr

    from testatlas.config import Settings
    from testatlas.services.supabase_identity import SupabaseIdentityVerifier

    store = store_for(tmp_path / "gateway")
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
    monkeypatch.setattr(worker, "build_workspace_store", lambda *a, **kw: store)
    monkeypatch.setattr(
        worker,
        "build_tenant_runtime",
        lambda *a: (SupabaseIdentityVerifier("a" * 20, SecretStr("sb_publishable_fixture")), None),
    )
    monkeypatch.setattr(worker, "Settings", lambda: Settings(_env_file=None))
    monkeypatch.setattr(worker, "DockerExecutionBackend", lambda *a: FixtureExecution())
    seen = []

    class Server:
        started = True

        def __init__(self, config):
            seen.append(config)

        async def serve(self):
            pass

    monkeypatch.setattr(worker.uvicorn, "Server", Server)
    args = argparse.Namespace(
        owner_id=store.owner_id,
        run_id=None,
        queue=False,
        serve=True,
        credentials_file=None,
        browser_origin="https://account.example",
        host="127.0.0.1",
        port=8766,
        allow_immediate_execution=False,
        policy=policy,
        runner_policy=runner,
        seccomp=tmp_path / "app-seccomp",
        apparmor=tmp_path / "app-apparmor",
        apparmor_name="app",
        runner_seccomp=tmp_path / "runner-seccomp",
        runner_apparmor=tmp_path / "runner-apparmor",
        runner_apparmor_name="runner",
    )
    assert await worker.run(args) == 0
    config = seen[0]
    assert config.host == "127.0.0.1" and config.port == 8766
    assert not config.access_log and not config.proxy_headers and not config.server_header
    assert not config.app.state.immediate_execution_enabled
    assert worker.gateway_port("8766") == 8766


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
