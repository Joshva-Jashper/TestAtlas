from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from threading import Barrier

import pytest
from test_execution import configured, mixed_plan
from test_execution_comparisons import attempt

from testatlas.domain.execution import ExecutionEvent, StoredArtifact
from testatlas.services.evidence_retention import EvidenceRetention
from testatlas.services.evidence_storage import (
    DEFAULT_EVIDENCE_LIMIT_BYTES,
    MAX_EVIDENCE_LIMIT_BYTES,
    MIN_EVIDENCE_LIMIT_BYTES,
    EvidenceStorage,
    EvidenceStorageFull,
    StoragePolicyChanged,
)
from testatlas.services.execution_jobs import ExecutionJobStore, ExecutionQueueWorker
from testatlas.services.failure_explanations import build_failure_report
from testatlas.services.run_store import RunPlanStore

MIB = 1024**2


def stored_fixture(tmp_path):
    store = RunPlanStore(tmp_path / "runs.sqlite3")
    store.initialize_executions()
    plan = mixed_plan()
    store.save(plan)
    return store, plan


def save_bytes(store, plan, size, *, identity=None):
    content = b"x" * size
    metadata = StoredArtifact(
        artifact_id="a" * 32,
        relative_path="observation.json",
        media_type="application/json",
        size_bytes=size,
        sha256=sha256(content).hexdigest(),
    )
    value = attempt(plan, identity=identity, artifacts=(metadata,))
    store.save_execution(value, ((metadata, content),))
    return value


def test_quota_counts_actual_bytes_and_rolls_back_the_whole_bundle(tmp_path):
    store, plan = stored_fixture(tmp_path)
    quota = EvidenceStorage(store)
    assert quota.snapshot()["limit_bytes"] == DEFAULT_EVIDENCE_LIMIT_BYTES
    quota.update(MIB, 0)
    saved = save_bytes(store, plan, MIB - 1)
    before = quota.snapshot()
    metadata = saved.artifacts[0].model_copy(update={"size_bytes": 1})
    rejected = attempt(plan, artifacts=(metadata,))
    with pytest.raises(EvidenceStorageFull, match="evidence_storage_limit"):
        store.save_execution(rejected, ((metadata, b"oversize"),))
    assert store.get_execution(plan.run_id, rejected.attempt_id) is None
    assert quota.snapshot() == before
    assert store.read_artifact(saved.attempt_id, metadata.artifact_id) == b"x" * (MIB - 1)
    # An exact-capacity commit succeeds; later status writes need no payload reservation.
    exact = save_bytes(store, plan, 1)
    assert quota.snapshot()["available_bytes"] == 0 and not quota.snapshot()["over_limit"]
    store.save_execution(exact)
    with pytest.raises(EvidenceStorageFull):
        save_bytes(store, plan, 1)


def test_independent_writers_cannot_both_spend_the_same_remaining_capacity(tmp_path):
    store, plan = stored_fixture(tmp_path)
    EvidenceStorage(store).update(MIB, 0)
    barrier = Barrier(2)

    def commit():
        separate = RunPlanStore(store.path)
        separate.initialize_executions()
        barrier.wait(timeout=5)
        try:
            save_bytes(separate, plan, 600 * 1024)
            return "saved"
        except EvidenceStorageFull:
            return "blocked"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: commit(), range(2)))
    assert sorted(results) == ["blocked", "saved"]
    assert EvidenceStorage(store).snapshot()["used_bytes"] == 600 * 1024


def test_policy_changes_are_shared_versioned_and_do_not_delete_existing_bytes(tmp_path):
    store, plan = stored_fixture(tmp_path)
    save_bytes(store, plan, MIB + 1)
    quota = EvidenceStorage(store)
    value = quota.update(MIB, 0)
    assert value["over_limit"] and value["available_bytes"] == 0
    second = RunPlanStore(store.path)
    second.initialize_executions()
    assert EvidenceStorage(second).snapshot() == value
    with pytest.raises(StoragePolicyChanged):
        EvidenceStorage(second).update(2 * MIB, 0)
    assert quota.snapshot() == value
    with pytest.raises(EvidenceStorageFull):
        save_bytes(second, plan, 1)
    quota.update(2 * MIB, 1)
    save_bytes(second, plan, 1)
    assert quota.snapshot()["used_bytes"] == MIB + 2


def test_purge_returns_capacity_without_changing_the_policy(tmp_path):
    store, plan = stored_fixture(tmp_path)
    quota = EvidenceStorage(store)
    quota.update(MIB, 0)
    value = save_bytes(store, plan, MIB)
    old = datetime.now(UTC) - timedelta(days=40)
    # Re-save a correctly aged terminal attempt; retention validates the bytes before purge.
    value = value.model_copy(
        update={"events": (ExecutionEvent(phase="collecting", occurred_at=old),)}
    )
    store.save_execution(value)
    with store._connect() as db:
        db.execute("UPDATE evidence_retention_clocks SET saved_at=?", (old.isoformat(),))
    retention = EvidenceRetention(store)
    retention.apply(value.attempt_id, retention.preview(value.attempt_id)["proof_digest"])
    assert quota.snapshot() == {
        "limit_bytes": MIB,
        "revision": 1,
        "used_bytes": 0,
        "available_bytes": MIB,
        "artifact_count": 0,
        "over_limit": False,
    }
    save_bytes(store, plan, MIB)


@pytest.mark.parametrize(
    "limit,revision",
    [
        (True, 0),
        (MIN_EVIDENCE_LIMIT_BYTES - 1, 0),
        (MAX_EVIDENCE_LIMIT_BYTES + 1, 0),
        (MIB, True),
        (MIB, -1),
        ("1000000", 0),
    ],
)
def test_invalid_policy_does_not_mutate_storage(tmp_path, limit, revision):
    store, _ = stored_fixture(tmp_path)
    quota = EvidenceStorage(store)
    before = quota.snapshot()
    with pytest.raises(ValueError):
        quota.update(limit, revision)
    assert quota.snapshot() == before


@pytest.mark.asyncio
@pytest.mark.parametrize("queued", [False, True])
async def test_quota_block_records_no_partial_verdict_releases_worker_and_can_retry(
    tmp_path, queued
):
    service = configured(tmp_path)
    store, plan = service.store, mixed_plan()
    store.save(plan)
    quota = EvidenceStorage(store)
    quota.update(MIB, 0)
    save_bytes(store, plan, MIB)
    jobs = ExecutionJobStore(store)
    consumer = ExecutionQueueWorker(service)
    if queued:
        job = jobs.enqueue(plan)
        await consumer.tick()
    else:
        await service.start(plan)
    await service.tasks[plan.run_id]
    result = store.latest_execution(plan.run_id)
    assert result.status == "blocked" and result.reason_code == "evidence_storage_limit"
    assert result.cleanup_confirmed and not result.outcomes and not result.artifacts
    assert service.backend.cleaned and not store.has_unconfirmed_cleanup()
    assert quota.snapshot()["used_bytes"] == MIB
    report = build_failure_report(plan, result)
    assert report.run_hypotheses[0].hypothesis_id == "evidence_storage"
    assert all(case.status == "not_run" for case in report.cases)
    if queued:
        assert jobs.get(plan.run_id, job.job_id).status == "blocked"
    # Raising the quota permits a fresh attempt rather than resurrecting discarded bytes.
    quota.update(2 * MIB, 1)
    await service.start(plan)
    await service.tasks[plan.run_id]
    assert store.latest_execution(plan.run_id).status == "succeeded"
    assert store.get_execution(plan.run_id, result.attempt_id) == result
    await service.close()
