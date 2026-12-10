import asyncio
import json

import pytest
from test_express_setup import request, snapshot
from test_preflight_backend import FakeDocker, archive_for, request_for
from test_preflight_backend import profiles as profiles

from testatlas.sandbox.contracts import SandboxRunRequest
from testatlas.sandbox.docker_setup import DockerSetupBackend, SetupFailure
from testatlas.sandbox.process import CommandResult
from testatlas.sandbox.source import normalize_archive
from testatlas.services.setup_inference import infer_repository_setup


def redis_plan():
    data = json.loads(snapshot().setup_config)
    data["services"] = [{"type": "redis", "version": "7.0.15"}]
    return infer_repository_setup(snapshot(setup_config=json.dumps(data)))


def test_dependency_inference_requires_exact_pinned_evidence():
    plan = redis_plan()
    assert plan.status == "ready" and plan.services[0].version == "7.0.15"
    result = request(plan)
    assert result.services == plan.services
    assert any(item.field == "services" for item in plan.evidence)
    with pytest.raises(ValueError):
        request(
            plan.model_copy(
                update={
                    "evidence": tuple(item for item in plan.evidence if item.field != "services")
                }
            )
        )
    with pytest.raises(ValueError):
        SandboxRunRequest.model_validate(
            {**result.model_dump(), "profile": "node-npm-vite", "health_check_path": "/"}
        )


@pytest.mark.parametrize(
    "services",
    [
        [{"type": "postgres", "version": "16.0.0"}],
        [{"type": "redis", "version": "7"}],
        [{"type": "redis", "version": "7.0.15", "host": "outside.test"}],
        [{"type": "redis", "version": "7.0.15", "password": "secret"}],
        [{"type": "redis", "version": "7.0.15", "command": "anything"}],
        [{"type": "redis", "version": "7.0.15"}] * 2,
    ],
)
def test_arbitrary_or_ambiguous_service_requests_do_not_become_ready(services):
    data = json.loads(snapshot().setup_config)
    data["services"] = services
    assert infer_repository_setup(snapshot(setup_config=json.dumps(data))).status == "needs_review"


class RedisCLI(FakeDocker):
    mode = None

    async def call(self, *args, **kwargs):
        if "redis-server" in args and "--version" in args:
            self.calls.append((args, kwargs))
            if self.mode == "missing":
                return CommandResult(127, b"private runtime output")
            return CommandResult(
                0, b"Redis server v=6.0.0" if self.mode == "version" else b"Redis server v=7.0.15"
            )
        if "redis-server" in args and "-d" in args:
            self.calls.append((args, kwargs))
            return CommandResult(1 if self.mode == "start" else 0, b"")
        if "PING" in args[-1]:
            self.calls.append((args, kwargs))
            if self.mode == "cancel":
                self.ready.set()
                await asyncio.Event().wait()
            return CommandResult(2 if self.mode == "readiness" else 0, b"")
        return await super().call(*args, **kwargs)


def configured(profiles, mode=None):
    base = request_for(profiles)
    req = request(redis_plan()).model_copy(
        update={
            "security": base.security,
            "runtime_version": base.runtime_version,
            "repository": base.repository,
        }
    )
    cli = RedisCLI()
    cli.mode = mode
    return DockerSetupBackend(profiles, cli), cli, req, normalize_archive(archive_for(req), req)


@pytest.mark.asyncio
async def test_redis_starts_before_install_with_loopback_limits_and_ephemeral_storage(profiles):
    backend, cli, req, source = configured(profiles)
    phases = []

    async def phase(name):
        phases.append(name)

    await backend.prepare(req, source, phase)
    assert phases.index("dependencies") < phases.index("install")
    created = next(args for args, _ in cli.calls if args[0] == "create")
    assert "REDIS_URL=redis://127.0.0.1:6379/0" in created and "--network=none" in created
    start = next(args for args, _ in cli.calls if "redis-server" in args and "-d" in args)
    assert start[start.index("--save") + 1] == "" and start[start.index("--appendonly") + 1] == "no"
    assert "67108864" in start and "127.0.0.1" in start and "noeviction" in start
    probe = next(args[-1] for args, _ in cli.calls if "PING" in args[-1])
    assert "PING\\r\\n" in probe and "PING\\\\r" not in probe
    assert cli.calls[-1][0][:2] == ("rm", "--force")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode,reason",
    [
        ("missing", "redis_runtime_unavailable"),
        ("version", "redis_version_mismatch"),
        ("start", "redis_start_failed"),
        ("readiness", "redis_readiness_failed"),
    ],
)
async def test_dependency_failure_never_runs_install_and_always_removes_container(
    profiles, monkeypatch, mode, reason
):
    backend, cli, req, source = configured(profiles, mode)

    async def no_delay(seconds):
        pass

    monkeypatch.setattr("testatlas.sandbox.docker_setup.asyncio.sleep", no_delay)

    async def phase(name):
        pass

    with pytest.raises(SetupFailure, match=reason):
        await backend.prepare(req, source, phase)
    assert not any("ci" in args for args, _ in cli.calls)
    assert cli.calls[-1][0][:2] == ("rm", "--force")


@pytest.mark.asyncio
async def test_cancelled_dependency_probe_reaches_existing_container_teardown(profiles):
    backend, cli, req, source = configured(profiles, "cancel")

    async def phase(name):
        pass

    task = asyncio.create_task(backend.prepare(req, source, phase))
    await asyncio.wait_for(cli.ready.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert cli.calls[-1][0][:2] == ("rm", "--force")


@pytest.mark.parametrize(
    "reason",
    [
        "redis_runtime_unavailable",
        "redis_version_mismatch",
        "redis_start_failed",
        "redis_readiness_failed",
    ],
)
def test_dependency_failure_explanation_does_not_infer_an_application_defect(reason):
    from test_failure_explanations import failed_attempt

    from testatlas.services.failure_explanations import build_failure_report

    plan, attempt = failed_attempt(reason_code=reason, outcomes=())
    report = build_failure_report(plan, attempt)
    assert "application checks did not run" in report.summary
    assert report.run_hypotheses[0].title == "Redis dependency readiness"
    assert report.run_hypotheses[0].certainty == "unconfirmed"
