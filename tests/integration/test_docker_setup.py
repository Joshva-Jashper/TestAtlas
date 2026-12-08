"""Opt-in real Docker checks using only the controlled zero-dependency Node fixture."""

import asyncio
import io
import json
import os
import tarfile
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest

from testatlas.sandbox.contracts import (
    SandboxLimits,
    SandboxRunRequest,
    SandboxSecurityPolicy,
    SandboxStep,
)
from testatlas.sandbox.docker_setup import DockerProfiles, DockerSetupBackend, SetupFailure
from testatlas.sandbox.process import DockerCLI
from testatlas.sandbox.source import SourceSnapshot

pytestmark = pytest.mark.skipif(
    not os.environ.get("TESTATLAS_DOCKER_FIXTURE_IMAGE"),
    reason="Opt-in dedicated Docker worker required",
)


class FixtureCLI(DockerCLI):
    async def call(self, *args, **kwargs):
        result = await super().call(*args, **kwargs)
        if result.code:
            # Controlled fixture diagnostics only. Production never persists raw workload output.
            print(
                "Fixture Docker command failed:",
                args[:2],
                result.code,
                result.stderr.decode(errors="replace")[:4000],
                result.stdout.decode(errors="replace")[-8000:],
            )
        return result


async def fixture(tmp_path, *, fail_build=False, never_ready=False, server_source=None):
    image = os.environ["TESTATLAS_DOCKER_FIXTURE_IMAGE"]
    seccomp = Path(os.environ["TESTATLAS_DOCKER_SECCOMP"])
    apparmor = Path(__file__).parents[1] / "fixtures/preflight.apparmor"
    profiles = DockerProfiles(seccomp, apparmor, "testatlas-preflight-fixture")
    cli = FixtureCLI()
    version = await cli.call(
        "run", "--rm", "--network=none", "--read-only", image, "node", "--version"
    )
    assert version.code == 0
    seccomp_bytes, apparmor_bytes = await asyncio.gather(
        asyncio.to_thread(seccomp.read_bytes), asyncio.to_thread(apparmor.read_bytes)
    )
    security = SandboxSecurityPolicy(
        image_ref=image,
        platform="linux/amd64",
        run_uid=10001,
        seccomp_profile_digest="sha256:" + sha256(seccomp_bytes).hexdigest(),
        mandatory_lsm_profile_digest="sha256:" + sha256(apparmor_bytes).hexdigest(),
    )
    req = SandboxRunRequest(
        run_id=uuid4(),
        repository="testatlas/fixture",
        commit_sha="a" * 40,
        runtime="node",
        runtime_version=version.stdout.decode().strip().removeprefix("v"),
        profile="node-npm-vite",
        port=3000,
        health_check_path="/",
        security=security,
        limits=SandboxLimits(wall_time_seconds=60),
        steps=(
            SandboxStep(name="install", argv=("npm", "ci"), provenance="package-lock.json"),
            SandboxStep(
                name="build", argv=("npm", "run", "build"), provenance="package.json#scripts.build"
            ),
            SandboxStep(
                name="start", argv=("npm", "run", "start"), provenance="package.json#scripts.start"
            ),
        ),
    )
    # Exercises install/build/start independently of Vite discovery. No third-party dependencies.
    manifest = {
        "name": "testatlas-fixture",
        "version": "1.0.0",
        "scripts": {
            "build": "node verify.cjs" if not fail_build else "node -e 'process.exit(9)'",
            "start": "node server.cjs",
        },
    }
    verify = """
const fs = require('node:fs');
if (process.getuid() === 0 || process.env.TESTATLAS_PLATFORM_SECRET) process.exit(10);
try { fs.writeFileSync('/etc/testatlas-must-not-write', 'x'); process.exit(11); } catch {}
if (process.env.npm_config_offline !== 'true') process.exit(12);
// The workload has only loopback. Even cloud-metadata traffic must be unreachable.
const net = require('node:net');
const socket = net.connect({host:'169.254.169.254',port:80});
socket.on('connect',()=>process.exit(13));
socket.on('error',()=>process.exit(0));
setTimeout(()=>process.exit(14),2000);
"""
    server = (
        "setInterval(()=>{},1000)"
        if never_ready
        else "require('node:http').createServer((q,r)=>r.end('ready')).listen(3000,'127.0.0.1')"
    )
    if server_source is not None:
        server = server_source
    files = {
        "package.json": json.dumps(manifest),
        "package-lock.json": json.dumps(
            {
                "name": "testatlas-fixture",
                "version": "1.0.0",
                "lockfileVersion": 3,
                "packages": {"": {"name": "testatlas-fixture", "version": "1.0.0"}},
            }
        ),
        "verify.cjs": verify,
        "server.cjs": server,
    }
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        for name, text in files.items():
            data = text.encode()
            member = tarfile.TarInfo(name)
            member.size, member.mode = len(data), 0o644
            archive.addfile(member, io.BytesIO(data))
    return (
        DockerSetupBackend(profiles, cli),
        req,
        SourceSnapshot(req.repository, req.commit_sha, output.getvalue()),
    )


async def assert_removed(backend, request):
    result = await backend.cli.call(
        "ps",
        "--all",
        "--filter",
        f"name=^/testatlas-setup-{request.run_id.hex}$",
        "--format",
        "{{.Names}}",
    )
    assert result.code == 0 and not result.stdout.strip()


@pytest.mark.asyncio
async def test_real_offline_setup_readiness_and_cleanup(tmp_path, monkeypatch):
    monkeypatch.setenv("TESTATLAS_PLATFORM_SECRET", "must-not-enter-workload")
    backend, req, source = await fixture(tmp_path)
    phases = []

    async def phase(name):
        phases.append(name)

    await backend.prepare(req, source, phase)
    assert phases == ["provisioning", "runtime", "install", "build", "starting", "readiness"]
    await assert_removed(backend, req)


@pytest.mark.asyncio
async def test_real_build_failure_cleans_up(tmp_path):
    backend, req, source = await fixture(tmp_path, fail_build=True)

    async def phase(name):
        pass

    with pytest.raises(SetupFailure, match="build_failed"):
        await backend.prepare(req, source, phase)
    await assert_removed(backend, req)


@pytest.mark.asyncio
async def test_real_cancelled_startup_cleans_up(tmp_path):
    backend, req, source = await fixture(tmp_path, never_ready=True)
    readiness = asyncio.Event()

    async def phase(name):
        if name == "readiness":
            readiness.set()

    task = asyncio.create_task(backend.prepare(req, source, phase))
    try:
        waiter = asyncio.create_task(readiness.wait())
        done, _ = await asyncio.wait(
            {task, waiter}, timeout=40, return_when=asyncio.FIRST_COMPLETED
        )
        waiter.cancel()
        await asyncio.gather(waiter, return_exceptions=True)
        if task in done:
            await task  # Report setup failures immediately instead of an unrelated wait timeout.
        assert readiness.is_set(), "Preflight did not reach readiness before the fixture deadline"
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    await assert_removed(backend, req)
