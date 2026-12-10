"""Run only trusted smoke templates in a separate, offline test container."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from testatlas.domain.run_plan import SavedRunPlan
from testatlas.sandbox.contracts import SandboxRunRequest
from testatlas.sandbox.docker_setup import CleanupFailure, DockerSetupBackend, _canonical_image
from testatlas.sandbox.evidence import ExecutionBundle, validate_evidence
from testatlas.services.hosted_suite import hosted_suite_tar


class RunnerPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    image_ref: str = Field(
        pattern=r"^[a-z0-9.-]+(?::[0-9]{1,5})?(?:/[a-z0-9._-]+)+@sha256:[0-9a-f]{64}$"
    )
    seccomp_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    apparmor_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    run_uid: int = Field(default=10001, ge=10000, le=65534)


class DockerExecutionBackend:
    async def daemon_identity(self):
        return await self.setup.daemon_identity()

    supports_credentials = True

    def __init__(
        self,
        setup: DockerSetupBackend,
        runner: RunnerPolicy,
        seccomp: Path,
        apparmor: Path,
        apparmor_name: str,
    ) -> None:
        self.setup, self.runner = setup, runner
        self.seccomp, self.apparmor, self.apparmor_name = seccomp, apparmor, apparmor_name

    async def execute(
        self, request: SandboxRunRequest, source, plan: SavedRunPlan, phase, *, credentials=None
    ) -> ExecutionBundle:
        from testatlas.sandbox.docker_setup import DockerProfiles, SetupFailure

        if credentials is not None:
            credentials.bind(plan)

        if (
            request.commit_sha != plan.inventory.commit_sha
            or request.repository != plan.inventory.repository
        ):
            raise SetupFailure("suite_identity_mismatch")
        # Reuse profile validation, without changing the app's execution request or policy.
        security = request.security.model_copy(
            update={
                "seccomp_profile_digest": self.runner.seccomp_digest,
                "mandatory_lsm_profile_digest": self.runner.apparmor_digest,
            }
        )
        DockerProfiles(self.seccomp, self.apparmor, self.apparmor_name).validate(
            request.model_copy(update={"security": security})
        )
        image = json.loads(await self.setup._checked("image", "inspect", self.runner.image_ref))[0]
        if (
            image.get("Config", {}).get("Volumes")
            or (image.get("Os"), image.get("Architecture"))
            != tuple(request.security.platform.split("/"))
            or _canonical_image(self.runner.image_ref)
            not in {_canonical_image(ref) for ref in image.get("RepoDigests", [])}
        ):
            raise SetupFailure("runner_image_invalid")
        async with self.setup.application(request, source, phase) as app_name:
            return await self._test(request, app_name, plan, phase, credentials=credentials)

    async def _test(self, request, app_name, plan, phase, *, credentials=None) -> ExecutionBundle:
        cli = self.setup.cli
        name = f"testatlas-tests-{request.run_id.hex}"
        uid, limits = self.runner.run_uid, request.limits
        expires = datetime.now(UTC) + timedelta(seconds=limits.wall_time_seconds)
        watchdog = f"import time;time.sleep({limits.wall_time_seconds})"
        args = (
            "create",
            "--name",
            name,
            "--label",
            "testatlas.kind=runner",
            "--label",
            f"testatlas.attempt={request.run_id}",
            "--label",
            f"testatlas.expires={expires.isoformat()}",
            "--pull=never",
            "--platform",
            request.security.platform,
            "--network",
            f"container:{app_name}",
            "--ipc=private",
            "--read-only",
            "--cap-drop=ALL",
            "--init",
            "--user",
            f"{uid + 1}:{uid + 1}",
            "--security-opt",
            "no-new-privileges=true",
            "--security-opt",
            f"seccomp={self.seccomp.resolve()}",
            "--security-opt",
            f"apparmor={self.apparmor_name}",
            "--memory",
            f"{limits.memory_mib}m",
            "--memory-swap",
            f"{limits.memory_mib}m",
            "--cpus",
            str(limits.cpu_millis / 1000),
            "--pids-limit",
            str(limits.pids_limit),
            "--shm-size=256m",
            "--ulimit",
            f"nofile={limits.open_files_limit}:{limits.open_files_limit}",
            "--ulimit",
            "core=0:0",
            "--log-driver=none",
            "--stop-timeout=2",
            "--tmpfs",
            f"/suite:rw,nosuid,nodev,size=16777216,uid={uid},gid={uid}",
            "--tmpfs",
            f"/evidence:rw,nosuid,nodev,noexec,size={limits.total_artifact_bytes},uid={uid},gid={uid}",
            "--tmpfs",
            f"/tmp:rw,nosuid,nodev,size=268435456,uid={uid},gid={uid}",
            "--workdir=/suite",
            "--env",
            "HOME=/tmp",
            "--env",
            "PYTHONDONTWRITEBYTECODE=1",
            "--env",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1",
            "--env",
            "TESTATLAS_EVIDENCE_DIR=/evidence",
            "--env",
            "TESTATLAS_CREDENTIALS_FILE=/suite/credentials.json",
            "--env",
            f"TESTATLAS_TARGET_URL=http://127.0.0.1:{request.port}",
            "--entrypoint=python",
            self.runner.image_ref,
            "-c",
            watchdog,
        )
        try:
            await phase("testing")
            await self.setup._checked(*args)
            await self.setup._checked("start", name)
            await self.setup._checked(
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
                input_bytes=hosted_suite_tar(
                    plan, request.run_id, restricted=credentials is not None
                ),
            )
            if credentials is not None:
                await self.setup._checked(
                    "exec",
                    "--user",
                    f"{uid}:{uid}",
                    "-i",
                    name,
                    "python",
                    "-c",
                    "import os,sys;f=os.fdopen(os.open('/suite/credentials.json',"
                    "os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb');"
                    "f.write(sys.stdin.buffer.read());f.close()",
                    input_bytes=credentials.runner_bytes(),
                )
            result = await cli.call(
                "exec",
                "--user",
                f"{uid}:{uid}",
                name,
                "python",
                "-m",
                "pytest",
                "-c",
                "/suite/pytest.ini",
                "--rootdir=/suite",
                "-p",
                "no:cacheprovider",
                "/suite/test_smoke.py",
                "-q",
                deadline_seconds=limits.wall_time_seconds,
                output_limit=limits.log_bytes,
            )
            await phase("collecting")
            archive = await self.setup._checked(
                "exec",
                "--user",
                f"{uid}:{uid}",
                name,
                "tar",
                "-c",
                "-f",
                "-",
                "-C",
                "/evidence",
                ".",
                output_limit=limits.total_artifact_bytes + 128 * 1024,
            )
            return validate_evidence(
                archive,
                plan,
                result.code,
                limits.total_artifact_bytes,
                request.run_id,
                restricted=credentials is not None,
            )
        finally:
            task = asyncio.create_task(cli.call("rm", "--force", name, deadline_seconds=15))
            try:
                result = await asyncio.shield(task)
            except asyncio.CancelledError:
                result = await task
                if result.code:
                    raise CleanupFailure("runner_cleanup_unconfirmed") from None
                raise
            if result.code:
                raise CleanupFailure("runner_cleanup_unconfirmed")
