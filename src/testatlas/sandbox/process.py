"""Bounded argv-only Docker CLI calls. Never run a repository command on the host."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass


class ProcessLimit(RuntimeError):
    pass


@dataclass(frozen=True)
class CommandResult:
    code: int
    stdout: bytes


class DockerCLI:
    def __init__(self, executable: str = "docker") -> None:
        self.executable = executable

    async def call(
        self,
        *args: str,
        input_bytes: bytes | None = None,
        deadline_seconds: float = 30,
        output_limit: int = 64 * 1024,
    ) -> CommandResult:
        proc = await asyncio.create_subprocess_exec(
            self.executable,
            *args,
            stdin=asyncio.subprocess.PIPE
            if input_bytes is not None
            else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        async def read(stream):
            body = bytearray()
            while chunk := await stream.read(8192):
                if len(body) + len(chunk) > output_limit:
                    raise ProcessLimit("command_output_limit")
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
                stdout, _, _ = await asyncio.gather(*tasks)
                code = await proc.wait()
            return CommandResult(code, stdout)
        finally:
            if proc.returncode is None:
                proc.kill()
            await proc.wait()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
