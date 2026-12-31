"""Real PostgreSQL tenant queue ownership and integrity-checked result/evidence access."""

import asyncio
from hashlib import sha256
from uuid import UUID, uuid4

import psycopg
import pytest
from pg_fixtures import dump_store
from test_tenant_source_review import A, B
from test_tenant_source_review import personal as personal

from testatlas.config import Settings
from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent, StoredArtifact
from testatlas.domain.execution import TestOutcome as Outcome
from testatlas.services.execution import ExecutionService
from testatlas.services.execution_jobs import ExecutionJobStore, ExecutionQueueWorker, QueueFull
from testatlas.services.queue_health import QueueHealthStore
from testatlas.services.run_store import RunPlanStore


def enabled(personal):
    client, root, own, foreign, calls = personal
    client.app.state.tenant_execution_enabled = True
    return client, root, own, foreign, calls


def submit(client, root):
    result = client.post(root + "/jobs", json={}, headers=A)
    assert result.status_code == 202, result.text
    return result.json()


def saved_result(own, root):
    parent = own.get(UUID(root.rsplit("/", 1)[1]))
    content = b'{"controlled_fixture":true}'
    metadata = StoredArtifact(
        artifact_id="b" * 32,
        relative_path="results.json",
        media_type="application/json",
        size_bytes=len(content),
        sha256=sha256(content).hexdigest(),
    )
    result = ExecutionAttempt(
        attempt_id=uuid4(),
        run_id=parent.run_id,
        commit_sha=parent.inventory.commit_sha,
        status="succeeded",
        cleanup_confirmed=True,
        events=(ExecutionEvent(phase="testing"),),
        outcomes=tuple(
            Outcome(test_id=t.test_id, status="passed", actual_http_status=200, duration_ms=1)
            for t in parent.tests
        ),
        artifacts=(metadata,),
    )
    own.initialize_executions()
    own.save_execution(result, ((metadata, content),))
    return result, metadata, content


def test_queue_is_default_off_and_reads_do_not_write(personal):
    client, root, own, _, _ = personal
    before = dump_store(own)
    assert client.post(root + "/jobs", json={}, headers=A).status_code == 503
    assert client.get(root + "/jobs", headers=A).json() == {"items": [], "next_before": None}
    status = client.get("/api/v2/execution-status", headers=A).json()
    assert status["enabled"] is False and status["queue"]["dispatch_state"] == "no_consumer"
    assert dump_store(own) == before


def test_queue_deduplicates_and_cancel_works_after_admission_is_disabled(personal):
    client, root, own, foreign, calls = enabled(personal)
    before = len(calls)
    job = submit(client, root)
    assert submit(client, root)["job_id"] == job["job_id"]
    assert job["status"] == "queued" and job["attempt_id"] is None
    assert own.latest_execution(UUID(job["run_id"])) is None
    assert not ExecutionJobStore(foreign, initialize=False).pending()
    assert client.get(root + "/jobs", headers=A).json()["items"] == [job]
    assert client.get(root + "/jobs/" + job["job_id"], headers=A).json() == job
    client.app.state.tenant_execution_enabled = False
    cancelled = client.post(root + "/jobs/" + job["job_id"] + "/cancel", json={}, headers=A)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert len(calls) == before


def test_foreign_owner_never_reads_or_cancels_jobs_results_or_evidence(personal):
    client, root, own, foreign, _ = enabled(personal)
    job = submit(client, root)
    result, artifact, _ = saved_result(own, root)
    result_path = root + "/executions/" + str(result.attempt_id)
    for path in (
        root + "/jobs",
        root + "/jobs/" + job["job_id"],
        result_path,
        result_path + "/artifacts/" + artifact.artifact_id,
    ):
        assert client.get(path, headers=B).status_code == 404
    for path in (root + "/jobs", root + "/jobs/" + job["job_id"] + "/cancel"):
        assert client.post(path, json={}, headers=B).status_code == 404
    assert client.get("/api/v2/execution-status", headers=B).json()["queue"]["queued_jobs"] == 0
    assert not foreign.list_recent()


@pytest.mark.parametrize(
    "headers", [{}, {"authorization": "Basic eDp5"}, {"authorization": "Bearer wrong"}]
)
def test_execution_requires_verified_bearer_identity(personal, headers):
    client, root, _, _, _ = enabled(personal)
    assert client.get("/api/v2/execution-status", headers=headers).status_code == 401
    assert client.get(root + "/jobs", headers=headers).status_code == 401
    assert client.post(root + "/jobs", json={}, headers=headers).status_code == 401


@pytest.mark.parametrize(
    "extra",
    [
        {"owner_id": str(uuid4())},
        {"api_key": "private-key"},
        {"github_token": "private-key"},
        {"test_credentials": {"secret": "private-key"}},
    ],
)
def test_queue_and_cancel_accept_no_credentials_or_owner_override(personal, extra):
    client, root, _, _, _ = enabled(personal)
    job = submit(client, root)
    for path in (root + "/jobs", root + "/jobs/" + job["job_id"] + "/cancel"):
        result = client.post(path, json=extra, headers=A)
        assert result.status_code == 422 and "private-key" not in result.text


@pytest.mark.parametrize(
    "headers", [{"origin": "https://other.invalid"}, {"sec-fetch-site": "cross-site"}]
)
def test_queue_mutations_reject_cross_origin_requests(personal, headers):
    client, root, _, _, _ = enabled(personal)
    job = submit(client, root)
    for path in (root + "/jobs", root + "/jobs/" + job["job_id"] + "/cancel"):
        assert client.post(path, json={}, headers={**A, **headers}).status_code == 403


@pytest.mark.parametrize("kind,status", [("private", 409), ("empty", 422), ("credentialed", 422)])
def test_unsupported_execution_cannot_enter_the_queue(personal, kind, status):
    client, root, own, _, _ = enabled(personal)
    parent = own.get(UUID(root.rsplit("/", 1)[1]))
    changed = parent.model_copy(
        update={"repository_access": "private"}
        if kind == "private"
        else {"tests": ()}
        if kind == "empty"
        else {
            "tests": tuple(
                t.model_copy(update={"requires_bearer": True}) if t.kind == "api" else t
                for t in parent.tests
            )
        }
    )
    with own._connect() as db:
        db.execute(
            "UPDATE run_plans SET payload=%s WHERE id=%s",
            (changed.model_dump_json(), str(parent.run_id)),
        )
    assert client.post(root + "/jobs", json={}, headers=A).status_code == status
    assert not ExecutionJobStore(own, initialize=False).pending()


def test_worker_bound_to_other_owner_cannot_claim_and_unconfigured_owner_worker_reports_blocked(
    personal,
):
    client, root, own, foreign, _ = enabled(personal)
    job = submit(client, root)

    async def work():
        service_b = ExecutionService(foreign)
        worker_b = ExecutionQueueWorker(service_b)
        await worker_b.tick()
        assert worker_b.active is None
        service_a = ExecutionService(own)
        worker_a = ExecutionQueueWorker(service_a)
        await worker_a.tick()
        if worker_a.active:
            await asyncio.gather(*service_a.tasks.values())
            await worker_a.tick()
        await service_a.close()
        await service_b.close()

    asyncio.run(work())
    observed = client.get(root + "/jobs/" + job["job_id"], headers=A).json()
    assert observed["status"] == "blocked"
    result = client.get(root + "/executions/" + observed["attempt_id"], headers=A)
    assert result.status_code == 200 and not result.json()["attempt"]["outcomes"]
    assert result.json()["attempt"]["reason_code"] == "execution_not_configured"


def test_completed_results_and_evidence_remain_owned_and_integrity_checked(personal):
    client, root, own, _, _ = enabled(personal)
    result, artifact, content = saved_result(own, root)
    path = root + "/executions/" + str(result.attempt_id)
    response = client.get(path, headers=A)
    assert response.status_code == 200 and response.json()["evidence_expired"] is False
    downloaded = client.get(path + "/artifacts/" + artifact.artifact_id, headers=A)
    assert downloaded.content == content and downloaded.headers["cache-control"] == "no-store"
    assert downloaded.headers["content-disposition"].startswith("attachment;")
    with own._connect() as db:
        db.execute("UPDATE evidence SET content=%s", (b"corrupt",))
    assert client.get(path + "/artifacts/" + artifact.artifact_id, headers=A).status_code == 502


@pytest.mark.parametrize("corruption", ["commit", "test", "status"])
def test_corrupt_execution_identity_fails_closed(personal, corruption):
    client, root, own, _, _ = enabled(personal)
    result, _, _ = saved_result(own, root)
    changed = (
        result.model_copy(update={"commit_sha": "f" * 40})
        if corruption == "commit"
        else result.model_copy(
            update={
                "outcomes": tuple(
                    item.model_copy(
                        update={"test_id": "0" * 24}
                        if corruption == "test"
                        else {"actual_http_status": 201, "expected_http_status": 201}
                    )
                    for item in result.outcomes
                )
            }
        )
    )
    with own._connect() as db:
        db.execute(
            "UPDATE executions SET payload=%s WHERE id=%s",
            (changed.model_dump_json(), str(result.attempt_id)),
        )
    assert client.get(root + "/executions/" + str(result.attempt_id), headers=A).status_code == 409


@pytest.mark.parametrize("method", ["enqueue", "page", "get", "request_cancel"])
def test_queue_storage_errors_never_echo_private_details(personal, monkeypatch, method):
    client, root, _, _, _ = enabled(personal)
    job = submit(client, root)

    def fail(*args, **kwargs):
        raise psycopg.OperationalError("private-db-password")

    if method == "page":
        monkeypatch.setattr("testatlas.api.tenant_execution.execution_jobs", fail)
    else:
        monkeypatch.setattr(ExecutionJobStore, method, fail)
    if method == "enqueue":
        response = client.post(root + "/jobs", json={}, headers=A)
    elif method == "page":
        response = client.get(root + "/jobs", headers=A)
    elif method == "get":
        response = client.get(root + "/jobs/" + job["job_id"], headers=A)
    else:
        response = client.post(root + "/jobs/" + job["job_id"] + "/cancel", json={}, headers=A)
    assert response.status_code == 503 and "private-db-password" not in response.text


def test_queue_capacity_has_bounded_error(personal, monkeypatch):
    client, root, _, _, _ = enabled(personal)

    def full(*args):
        raise QueueFull("private-detail")

    monkeypatch.setattr(ExecutionJobStore, "enqueue", full)
    assert client.post(root + "/jobs", json={}, headers=A).status_code == 429


def test_execution_setting_requires_database_configuration():
    with pytest.raises(ValueError):
        Settings(_env_file=None, tenant_execution_enabled=True)


def test_running_cancellation_is_a_request_and_keeps_worker_lease(personal):
    client, root, own, _, _ = enabled(personal)
    job = submit(client, root)
    parent = own.get(UUID(job["run_id"]))
    attempt = ExecutionAttempt(
        attempt_id=uuid4(),
        run_id=parent.run_id,
        commit_sha=parent.inventory.commit_sha,
        events=(ExecutionEvent(phase="queued"),),
    )
    own.initialize_executions()
    ExecutionJobStore(own, initialize=False).claim(UUID(job["job_id"]), parent, attempt)
    response = client.post(root + "/jobs/" + job["job_id"] + "/cancel", json={}, headers=A)
    assert response.status_code == 200
    assert response.json()["status"] == "running" and response.json()["cancel_requested"] is True
    assert QueueHealthStore(own, initialize=False).snapshot().worker_slot == "reserved"
    assert own.get_execution(parent.run_id, attempt.attempt_id).status == "running"


def test_expired_evidence_is_not_downloadable_and_saved_outcomes_remain(personal):
    client, root, own, _, _ = enabled(personal)
    result, artifact, _ = saved_result(own, root)
    with own._connect() as db:
        db.execute("DELETE FROM evidence WHERE attempt_id=%s", (str(result.attempt_id),))
        db.execute(
            "INSERT INTO evidence_purges VALUES (%s,%s)",
            (str(result.attempt_id), '{"status":"purged"}'),
        )
    path = root + "/executions/" + str(result.attempt_id)
    assert client.get(path, headers=A).json()["evidence_expired"] is True
    assert client.get(path, headers=A).json()["attempt"]["outcomes"]
    assert client.get(path + "/artifacts/" + artifact.artifact_id, headers=A).status_code == 410


def test_missing_ids_and_execution_read_failures_are_fixed_responses(personal, monkeypatch):
    client, root, own, _, _ = enabled(personal)
    assert client.get(root + "/jobs/" + str(uuid4()), headers=A).status_code == 404
    assert (
        client.post(root + "/jobs/" + str(uuid4()) + "/cancel", json={}, headers=A).status_code
        == 404
    )
    assert client.get(root + "/executions/" + str(uuid4()), headers=A).status_code == 404
    result, _, _ = saved_result(own, root)

    def fail(*args):
        raise psycopg.OperationalError("private-db-password")

    for method in ("get_execution", "artifact_purge"):
        with monkeypatch.context() as patch:
            patch.setattr(RunPlanStore, method, fail)
            response = client.get(root + "/executions/" + str(result.attempt_id), headers=A)
            assert response.status_code == 503 and "private-db-password" not in response.text
    monkeypatch.setattr(QueueHealthStore, "snapshot", fail)
    assert client.get("/api/v2/execution-status", headers=A).status_code == 503
