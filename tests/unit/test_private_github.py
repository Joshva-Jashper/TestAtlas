import base64
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.services.github_metadata import GitHubRootEntry, GitHubUpstreamUnavailable
from testatlas.services.private_github import (
    CredentialedGitHubClient,
    PrivateGitHubAccess,
    private_client,
)

TOKEN = "github_pat_" + "t" * 70
REPO = GitHubRepositoryRef("example", "vault")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    [
        "https://outside.example/repos/example/vault",
        "http://api.github.com/repos/example/vault",
        "https://api.github.com:444/repos/example/vault",
        "https://u:p@api.github.com/repos/example/vault",
        "/repos/example/other",
        "/repos/example/vault-extra",
        "/user",
        "/repos/example/vault/../other",
        "/repos/example/vault/contents/%2e%2e/file",
        "/repos/example/vault/contents/%252e%252e/file",
        "/repos/example/vault/contents/a\\b",
        "/repos/example/vault/contents/%2525252525",
        "/repos/example/vault/contents/" + TOKEN,
    ],
)
async def test_scope_rejections_happen_before_any_credentialed_network_call(path):
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(
        base_url="https://api.github.com", trust_env=False, transport=httpx.MockTransport(handle)
    ) as http:
        client = CredentialedGitHubClient(http, REPO, SecretStr(TOKEN))
        with pytest.raises(GitHubUpstreamUnavailable, match="scope"):
            await client._get_json(path, max_bytes=1024)
    assert not requests


@pytest.mark.asyncio
@pytest.mark.parametrize("decoded", [False, True])
async def test_credentials_echoed_in_json_or_base64_source_are_rejected(decoded):
    def handle(request):
        return httpx.Response(
            200,
            json=(
                {"encoding": "base64", "content": base64.b64encode(TOKEN.encode()).decode()}
                if decoded
                else {"description": TOKEN}
            ),
        )

    async with httpx.AsyncClient(
        base_url="https://api.github.com", trust_env=False, transport=httpx.MockTransport(handle)
    ) as http:
        client = CredentialedGitHubClient(http, REPO, SecretStr(TOKEN))
        with pytest.raises(GitHubUpstreamUnavailable, match="credential-bearing"):
            if decoded:
                await client._read_root_file(
                    repository=REPO,
                    commit_sha="a" * 40,
                    entry=GitHubRootEntry(
                        name="package.json", path="package.json", type="file", size=100
                    ),
                    max_file_bytes=4096,
                )
            else:
                await client._get_json("/repos/example/vault", max_bytes=1024)


@pytest.mark.asyncio
async def test_repository_identity_is_bound_and_private_client_closes_on_success_and_error():
    def handle(request):
        return httpx.Response(
            200,
            json={
                "id": 1,
                "name": "other",
                "full_name": "example/other",
                "html_url": "https://github.com/example/other",
                "private": True,
                "default_branch": "main",
                "size": 1,
            },
        )

    async with httpx.AsyncClient(
        base_url="https://api.github.com", headers={"User-Agent": "test"}, trust_env=False
    ) as public:
        request = SimpleNamespace(
            app=SimpleNamespace(
                state=SimpleNamespace(
                    github_http_client=public, github_transport=httpx.MockTransport(handle)
                )
            )
        )
        access = PrivateGitHubAccess(github_token=TOKEN, allow_private_source=True)
        assert TOKEN not in repr(access) and TOKEN not in access.model_dump_json()
        for fail in (False, True):
            try:
                async with private_client(request, REPO, access) as client:
                    http = client._client
                    assert http.headers["Authorization"] == "Bearer " + TOKEN
                    assert http.trust_env is False and http.follow_redirects is False
                    with pytest.raises(GitHubUpstreamUnavailable, match="identity"):
                        await client.inspect(REPO)
                    if fail:
                        raise RuntimeError("fixture")
            except RuntimeError:
                pass
            assert http.is_closed and "Authorization" not in http.headers
            assert "Authorization" not in public.headers and not public.is_closed


def test_public_plans_keep_legacy_serialization():
    from test_execution import mixed_plan

    from testatlas.domain.run_plan import SavedRunPlan

    plan = mixed_plan()
    assert plan.repository_access == "public" and "repository_access" not in plan.model_dump_json()
    assert SavedRunPlan.model_validate_json(plan.model_dump_json()).repository_access == "public"


@pytest.mark.asyncio
async def test_failed_or_cancelled_reads_join_all_request_scoped_siblings():
    import asyncio

    from testatlas.services.github_metadata import RepositoryUnavailable, read_in_parallel

    closed = []
    started = asyncio.Event()

    async def waiting():
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            closed.append(True)

    async def fail():
        await started.wait()
        raise RepositoryUnavailable("fixture")

    with pytest.raises(RepositoryUnavailable):
        await read_in_parallel(waiting(), fail())
    assert closed == [True]
    closed.clear()
    started.clear()
    task = asyncio.create_task(read_in_parallel(waiting(), waiting()))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert closed == [True, True]


@pytest.mark.asyncio
async def test_credentials_in_query_values_or_escaped_json_are_never_sent_or_returned():
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(
        base_url="https://api.github.com", trust_env=False, transport=httpx.MockTransport(handle)
    ) as http:
        client = CredentialedGitHubClient(http, REPO, SecretStr(TOKEN))
        with pytest.raises(GitHubUpstreamUnavailable, match="scope"):
            await client._get_json(
                "/repos/example/vault/commits", params={"sha": TOKEN}, max_bytes=1024
            )
        quoted = 'request-token-with-quote-"-fixture'
        client = CredentialedGitHubClient(http, REPO, SecretStr(quoted))
        with pytest.raises(GitHubUpstreamUnavailable, match="credential-bearing"):
            client._clean({"nested": [{"description": quoted}]})
        with pytest.raises(GitHubUpstreamUnavailable, match="scope"):
            await client._get_json(
                "/repos/example/vault/commits", params={"sha": quoted}, max_bytes=1024
            )
    assert requests == []


@pytest.mark.asyncio
async def test_public_client_never_picks_up_ambient_netrc_credentials(tmp_path, monkeypatch):
    from testatlas.services.github_metadata import build_github_http_client

    netrc = tmp_path / "github-test.netrc"
    netrc.write_text("machine api.github.com login fixture password private-netrc-fixture\n")
    netrc.chmod(0o600)
    monkeypatch.setenv("NETRC", str(netrc))
    seen = []

    def handle(request):
        seen.append(request)
        return httpx.Response(200, json={})

    async with build_github_http_client(
        timeout_seconds=2, user_agent="fixture", transport=httpx.MockTransport(handle)
    ) as client:
        assert client.trust_env is False
        await client.get("/repos/example/vault")
    assert len(seen) == 1 and "Authorization" not in seen[0].headers
