"""Standalone experimental worker: setup, isolated pytest/Playwright, and private evidence."""

import argparse
import asyncio
import json
import signal
from pathlib import Path
from uuid import UUID

from testatlas.config import Settings
from testatlas.domain.test_credentials import TestCredentials
from testatlas.sandbox.contracts import SandboxLimits, SandboxSecurityPolicy
from testatlas.sandbox.docker_execution import DockerExecutionBackend, RunnerPolicy
from testatlas.sandbox.docker_setup import DockerProfiles, DockerSetupBackend
from testatlas.services.execution import ExecutionService
from testatlas.services.execution_jobs import ExecutionQueueWorker
from testatlas.services.preflight import WorkerPolicy
from testatlas.services.tenant_runtime import build_workspace_store


async def run(args) -> int:
    store = build_workspace_store(Settings(), owner_id=args.owner_id)
    queued = getattr(args, "queue", False)
    if queued and args.credentials_file:
        raise ValueError("Queue workers do not accept credential files.")
    plan = store.get(args.run_id) if not queued else None
    if not queued and plan is None:
        raise ValueError("Saved run does not exist.")
    policy_data = json.loads(args.policy.read_text())
    if set(policy_data) != {"security", "limits"}:
        raise ValueError("Application policy requires exactly security and limits.")
    policy = WorkerPolicy(
        SandboxSecurityPolicy.model_validate(policy_data["security"]),
        SandboxLimits.model_validate(policy_data["limits"]),
    )
    runner = RunnerPolicy.model_validate_json(args.runner_policy.read_text())
    setup = DockerSetupBackend(DockerProfiles(args.seccomp, args.apparmor, args.apparmor_name))
    backend = DockerExecutionBackend(
        setup, runner, args.runner_seccomp, args.runner_apparmor, args.runner_apparmor_name
    )
    service = ExecutionService(store, backend=backend, policy=policy)
    if queued:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        loop.add_signal_handler(signal.SIGTERM, stop.set)
        loop.add_signal_handler(signal.SIGINT, stop.set)
        try:
            await ExecutionQueueWorker(service).run(stop)
        finally:
            loop.remove_signal_handler(signal.SIGTERM)
            loop.remove_signal_handler(signal.SIGINT)
        return 0
    try:
        try:
            credentials = (
                TestCredentials.model_validate_json(args.credentials_file.read_text())
                if args.credentials_file
                else None
            )
        except (ValueError, OSError):
            raise ValueError("Invalid or unavailable execution credential file.") from None
        await service.start(plan, credentials)
        credentials = None
        task = service.tasks[plan.run_id]
        loop = asyncio.get_running_loop()
        loop.add_signal_handler(signal.SIGTERM, task.cancel)
        try:
            await asyncio.shield(task)
        finally:
            loop.remove_signal_handler(signal.SIGTERM)
    finally:
        await service.close()
    result = store.latest_execution(plan.run_id)
    print(result.model_dump_json(indent=2))
    return 0 if result.status == "succeeded" else 1


def main():
    parser = argparse.ArgumentParser(description="Experimental offline UI/API execution worker")
    parser.add_argument("--owner-id", type=UUID, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run-id", type=UUID)
    mode.add_argument("--queue", action="store_true", help="Consume saved jobs until stopped")
    parser.add_argument("--credentials-file", type=Path)
    for name in (
        "policy",
        "seccomp",
        "apparmor",
        "runner-policy",
        "runner-seccomp",
        "runner-apparmor",
    ):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--apparmor-name", required=True)
    parser.add_argument("--runner-apparmor-name", required=True)
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
