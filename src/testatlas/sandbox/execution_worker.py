"""Standalone experimental worker: setup, isolated pytest/Playwright, and private evidence."""

import argparse
import asyncio
import json
import signal
from pathlib import Path
from uuid import UUID

import uvicorn

from testatlas.config import Settings
from testatlas.domain.test_credentials import TestCredentials
from testatlas.sandbox.contracts import SandboxLimits, SandboxSecurityPolicy
from testatlas.sandbox.docker_execution import DockerExecutionBackend, RunnerPolicy
from testatlas.sandbox.docker_setup import DockerProfiles, DockerSetupBackend
from testatlas.services.execution import ExecutionService
from testatlas.services.execution_jobs import ExecutionQueueWorker
from testatlas.services.preflight import WorkerPolicy
from testatlas.services.tenant_runtime import build_tenant_runtime, build_workspace_store


async def run(args) -> int:
    settings = Settings()
    queued = getattr(args, "queue", False)
    serving = getattr(args, "serve", False)
    verifier = None
    if serving:
        from testatlas.sandbox.worker_gateway import browser_origin

        if queued or args.run_id is not None or args.credentials_file:
            raise ValueError("Control gateways cannot queue or read credential files.")
        if getattr(args, "host", "127.0.0.1") not in {"127.0.0.1", "::1"}:
            raise ValueError("Control gateways must bind to loopback.")
        browser_origin(getattr(args, "browser_origin", None))
        verifier, _ = build_tenant_runtime(settings)
        if verifier is None:
            raise ValueError("Control gateways require configured Supabase Auth.")
    elif getattr(args, "browser_origin", None) or getattr(args, "allow_immediate_execution", False):
        raise ValueError("Immediate control options require gateway mode.")
    store = build_workspace_store(settings, owner_id=args.owner_id)
    if queued and args.credentials_file:
        raise ValueError("Queue workers do not accept credential files.")
    plan = store.get(args.run_id) if not queued and not serving else None
    if not queued and not serving and plan is None:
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
    if serving:
        from testatlas.sandbox.worker_gateway import create_worker_gateway

        app = create_worker_gateway(
            service,
            verifier,
            origin=args.browser_origin,
            enabled=getattr(args, "allow_immediate_execution", False),
        )
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host=getattr(args, "host", "127.0.0.1"),
                port=getattr(args, "port", 8766),
                access_log=False,
                log_level="warning",
                proxy_headers=False,
                server_header=False,
                limit_concurrency=8,
                timeout_keep_alive=5,
            )
        )
        try:
            await server.serve()
        finally:
            await service.close()
        return 0 if server.started else 1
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
    mode.add_argument(
        "--serve", action="store_true", help="Serve owner-verified immediate control on loopback"
    )
    parser.add_argument("--browser-origin", help="Exact HTTPS account origin; required for --serve")
    parser.add_argument(
        "--allow-immediate-execution",
        action="store_true",
        help="Opt in to new immediate admissions in --serve mode",
    )
    parser.add_argument("--host", choices=("127.0.0.1", "::1"), default="127.0.0.1")
    parser.add_argument("--port", type=gateway_port, default=8766)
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


def gateway_port(value):
    try:
        port = int(value)
        if not 1 <= port <= 65535:
            raise ValueError()
        return port
    except ValueError:
        raise argparse.ArgumentTypeError("Use a TCP port from 1 to 65535.") from None


if __name__ == "__main__":
    main()
