"""Experimental offline setup adapter for a dedicated user-namespaced Docker worker.

Not auto-enabled by the API. Requires operator-provided, reviewed security profiles and image.
A successful preflight proves temporary readiness only; the container is always destroyed.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

from testatlas.domain.preflight import PreflightPhase
from testatlas.sandbox.contracts import SandboxRunRequest
from testatlas.sandbox.process import DockerCLI, ProcessLimit
from testatlas.sandbox.source import SourceSnapshot

PhaseSink = Callable[[PreflightPhase], Awaitable[None]]


class SetupFailure(RuntimeError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class CleanupFailure(SetupFailure):
    pass


@dataclass(frozen=True)
class DockerProfiles:
    seccomp_path: Path
    apparmor_path: Path
    apparmor_name: str

    def validate(self, request: SandboxRunRequest) -> None:
        import re

        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", self.apparmor_name):
            raise SetupFailure("security_profile_invalid")
        pairs = (
            (self.seccomp_path, request.security.seccomp_profile_digest),
            (self.apparmor_path, request.security.mandatory_lsm_profile_digest),
        )
        for path, digest in pairs:
            if not path.is_file() or path.stat().st_size > 1024**2:
                raise SetupFailure("security_profile_unavailable")
            if "sha256:" + sha256(path.read_bytes()).hexdigest() != digest:
                raise SetupFailure("security_profile_mismatch")


def _canonical_image(value: str) -> str:
    repository, digest = value.rsplit("@", 1)
    first = repository.split("/")[0]
    if "/" not in repository:
        repository = "docker.io/library/" + repository
    elif "." not in first and ":" not in first and first != "localhost":
        repository = "docker.io/" + repository
    if repository.startswith("docker.io/") and repository.count("/") == 1:
        repository = repository.replace("docker.io/", "docker.io/library/", 1)
    return repository + "@" + digest


class DockerSetupBackend:
    def __init__(self, profiles: DockerProfiles, cli: DockerCLI | None = None) -> None:
        self.profiles = profiles
        self.cli = cli or DockerCLI()

    async def _checked(self, *args: str, **kwargs) -> bytes:
        result = await self.cli.call(*args, **kwargs)
        if result.code != 0:
            raise SetupFailure("sandbox_command_failed")
        return result.stdout

    @asynccontextmanager
    async def application(
        self,
        request: SandboxRunRequest,
        source: SourceSnapshot,
        phase: PhaseSink,
    ) -> AsyncIterator[str]:
        if (source.repository, source.commit_sha) != (request.repository, request.commit_sha):
            raise SetupFailure("source_identity_mismatch")
        if request.security.network_egress != "deny_all":
            raise SetupFailure("offline_backend_required")
        self.profiles.validate(request)
        # No workload is created until daemon capabilities and the preloaded image are checked.
        info = json.loads(await self._checked("info", "--format", "{{json .}}"))
        options = " ".join(info.get("SecurityOptions", []))
        if (
            not any(name in options for name in ("name=userns", "name=rootless"))
            or "name=apparmor" not in options
            or "name=seccomp" not in options
            or info.get("OSType") != "linux"
            or info.get("CgroupVersion") != "2"
            or not all(
                info.get(name) for name in ("MemoryLimit", "SwapLimit", "PidsLimit", "CpuCfsQuota")
            )
        ):
            raise SetupFailure("daemon_isolation_unavailable")
        image = json.loads(await self._checked("image", "inspect", request.security.image_ref))[0]
        if (image.get("Os"), image.get("Architecture")) != tuple(
            request.security.platform.split("/")
        ):
            raise SetupFailure("image_platform_mismatch")
        if image.get("Config", {}).get("Volumes"):
            raise SetupFailure("image_volumes_forbidden")
        if _canonical_image(request.security.image_ref) not in {
            _canonical_image(ref) for ref in image.get("RepoDigests", [])
        }:
            raise SetupFailure("image_digest_mismatch")
        name = f"testatlas-setup-{request.run_id.hex}"
        limits = request.limits
        uid = request.security.run_uid
        watchdog_uid = uid + 1 if uid < 2**31 - 1 else uid - 1
        expires = datetime.now(UTC) + timedelta(seconds=limits.wall_time_seconds)
        # PID 1's timer expires even if the Python worker disappears; logs are never unbounded.
        watchdog = f"setTimeout(()=>process.exit(124),{limits.wall_time_seconds * 1000})"
        args = (
            "create",
            "--name",
            name,
            "--pull=never",
            "--platform",
            request.security.platform,
            "--label",
            "testatlas.kind=setup",
            "--label",
            f"testatlas.expires={expires.isoformat()}",
            "--network=none",
            "--ipc=private",
            "--read-only",
            "--cap-drop=ALL",
            "--init",
            "--user",
            f"{watchdog_uid}:{watchdog_uid}",
            "--security-opt",
            "no-new-privileges=true",
            "--security-opt",
            f"seccomp={self.profiles.seccomp_path.resolve()}",
            "--security-opt",
            f"apparmor={self.profiles.apparmor_name}",
            "--memory",
            f"{limits.memory_mib}m",
            "--memory-swap",
            f"{limits.memory_mib}m",
            "--cpus",
            str(limits.cpu_millis / 1000),
            "--pids-limit",
            str(limits.pids_limit),
            "--ulimit",
            f"nofile={limits.open_files_limit}:{limits.open_files_limit}",
            "--ulimit",
            "core=0:0",
            "--log-driver=none",
            "--stop-timeout=2",
            "--tmpfs",
            f"/workspace:rw,nosuid,nodev,size={limits.workspace_bytes},uid={uid},gid={uid}",
            "--tmpfs",
            f"/tmp:rw,nosuid,nodev,noexec,size=67108864,uid={uid},gid={uid}",
            "--workdir=/workspace",
            "--env",
            "HOME=/tmp",
            "--env",
            "npm_config_offline=true",
            "--env",
            "npm_config_cache=/tmp/npm-cache",
            "--env",
            "npm_config_audit=false",
            "--env",
            "npm_config_fund=false",
            "--env",
            "npm_config_logs_max=0",
            *(("--env", f"PORT={request.port}") if request.profile == "node-npm-express" else ()),
            "--entrypoint=node",
            request.security.image_ref,
            "-e",
            watchdog,
        )
        # Even a failed create can leave a container behind, so cleanup starts before create.
        try:
            await phase("provisioning")
            await self._checked(*args)
            await self._checked("start", name)
            await self._checked(
                "exec",
                "--user",
                f"{uid}:{uid}",
                "-i",
                name,
                "tar",
                "-x",
                "--no-same-owner",
                "--no-same-permissions",
                "-f",
                "-",
                input_bytes=source.tar_bytes,
            )
            # Copy an optional approved cache into bounded scratch; npm may write cache metadata.
            cache_copy = (
                "const fs=require('node:fs');const p='/opt/testatlas/npm-cache';"
                "if(fs.existsSync(p))fs.cpSync(p,'/tmp/npm-cache',{recursive:true});"
            )
            await self._checked("exec", "--user", f"{uid}:{uid}", name, "node", "-e", cache_copy)
            await phase("runtime")
            version = await self._checked(
                "exec", "--user", f"{uid}:{uid}", name, "node", "--version"
            )
            if version.decode().strip() != f"v{request.runtime_version}":
                raise SetupFailure("runtime_version_mismatch")
            for step in request.steps:
                if step.name == "start":
                    await phase("starting")
                    await self._checked("exec", "--user", f"{uid}:{uid}", "-d", name, *step.argv)
                else:
                    await phase(step.name)
                    argv = (*step.argv, "--offline") if step.name == "install" else step.argv
                    result = await self.cli.call(
                        "exec",
                        "--user",
                        f"{uid}:{uid}",
                        name,
                        *argv,
                        deadline_seconds=limits.wall_time_seconds,
                        output_limit=limits.log_bytes,
                    )
                    if result.code:
                        raise SetupFailure(f"{step.name}_failed")
            await phase("readiness")
            # The probe runs inside the workload network, never against host or caller URLs.
            probe = (
                "const http=require('node:http');setTimeout(()=>process.exit(2),1500);"
                f"http.get({{hostname:'127.0.0.1',port:{request.port},"
                f"path:{json.dumps(request.health_check_path)}}},"
                "r=>{r.resume();process.exit(r.statusCode===200?0:2)})"
                ".on('error',()=>process.exit(2));"
            )
            for _ in range(20):
                result = await self.cli.call(
                    "exec", "--user", f"{uid}:{uid}", name, "node", "-e", probe, deadline_seconds=5
                )
                if result.code == 0:
                    break
                await asyncio.sleep(0.5)
            else:
                raise SetupFailure("readiness_failed")
            yield name
        except ProcessLimit as exc:
            raise SetupFailure("command_output_limit") from exc
        finally:
            cleanup = asyncio.create_task(self.cli.call("rm", "--force", name, deadline_seconds=15))
            try:
                result = await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                result = await cleanup
                if result.code:
                    raise CleanupFailure("cleanup_unconfirmed") from None
                raise
            if result.code:
                raise CleanupFailure("cleanup_unconfirmed")

    async def prepare(
        self, request: SandboxRunRequest, source: SourceSnapshot, phase: PhaseSink
    ) -> None:
        async with self.application(request, source, phase):
            pass
