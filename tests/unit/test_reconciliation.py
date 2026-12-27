import json
from datetime import datetime
from uuid import uuid4

import psycopg
import pytest
from pg_fixtures import store_for
from test_execution import FixtureExecution, configured, mixed_plan
from test_execution_jobs import attempt_for
from test_preflight_service import make_plan

from testatlas.domain.preflight import PreflightAttempt, PreflightEvent
from testatlas.sandbox.process import CommandResult
from testatlas.sandbox.reconcile import Reconciler
from testatlas.services.execution_jobs import ExecutionJobStore
from testatlas.services.queue_health import QueueHealthStore
from testatlas.services.reconciliation import ReconciliationRejected, ReconciliationStore


class InventoryCLI:
    def __init__(self, attempt_id):
        self.calls = []
        self.daemon = "fixture-daemon"
        self.error = None
        self.ghost = False
        self.items = {}
        for kind, suffix, letter in [("setup", "setup", "a"), ("runner", "tests", "b")]:
            self.items[letter * 64] = dict(
                Id=letter * 64,
                Name=f"/testatlas-{suffix}-{attempt_id.hex}",
                Config={
                    "Labels": {
                        "testatlas.kind": kind,
                        "testatlas.attempt": str(attempt_id),
                        "testatlas.expires": "2020-01-01T00:00:00+00:00",
                    }
                },
                State={"Status": "exited", "Running": False, "Paused": False, "Restarting": False},
            )

    async def call(self, *args, **kwargs):
        self.calls.append(args)
        if self.error and self.error in args:
            return CommandResult(1, b"private daemon failure")
        if args[0] == "info":
            return CommandResult(0, self.daemon.encode())
        if args[:2] == ("container", "ls"):
            return CommandResult(0, ("\n".join(sorted(self.items))).encode())
        if args[:2] == ("container", "inspect"):
            return CommandResult(0, json.dumps([self.items[args[2]]]).encode())
        if args[:2] == ("container", "rm"):
            if not self.ghost:
                self.items.pop(args[2])
            return CommandResult(0, b"")
        raise AssertionError(args)


def held(tmp_path, *, preflight=False):
    service = configured(tmp_path)
    plan = make_plan() if preflight else mixed_plan()
    service.store.save(plan)
    if preflight:
        attempt = PreflightAttempt(
            attempt_id=uuid4(),
            run_id=plan.run_id,
            commit_sha=plan.inventory.commit_sha,
            events=(PreflightEvent(phase="queued"),),
        )
        service.store.claim_worker(attempt.attempt_id)
        service.store.save_preflight(attempt)
    else:
        jobs = ExecutionJobStore(service.store)
        job = jobs.enqueue(plan)
        attempt = attempt_for(plan)
        jobs.claim(job.job_id, plan, attempt)
    records = ReconciliationStore(service.store)
    records.bind(attempt.attempt_id, "fixture-daemon", 30)
    with service.store._connect() as db:
        db.execute("UPDATE sandbox_bindings SET not_before=%s", ("2020-01-01T00:00:00+00:00",))
    cli = InventoryCLI(attempt.attempt_id)
    return service, plan, attempt, records, cli, Reconciler(service.store, cli)


@pytest.mark.asyncio
@pytest.mark.parametrize("preflight", [False, True])
async def test_preview_then_apply_verifies_absence_and_atomically_audits_and_unlocks(
    tmp_path, preflight
):
    service, plan, attempt, records, cli, recovery = held(tmp_path, preflight=preflight)
    target, preview = await recovery.inspect(attempt.attempt_id)
    assert preview["status"] == "eligible" and len(preview["containers"]) == 2
    assert not any("rm" in call for call in cli.calls)
    assert "fixture-daemon" not in json.dumps(preview)
    audit = await recovery.apply(attempt.attempt_id, preview["proof_digest"], workers_stopped=True)
    assert audit["previous_status"] == "running" and audit["reason"] == "orphan_cleanup_verified"
    assert len(audit["removed_container_ids"]) == 2 and not cli.items
    result = (
        service.store.latest_preflight(plan.run_id)
        if preflight
        else service.store.latest_execution(plan.run_id)
    )
    assert result.status == "failed" and result.reason_code == "worker_interrupted"
    assert result.cleanup_confirmed and result.events[-1].phase == "reconciled"
    if not preflight:
        assert not result.outcomes and not result.artifacts
        assert ExecutionJobStore(service.store).list_recent(plan.run_id)[0].status == "failed"
        with service.store._connect() as db:
            stamp = db.execute(
                "SELECT saved_at FROM evidence_retention_clocks WHERE attempt_id=%s",
                (str(attempt.attempt_id),),
            ).fetchone()[0]
        assert datetime.fromisoformat(stamp) >= result.events[-1].occurred_at
    with service.store._connect() as db:
        assert db.execute("SELECT count(*) FROM worker_lease").fetchone()[0] == 0
        assert json.loads(db.execute("SELECT payload FROM reconciliations").fetchone()[0]) == audit
    with pytest.raises(ReconciliationRejected):
        records.target(attempt.attempt_id)
    assert all("--force" not in call for call in cli.calls)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario,reason",
    [
        ("live", "container_not_stopped"),
        ("expiry", "container_not_expired"),
        ("labels", "container_ownership_rejected"),
        ("name", "container_ownership_rejected"),
        ("daemon", "recovery_daemon_mismatch"),
        ("metadata", "container_metadata_rejected"),
        ("deadline", "attempt_deadline_not_expired"),
        ("contact", "worker_contact_still_recent"),
        ("extra", "unexpected_attempt_containers"),
        ("error", "docker_verification_failed"),
    ],
)
async def test_ineligible_preview_never_removes_anything_or_clears_lease(
    tmp_path, scenario, reason
):
    service, plan, attempt, records, cli, recovery = held(tmp_path)
    item = cli.items["a" * 64]
    if scenario == "live":
        item["State"].update(Running=True, Status="running")
    if scenario == "expiry":
        item["Config"]["Labels"]["testatlas.expires"] = "2999-01-01T00:00:00+00:00"
    if scenario == "labels":
        item["Config"]["Labels"]["testatlas.attempt"] = str(uuid4())
    if scenario == "name":
        item["Name"] = "/somebody-else"
    if scenario == "daemon":
        cli.daemon = "different-daemon"
    if scenario == "metadata":
        item.pop("State")
    if scenario == "deadline":
        with service.store._connect() as db:
            db.execute("UPDATE sandbox_bindings SET not_before=%s", ("2999-01-01T00:00:00+00:00",))
    if scenario == "contact":
        QueueHealthStore(service.store).record(uuid4())
    if scenario == "extra":
        cli.items["c" * 64] = item
    if scenario == "error":
        cli.error = "ls"
    with pytest.raises(ReconciliationRejected, match=reason):
        await recovery.inspect(attempt.attempt_id)
    assert not any("rm" in call for call in cli.calls)
    assert not service.store.latest_execution(plan.run_id).cleanup_confirmed
    with service.store._connect() as db:
        assert db.execute("SELECT owner FROM worker_lease").fetchone()[0] == str(attempt.attempt_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["review", "stopped", "changed", "remove", "absence", "database"])
async def test_apply_failure_retains_hold_and_never_commits_success(tmp_path, mode, monkeypatch):
    service, plan, attempt, records, cli, recovery = held(tmp_path)
    target, preview = await recovery.inspect(attempt.attempt_id)
    if mode == "changed":
        cli.items.pop("b" * 64)
    if mode == "remove":
        cli.error = "rm"
    if mode == "absence":
        cli.ghost = True
    if mode == "database":
        from pg_fixtures import rejecting_factory

        monkeypatch.setattr(
            service.store,
            "connection_factory",
            rejecting_factory(service.store, "INSERT INTO reconciliations"),
        )
    with pytest.raises((ReconciliationRejected, psycopg.IntegrityError)):
        await recovery.apply(
            attempt.attempt_id,
            "" if mode == "review" else preview["proof_digest"],
            workers_stopped=mode != "stopped",
        )
    with service.store._connect() as db:
        assert db.execute("SELECT owner FROM worker_lease").fetchone()[0] == str(attempt.attempt_id)
        assert db.execute("SELECT count(*) FROM reconciliations").fetchone()[0] == 0
    assert not service.store.latest_execution(plan.run_id).cleanup_confirmed


@pytest.mark.asyncio
async def test_missing_containers_can_be_reconciled_but_legacy_or_changed_state_cannot(tmp_path):
    service, plan, attempt, records, cli, recovery = held(tmp_path)
    cli.items.clear()
    target, preview = await recovery.inspect(attempt.attempt_id)
    changed = service.store.latest_execution(plan.run_id).model_copy(
        update={
            "status": "failed",
            "reason_code": "worker_error",
        }
    )
    service.store.save_execution(changed)
    with pytest.raises(ReconciliationRejected, match="state_changed"):
        records.finalize(attempt.attempt_id, target, preview["proof_digest"], [])
    with service.store._connect() as db:
        db.execute("DELETE FROM sandbox_bindings")
    with pytest.raises(ReconciliationRejected, match="unavailable"):
        await recovery.inspect(attempt.attempt_id)


@pytest.mark.asyncio
async def test_binding_precedes_checkout_and_terminal_evidence_is_preserved(tmp_path):
    class BoundBackend(FixtureExecution):
        async def daemon_identity(self):
            return "fixture-daemon"

    service = configured(tmp_path, BoundBackend(wait=True))
    plan = mixed_plan()
    service.store.save(plan)
    attempt = await service.start(plan)
    await service.backend.started.wait()
    target = ReconciliationStore(service.store).target(attempt.attempt_id)
    assert target["daemon_id"] == "fixture-daemon"
    await service.close()


@pytest.mark.asyncio
async def test_existing_failed_outcomes_and_private_artifacts_survive_cleanup_reconciliation(
    tmp_path,
):
    from test_execution import bundle_for

    service, plan, attempt, records, cli, recovery = held(tmp_path)
    bundle = bundle_for(plan, failed=True, attempt_id=attempt.attempt_id)
    previous = attempt.model_copy(
        update={
            "status": "failed",
            "reason_code": "cleanup_unconfirmed",
            "outcomes": bundle.outcomes,
            "artifacts": tuple(item for item, _ in bundle.artifacts),
        }
    )
    service.store.save_execution(previous, bundle.artifacts)
    _, preview = await recovery.inspect(attempt.attempt_id)
    await recovery.apply(attempt.attempt_id, preview["proof_digest"], workers_stopped=True)
    recovered = service.store.latest_execution(plan.run_id)
    assert recovered.outcomes == previous.outcomes and recovered.artifacts == previous.artifacts
    assert recovered.reason_code == "cleanup_unconfirmed" and recovered.cleanup_confirmed
    for metadata, content in bundle.artifacts:
        assert service.store.read_artifact(attempt.attempt_id, metadata.artifact_id) == content


@pytest.mark.asyncio
async def test_new_worker_contact_between_preview_and_commit_keeps_lock(tmp_path):
    service, plan, attempt, records, cli, recovery = held(tmp_path)
    target, preview = await recovery.inspect(attempt.attempt_id)
    QueueHealthStore(service.store).record(uuid4())
    with pytest.raises(ReconciliationRejected, match="contact_still_recent"):
        records.finalize(attempt.attempt_id, target, preview["proof_digest"], [])


@pytest.mark.asyncio
async def test_cli_preview_apply_and_safe_error_reporting(tmp_path, monkeypatch, capsys):
    import argparse

    from testatlas.sandbox import reconcile as command

    service, plan, attempt, records, cli, recovery = held(tmp_path)
    monkeypatch.setattr(command, "DockerCLI", lambda: cli)
    args = argparse.Namespace(
        owner_id=service.store.owner_id,
        attempt_id=attempt.attempt_id,
        apply=False,
        expected_digest=None,
        workers_stopped=False,
    )
    assert await command.run(args) == 0
    preview = json.loads(capsys.readouterr().out)
    args.apply = True
    args.expected_digest = preview["proof_digest"]
    assert await command.run(args) == 1
    assert json.loads(capsys.readouterr().out)["reason"] == "review_and_stopped_workers_required"
    args.workers_stopped = True
    assert await command.run(args) == 0
    assert json.loads(capsys.readouterr().out)["reason"] == "orphan_cleanup_verified"
    assert await command.run(args) == 1
    assert "private daemon failure" not in capsys.readouterr().out


def test_recovery_cli_help_and_binding_rejections(tmp_path):
    import subprocess
    import sys

    service, plan, attempt, records, cli, recovery = held(tmp_path)
    with pytest.raises(ReconciliationRejected):
        records.bind(uuid4(), "fixture-daemon", 30)
    with pytest.raises(ReconciliationRejected):
        records.bind(attempt.attempt_id, "invalid daemon", 30)
    result = subprocess.run(
        [sys.executable, "-m", "testatlas.sandbox.reconcile", "--help"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0 and "--expected-digest" in result.stdout


@pytest.mark.asyncio
async def test_interruption_explanation_is_not_an_application_verdict(tmp_path):
    from testatlas.services.failure_explanations import build_failure_report

    service, plan, attempt, records, cli, recovery = held(tmp_path)
    cli.items.clear()
    _, preview = await recovery.inspect(attempt.attempt_id)
    await recovery.apply(attempt.attempt_id, preview["proof_digest"], workers_stopped=True)
    report = build_failure_report(plan, service.store.latest_execution(plan.run_id))
    assert "no application defect can be inferred" in report.summary
    assert report.run_hypotheses[0].title == "Worker interruption"


@pytest.mark.asyncio
@pytest.mark.parametrize("valid", [True, False])
async def test_daemon_binding_identity_is_validated_before_use(tmp_path, valid):
    from testatlas.sandbox.docker_setup import DockerSetupBackend, SetupFailure

    class IdentityCLI:
        async def call(self, *args, **kwargs):
            assert args == ("info", "--format", "{{.ID}}")
            return CommandResult(0, b"fixture-daemon" if valid else b"private invalid output")

    backend = DockerSetupBackend(None, IdentityCLI())
    if valid:
        assert await backend.daemon_identity() == "fixture-daemon"
    else:
        with pytest.raises(SetupFailure, match="daemon_identity_unavailable"):
            await backend.daemon_identity()


@pytest.mark.asyncio
async def test_preflight_binds_daemon_before_repository_setup(tmp_path):
    from test_preflight_backend import request_for
    from test_preflight_service import FixtureBackend, FixtureSource

    from testatlas.services.preflight import PreflightService, WorkerPolicy

    class Backend(FixtureBackend):
        async def daemon_identity(self):
            return "fixture-daemon"

    backend = Backend()
    backend.wait = True
    req = request_for()
    store = store_for(tmp_path / "preflight-workspace")
    plan = make_plan()
    store.save(plan)
    service = PreflightService(
        store,
        backend=backend,
        source=FixtureSource(),
        policy=WorkerPolicy(req.security, req.limits),
    )
    attempt = await service.start(plan)
    await backend.started.wait()
    assert ReconciliationStore(store).target(attempt.attempt_id)["daemon_id"] == "fixture-daemon"
    await service.close()
