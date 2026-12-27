import argparse
import json
import subprocess
import sys

import pytest
from pg_fixtures import owner_for, store_for
from test_preflight_backend import request_for
from test_preflight_service import FixtureBackend, FixtureSource, make_plan

from testatlas.sandbox import worker
from testatlas.services.preflight import PreflightService


def arguments(tmp_path):
    plan = make_plan()
    database = tmp_path / "workspace"
    store_for(database).save(plan)
    req = request_for()
    policy = tmp_path / "policy.json"
    policy.write_text(
        json.dumps({"security": req.security.model_dump(), "limits": req.limits.model_dump()})
    )
    return argparse.Namespace(
        owner_id=owner_for(database),
        run_id=plan.run_id,
        policy=policy,
        seccomp=tmp_path / "seccomp",
        apparmor=tmp_path / "apparmor",
        apparmor_name="fixture",
    )


@pytest.mark.asyncio
async def test_dedicated_worker_persists_outcome_and_emits_only_typed_result(
    tmp_path, monkeypatch, capsys
):
    args = arguments(tmp_path)
    backend = FixtureBackend()
    monkeypatch.setattr(worker, "DockerSetupBackend", lambda profiles: backend)
    monkeypatch.setattr(
        worker,
        "PreflightService",
        lambda *a, **kw: PreflightService(*a, source=FixtureSource(), **kw),
    )
    assert await worker.run(args) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "ready"
    assert output["cleanup_confirmed"]
    assert backend.cleaned


@pytest.mark.asyncio
async def test_worker_rejects_missing_plan_and_unexpected_policy_fields(tmp_path):
    args = arguments(tmp_path)
    args.policy.write_text('{"untrusted_command":"run anything"}')
    with pytest.raises(ValueError, match="exactly"):
        await worker.run(args)
    args.owner_id = owner_for(tmp_path / "missing-owner")
    with pytest.raises(ValueError, match="does not exist"):
        await worker.run(args)


def test_worker_cli_help_is_available_without_a_daemon():
    result = subprocess.run(
        [sys.executable, "-m", "testatlas.sandbox.worker", "--help"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0
    assert "--run-id" in result.stdout and "--seccomp" in result.stdout
