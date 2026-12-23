"""Read-only dedicated-worker inspection. Never opens a run store or starts a workload."""

import argparse
import asyncio
import json
from pathlib import Path

from testatlas.sandbox.contracts import SandboxLimits, SandboxSecurityPolicy
from testatlas.sandbox.docker_execution import RunnerPolicy
from testatlas.sandbox.docker_setup import (
    DockerProfiles,
    SetupFailure,
    validate_daemon,
    validate_image,
)
from testatlas.sandbox.process import DockerCLI, ProcessLimit


def policy_json(path):
    if not path.is_file():
        raise ValueError("Policy must be a regular file")
    with path.open("rb") as handle:
        value = handle.read(1024**2 + 1)
    if len(value) > 1024**2:
        raise ValueError("Policy exceeds the supported limit")
    return json.loads(value)


async def inspect_worker(args, *, cli=None):
    report = {
        "scope": "worker_configuration_and_inspection",
        "status": "blocked",
        "checks": [],
        "blocked_check": None,
        "reason_code": None,
        "runtime_verified": False,
        "admission_guaranteed": False,
    }
    stage = "configuration"
    try:
        data = policy_json(args.policy)
        if not isinstance(data, dict) or set(data) != {"security", "limits"}:
            raise ValueError("Unsupported application policy")
        security = SandboxSecurityPolicy.model_validate(data["security"])
        SandboxLimits.model_validate(data["limits"])
        runner = RunnerPolicy.model_validate(policy_json(args.runner_policy))
        if security.network_egress != "deny_all":
            raise SetupFailure("offline_backend_required")
        report["checks"].append(stage)
        stage = "application_profiles"
        DockerProfiles(args.seccomp, args.apparmor, args.apparmor_name).validate_security(security)
        report["checks"].append(stage)
        stage = "runner_profiles"
        DockerProfiles(
            args.runner_seccomp, args.runner_apparmor, args.runner_apparmor_name
        ).validate_security(
            security.model_copy(
                update={
                    "seccomp_profile_digest": runner.seccomp_digest,
                    "mandatory_lsm_profile_digest": runner.apparmor_digest,
                }
            )
        )
        report["checks"].append(stage)
        cli = cli or DockerCLI()

        async def read(*argv):
            result = await cli.call(*argv, deadline_seconds=10, output_limit=64 * 1024)
            if result.code:
                raise SetupFailure("docker_inspection_unavailable")
            return json.loads(result.stdout)

        # The only daemon operations are info and inspection of two preloaded images.
        async with asyncio.timeout(30):
            stage = "daemon_capabilities"
            validate_daemon(await read("info", "--format", "{{json .}}"))
            report["checks"].append(stage)
            for stage, image_ref, is_runner in (
                ("application_image", security.image_ref, False),
                ("runner_image", runner.image_ref, True),
            ):
                images = await read("image", "inspect", image_ref)
                if not isinstance(images, list) or len(images) != 1:
                    raise SetupFailure("inspection_metadata_invalid")
                validate_image(images[0], image_ref, security.platform, runner=is_runner)
                report["checks"].append(stage)
        report["status"] = "observed"
    except SetupFailure as exc:
        report.update(blocked_check=stage, reason_code=exc.code)
    except (ProcessLimit, TimeoutError):
        report.update(blocked_check=stage, reason_code="docker_inspection_unavailable")
    except (OSError, ValueError, TypeError, RecursionError):
        report.update(
            blocked_check=stage,
            reason_code="configuration_unavailable_or_invalid"
            if stage == "configuration"
            else "inspection_unavailable_or_invalid",
        )
    return report


def main():
    parser = argparse.ArgumentParser(
        description="Inspect worker configuration without starting jobs"
    )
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
    report = asyncio.run(inspect_worker(parser.parse_args()))
    print(json.dumps(report, sort_keys=True))
    raise SystemExit(0 if report["status"] == "observed" else 1)


if __name__ == "__main__":
    main()
