"""One-shot authenticated Git data checkout; credentials never enter the source TAR."""

import asyncio
import base64
import binascii
import hashlib
import io
import re
import tarfile
from pathlib import PurePosixPath

from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.sandbox.source import SourceRejected, SourceSnapshot
from testatlas.services.github_metadata import (
    MAX_TREE_BYTES,
    MAX_TREE_ENTRIES,
    GitHubRateLimited,
    GitHubUpstreamUnavailable,
    RepositoryUnavailable,
    read_in_parallel,
)
from testatlas.services.private_github import credentialed_client

MAX_PRIVATE_FILES = 256
MAX_PRIVATE_FILE_BYTES = 2 * 1024**2
MAX_PRIVATE_SOURCE_BYTES = 16 * 1024**2


def object_sha(kind, data):
    return hashlib.sha1(
        kind.encode() + b" " + str(len(data)).encode() + b"\0" + data, usedforsecurity=False
    ).hexdigest()


def require_sha(value):
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{40}", value) is None:
        raise SourceRejected("private_source_invalid")
    return value


def verified_entries(response, root_sha):
    if response.get("sha") != root_sha or response.get("truncated") is not False:
        raise SourceRejected("private_source_tree_invalid")
    entries = response.get("tree")
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_TREE_ENTRIES:
        raise SourceRejected("source_entry_limit")
    by_path = {}
    total = 0
    for entry in entries:
        if not isinstance(entry, dict):
            raise SourceRejected("private_source_tree_invalid")
        path = entry.get("path")
        if (
            not isinstance(path, str)
            or len(path) > 1024
            or not path
            or "\\" in path
            or any(ord(c) < 32 or ord(c) == 127 for c in path)
            or any(p in {"", ".", "..", ".git"} for p in path.split("/"))
            or str(PurePosixPath(path)) != path
            or path in by_path
        ):
            raise SourceRejected("source_path_invalid")
        require_sha(entry.get("sha"))
        mode = entry.get("mode")
        if (mode, entry.get("type")) not in {
            ("040000", "tree"),
            ("100644", "blob"),
            ("100755", "blob"),
        }:
            raise SourceRejected("source_special_file")
        if mode != "040000":
            size = entry.get("size")
            if type(size) is not int or not 0 <= size <= MAX_PRIVATE_FILE_BYTES:
                raise SourceRejected("source_size_limit")
            total += size
        by_path[path] = entry
    files = [e for e in entries if e["type"] == "blob"]
    if not 1 <= len(files) <= MAX_PRIVATE_FILES or total > MAX_PRIVATE_SOURCE_BYTES:
        raise SourceRejected("source_size_limit")
    children = {"": []}
    for path, entry in by_path.items():
        parent = path.rpartition("/")[0]
        if parent and (parent not in by_path or by_path[parent]["type"] != "tree"):
            raise SourceRejected("private_source_tree_invalid")
        children.setdefault(parent, []).append(entry)
        if entry["type"] == "tree":
            children.setdefault(path, [])
    for directory, items in children.items():
        items.sort(
            key=lambda e: (
                e["path"].rsplit("/", 1)[-1].encode() + (b"/" if e["type"] == "tree" else b"")
            )
        )
        body = b"".join(
            e["mode"].lstrip("0").encode()
            + b" "
            + e["path"].rsplit("/", 1)[-1].encode()
            + b"\0"
            + bytes.fromhex(e["sha"])
            for e in items
        )
        expected = by_path[directory]["sha"] if directory else root_sha
        if object_sha("tree", body) != expected:
            raise SourceRejected("private_source_tree_invalid")
    return sorted(files, key=lambda e: e["path"])


class PrivateGitHubSource:
    def __init__(self, plan, access, *, transport=None):
        self.repository = plan.inventory.repository
        self.commit_sha = plan.inventory.commit_sha
        self._access = access
        self.transport = transport

    def matches(self, plan):
        return (
            plan.repository_access == "private"
            and self._access is not None
            and plan.inventory.repository == self.repository
            and plan.inventory.commit_sha == self.commit_sha
        )

    def discard(self):
        self._access = None

    async def fetch(self, request):
        access, self._access = self._access, None
        if access is None or (request.repository, request.commit_sha) != (
            self.repository,
            self.commit_sha,
        ):
            raise SourceRejected("private_source_binding_invalid")
        try:
            async with asyncio.timeout(30):
                repository = GitHubRepositoryRef(*self.repository.split("/"))
                async with credentialed_client(
                    repository, access, transport=self.transport
                ) as client:
                    prefix = f"/repos/{self.repository}/git"
                    commit = await client._get_json(
                        f"{prefix}/commits/{self.commit_sha}", max_bytes=256 * 1024
                    )
                    if commit.get("sha") != self.commit_sha:
                        raise SourceRejected("private_source_commit_invalid")
                    root = require_sha(commit["tree"]["sha"])
                    tree = await client._get_json(
                        f"{prefix}/trees/{root}",
                        params={"recursive": "1"},
                        max_bytes=MAX_TREE_BYTES,
                    )
                    files = verified_entries(tree, root)
                    gate = asyncio.Semaphore(4)

                    async def read(entry):
                        async with gate:
                            blob = await client._get_json(
                                f"{prefix}/blobs/{entry['sha']}", max_bytes=3 * 1024**2
                            )
                        if blob.get("encoding") != "base64" or not isinstance(
                            blob.get("content"), str
                        ):
                            raise SourceRejected("private_source_blob_invalid")
                        content = base64.b64decode("".join(blob["content"].split()), validate=True)
                        if (
                            blob.get("sha") != entry["sha"]
                            or blob.get("size") != len(content)
                            or len(content) != entry["size"]
                            or object_sha("blob", content) != entry["sha"]
                            or access.github_token.get_secret_value().encode() in content
                        ):
                            raise SourceRejected("private_source_blob_invalid")
                        return content

                    contents = await read_in_parallel(*(read(e) for e in files))
                output = io.BytesIO()
                with tarfile.open(fileobj=output, mode="w") as archive:
                    for entry, content in zip(files, contents, strict=True):
                        info = tarfile.TarInfo(entry["path"])
                        info.size = len(content)
                        info.mode = int(entry["mode"], 8) & 0o777
                        info.uid = info.gid = request.security.run_uid
                        archive.addfile(info, io.BytesIO(content))
                return SourceSnapshot(self.repository, self.commit_sha, output.getvalue())
        except RepositoryUnavailable:
            raise SourceRejected("private_source_unauthorized") from None
        except GitHubRateLimited:
            raise SourceRejected("private_source_rate_limited") from None
        except TimeoutError:
            raise SourceRejected("private_source_deadline") from None
        except GitHubUpstreamUnavailable:
            raise SourceRejected("private_source_unavailable") from None
        except (KeyError, TypeError, ValueError, AttributeError, binascii.Error) as exc:
            if isinstance(exc, SourceRejected):
                raise
            raise SourceRejected("private_source_invalid") from None
        finally:
            access = None
