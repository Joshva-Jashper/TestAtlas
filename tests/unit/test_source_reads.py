import asyncio
import base64
import hashlib

import httpx
import pytest

from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.services.github_metadata import GitHubMetadataClient, GitHubUpstreamUnavailable

SHA = "a" * 40
REPO = GitHubRepositoryRef("example", "shop")


def metadata(raw=b"export default 'test';"):
    return {
        "type": "file",
        "path": "app/page.tsx",
        "encoding": "base64",
        "content": base64.b64encode(raw).decode(),
        "sha": hashlib.sha1(
            b"blob " + str(len(raw)).encode() + b"\0" + raw, usedforsecurity=False
        ).hexdigest(),
    }


def read(payload, status=200, path="app/page.tsx", sha=SHA):
    async def run():
        def handle(request):
            assert request.url.host == "api.github.com"
            assert request.url.params["ref"] == SHA
            assert request.url.path == "/repos/example/shop/contents/app/page.tsx"
            return httpx.Response(status, json=payload)

        async with httpx.AsyncClient(
            base_url="https://api.github.com", transport=httpx.MockTransport(handle)
        ) as http:
            return await GitHubMetadataClient(http).read_source_file(REPO, sha, path)

    return asyncio.run(run())


def test_source_reads_pinned_and_content_integrity_checked():
    assert read(metadata()) == "export default 'test';"
    assert read({}, status=404) is None
    assert read(metadata(b"binary\0text")) is None
    assert read(metadata(b"x" * (24 * 1024 + 1))) is None


@pytest.mark.parametrize(
    "changes",
    [
        {"type": "symlink"},
        {"path": "other.tsx"},
        {"encoding": "text"},
        {"content": 1},
        {"content": "!!!!"},
        {"sha": "b" * 40},
    ],
)
def test_source_metadata_mismatch_rejected(changes):
    with pytest.raises(GitHubUpstreamUnavailable):
        read({**metadata(), **changes})
    with pytest.raises(GitHubUpstreamUnavailable):
        read(metadata(b"\xff"))


@pytest.mark.parametrize(
    "path,sha", [(".env", SHA), ("../readme.md", SHA), ("app/page.tsx", "main")]
)
def test_source_path_and_ref_validated_before_network(path, sha):
    with pytest.raises(ValueError):
        read({}, path=path, sha=sha)
