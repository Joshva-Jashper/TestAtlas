"""Bounded public GitHub snapshots. Never extract repository files on the host."""

from __future__ import annotations

import io
import stat
import tarfile
import zipfile
from dataclasses import dataclass
from hashlib import sha256
from pathlib import PurePosixPath

import httpx

from testatlas.sandbox.contracts import SandboxRunRequest

MAX_ARCHIVE_BYTES = 20 * 1024**2
MAX_SOURCE_BYTES = 64 * 1024**2
MAX_SOURCE_FILES = 5000


class SourceRejected(ValueError):
    """Snapshot is unavailable, unsafe, or exceeds the bounded source profile."""


@dataclass(frozen=True)
class SourceSnapshot:
    repository: str
    commit_sha: str
    tar_bytes: bytes

    @property
    def sha256(self) -> str:
        return sha256(self.tar_bytes).hexdigest()


def normalize_archive(data: bytes, request: SandboxRunRequest) -> SourceSnapshot:
    """Validate a GitHub archive and repack regular files only, with fixed ownership/modes."""
    if len(data) > MAX_ARCHIVE_BYTES:
        raise SourceRejected("source_archive_limit")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if not entries or len(entries) > MAX_SOURCE_FILES:
                raise SourceRejected("source_entry_limit")
            prefix = f"{request.repository.split('/')[1]}-{request.commit_sha}"
            seen: set[str] = set()
            total = 0
            output = io.BytesIO()
            with tarfile.open(fileobj=output, mode="w") as tar:
                for entry in entries:
                    name = entry.filename.rstrip("/")
                    parts = name.split("/")
                    if (
                        parts[0].casefold() != prefix.casefold()
                        or name.startswith("/")
                        or "\\" in name
                        or any(part in {"", ".", "..", ".git"} for part in parts)
                        or any(ord(char) < 32 or ord(char) == 127 for char in name)
                        or len(name) > 1200
                    ):
                        raise SourceRejected("source_path_invalid")
                    mode = entry.external_attr >> 16
                    if stat.S_IFMT(mode) not in {0, stat.S_IFREG, stat.S_IFDIR}:
                        raise SourceRejected("source_special_file")
                    if len(parts) == 1 and entry.is_dir():
                        continue
                    path = "/".join(parts[1:])
                    if not path or path in seen or str(PurePosixPath(path)) != path:
                        raise SourceRejected("source_path_invalid")
                    seen.add(path)
                    if entry.is_dir():
                        continue
                    total += entry.file_size
                    if total > MAX_SOURCE_BYTES:
                        raise SourceRejected("source_size_limit")
                    with archive.open(entry) as member:
                        content = member.read(MAX_SOURCE_BYTES + 1)
                    if len(content) != entry.file_size or len(content) > MAX_SOURCE_BYTES:
                        raise SourceRejected("source_size_invalid")
                    info = tarfile.TarInfo(path)
                    info.size = len(content)
                    info.mode = 0o755 if mode & 0o111 else 0o644
                    info.uid = info.gid = request.security.run_uid
                    tar.addfile(info, io.BytesIO(content))
            return SourceSnapshot(request.repository, request.commit_sha, output.getvalue())
    except (zipfile.BadZipFile, RuntimeError, OSError, EOFError, NotImplementedError) as exc:
        raise SourceRejected("source_archive_invalid") from exc


class GitHubSource:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.transport = transport

    async def fetch(self, request: SandboxRunRequest) -> SourceSnapshot:
        # Fixed origin and full commit path; no caller URL, redirects, tokens, or netrc.
        url = f"https://codeload.github.com/{request.repository}/zip/{request.commit_sha}"
        async with httpx.AsyncClient(
            timeout=20, follow_redirects=False, trust_env=False, transport=self.transport
        ) as client:
            try:
                async with client.stream("GET", url) as response:
                    if response.status_code != 200:
                        raise SourceRejected("source_unavailable")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > MAX_ARCHIVE_BYTES:
                            raise SourceRejected("source_archive_limit")
                        body.extend(chunk)
            except httpx.HTTPError as exc:
                raise SourceRejected("source_unavailable") from exc
        return normalize_archive(bytes(body), request)
