import asyncio
import io
import json
import tarfile
from dataclasses import replace
from uuid import uuid4

import pytest
from test_preflight_backend import archive_for, request_for
from test_preflight_backend import profiles as profiles
from test_preflight_service import FixtureSource, make_plan

from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.sandbox.docker_execution import DockerExecutionBackend, RunnerPolicy
from testatlas.sandbox.docker_setup import CleanupFailure, DockerSetupBackend, SetupFailure
from testatlas.sandbox.evidence import EvidenceRejected, revalidate_bundle, validate_evidence
from testatlas.sandbox.source import SourceRejected, normalize_archive
from testatlas.services.execution import ExecutionService
from testatlas.services.preflight import PreflightBusy, WorkerPolicy
from testatlas.services.run_store import RunPlanStore
from testatlas.services.smoke_suite import build_run_plan


def mixed_plan():
    base = make_plan()
    inventory = discover_repository_modules(
        GitHubRepositoryRef("example", "shop"), "a" * 40, ("app/page.tsx", "app/api/users/route.ts")
    )
    return build_run_plan(base.run_id, inventory, base.setup)


def evidence_tar(plan, *, failed=False, extra=None, reports=None, attempt_id=None):
    entries = {
        "results.json": json.dumps(
            {
                "run_id": str(plan.run_id),
                "attempt_id": str(attempt_id or plan.run_id),
                "commit_sha": plan.inventory.commit_sha,
                "tests": reports
                if reports is not None
                else [
                    {"test_id": test.test_id, "status": "failed" if failed and i == 0 else "passed"}
                    for i, test in enumerate(plan.tests)
                ],
            }
        ).encode(),
        "junit.xml": b"<testsuites/>",
    }
    for i, test in enumerate(plan.tests):
        entries[f"{test.test_id}/observation.json"] = json.dumps(
            {
                "actual_http_status": 500 if failed and i == 0 else 200,
                "error_code": "assertion_failed" if failed and i == 0 else None,
                "duration_ms": 12,
                "body_visible": test.kind == "ui" and not (failed and i == 0),
            }
        ).encode()
    if extra:
        entries.update(extra)
    return pack(entries)


def pack(entries):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        for name, value in entries.items():
            if isinstance(value, tarfile.TarInfo):
                archive.addfile(value)
            else:
                entry = tarfile.TarInfo(name)
                entry.size = len(value)
                archive.addfile(entry, io.BytesIO(value))
    return output.getvalue()


def bundle_for(plan, failed=False, attempt_id=None):
    return validate_evidence(
        evidence_tar(plan, failed=failed, attempt_id=attempt_id),
        plan,
        int(failed),
        20 * 1024**2,
        attempt_id,
    )


def test_evidence_binds_results_to_exact_test_ids_and_http_observations():
    plan = mixed_plan()
    bundle = bundle_for(plan, True)
    assert bundle.outcomes[0].status == "failed"
    assert bundle.outcomes[0].actual_http_status == 500
    assert bundle.outcomes[1].status == "passed"
    assert revalidate_bundle(bundle, plan, 20 * 1024**2) == bundle
    bad = replace(bundle, outcomes=(bundle.outcomes[1],))
    with pytest.raises(EvidenceRejected):
        revalidate_bundle(bad, plan, 20 * 1024**2)
    metadata, body = bundle.artifacts[0]
    with pytest.raises(EvidenceRejected, match="integrity"):
        revalidate_bundle(replace(bundle, artifacts=((metadata, body + b"x"),)), plan, 20 * 1024**2)


@pytest.mark.parametrize(
    "path", ["../secret", "/outside", "not-expected.json", "a" * 24 + "/page.png"]
)
def test_artifact_paths_are_not_extracted_or_accepted(path):
    plan = mixed_plan()
    with pytest.raises(EvidenceRejected, match="path"):
        validate_evidence(evidence_tar(plan, extra={path: b"x"}), plan, 0, 20 * 1024**2)


def test_symlinks_bad_media_limits_and_bad_archives_are_rejected():
    plan = mixed_plan()
    link = tarfile.TarInfo("results.json")
    link.type, link.linkname = tarfile.SYMTYPE, "/private/token"
    with pytest.raises(EvidenceRejected, match="path"):
        validate_evidence(pack({"results.json": link}), plan, 0, 20 * 1024**2)
    for suffix in ("page.png", "trace.zip"):
        with pytest.raises(EvidenceRejected, match="media"):
            validate_evidence(
                evidence_tar(plan, extra={f"{plan.tests[0].test_id}/{suffix}": b"wrong"}),
                plan,
                0,
                20 * 1024**2,
            )
    with pytest.raises(EvidenceRejected, match="size_limit"):
        validate_evidence(evidence_tar(plan), plan, 0, 1)
    with pytest.raises(EvidenceRejected, match="invalid"):
        validate_evidence(b"bad archive", plan, 0, 20 * 1024**2)


@pytest.mark.parametrize(
    "reports",
    [
        [],
        [{"test_id": "a" * 24, "status": "passed"}],
        [{"test_id": "a" * 24, "status": "passed"}] * 2,
    ],
)
def test_missing_extra_duplicate_result_ids_are_rejected(reports):
    plan = mixed_plan()
    with pytest.raises(EvidenceRejected, match="identity"):
        validate_evidence(evidence_tar(plan, reports=reports), plan, 0, 20 * 1024**2)


def test_exit_code_and_fabricated_pass_are_rejected():
    plan = mixed_plan()
    with pytest.raises(EvidenceRejected, match="exit"):
        validate_evidence(evidence_tar(plan), plan, 1, 20 * 1024**2)
    with pytest.raises(EvidenceRejected, match="observation"):
        validate_evidence(
            evidence_tar(
                plan,
                extra={
                    f"{plan.tests[0].test_id}/observation.json": (
                        b'{"actual_http_status":500,"duration_ms":1}'
                    )
                },
            ),
            plan,
            0,
            20 * 1024**2,
        )
    with pytest.raises(ValueError):
        ExecutionAttempt(
            attempt_id=uuid4(),
            run_id=uuid4(),
            commit_sha="a" * 40,
            status="succeeded",
            cleanup_confirmed=True,
            events=(ExecutionEvent(phase="queued"),),
        )


class FixtureExecution:
    def __init__(self, *, failed=False, error=None, wait=False):
        self.failed, self.error, self.wait = failed, error, wait
        self.started = asyncio.Event()
        self.cleaned = False

    async def execute(self, request, source, plan, phase):
        try:
            await phase("testing")
            self.started.set()
            if self.wait:
                await asyncio.Event().wait()
            if self.error:
                raise self.error
            await phase("collecting")
            return bundle_for(plan, self.failed, request.run_id)
        finally:
            self.cleaned = True


def configured(tmp_path, backend=None):
    request = request_for()
    store = RunPlanStore(tmp_path / "runs.sqlite3")
    return ExecutionService(
        store,
        backend=backend or FixtureExecution(),
        policy=WorkerPolicy(security=request.security, limits=request.limits),
        source=FixtureSource(),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("failed", [False, True])
async def test_execution_persists_verified_results_and_evidence_atomically(tmp_path, failed):
    service = configured(tmp_path, FixtureExecution(failed=failed))
    plan = mixed_plan()
    service.store.save(plan)
    await service.start(plan)
    await service.tasks[plan.run_id]
    result = service.store.latest_execution(plan.run_id)
    assert result.status == ("failed" if failed else "succeeded")
    assert result.cleanup_confirmed and len(result.outcomes) == 2 and result.artifacts
    artifact = result.artifacts[0]
    assert (
        len(service.store.read_artifact(result.attempt_id, artifact.artifact_id))
        == artifact.size_bytes
    )
    assert service.store.path.stat().st_mode & 0o777 == 0o600
    reopened = RunPlanStore(service.store.path)
    assert reopened.get_execution(plan.run_id, result.attempt_id) == result
    assert reopened.get_execution(uuid4(), result.attempt_id) is None
    assert service.store.get(plan.run_id).tests[0].status == "not_run"
    await service.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "status", "reason", "clean"),
    [
        (SetupFailure("install_failed"), "failed", "install_failed", True),
        (CleanupFailure("cleanup_unconfirmed"), "failed", "cleanup_unconfirmed", False),
        (EvidenceRejected("unsafe"), "failed", "runner_output_rejected", True),
        (TimeoutError(), "timed_out", "execution_deadline", True),
        (RuntimeError("private secret"), "failed", "worker_error", False),
        (SourceRejected("source_unavailable"), "blocked", "source_unavailable", True),
    ],
)
async def test_execution_failures_never_create_test_passes(tmp_path, error, status, reason, clean):
    service = configured(tmp_path, FixtureExecution(error=error))
    plan = mixed_plan()
    await service.start(plan)
    await service.tasks[plan.run_id]
    result = service.store.latest_execution(plan.run_id)
    assert (result.status, result.reason_code, result.cleanup_confirmed) == (status, reason, clean)
    assert not result.outcomes and not result.artifacts
    assert "private secret" not in result.model_dump_json()
    if not clean:
        with pytest.raises(PreflightBusy):
            await configured(tmp_path).start(mixed_plan())


@pytest.mark.asyncio
async def test_missing_backend_empty_suite_and_unready_setup_are_blocked(tmp_path):
    plan = mixed_plan()
    service = ExecutionService(RunPlanStore(tmp_path / "none.sqlite3"))
    await service.start(plan)
    await service.tasks[plan.run_id]
    assert service.store.latest_execution(plan.run_id).reason_code == "execution_not_configured"
    for test_plan, reason in [
        (plan.model_copy(update={"tests": ()}), "suite_size_unsupported"),
        (
            plan.model_copy(
                update={"setup": plan.setup.model_copy(update={"status": "needs_review"})}
            ),
            "setup_plan_not_ready",
        ),
    ]:
        service = configured(tmp_path)
        await service.start(test_plan)
        await service.tasks[test_plan.run_id]
        assert service.store.latest_execution(test_plan.run_id).reason_code == reason


@pytest.mark.asyncio
async def test_cancel_and_worker_exclusion(tmp_path):
    backend = FixtureExecution(wait=True)
    service = configured(tmp_path, backend)
    plan = mixed_plan()
    await service.start(plan)
    await backend.started.wait()
    with pytest.raises(PreflightBusy):
        await service.start(plan)
    with pytest.raises(PreflightBusy):
        await configured(tmp_path).start(plan)
    with pytest.raises(PreflightBusy):
        await configured(tmp_path).start(mixed_plan())
    assert await service.cancel(plan.run_id)
    assert service.store.latest_execution(plan.run_id).status == "cancelled" and backend.cleaned
    assert not await service.cancel(plan.run_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("with_credentials", [False, True])
async def test_docker_execution_uses_separate_filesystem_pid_and_only_app_network(
    profiles, with_credentials
):
    from test_preflight_backend import FakeDocker

    plan = mixed_plan()
    from test_test_credentials import PASSWORD, restricted_archive

    from testatlas.domain.test_credentials import TestCredentials

    credentials = (
        TestCredentials(
            allow_test_credentials=True,
            api_bearer={next(case.test_id for case in plan.tests if case.kind == "api"): PASSWORD},
        )
        if with_credentials
        else None
    )

    class CLI(FakeDocker):
        async def call(self, *args, **kw):
            from testatlas.sandbox.process import CommandResult

            if args[0] == "exec" and "tar" in args and "-c" in args:
                self.calls.append((args, kw))
                data = (
                    restricted_archive(plan, attempt_id=request.run_id)
                    if with_credentials
                    else evidence_tar(plan, attempt_id=request.run_id)
                )
                return CommandResult(0, data)
            return await super().call(*args, **kw)

    cli = CLI()
    request = request_for(profiles)
    runner = RunnerPolicy(
        image_ref=request.security.image_ref,
        seccomp_digest=request.security.seccomp_profile_digest,
        apparmor_digest=request.security.mandatory_lsm_profile_digest,
    )
    backend = DockerExecutionBackend(
        DockerSetupBackend(profiles, cli),
        runner,
        profiles.seccomp_path,
        profiles.apparmor_path,
        profiles.apparmor_name,
    )

    async def phase(name):
        pass

    result = await backend.execute(
        request,
        normalize_archive(archive_for(request), request),
        plan,
        phase,
        credentials=credentials,
    )
    assert all(test.status == "passed" for test in result.outcomes)
    runner_create = next(
        args for args, _ in cli.calls if args[0] == "create" and "--network" in args
    )
    assert f"container:testatlas-setup-{request.run_id.hex}" in runner_create
    assert "--ipc=private" in runner_create and "--read-only" in runner_create
    assert not any(
        arg in runner_create for arg in ["--pid=host", "--ipc=host", "--privileged", "--volume"]
    )
    if with_credentials:
        assert PASSWORD not in repr([args for args, _ in cli.calls])
        private_writes = [
            (args, kw) for args, kw in cli.calls if PASSWORD.encode() in kw.get("input_bytes", b"")
        ]
        assert len(private_writes) == 1
        args, kw = private_writes[0]
        assert "-i" in args and f"testatlas-tests-{request.run_id.hex}" in args
        assert "0o600" in args[-1] and "O_EXCL" in args[-1]
        assert json.loads(kw["input_bytes"])["api_bearer"]
    removed = [args[-1] for args, _ in cli.calls if args[0] == "rm"]
    assert removed == [
        f"testatlas-tests-{request.run_id.hex}",
        f"testatlas-setup-{request.run_id.hex}",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["cleanup", "cancel", "deadline", "image"])
async def test_runner_failure_or_cancellation_always_tears_down_application(profiles, failure):
    from test_preflight_backend import FakeDocker

    from testatlas.sandbox.process import CommandResult

    plan = mixed_plan()
    started = asyncio.Event()

    class CLI(FakeDocker):
        async def call(self, *args, **kw):
            if args[0] == "image" and failure == "image":
                self.image["Config"] = {"Volumes": {"/private": {}}}
            if "pytest" in args:
                started.set()
                if failure == "cancel":
                    await asyncio.Event().wait()
                if failure == "deadline":
                    raise TimeoutError
            if args[0] == "exec" and "tar" in args and "-c" in args:
                self.calls.append((args, kw))
                return CommandResult(0, evidence_tar(plan, attempt_id=request.run_id))
            if args[0] == "rm" and "testatlas-tests-" in args[-1] and failure == "cleanup":
                self.calls.append((args, kw))
                return CommandResult(1, b"")
            return await super().call(*args, **kw)

    cli = CLI()
    request = request_for(profiles)
    runner = RunnerPolicy(
        image_ref=request.security.image_ref,
        seccomp_digest=request.security.seccomp_profile_digest,
        apparmor_digest=request.security.mandatory_lsm_profile_digest,
    )
    backend = DockerExecutionBackend(
        DockerSetupBackend(profiles, cli),
        runner,
        profiles.seccomp_path,
        profiles.apparmor_path,
        profiles.apparmor_name,
    )

    async def phase(name):
        pass

    task = asyncio.create_task(
        backend.execute(request, normalize_archive(archive_for(request), request), plan, phase)
    )
    if failure == "cancel":
        await started.wait()
        task.cancel()
    expected_error = {
        "cleanup": CleanupFailure,
        "cancel": asyncio.CancelledError,
        "deadline": TimeoutError,
        "image": SetupFailure,
    }[failure]
    with pytest.raises(expected_error):
        await task
    removed = [args[-1] for args, _ in cli.calls if args[0] == "rm"]
    if failure == "image":
        assert not removed and not any(args[0] == "create" for args, _ in cli.calls)
    else:
        assert removed == [
            f"testatlas-tests-{request.run_id.hex}",
            f"testatlas-setup-{request.run_id.hex}",
        ]


def test_ui_pass_needs_visible_body_and_valid_observation_types():
    plan = mixed_plan()
    case = next(test for test in plan.tests if test.kind == "ui")
    for observation in [
        {"actual_http_status": 200, "body_visible": False, "duration_ms": 1},
        {"actual_http_status": "200", "body_visible": True, "duration_ms": 1},
    ]:
        with pytest.raises(EvidenceRejected):
            validate_evidence(
                evidence_tar(
                    plan,
                    extra={f"{case.test_id}/observation.json": json.dumps(observation).encode()},
                ),
                plan,
                0,
                20 * 1024**2,
            )


@pytest.mark.asyncio
async def test_cancellation_waits_for_inflight_database_write():
    import threading

    from testatlas.services.worker_tasks import durable_write

    entered, released, committed = threading.Event(), threading.Event(), threading.Event()

    def write():
        entered.set()
        released.wait(timeout=2)
        committed.set()

    task = asyncio.create_task(durable_write(write))
    assert await asyncio.to_thread(entered.wait, 1)
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    released.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert committed.is_set()


def test_report_from_another_attempt_or_commit_cannot_be_replayed():
    plan = mixed_plan()
    attempt_id = uuid4()
    bundle = bundle_for(plan, attempt_id=attempt_id)
    with pytest.raises(EvidenceRejected, match="identity"):
        revalidate_bundle(bundle, plan, 20 * 1024**2, uuid4())
    different_commit = plan.model_copy(
        update={"inventory": plan.inventory.model_copy(update={"commit_sha": "b" * 40})}
    )
    with pytest.raises(EvidenceRejected, match="identity"):
        revalidate_bundle(bundle, different_commit, 20 * 1024**2, attempt_id)


@pytest.mark.asyncio
async def test_late_cancel_during_lease_release_does_not_abort_shutdown(tmp_path):
    import threading

    service = ExecutionService(RunPlanStore(tmp_path / "late.sqlite3"))
    original = service.store.release_worker
    entered, release = threading.Event(), threading.Event()

    def delayed_release(attempt_id):
        entered.set()
        release.wait(timeout=2)
        original(attempt_id)

    service.store.release_worker = delayed_release
    plan = mixed_plan()
    await service.start(plan)
    assert await asyncio.to_thread(entered.wait, 1)
    cancellation = asyncio.create_task(service.cancel(plan.run_id))
    await asyncio.sleep(0)
    assert not cancellation.done()
    release.set()
    assert await cancellation
    assert service.store.latest_execution(plan.run_id).status != "running"
    service.store.claim_worker(uuid4())  # The durable lease is released before cancel returns.
    await service.close()
