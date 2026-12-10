import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from test_execution import FixtureExecution
from test_execution_jobs import attempt_for, saved_jobs

from testatlas.sandbox.docker_setup import CleanupFailure
from testatlas.services.execution_jobs import ExecutionQueueWorker
from testatlas.services.queue_health import QueueHealthStore


@pytest.fixture
def monitored(tmp_path):
    service, plan, jobs = saved_jobs(tmp_path)
    health = QueueHealthStore(service.store, clock=lambda: datetime(2026, 12, 10, tzinfo=UTC))
    return service, plan, jobs, health


def test_contact_snapshot_is_persistent_read_only_and_distinct_from_results(monitored):
    service, plan, jobs, health = monitored
    job = jobs.enqueue(plan)
    absent = health.snapshot()
    assert absent.dispatch_state == "no_consumer" and absent.queued_jobs == 1
    assert absent.running_jobs == 0 and absent.owner_contact == "not_applicable"
    worker_id = uuid4()
    health.record(worker_id)
    assert health.snapshot().dispatch_state == "available"
    assert QueueHealthStore(service.store, clock=health.clock).snapshot().consumers_reporting == 1
    assert jobs.get(plan.run_id, job.job_id).status == "queued"
    assert service.store.latest_execution(plan.run_id) is None
    health.record(worker_id, stopped=True)
    assert health.snapshot().dispatch_state == "no_consumer"


def test_idle_consumer_never_masks_stale_owner_or_releases_lease(monitored):
    service, plan, jobs, health = monitored
    job, attempt = jobs.enqueue(plan), attempt_for(plan)
    jobs.claim(job.job_id, plan, attempt)
    health.record(uuid4(), attempt.attempt_id)
    first = health.snapshot()
    assert first.dispatch_state == "occupied" and first.owner_contact == "recent"
    now = first.observed_at
    health.clock = lambda: now + timedelta(seconds=16)
    health.record(uuid4())
    stale = health.snapshot()
    assert stale.consumers_reporting == 1 and stale.owner_contact == "stale"
    assert stale.dispatch_state == "owner_unobserved" and stale.worker_slot == "reserved"
    assert jobs.get(plan.run_id, job.job_id).status == "running"
    with service.store._connect() as db:
        assert db.execute("SELECT owner FROM worker_lease").fetchone()[0] == str(attempt.attempt_id)
    assert stale.last_owner_heartbeat == first.last_owner_heartbeat


def test_stopped_owner_and_untracked_direct_lease_are_not_healthy(monitored):
    service, _, _, health = monitored
    owner = uuid4()
    service.store.claim_worker(owner)
    assert health.snapshot().owner_contact == "untracked"
    assert health.snapshot().dispatch_state == "owner_unobserved"
    health.record(uuid4(), owner, stopped=True)
    assert health.snapshot().owner_contact == "stopped"
    assert health.snapshot().worker_slot == "reserved"
    # A consumer cannot report contact for an unrelated attempt.
    health.record(uuid4(), uuid4())
    assert health.snapshot().owner_contact == "stopped"


def test_clock_skew_is_visible_and_never_counts_as_recent_contact(monitored):
    service, _, _, health = monitored
    owner = uuid4()
    service.store.claim_worker(owner)
    now = health.clock()
    worker = uuid4()
    health.record(worker, owner)
    health.clock = lambda: now - timedelta(seconds=1)
    future = health.snapshot()
    assert future.clock_warning and future.owner_contact == "clock_uncertain"
    assert future.consumers_reporting == 0 and future.dispatch_state == "owner_unobserved"
    health.clock = lambda: now + timedelta(seconds=15)
    assert health.snapshot().owner_contact == "recent"
    health.clock = lambda: now + timedelta(seconds=16)
    assert health.snapshot().owner_contact == "stale"


def test_registry_capacity_and_pruning_preserve_active_owner_contact(monitored):
    service, _, _, health = monitored
    owner, worker = uuid4(), uuid4()
    service.store.claim_worker(owner)
    health.record(worker, owner)
    for _ in range(31):
        health.record(uuid4())
    assert health.snapshot().consumers_reporting == 32
    with pytest.raises(ValueError, match="capacity"):
        health.record(uuid4())
    health.record(worker, owner)  # Existing consumers may still report at capacity.
    now = health.clock()
    health.clock = lambda: now + timedelta(minutes=6)
    health.record(uuid4())
    stale = health.snapshot()
    assert stale.owner_contact == "stale" and stale.consumers_reporting == 1
    with service.store._connect() as db:
        assert db.execute("SELECT count(*) FROM queue_worker_contacts").fetchone()[0] == 2
    assert stale.worker_slot == "reserved"


def test_cleanup_holds_and_inconsistent_running_state_override_fresh_contact(monitored):
    service, plan, jobs, health = monitored
    job, attempt = jobs.enqueue(plan), attempt_for(plan)
    jobs.claim(job.job_id, plan, attempt)
    health.record(uuid4(), attempt.attempt_id)
    service.store.save_execution(
        attempt.model_copy(
            update={
                "status": "failed",
                "reason_code": "cleanup_unconfirmed",
                "cleanup_confirmed": False,
            }
        )
    )
    snapshot = health.snapshot()
    assert snapshot.owner_contact == "recent" and snapshot.dispatch_state == "cleanup_hold"
    assert snapshot.running_jobs == 0
    # Read diagnostics do not "repair" a missing lease or lost execution state.
    service.store.release_worker(attempt.attempt_id)
    assert health.snapshot().dispatch_state == "cleanup_hold"
    service.store.save_execution(attempt)
    assert health.snapshot().dispatch_state == "cleanup_hold"
    assert health.snapshot().running_jobs == 1


@pytest.mark.asyncio
async def test_consumer_records_active_owner_and_graceful_shutdown(tmp_path):
    backend = FixtureExecution(wait=True)
    service, plan, jobs = saved_jobs(tmp_path, backend)
    job = jobs.enqueue(plan)
    consumer = ExecutionQueueWorker(service)
    stop = asyncio.Event()
    task = asyncio.create_task(consumer.run(stop, poll_seconds=0.01))
    try:
        await asyncio.wait_for(backend.started.wait(), 2)
        # Flush a poll to make contact assertions independent of backend startup scheduling.
        await consumer.heartbeat()
        snapshot = consumer.health.snapshot()
        assert snapshot.dispatch_state == "occupied" and snapshot.owner_contact == "recent"
    finally:
        stop.set()
        await asyncio.wait_for(task, 2)
    ended = consumer.health.snapshot()
    assert ended.dispatch_state == "no_consumer" and ended.worker_slot == "free"
    assert jobs.get(plan.run_id, job.job_id).status == "cancelled" and backend.cleaned


@pytest.mark.asyncio
async def test_contact_failure_stops_consumer_and_tears_down_active_execution(
    tmp_path, monkeypatch
):
    service, plan, jobs = saved_jobs(tmp_path, FixtureExecution(wait=True))
    job = jobs.enqueue(plan)
    consumer = ExecutionQueueWorker(service)
    record = consumer.health.record

    def fail_active(worker_id, attempt_id, stopped):
        if attempt_id and not stopped:
            raise RuntimeError("fixture storage error")
        record(worker_id, attempt_id, stopped)

    monkeypatch.setattr(consumer.health, "record", fail_active)
    with pytest.raises(RuntimeError, match="fixture storage error"):
        await consumer.run(asyncio.Event(), poll_seconds=0.01)
    result = jobs.get(plan.run_id, job.job_id)
    assert result.status == "cancelled" and result.cleanup_confirmed
    assert consumer.health.snapshot().consumers_reporting == 0


@pytest.mark.asyncio
async def test_failed_teardown_keeps_cleanup_hold_when_consumer_stops(tmp_path):
    service, plan, jobs = saved_jobs(
        tmp_path, FixtureExecution(error=CleanupFailure("cleanup_unconfirmed"))
    )
    job = jobs.enqueue(plan)
    consumer = ExecutionQueueWorker(service)
    await consumer.tick()
    await service.tasks[plan.run_id]
    stop = asyncio.Event()
    stop.set()
    await consumer.run(stop)
    snapshot = consumer.health.snapshot()
    assert snapshot.dispatch_state == "cleanup_hold" and snapshot.owner_contact == "stopped"
    assert not jobs.get(plan.run_id, job.job_id).cleanup_confirmed
