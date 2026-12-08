"""Bounded argv-only Docker CLI calls. Never run a repository command on the host."""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
from dataclasses import dataclass


class ProcessLimit(RuntimeError):
    pass


@dataclass(frozen=True)
class CommandResult:
    code: int
    stdout: bytes
    stderr: bytes = b""


class DockerCLI:
    def __init__(self, executable: str = "docker") -> None:
        self.executable = shutil.which(executable) or executable

    async def call(
        self,
        *args: str,
        input_bytes: bytes | None = None,
        deadline_seconds: float = 30,
        output_limit: int = 64 * 1024,
    ) -> CommandResult:
        # Empty Docker config prevents client proxy/auth settings from entering workloads.
        # Only a dedicated local daemon is supported; no host credentials or context variables.
        host = os.environ.get("DOCKER_HOST", "unix:///var/run/docker.sock")
        if not host.startswith("unix:///"):
            raise ProcessLimit("local_docker_daemon_required")
        with tempfile.TemporaryDirectory(prefix="testatlas-docker-") as config_dir:
            environment = {"PATH": os.defpath, "DOCKER_CONFIG": config_dir, "DOCKER_HOST": host}
            proc = await asyncio.create_subprocess_exec(
                self.executable,
                *args,
                env=environment,
                stdin=asyncio.subprocess.PIPE
                if input_bytes is not None
                else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            bytes_read = 0

            async def read(stream):
                nonlocal bytes_read
                body = bytearray()
                while chunk := await stream.read(8192):
                    if bytes_read + len(chunk) > output_limit:
                        raise ProcessLimit("command_output_limit")
                    bytes_read += len(chunk)
                    body.extend(chunk)
                return bytes(body)

            async def write():
                if input_bytes is not None:
                    try:
                        proc.stdin.write(input_bytes)
                        await proc.stdin.drain()
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    finally:
                        proc.stdin.close()

            tasks = [
                asyncio.create_task(read(proc.stdout)),
                asyncio.create_task(read(proc.stderr)),
                asyncio.create_task(write()),
            ]
            try:
                async with asyncio.timeout(deadline_seconds):
                    stdout, stderr, _ = await asyncio.gather(*tasks)
                    code = await proc.wait()
                return CommandResult(code, stdout, stderr)
            finally:
                if proc.returncode is None:
                    proc.kill()
                await proc.wait()
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
