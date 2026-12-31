"""Exercise the recovery harness locally with seeded evidence and real CLI/HTTP calls."""

import importlib.util
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from test_execution_results import result_for
from test_runs import BODY, handler

from testatlas.config import Settings
from testatlas.main import create_app
from testatlas.services.execution_jobs import ExecutionJobStore


def modules():
    source = Path(__file__).parents[1] / "acceptance/packaged_container.py"
    spec = importlib.util.spec_from_file_location("container_acceptance", source)
    container = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(container)
    return container, container.support("packaged_recovery.py"), container.support()


@pytest.mark.asyncio
async def test_packaged_worker_consumes_only_the_supplied_postgres_owner(tmp_path):
    from test_execution import mixed_plan

    container, _, helper = modules()
    own = helper.test_store(tmp_path / "worker-owner")
    foreign = helper.test_store(tmp_path / "other-owner")
    plan = mixed_plan()
    own.save(plan)
    foreign.save(plan)
    job = ExecutionJobStore(own).enqueue(plan)
    other = ExecutionJobStore(foreign).enqueue(plan)
    probe = helper.Probe()
    # Exercise the packaged consumer's real owner/queue binding without Docker.
    # An unconfigured backend must persist an honest blocker, never a pass.
    await container.consume_one(own, None, None, None, plan.run_id, probe)
    observed = ExecutionJobStore(own, initialize=False).get(plan.run_id, job.job_id)
    assert observed.status == "blocked"
    attempt = own.get_execution(plan.run_id, observed.attempt_id)
    assert attempt.reason_code == "execution_not_configured" and not attempt.outcomes
    assert attempt.cleanup_confirmed
    assert ExecutionJobStore(foreign, initialize=False).get(plan.run_id, other.job_id) == other
    assert foreign.latest_execution(plan.run_id) is None
    assert probe.checks == ["queued_attempt_claimed", "queue_consumer_idle_after_attempt"]


@pytest.mark.parametrize("expired", [False, True])
def test_recovery_preserves_results_pending_work_and_rotation_without_publishing_secrets(
    tmp_path, expired
):
    container, recovery, helper = modules()
    probe = helper.Probe()
    database = helper.test_store(tmp_path / "workspace")
    app = create_app(
        settings=Settings(
            _env_file=None,
            run_access_token=helper.OWNER[1],
            workspace_owner_id=database.owner_id,
            artifact_link_secret=recovery.ORIGINAL_KEY,
        ),
        workspace_connection_factory=database.connection_factory,
        github_transport=httpx.MockTransport(handler),
    )
    with (
        container.api_server(app, probe) as base,
        httpx.Client(base_url=base, auth=helper.OWNER, trust_env=False) as client,
    ):
        plan_data = client.post("/api/v1/runs", json=BODY).json()
        store = app.state.run_plan_store
        plan = store.get(UUID(plan_data["run_id"]))
        result, artifact, content = result_for(plan)
        root = "/api/v1/runs/" + str(plan.run_id)
        job = client.post(root + "/jobs").json()
        running = result.model_copy(
            update={
                "status": "running",
                "cleanup_confirmed": False,
                "outcomes": (),
                "artifacts": (),
            }
        )
        ExecutionJobStore(store).claim(UUID(job["job_id"]), plan, running)
        store.save_execution(result, ((artifact, content),))
        store.release_worker(result.attempt_id)
        scenario = {
            "scenario": "seeded",
            "plan": plan_data,
            "execution": client.get(root + "/executions/latest").json(),
            "job": client.get(root + "/jobs/" + job["job_id"]).json(),
            "explanation": client.get(
                root + "/executions/" + str(result.attempt_id) + "/explanation"
            ).json()["report"],
        }
        fixture = recovery.prepare_fixture(client, [scenario], probe)
    if expired:
        fixture["expires_at"] = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
        with pytest.raises(helper.AcceptanceFailure, match="original_link_still_unexpired"):
            recovery.verify_recovery(
                database, [scenario], fixture, helper, probe, tmp_path, container.api_server
            )
    else:
        report = recovery.verify_recovery(
            database, [scenario], fixture, helper, probe, tmp_path, container.api_server
        )
        assert report["verified_restored_artifacts"] == 1
        assert report["pending_jobs_preserved"] == 1 and not report["pending_job_replayed"]
        assert report["requires_operator_review"] and report["unexpired_old_link_rejected"]
        assert report["original_and_snapshot_unchanged"]
        encoded = json.dumps(report)
        assert all(
            value not in encoded
            for value in (
                fixture["token"],
                recovery.ORIGINAL_KEY,
                recovery.ROTATED_KEY,
                helper.OWNER[1],
                str(tmp_path),
            )
        )
    assert probe.current in {
        "recovery_preserves_original_and_snapshot",
        "original_link_still_unexpired",
    }
