import asyncio
from uuid import uuid4

import pytest
from test_preflight_backend import archive_for, request_for
from test_sandbox_contracts import ready_plan

from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.preflight import PreflightAttempt, PreflightEvent
from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.sandbox.docker_setup import CleanupFailure, SetupFailure
from testatlas.sandbox.source import SourceRejected, normalize_archive
from testatlas.services.preflight import PreflightBusy, PreflightService, WorkerPolicy
from testatlas.services.run_store import RunPlanStore
from testatlas.services.smoke_suite import build_run_plan


def make_plan():
    inventory = discover_repository_modules(
        GitHubRepositoryRef("example", "shop"), "a" * 40, ("app/page.tsx",)
    )
    return build_run_plan(uuid4(), inventory, ready_plan())


class FixtureSource:
    async def fetch(self, request):
        return normalize_archive(archive_for(request), request)


class FixtureBackend:
    def __init__(self, error=None):
        self.error = error
        self.started = asyncio.Event()
        self.wait = False
        self.cleaned = False

    async def prepare(self, request, source, phase):
        assert source.commit_sha == request.commit_sha
        try:
            for name in ("provisioning", "runtime", "install", "build", "starting", "readiness"):
                await phase(name)
            self.started.set()
            if self.wait:
                await asyncio.Event().wait()
            if self.error:
                raise self.error
        finally:
            self.cleaned = True


def configured(tmp_path, backend=None):
    request = request_for()
    store = RunPlanStore(tmp_path / "runs.sqlite3")
    service = PreflightService(
        store,
        backend=backend or FixtureBackend(),
        policy=WorkerPolicy(security=request.security, limits=request.limits),
        source=FixtureSource(),
    )
    return service


@pytest.mark.asyncio
async def test_preflight_saves_phases_and_readiness_without_marking_tests_passed(tmp_path):
    service = configured(tmp_path)
    plan = make_plan()
    service.store.save(plan)
    await service.start(plan)
    await service.tasks[plan.run_id]
    result = service.store.latest_preflight(plan.run_id)
    assert result.status == "ready" and result.cleanup_confirmed
    assert [event.phase for event in result.events] == [
        "queued",
        "checkout",
        "provisioning",
        "runtime",
        "install",
        "build",
        "starting",
        "readiness",
    ]
    assert result.source_sha256
    assert service.store.get(plan.run_id).tests[0].status == "not_run"
    assert RunPlanStore(service.store.path).latest_preflight(plan.run_id) == result
    await service.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "status", "reason", "clean"),
    [
        (SetupFailure("install_failed"), "failed", "install_failed", True),
        (CleanupFailure("cleanup_unconfirmed"), "failed", "cleanup_unconfirmed", False),
        (TimeoutError(), "timed_out", "preflight_deadline", True),
        (RuntimeError("secret-token"), "failed", "worker_error", False),
    ],
)
async def test_preflight_errors_are_durable_and_sanitized(tmp_path, error, status, reason, clean):
    service = configured(tmp_path, FixtureBackend(error))
    plan = make_plan()
    await service.start(plan)
    await service.tasks[plan.run_id]
    result = service.store.latest_preflight(plan.run_id)
    assert (result.status, result.reason_code, result.cleanup_confirmed) == (status, reason, clean)
    assert "secret-token" not in result.model_dump_json()


@pytest.mark.asyncio
async def test_no_backend_and_unsupported_setup_are_blocked(tmp_path):
    plan = make_plan()
    service = PreflightService(RunPlanStore(tmp_path / "none.sqlite3"))
    await service.start(plan)
    await service.tasks[plan.run_id]
    assert service.store.latest_preflight(plan.run_id).reason_code == "sandbox_not_configured"
    service = configured(tmp_path)
    plan = plan.model_copy(
        update={"setup": plan.setup.model_copy(update={"status": "needs_review"})}
    )
    await service.start(plan)
    await service.tasks[plan.run_id]
    assert service.store.latest_preflight(plan.run_id).reason_code == "setup_plan_not_ready"


@pytest.mark.asyncio
async def test_rejected_source_is_blocked_without_touching_backend(tmp_path):
    service = configured(tmp_path)

    class RejectedSource:
        async def fetch(self, request):
            raise SourceRejected("source_path_invalid")

    service.source = RejectedSource()
    plan = make_plan()
    await service.start(plan)
    await service.tasks[plan.run_id]
    result = service.store.latest_preflight(plan.run_id)
    assert result.status == "blocked" and result.cleanup_confirmed
    assert not service.backend.started.is_set()


@pytest.mark.asyncio
async def test_concurrent_submissions_and_cross_worker_lease(tmp_path):
    backend = FixtureBackend()
    backend.wait = True
    service = configured(tmp_path, backend)
    plan = make_plan()
    await service.start(plan)
    await backend.started.wait()
    with pytest.raises(PreflightBusy, match="active"):
        await service.start(plan)
    other = configured(tmp_path)
    with pytest.raises(PreflightBusy, match="reconciliation"):
        await other.start(plan)
    with pytest.raises(PreflightBusy, match="owns"):
        await other.start(make_plan())
    assert await service.cancel(plan.run_id)
    result = service.store.latest_preflight(plan.run_id)
    assert result.status == "cancelled" and result.cleanup_confirmed and backend.cleaned
    assert not await service.cancel(uuid4())
    assert not await service.cancel(plan.run_id)
    await other.start(plan)
    await other.tasks[plan.run_id]
    assert other.store.latest_preflight(plan.run_id).status == "ready"


@pytest.mark.asyncio
async def test_shutdown_cancels_work_and_waits_for_cleanup(tmp_path):
    backend = FixtureBackend()
    backend.wait = True
    service = configured(tmp_path, backend)
    plan = make_plan()
    await service.start(plan)
    await backend.started.wait()
    await service.close()
    assert backend.cleaned
    assert service.store.latest_preflight(plan.run_id).status == "cancelled"


def test_terminal_failure_requires_reason():
    with pytest.raises(ValueError, match="reason"):
        PreflightAttempt(
            attempt_id=uuid4(),
            run_id=uuid4(),
            commit_sha="a" * 40,
            status="failed",
            events=(PreflightEvent(phase="queued"),),
        )


@pytest.mark.asyncio
async def test_unconfirmed_cleanup_blocks_new_work(tmp_path):
    service = configured(tmp_path, FixtureBackend(CleanupFailure("cleanup_unconfirmed")))
    plan = make_plan()
    await service.start(plan)
    await service.tasks[plan.run_id]
    with pytest.raises(PreflightBusy, match="Unconfirmed cleanup"):
        await service.start(make_plan())
