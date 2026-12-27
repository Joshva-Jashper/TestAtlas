import asyncio
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
import pytest
from pg_fixtures import store_for
from test_execution import FixtureExecution, configured, mixed_plan

from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
from testatlas.sandbox.docker_setup import CleanupFailure, SetupFailure
from testatlas.services.execution_jobs import ExecutionJobStore, ExecutionQueueWorker, QueueFull
from testatlas.services.preflight import PreflightBusy


def saved_jobs(tmp_path, backend=None):
    service = configured(tmp_path, backend)
    plan = mixed_plan()
    service.store.save(plan)
    jobs = ExecutionJobStore(service.store)
    return service, plan, jobs


def attempt_for(plan):
    return ExecutionAttempt(
        attempt_id=uuid4(),
        run_id=plan.run_id,
        commit_sha=plan.inventory.commit_sha,
        events=(ExecutionEvent(phase="queued"),),
    )


def test_queue_survives_reopen_and_concurrent_duplicate_submissions(tmp_path):
    service, plan, jobs = saved_jobs(tmp_path)
    with ThreadPoolExecutor(max_workers=4) as pool:
        submitted = list(pool.map(lambda _: jobs.enqueue(plan), range(8)))
    assert len({job.job_id for job in submitted}) == 1
    reopened = ExecutionJobStore(store_for(service.store.owner_id))
    assert reopened.get(plan.run_id, submitted[0].job_id) == submitted[0]
    assert reopened.next_plan() == (str(submitted[0].job_id), plan)
    assert reopened.get(uuid4(), submitted[0].job_id) is None
    assert service.store.latest_execution(plan.run_id) is None


def test_queue_capacity_recent_bound_and_retry_after_cancel(tmp_path):
    service, plan, jobs = saved_jobs(tmp_path)
    first = jobs.enqueue(plan)
    for _ in range(99):
        other = mixed_plan()
        service.store.save(other)
        jobs.enqueue(other)
    assert jobs.enqueue(plan).job_id == first.job_id
    overflow = mixed_plan()
    service.store.save(overflow)
    with pytest.raises(QueueFull):
        jobs.enqueue(overflow)
    assert jobs.request_cancel(plan.run_id, first.job_id).status == "cancelled"
    assert jobs.enqueue(overflow).status == "queued"
    jobs.request_cancel(overflow.run_id, jobs.list_recent(overflow.run_id)[0].job_id)
    for _ in range(22):
        job = jobs.enqueue(plan)
        jobs.request_cancel(plan.run_id, job.job_id)
    assert len(jobs.list_recent(plan.run_id)) == 20


def test_queue_validates_saved_identity_suite_and_required_credentials(tmp_path):
    service, plan, jobs = saved_jobs(tmp_path)
    for invalid in (
        mixed_plan(),
        plan.model_copy(update={"tests": ()}),
        plan.model_copy(update={"tests": plan.tests * 20}),
        plan.model_copy(
            update={
                "tests": tuple(
                    case.model_copy(update={"requires_bearer": True})
                    if case.kind == "api"
                    else case
                    for case in plan.tests
                )
            }
        ),
        plan.model_copy(update={"created_at": plan.created_at.replace(year=2020)}),
    ):
        with pytest.raises(ValueError):
            jobs.enqueue(invalid)
    job = jobs.enqueue(plan)
    with service.store._connect() as db:
        db.execute(
            "UPDATE run_plans SET payload=%s WHERE id=%s",
            (plan.model_copy(update={"tests": ()}).model_dump_json(), str(plan.run_id)),
        )
    with pytest.raises(ValueError, match="identity changed"):
        jobs.claim(job.job_id, plan, attempt_for(plan))
    assert jobs.get(plan.run_id, job.job_id).status == "queued"
    assert service.store.latest_execution(plan.run_id) is None


def test_claim_is_atomic_under_competing_workers_and_database_failure(tmp_path, monkeypatch):
    service, plan, jobs = saved_jobs(tmp_path)
    job = jobs.enqueue(plan)
    from pg_fixtures import rejecting_factory

    with monkeypatch.context() as fault:
        fault.setattr(
            service.store,
            "connection_factory",
            rejecting_factory(service.store, "INSERT INTO executions"),
        )
        with pytest.raises(psycopg.IntegrityError):
            jobs.claim(job.job_id, plan, attempt_for(plan))
    with service.store._connect() as db:
        assert db.execute("SELECT count(*) FROM worker_lease").fetchone()[0] == 0
    assert jobs.get(plan.run_id, job.job_id).status == "queued"

    def claim(_):
        try:
            jobs.claim(job.job_id, plan, attempt_for(plan))
            return True
        except (PreflightBusy, psycopg.IntegrityError):
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(claim, range(2))) == 1
    result = jobs.get(plan.run_id, job.job_id)
    assert result.status == "running" and result.attempt_id
    assert len(service.store.list_executions(plan.run_id)) == 1


@pytest.mark.asyncio
async def test_new_consumer_runs_persisted_jobs_in_order_and_links_evidence(tmp_path):
    service, first, jobs = saved_jobs(tmp_path)
    second = mixed_plan()
    service.store.save(second)
    one, two = jobs.enqueue(first), jobs.enqueue(second)
    consumer = ExecutionQueueWorker(configured(tmp_path))
    await consumer.tick()
    assert consumer.active == (first.run_id, str(one.job_id))
    await consumer.service.tasks[first.run_id]
    await consumer.tick()
    assert consumer.active == (second.run_id, str(two.job_id))
    await consumer.service.tasks[second.run_id]
    await consumer.tick()
    assert consumer.active is None
    for plan, job in ((first, one), (second, two)):
        result = jobs.get(plan.run_id, job.job_id)
        assert result.status == "succeeded" and result.cleanup_confirmed
        execution = service.store.get_execution(plan.run_id, result.attempt_id)
        assert len(execution.outcomes) == 2 and execution.artifacts
    assert jobs.enqueue(first).job_id != one.job_id
    await consumer.service.close()


@pytest.mark.asyncio
async def test_pending_cancel_and_cross_process_running_cancel(tmp_path):
    backend = FixtureExecution(wait=True)
    service, plan, jobs = saved_jobs(tmp_path, backend)
    consumer = ExecutionQueueWorker(service)
    job = jobs.enqueue(plan)
    assert jobs.request_cancel(uuid4(), job.job_id) is None
    assert jobs.request_cancel(plan.run_id, job.job_id).status == "cancelled"
    with pytest.raises(PreflightBusy):
        jobs.claim(job.job_id, plan, attempt_for(plan))
    await consumer.tick()
    assert not service.tasks
    job = jobs.enqueue(plan)
    await consumer.tick()
    await backend.started.wait()
    external = ExecutionJobStore(store_for(service.store.owner_id))
    requested = external.request_cancel(plan.run_id, job.job_id)
    assert requested.status == "running" and requested.cancel_requested
    await consumer.tick()
    result = jobs.get(plan.run_id, job.job_id)
    assert result.status == "cancelled" and result.cleanup_confirmed and backend.cleaned
    assert consumer.active is None
    await service.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error,clean",
    [
        (SetupFailure("install_failed"), True),
        (CleanupFailure("cleanup_unconfirmed"), False),
    ],
)
async def test_terminal_failure_is_atomic_and_uncertain_cleanup_stops_next_job(
    tmp_path, error, clean
):
    service, first, jobs = saved_jobs(tmp_path, FixtureExecution(error=error))
    second = mixed_plan()
    service.store.save(second)
    one, two = jobs.enqueue(first), jobs.enqueue(second)
    consumer = ExecutionQueueWorker(service)
    await consumer.tick()
    await service.tasks[first.run_id]
    result = jobs.get(first.run_id, one.job_id)
    assert result.status == "failed" and result.cleanup_confirmed is clean
    await consumer.tick()
    dispatched = jobs.get(second.run_id, two.job_id)
    if clean:
        assert dispatched.attempt_id is not None
        await service.tasks[second.run_id]
        assert jobs.get(second.run_id, two.job_id).status == "failed"
        assert jobs.get(second.run_id, two.job_id).cleanup_confirmed
    else:
        assert dispatched.status == "queued" and dispatched.attempt_id is None
    await service.close()


@pytest.mark.asyncio
async def test_restart_never_replays_interrupted_execution_or_steals_cleanup_lock(tmp_path):
    service, first, jobs = saved_jobs(tmp_path)
    second = mixed_plan()
    service.store.save(second)
    one, two = jobs.enqueue(first), jobs.enqueue(second)
    attempt = attempt_for(first)
    jobs.claim(one.job_id, first, attempt)
    restarted = configured(tmp_path)
    consumer = ExecutionQueueWorker(restarted)
    await consumer.tick()
    assert not restarted.tasks
    assert jobs.get(first.run_id, one.job_id).attempt_id == attempt.attempt_id
    assert jobs.get(second.run_id, two.job_id).status == "queued"
    assert service.store.latest_execution(second.run_id) is None
    await restarted.close()


@pytest.mark.asyncio
async def test_graceful_stop_cancels_active_job_but_preserves_pending_work(tmp_path):
    backend = FixtureExecution(wait=True)
    service, first, jobs = saved_jobs(tmp_path, backend)
    second = mixed_plan()
    service.store.save(second)
    one, two = jobs.enqueue(first), jobs.enqueue(second)
    stop = asyncio.Event()
    task = asyncio.create_task(ExecutionQueueWorker(service).run(stop, poll_seconds=0.01))
    await asyncio.wait_for(backend.started.wait(), 2)
    stop.set()
    await asyncio.wait_for(task, 2)
    assert backend.cleaned
    assert jobs.get(first.run_id, one.job_id).status == "cancelled"
    assert jobs.get(second.run_id, two.job_id).status == "queued"


@pytest.mark.asyncio
async def test_immediate_execution_and_preflight_leases_exclude_queue(tmp_path):
    service, plan, jobs = saved_jobs(tmp_path)
    queued = jobs.enqueue(plan)
    other = mixed_plan()
    service.store.save(other)
    owner = uuid4()
    service.store.claim_worker(owner)
    consumer = ExecutionQueueWorker(service)
    await consumer.tick()
    assert not service.tasks
    assert jobs.get(plan.run_id, queued.job_id).status == "queued"
    with pytest.raises(PreflightBusy):
        await service.start(other)
    service.store.release_worker(owner)
    await consumer.tick()
    await service.tasks[plan.run_id]
    result = jobs.get(plan.run_id, queued.job_id)
    assert jobs.request_cancel(plan.run_id, queued.job_id) == result
    await service.close()


@pytest.mark.asyncio
async def test_disabled_worker_records_blocker_in_job_without_test_outcomes(tmp_path):
    from testatlas.services.execution import ExecutionService

    service, plan, jobs = saved_jobs(tmp_path)
    job = jobs.enqueue(plan)
    disabled = ExecutionService(service.store)
    consumer = ExecutionQueueWorker(disabled)
    await consumer.tick()
    await disabled.tasks[plan.run_id]
    result = jobs.get(plan.run_id, job.job_id)
    assert result.status == "blocked" and result.reason_code == "execution_not_configured"
    assert not service.store.latest_execution(plan.run_id).outcomes
    await disabled.close()


def test_plan_and_execution_identity_corruption_fail_closed(tmp_path):
    service, plan, jobs = saved_jobs(tmp_path)
    job = jobs.enqueue(plan)
    jobs.claim(job.job_id, plan, attempt_for(plan))
    with service.store._connect() as db:
        db.execute("UPDATE execution_jobs SET status='succeeded' WHERE id=%s", (str(job.job_id),))
    with pytest.raises(ValueError, match="identity mismatch"):
        jobs.get(plan.run_id, job.job_id)


def test_committed_claim_survives_hard_process_exit(tmp_path):
    import subprocess
    import sys

    service, plan, jobs = saved_jobs(tmp_path)
    job = jobs.enqueue(plan)
    script = """
import os,sys
from uuid import uuid4
from testatlas.domain.execution import ExecutionAttempt,ExecutionEvent
from testatlas.services.run_store import RunPlanStore
from testatlas.services.execution_jobs import ExecutionJobStore
from testatlas.services.queue_health import QueueHealthStore
import psycopg
from uuid import UUID
store=RunPlanStore(psycopg.connect,UUID(sys.argv[1]))
plan=store.get(sys.argv[2])
attempt=ExecutionAttempt(
    attempt_id=uuid4(),run_id=plan.run_id,commit_sha=plan.inventory.commit_sha,
    events=(ExecutionEvent(phase="queued"),))
ExecutionJobStore(store).claim(sys.argv[3],plan,attempt)
QueueHealthStore(store).record(uuid4(),attempt.attempt_id)
os._exit(23)
"""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            str(service.store.owner_id),
            str(plan.run_id),
            str(job.job_id),
        ],
        capture_output=True,
        timeout=10,
    )
    assert result.returncode == 23, result.stderr.decode()
    reopened = ExecutionJobStore(store_for(service.store.owner_id))
    recovered = reopened.get(plan.run_id, job.job_id)
    assert recovered.status == "running" and recovered.attempt_id
    from datetime import timedelta

    from testatlas.services.queue_health import QueueHealthStore

    before = QueueHealthStore(service.store).snapshot()
    assert before.owner_contact == "recent"
    after = QueueHealthStore(
        service.store, clock=lambda: before.observed_at + timedelta(seconds=16)
    ).snapshot()
    assert after.owner_contact == "stale" and after.dispatch_state == "owner_unobserved"
    with service.store._connect() as db:
        assert db.execute("SELECT owner FROM worker_lease").fetchone()[0] == str(
            recovered.attempt_id
        )


@pytest.mark.asyncio
async def test_queue_rejects_attempt_and_credential_overrides(tmp_path):
    from testatlas.domain.test_credentials import TestCredentials

    service, plan, jobs = saved_jobs(tmp_path)
    job = jobs.enqueue(plan)
    with pytest.raises(ValueError, match="cannot carry credentials"):
        await service.start(
            plan,
            TestCredentials(allow_test_credentials=True, values={"test_secret": "fixture-value"}),
            job_id=job.job_id,
        )
    with pytest.raises(ValueError, match="does not match"):
        jobs.claim(job.job_id, plan, attempt_for(mixed_plan()))
    assert jobs.get(plan.run_id, job.job_id).status == "queued"
    await service.close()
