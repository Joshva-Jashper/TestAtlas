"""Worker diagnostics inspect only approved metadata and never admit a workload."""

import argparse
import copy
import json
import subprocess
import sys

import pytest
from test_preflight_backend import FakeDocker, request_for
from test_preflight_backend import profiles as profiles

from testatlas.sandbox.doctor import inspect_worker
from testatlas.sandbox.process import CommandResult, ProcessLimit

RUNNER = "ghcr.io/testatlas/runner@sha256:" + "d" * 64
MARKER = "private-policy-or-daemon-value"


def configuration(tmp_path, profiles):
    request = request_for(profiles)
    policy, runner = tmp_path / "app.json", tmp_path / "runner.json"
    policy.write_text(json.dumps({"security": request.security.model_dump(), "limits": {}}))
    runner.write_text(
        json.dumps(
            {
                "image_ref": RUNNER,
                "seccomp_digest": request.security.seccomp_profile_digest,
                "apparmor_digest": request.security.mandatory_lsm_profile_digest,
            }
        )
    )
    return argparse.Namespace(
        policy=policy,
        runner_policy=runner,
        seccomp=profiles.seccomp_path,
        apparmor=profiles.apparmor_path,
        apparmor_name=profiles.apparmor_name,
        runner_seccomp=profiles.seccomp_path,
        runner_apparmor=profiles.apparmor_path,
        runner_apparmor_name=profiles.apparmor_name,
    )


class Inspector:
    def __init__(self):
        fixture = FakeDocker()
        self.info, self.image = fixture.info, fixture.image
        self.runner = copy.deepcopy(self.image)
        self.runner["RepoDigests"] = [RUNNER]
        self.calls = []
        self.failure = None

    async def call(self, *argv, **kwargs):
        self.calls.append((argv, kwargs))
        if self.failure == "timeout":
            raise TimeoutError(MARKER)
        if self.failure == "process_limit":
            raise ProcessLimit(MARKER)
        if self.failure == "command_error":
            return CommandResult(1, MARKER.encode(), MARKER.encode())
        if self.failure == "malformed_response":
            return CommandResult(0, MARKER.encode())
        if argv == ("info", "--format", "{{json .}}"):
            return CommandResult(0, json.dumps(self.info).encode())
        assert argv[:2] == ("image", "inspect"), "Mutating Docker command forbidden"
        return CommandResult(
            0, json.dumps([self.runner if argv[2] == RUNNER else self.image]).encode()
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("rootless", [False, True])
async def test_success_observes_only_metadata_without_runtime_claims(tmp_path, profiles, rootless):
    args, cli = configuration(tmp_path, profiles), Inspector()
    if rootless:
        cli.info["SecurityOptions"][0] = "name=rootless"
    report = await inspect_worker(args, cli=cli)
    assert report["status"] == "observed" and report["reason_code"] is None
    assert report["checks"] == [
        "configuration",
        "application_profiles",
        "runner_profiles",
        "daemon_capabilities",
        "application_image",
        "runner_image",
    ]
    assert report["runtime_verified"] is report["admission_guaranteed"] is False
    assert len(cli.calls) == 3
    assert all(
        options == {"deadline_seconds": 10, "output_limit": 65536} for _, options in cli.calls
    )
    assert not list(tmp_path.rglob("*.sqlite3"))
    assert str(tmp_path) not in json.dumps(report) and RUNNER not in json.dumps(report)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "damage",
    [
        "policy_missing",
        "policy_invalid",
        "policy_large",
        "policy_extra",
        "runner_invalid",
        "offline",
        "app_profile",
        "runner_profile",
        "profile_name",
        "profile_missing",
        "daemon",
        "daemon_shape",
        "daemon_options",
        "daemon_option_prefix",
        "daemon_limits",
        "image_platform",
        "image_digest",
        "image_volumes",
        "image_config",
        "image_metadata",
        "image_digest_type",
        "runner_platform",
        "runner_volumes",
        "runner_digest",
        "command_error",
        "malformed_response",
        "timeout",
        "process_limit",
    ],
)
async def test_blockers_are_bounded_and_never_create_or_pull(tmp_path, profiles, damage):
    args, cli = configuration(tmp_path, profiles), Inspector()
    if damage == "policy_missing":
        args.policy.unlink()
    elif damage == "policy_invalid":
        args.policy.write_text(MARKER)
    elif damage == "policy_large":
        args.policy.write_bytes(b"x" * (1024**2 + 1))
    elif damage in {"policy_extra", "offline"}:
        data = json.loads(args.policy.read_text())
        if damage == "policy_extra":
            data[MARKER] = MARKER
        else:
            data["security"].update(
                network_egress="enforcing_proxy", egress_domains=["example.com"]
            )
        args.policy.write_text(json.dumps(data))
    elif damage == "runner_invalid":
        args.runner_policy.write_text(json.dumps({"image_ref": MARKER}))
    elif damage == "app_profile":
        args.seccomp.write_text(MARKER)
    elif damage == "runner_profile":
        data = json.loads(args.runner_policy.read_text())
        data["apparmor_digest"] = "sha256:" + "f" * 64
        args.runner_policy.write_text(json.dumps(data))
    elif damage == "profile_name":
        args.apparmor_name = MARKER + "/invalid"
    elif damage == "profile_missing":
        args.apparmor.unlink()
    elif damage == "daemon":
        cli.info["SecurityOptions"] = []
    elif damage == "daemon_shape":
        cli.info = []
    elif damage == "daemon_options":
        cli.info["SecurityOptions"] = [None]
    elif damage == "daemon_option_prefix":
        cli.info["SecurityOptions"][0] = "name=userns-disabled"
    elif damage == "daemon_limits":
        cli.info["MemoryLimit"] = "false"
    elif damage.startswith(("image_", "runner_")):
        image = cli.runner if damage.startswith("runner_") else cli.image
        if damage.endswith("platform"):
            image["Architecture"] = "arm64"
        elif damage.endswith("volumes"):
            image["Config"] = {"Volumes": {"/private": {}}}
        elif damage.endswith("config"):
            image["Config"] = None
        elif damage.endswith("metadata"):
            cli.image = MARKER
        else:
            image["RepoDigests"] = [None] if damage.endswith("type") else []
    else:
        cli.failure = damage
    report = await inspect_worker(args, cli=cli)
    assert report["status"] == "blocked" and report["blocked_check"] and report["reason_code"]
    assert report["runtime_verified"] is report["admission_guaranteed"] is False
    encoded = json.dumps(report)
    assert MARKER not in encoded and str(tmp_path) not in encoded and RUNNER not in encoded
    assert all(argv[0] in {"info", "image"} for argv, _ in cli.calls)
    if damage in {
        "policy_missing",
        "policy_invalid",
        "policy_large",
        "policy_extra",
        "runner_invalid",
        "offline",
        "app_profile",
        "runner_profile",
        "profile_name",
        "profile_missing",
    }:
        assert cli.calls == []
    assert not list(tmp_path.rglob("*.sqlite3"))


def test_cli_reports_configuration_failure_without_tracebacks_or_input_echo(tmp_path, profiles):
    args = configuration(tmp_path, profiles)
    args.policy.write_text(MARKER)
    argv = [sys.executable, "-m", "testatlas.sandbox.doctor"]
    for key, value in vars(args).items():
        argv.extend(["--" + key.replace("_", "-"), str(value)])
    result = subprocess.run(argv, capture_output=True, text=True, timeout=15, check=False)
    assert result.returncode == 1 and not result.stderr
    report = json.loads(result.stdout)
    assert report["reason_code"] == "configuration_unavailable_or_invalid"
    assert MARKER not in result.stdout and str(tmp_path) not in result.stdout
    assert not list(tmp_path.rglob("*.sqlite3"))
