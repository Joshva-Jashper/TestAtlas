"""Controlled Docker recovery fixture; no repository scripts are run by reconciliation."""

import os
from uuid import uuid4

import pytest
from test_docker_setup import fixture

from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
from testatlas.sandbox.reconcile import Reconciler
from testatlas.services.reconciliation import ReconciliationRejected, ReconciliationStore
from testatlas.services.run_store import RunPlanStore

pytestmark = pytest.mark.skipif(
    not os.environ.get("TESTATLAS_DOCKER_FIXTURE_IMAGE"),
    reason="Opt-in dedicated Docker worker required",
)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["stopped", "live", "unlabelled"])
async def test_real_recovery_verifies_original_daemon_and_never_removes_live_container(
    tmp_path, mode
):
    live = mode == "live"
    setup, request, _ = await fixture(tmp_path)
    store = RunPlanStore(tmp_path / "recovery.sqlite3")
    store.initialize_executions()
    attempt = ExecutionAttempt(
        attempt_id=uuid4(),
        run_id=uuid4(),
        commit_sha=request.commit_sha,
        events=(ExecutionEvent(phase="queued"),),
    )
    store.claim_worker(attempt.attempt_id)
    store.save_execution(attempt)
    records = ReconciliationStore(store)
    records.bind(attempt.attempt_id, await setup.daemon_identity(), 30)
    # This fixture represents a crashed, past-deadline attempt, without waiting for a real crash.
    with store._connect() as db:
        db.execute("UPDATE sandbox_bindings SET not_before=?", ("2020-01-01T00:00:00+00:00",))
    name = f"testatlas-setup-{attempt.attempt_id.hex}"
    created = await setup.cli.call(
        "create",
        "--name",
        name,
        "--pull=never",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt",
        "no-new-privileges=true",
        "--label",
        "testatlas.kind=setup",
        *(("--label", f"testatlas.attempt={attempt.attempt_id}") if mode != "unlabelled" else ()),
        "--label",
        "testatlas.expires=2020-01-01T00:00:00+00:00",
        request.security.image_ref,
        "node",
        "-e",
        "setTimeout(()=>process.exit(0),60000)" if live else "process.exit(0)",
    )
    assert created.code == 0
    container_id = created.stdout.decode().strip()
    try:
        start = await setup.cli.call("start", *(() if live else ("--attach",)), container_id)
        assert start.code == 0
        recovery = Reconciler(store, setup.cli)
        if live or mode == "unlabelled":
            reason = "container_not_stopped" if live else "container_metadata_rejected"
            with pytest.raises(ReconciliationRejected, match=reason):
                await recovery.inspect(attempt.attempt_id)
            inspected = await setup.cli.call(
                "container", "inspect", "--format", "{{.State.Running}}", container_id
            )
            assert inspected.code == 0
            assert inspected.stdout.strip() == (b"true" if live else b"false")
            assert not store.latest_execution(attempt.run_id).cleanup_confirmed
        else:
            _, preview = await recovery.inspect(attempt.attempt_id)
            assert len(preview["containers"]) == 1
            await recovery.apply(attempt.attempt_id, preview["proof_digest"], workers_stopped=True)
            assert await recovery.inventory(attempt.attempt_id) == []
            result = store.latest_execution(attempt.run_id)
            assert result.status == "failed" and result.cleanup_confirmed and not result.outcomes
    finally:
        await setup.cli.call("rm", "--force", container_id)
