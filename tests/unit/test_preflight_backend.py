import asyncio
import io
import json
import stat
import sys
import tarfile
import zipfile
from hashlib import sha256
from uuid import uuid4

import httpx
import pytest

from testatlas.sandbox import source as source_module
from testatlas.sandbox.contracts import (
    SandboxLimits,
    SandboxRunRequest,
    SandboxSecurityPolicy,
    SandboxStep,
)
from testatlas.sandbox.docker_setup import (
    CleanupFailure,
    DockerProfiles,
    DockerSetupBackend,
    SetupFailure,
)
from testatlas.sandbox.process import CommandResult, DockerCLI, ProcessLimit
from testatlas.sandbox.source import GitHubSource, SourceRejected, SourceSnapshot, normalize_archive


def request_for(profiles=None, **updates):
    security = SandboxSecurityPolicy(
        image_ref="ghcr.io/testatlas/node@sha256:" + "a" * 64,
        platform="linux/amd64",
        seccomp_profile_digest="sha256:" + "b" * 64,
        mandatory_lsm_profile_digest="sha256:" + "c" * 64,
        run_uid=10001,
    )
    if profiles:
        security = security.model_copy(
            update={
                "seccomp_profile_digest": "sha256:"
                + sha256(profiles.seccomp_path.read_bytes()).hexdigest(),
                "mandatory_lsm_profile_digest": "sha256:"
                + sha256(profiles.apparmor_path.read_bytes()).hexdigest(),
            }
        )
    return SandboxRunRequest(
        run_id=uuid4(),
        repository="example/shop",
        commit_sha="a" * 40,
        runtime="node",
        runtime_version="24.9.0",
        profile="node-npm-vite",
        port=3000,
        health_check_path="/",
        steps=(
            SandboxStep(name="install", argv=("npm", "ci"), provenance="package-lock.json"),
            SandboxStep(
                name="build", argv=("npm", "run", "build"), provenance="package.json#scripts.build"
            ),
            SandboxStep(
                name="start", argv=("npm", "run", "start"), provenance="package.json#scripts.start"
            ),
        ),
        security=security,
        limits=SandboxLimits(),
        **updates,
    )


def archive_for(request, entries=None):
    output = io.BytesIO()
    prefix = f"shop-{request.commit_sha}"
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr(prefix + "/", "")
        for name, content, mode in entries or [(prefix + "/package.json", b"{}", 0o100644)]:
            info = zipfile.ZipInfo(name)
            info.external_attr = mode << 16
            archive.writestr(info, content)
    return output.getvalue()


def test_archive_repacks_only_safe_files_and_preserves_identity():
    request = request_for()
    snapshot = normalize_archive(archive_for(request), request)
    assert (snapshot.repository, snapshot.commit_sha) == (request.repository, request.commit_sha)
    assert len(snapshot.sha256) == 64
    with tarfile.open(fileobj=io.BytesIO(snapshot.tar_bytes)) as archive:
        assert archive.getnames() == ["package.json"]
        assert archive.getmember("package.json").uid == 10001
        assert archive.extractfile("package.json").read() == b"{}"


@pytest.mark.parametrize(
    "name",
    [
        "../escape",
        "wrong-commit/file",
        "/absolute",
        "x\\file",
        "shop-" + "a" * 40 + "/../escape",
        "shop-" + "a" * 40 + "/.git/config",
    ],
)
def test_archive_rejects_untrusted_paths(name):
    req = request_for()
    with pytest.raises(SourceRejected):
        normalize_archive(archive_for(req, [(name, b"x", 0o100644)]), req)


@pytest.mark.parametrize("mode", [stat.S_IFLNK | 0o777, stat.S_IFIFO | 0o644, stat.S_IFCHR | 0o600])
def test_archive_rejects_links_and_special_files(mode):
    req = request_for()
    with pytest.raises(SourceRejected, match="special_file"):
        normalize_archive(
            archive_for(req, [(f"shop-{req.commit_sha}/link", b"outside", mode)]), req
        )


def test_archive_limits_invalid_zip_and_duplicates(monkeypatch):
    req = request_for()
    with pytest.raises(SourceRejected, match="invalid"):
        normalize_archive(b"invalid", req)
    monkeypatch.setattr(source_module, "MAX_ARCHIVE_BYTES", 1)
    with pytest.raises(SourceRejected, match="archive_limit"):
        normalize_archive(b"xx", req)
    monkeypatch.setattr(source_module, "MAX_ARCHIVE_BYTES", 10000)
    monkeypatch.setattr(source_module, "MAX_SOURCE_FILES", 1)
    with pytest.raises(SourceRejected, match="entry_limit"):
        normalize_archive(archive_for(req), req)
    monkeypatch.setattr(source_module, "MAX_SOURCE_FILES", 5000)
    monkeypatch.setattr(source_module, "MAX_SOURCE_BYTES", 1)
    with pytest.raises(SourceRejected, match="size_limit"):
        normalize_archive(archive_for(req), req)
    monkeypatch.setattr(source_module, "MAX_SOURCE_BYTES", 10000)
    duplicate = [(f"shop-{req.commit_sha}/file", b"x", 0o100644)] * 2
    with pytest.warns(UserWarning), pytest.raises(SourceRejected, match="path_invalid"):
        normalize_archive(archive_for(req, duplicate), req)


@pytest.mark.asyncio
async def test_source_fetch_has_fixed_origin_no_credentials_and_no_redirects(monkeypatch):
    req = request_for()

    def handler(request):
        assert request.url.host == "codeload.github.com"
        assert request.url.path.endswith("/zip/" + req.commit_sha)
        assert "authorization" not in request.headers
        return httpx.Response(200, content=archive_for(req))

    snapshot = await GitHubSource(httpx.MockTransport(handler)).fetch(req)
    assert snapshot.commit_sha == req.commit_sha
    for status in [302, 404, 500]:
        with pytest.raises(SourceRejected, match="unavailable"):
            await GitHubSource(
                httpx.MockTransport(lambda _, status=status: httpx.Response(status))
            ).fetch(req)

    def unavailable(request):
        raise httpx.ConnectError("private daemon detail")

    with pytest.raises(SourceRejected, match="unavailable"):
        await GitHubSource(httpx.MockTransport(unavailable)).fetch(req)
    monkeypatch.setattr(source_module, "MAX_ARCHIVE_BYTES", 1)
    with pytest.raises(SourceRejected, match="archive_limit"):
        await GitHubSource(httpx.MockTransport(handler)).fetch(req)


class FakeDocker:
    def __init__(self):
        self.calls = []
        self.fail_step = None
        self.probe_failures = 0
        self.info = {
            "SecurityOptions": ["name=userns", "name=seccomp", "name=apparmor"],
            "OSType": "linux",
            "CgroupVersion": "2",
            "MemoryLimit": True,
            "SwapLimit": True,
            "PidsLimit": True,
            "CpuCfsQuota": True,
        }
        self.image = {
            "Os": "linux",
            "Architecture": "amd64",
            "RepoDigests": ["ghcr.io/testatlas/node@sha256:" + "a" * 64],
        }
        self.ready = asyncio.Event()
        self.hold = False

    async def call(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if args[0] == "info":
            return CommandResult(0, json.dumps(self.info).encode())
        if args[:2] == ("image", "inspect"):
            return CommandResult(0, json.dumps([self.image]).encode())
        if self.fail_step and self.fail_step in args:
            return CommandResult(1, b"secret should never be persisted")
        if args[-1] == "--version":
            return CommandResult(0, b"v24.9.0\n")
        if args[0] == "exec" and "-e" in args and "http.get" in args[-1]:
            self.ready.set()
            if self.hold:
                await asyncio.Event().wait()
            if self.probe_failures:
                self.probe_failures -= 1
                return CommandResult(2, b"")
        return CommandResult(0, b"")


@pytest.fixture
def profiles(tmp_path):
    seccomp = tmp_path / "seccomp.json"
    apparmor = tmp_path / "apparmor"
    seccomp.write_text('{"defaultAction":"SCMP_ACT_ERRNO"}')
    apparmor.write_text("reviewed profile fixture")
    return DockerProfiles(seccomp, apparmor, "testatlas-setup")


async def phases_noop(phase):
    pass


@pytest.mark.asyncio
async def test_offline_backend_orders_setup_checks_and_destroys_container(profiles):
    cli = FakeDocker()
    req = request_for(profiles)
    snapshot = normalize_archive(archive_for(req), req)
    phases = []

    async def phase(name):
        phases.append(name)

    await DockerSetupBackend(profiles, cli).prepare(req, snapshot, phase)
    assert phases == ["provisioning", "runtime", "install", "build", "starting", "readiness"]
    create = next(args for args, _ in cli.calls if args[0] == "create")
    for flag in [
        "--read-only",
        "--network=none",
        "--cap-drop=ALL",
        "--pull=never",
        "--log-driver=none",
        "--stop-timeout=2",
    ]:
        assert flag in create
    assert not any(
        arg in create for arg in ["--privileged", "--volume", "--publish", "--userns=host"]
    )
    assert any(args[-3:] == ("npm", "ci", "--offline") for args, _ in cli.calls)
    assert cli.calls[-1][0][:2] == ("rm", "--force")
    assert not any(arg.startswith("https://") for arg in create)


@pytest.mark.asyncio
@pytest.mark.parametrize("step", ["ci", "build", "create", "tar"])
async def test_failed_setup_always_cleans_up(profiles, step):
    cli = FakeDocker()
    cli.fail_step = step
    req = request_for(profiles)
    with pytest.raises(SetupFailure):
        await DockerSetupBackend(profiles, cli).prepare(
            req, normalize_archive(archive_for(req), req), phases_noop
        )
    assert cli.calls[-1][0][0] == "rm"


@pytest.mark.asyncio
async def test_unconfirmed_cleanup_is_not_success(profiles):
    cli = FakeDocker()
    cli.fail_step = "rm"
    req = request_for(profiles)
    with pytest.raises(CleanupFailure):
        await DockerSetupBackend(profiles, cli).prepare(
            req, normalize_archive(archive_for(req), req), phases_noop
        )


@pytest.mark.asyncio
async def test_cancellation_waits_for_container_cleanup(profiles):
    cli = FakeDocker()
    cli.hold = True
    req = request_for(profiles)
    task = asyncio.create_task(
        DockerSetupBackend(profiles, cli).prepare(
            req, normalize_archive(archive_for(req), req), phases_noop
        )
    )
    await cli.ready.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert cli.calls[-1][0][0] == "rm"


@pytest.mark.asyncio
async def test_daemon_and_image_gates_before_container_creation(profiles):
    req = request_for(profiles)
    source = normalize_archive(archive_for(req), req)
    for change, error in [("daemon", "isolation"), ("platform", "platform"), ("digest", "digest")]:
        cli = FakeDocker()
        if change == "daemon":
            cli.info["SecurityOptions"] = []
        elif change == "platform":
            cli.image["Architecture"] = "arm64"
        else:
            cli.image["RepoDigests"] = []
        with pytest.raises(SetupFailure, match=error):
            await DockerSetupBackend(profiles, cli).prepare(req, source, phases_noop)
        assert not any(args[0] == "create" for args, _ in cli.calls)


@pytest.mark.asyncio
async def test_source_identity_and_profile_checks(profiles):
    req = request_for(profiles)
    backend = DockerSetupBackend(profiles, FakeDocker())
    with pytest.raises(SetupFailure, match="identity"):
        await backend.prepare(req, SourceSnapshot("other/repo", req.commit_sha, b""), phases_noop)
    profiles.seccomp_path.write_text("changed")
    with pytest.raises(SetupFailure, match="profile_mismatch"):
        await backend.prepare(req, normalize_archive(archive_for(req), req), phases_noop)
    profiles.seccomp_path.unlink()
    with pytest.raises(SetupFailure, match="profile_unavailable"):
        profiles.validate(req)
    invalid = DockerProfiles(profiles.seccomp_path, profiles.apparmor_path, "invalid/profile")
    with pytest.raises(SetupFailure, match="profile_invalid"):
        invalid.validate(req)


@pytest.mark.asyncio
async def test_command_transport_bounds_output_and_deadlines():
    cli = DockerCLI(sys.executable)
    result = await cli.call("-c", "print('ok')")
    assert result.code == 0 and result.stdout == b"ok\n"
    with pytest.raises(ProcessLimit):
        await cli.call("-c", "print('x'*20000)", output_limit=100)
    with pytest.raises(TimeoutError):
        await cli.call("-c", "import time;time.sleep(30)", deadline_seconds=0.03)
    result = await cli.call(
        "-c", "import sys;print(sys.stdin.read())", input_bytes=b"bounded input"
    )
    assert b"bounded input" in result.stdout


@pytest.mark.asyncio
async def test_readiness_retries_then_fails_and_cleans_up(profiles, monkeypatch):
    cli = FakeDocker()
    cli.probe_failures = 100
    req = request_for(profiles)

    async def no_sleep(delay):
        pass

    monkeypatch.setattr("testatlas.sandbox.docker_setup.asyncio.sleep", no_sleep)
    with pytest.raises(SetupFailure, match="readiness_failed"):
        await DockerSetupBackend(profiles, cli).prepare(
            req, normalize_archive(archive_for(req), req), phases_noop
        )
    assert cli.calls[-1][0][0] == "rm"


@pytest.mark.asyncio
async def test_readonly_image_volumes_and_nonoffline_policy_are_rejected(profiles):
    cli = FakeDocker()
    req = request_for(profiles)
    source = normalize_archive(archive_for(req), req)
    cli.image["Config"] = {"Volumes": {"/data": {}}}
    with pytest.raises(SetupFailure, match="volumes_forbidden"):
        await DockerSetupBackend(profiles, cli).prepare(req, source, phases_noop)
    req = req.model_copy(
        update={
            "security": req.security.model_copy(
                update={
                    "network_egress": "enforcing_proxy",
                    "egress_domains": ("registry.npmjs.org",),
                }
            )
        }
    )
    with pytest.raises(SetupFailure, match="offline_backend_required"):
        await DockerSetupBackend(profiles, cli).prepare(req, source, phases_noop)


@pytest.mark.asyncio
async def test_runtime_mismatch_never_enters_install(profiles):
    class WrongRuntime(FakeDocker):
        async def call(self, *args, **kwargs):
            result = await super().call(*args, **kwargs)
            return CommandResult(0, b"v20.0.0") if args[-1] == "--version" else result

    cli = WrongRuntime()
    req = request_for(profiles)
    with pytest.raises(SetupFailure, match="runtime_version_mismatch"):
        await DockerSetupBackend(profiles, cli).prepare(
            req, normalize_archive(archive_for(req), req), phases_noop
        )
    assert not any("ci" in args for args, _ in cli.calls)
    assert cli.calls[-1][0][0] == "rm"


@pytest.mark.asyncio
async def test_combined_stdout_stderr_cannot_exceed_log_budget():
    cli = DockerCLI(sys.executable)
    with pytest.raises(ProcessLimit):
        await cli.call(
            "-c", "import sys;sys.stdout.write('x'*80);sys.stderr.write('y'*80)", output_limit=100
        )


@pytest.mark.asyncio
async def test_output_limit_terminates_setup_and_cleans_up(profiles):
    class TooMuchOutput(FakeDocker):
        async def call(self, *args, **kwargs):
            if "ci" in args:
                raise ProcessLimit("untrusted logs")
            return await super().call(*args, **kwargs)

    cli = TooMuchOutput()
    req = request_for(profiles)
    with pytest.raises(SetupFailure, match="command_output_limit"):
        await DockerSetupBackend(profiles, cli).prepare(
            req, normalize_archive(archive_for(req), req), phases_noop
        )
    assert cli.calls[-1][0][0] == "rm"


@pytest.mark.asyncio
async def test_cli_does_not_inherit_platform_secrets_or_docker_proxy_configuration(monkeypatch):
    monkeypatch.setenv("TESTATLAS_PLATFORM_SECRET", "private-value")
    monkeypatch.setenv("HTTP_PROXY", "http://user:password@proxy.internal")
    monkeypatch.setenv("DOCKER_CONFIG", "/private/real-docker-config")
    cli = DockerCLI(sys.executable)
    result = await cli.call("-c", "import os,json;print(json.dumps(dict(os.environ)))")
    environment = json.loads(result.stdout)
    assert "TESTATLAS_PLATFORM_SECRET" not in environment
    assert "HTTP_PROXY" not in environment
    assert environment["DOCKER_CONFIG"] != "/private/real-docker-config"
    monkeypatch.setenv("DOCKER_HOST", "tcp://untrusted.example:2375")
    with pytest.raises(ProcessLimit, match="local_docker_daemon_required"):
        await cli.call("-c", "print('must not start')")
