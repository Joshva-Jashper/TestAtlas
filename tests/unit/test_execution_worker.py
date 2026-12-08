import argparse
import json
import subprocess
import sys

import pytest
from test_execution import FixtureExecution, mixed_plan
from test_preflight_backend import request_for
from test_preflight_service import FixtureSource

from testatlas.sandbox import execution_worker as worker
from testatlas.services.execution import ExecutionService
from testatlas.services.run_store import RunPlanStore


@pytest.mark.asyncio
async def test_worker_persists_verified_results_and_prints_summary(tmp_path, monkeypatch, capsys):
    plan = mixed_plan()
    path = tmp_path / "runs.sqlite3"
    RunPlanStore(path).save(plan)
    request = request_for()
    policy, runner = tmp_path / "app.json", tmp_path / "runner.json"
    policy.write_text(
        json.dumps(
            {"security": request.security.model_dump(), "limits": request.limits.model_dump()}
        )
    )
    runner.write_text(
        json.dumps(
            {
                "image_ref": request.security.image_ref,
                "seccomp_digest": request.security.seccomp_profile_digest,
                "apparmor_digest": request.security.mandatory_lsm_profile_digest,
            }
        )
    )
    backend = FixtureExecution()
    monkeypatch.setattr(worker, "DockerExecutionBackend", lambda *args: backend)
    monkeypatch.setattr(
        worker,
        "ExecutionService",
        lambda *a, **kw: ExecutionService(*a, source=FixtureSource(), **kw),
    )
    args = argparse.Namespace(
        database=path,
        run_id=plan.run_id,
        policy=policy,
        runner_policy=runner,
        seccomp=tmp_path / "seccomp",
        apparmor=tmp_path / "apparmor",
        apparmor_name="test",
        runner_seccomp=tmp_path / "runner-seccomp",
        runner_apparmor=tmp_path / "runner-apparmor",
        runner_apparmor_name="test-runner",
    )
    assert await worker.run(args) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "succeeded" and output["artifacts"]
    policy.write_text('{"bad":"policy"}')
    with pytest.raises(ValueError, match="exactly"):
        await worker.run(args)
    args.database = tmp_path / "missing.sqlite3"
    with pytest.raises(ValueError, match="does not exist"):
        await worker.run(args)


def test_execution_worker_cli_help_does_not_require_docker():
    result = subprocess.run(
        [sys.executable, "-m", "testatlas.sandbox.execution_worker", "--help"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0 and "--runner-policy" in result.stdout
