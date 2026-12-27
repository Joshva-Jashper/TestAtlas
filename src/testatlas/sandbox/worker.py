"""Run one saved preflight on a dedicated worker, never on the API host.

Usage: python -m testatlas.sandbox.worker --help
"""

from __future__ import annotations

import argparse
import asyncio
import json
import signal
from pathlib import Path
from uuid import UUID

from testatlas.config import Settings
from testatlas.sandbox.contracts import SandboxLimits, SandboxSecurityPolicy
from testatlas.sandbox.docker_setup import DockerProfiles, DockerSetupBackend
from testatlas.services.preflight import PreflightService, WorkerPolicy
from testatlas.services.tenant_runtime import build_workspace_store


async def run(args) -> int:
    store = build_workspace_store(Settings(), owner_id=args.owner_id)
    plan = store.get(args.run_id)
    if plan is None:
        raise ValueError("Saved run does not exist.")
    data = json.loads(args.policy.read_text())
    if set(data) != {"security", "limits"}:
        raise ValueError("Worker policy requires exactly security and limits.")
    policy = WorkerPolicy(
        security=SandboxSecurityPolicy.model_validate(data["security"]),
        limits=SandboxLimits.model_validate(data["limits"]),
    )
    backend = DockerSetupBackend(DockerProfiles(args.seccomp, args.apparmor, args.apparmor_name))
    service = PreflightService(store, backend=backend, policy=policy)
    try:
        await service.start(plan)
        task = service.tasks[plan.run_id]
        loop = asyncio.get_running_loop()
        loop.add_signal_handler(signal.SIGTERM, task.cancel)
        try:
            await asyncio.shield(task)
        finally:
            loop.remove_signal_handler(signal.SIGTERM)
    finally:
        await service.close()
    attempt = store.latest_preflight(plan.run_id)
    print(attempt.model_dump_json(indent=2))
    return 0 if attempt.status == "ready" else 1


def main() -> None:
    parser = argparse.ArgumentParser(description="Experimental offline Node setup preflight worker")
    parser.add_argument("--owner-id", type=UUID, required=True)
    parser.add_argument("--run-id", type=UUID, required=True)
    parser.add_argument("--policy", type=Path, required=True)
    parser.add_argument("--seccomp", type=Path, required=True)
    parser.add_argument("--apparmor", type=Path, required=True)
    parser.add_argument("--apparmor-name", required=True)
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
