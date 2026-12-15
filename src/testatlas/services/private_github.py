"""Request-only GitHub access constrained to one repository and the fixed API origin."""

from contextlib import asynccontextmanager
from urllib.parse import unquote

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from testatlas.services.github_metadata import (
    GITHUB_API_BASE_URL,
    GitHubMetadataClient,
    GitHubUpstreamUnavailable,
    RepositoryUnavailable,
)


class PrivateGitHubAccess(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)
    github_token: SecretStr = Field(min_length=20, max_length=512, exclude=True, repr=False)
    allow_private_source: bool = Field(strict=True)

    @field_validator("github_token")
    @classmethod
    def supported_token(cls, value):
        raw = value.get_secret_value()
        if not raw.isascii() or any(c.isspace() or not c.isprintable() for c in raw):
            raise ValueError("GitHub credential exceeds the supported header profile.")
        return value

    @field_validator("allow_private_source")
    @classmethod
    def require_consent(cls, value):
        if value is not True:
            raise ValueError("Explicit private-source access consent is required.")
        return value


class PrivateRepositoryRequest(PrivateGitHubAccess):
    repository_url: str = Field(min_length=1, max_length=2048)


class CredentialedGitHubClient(GitHubMetadataClient):
    def __init__(self, client, repository, credential):
        super().__init__(client, allow_private=True)
        self.repository, self.credential = repository, credential

    def _clean(self, value):
        pending = [value]
        token = self.credential.get_secret_value()
        while pending:
            item = pending.pop()
            if isinstance(item, str) and token in item:
                raise GitHubUpstreamUnavailable("GitHub returned credential-bearing data.")
            if isinstance(item, dict):
                pending.extend(item.keys())
                pending.extend(item.values())
            elif isinstance(item, list):
                pending.extend(item)
        return value

    async def _get_json(self, path, **kwargs):
        target = self._client.build_request("GET", path, params=kwargs.get("params")).url
        prefix = "/repos/" + self.repository.full_name
        decoded = target.path
        for _ in range(3):
            decoded = unquote(decoded)
            if "\\" in decoded or any(p in {".", ".."} for p in decoded.split("/")):
                raise GitHubUpstreamUnavailable("GitHub request exceeds repository scope.")
        if (
            target.scheme != "https"
            or target.host != "api.github.com"
            or target.port not in (None, 443)
            or target.username
            or target.password
            or "%" in decoded
            or self.credential.get_secret_value() in str(target)
            or self.credential.get_secret_value() in unquote(str(target))
            or self.credential.get_secret_value() in decoded
            or not (decoded == prefix or decoded.startswith(prefix + "/"))
        ):
            raise GitHubUpstreamUnavailable("GitHub request exceeds repository scope.")
        return self._clean(await super()._get_json(path, **kwargs))

    @staticmethod
    def _raise_for_status(response):
        if response.status_code == 401:
            raise RepositoryUnavailable("Repository access is not authorized.")
        GitHubMetadataClient._raise_for_status(response)

    async def inspect(self, repository):
        metadata = await super().inspect(repository)
        if metadata.full_name.casefold() != self.repository.full_name.casefold():
            raise GitHubUpstreamUnavailable("GitHub repository identity did not match.")
        return metadata

    async def read_source_file(self, *args, **kwargs):
        content = await super().read_source_file(*args, **kwargs)
        if content is None:
            raise RepositoryUnavailable(
                "Private source is unavailable or exceeds the read profile."
            )
        return self._clean(content)

    async def _read_root_file(self, **kwargs):
        return self._clean(await super()._read_root_file(**kwargs))


@asynccontextmanager
async def private_client(request, repository, access):
    public = request.app.state.github_http_client
    async with credentialed_client(
        repository,
        access,
        http_timeout=public.timeout,
        user_agent=public.headers["User-Agent"],
        transport=request.app.state.github_transport,
    ) as client:
        yield client


@asynccontextmanager
async def credentialed_client(
    repository, access, *, http_timeout=20, user_agent="TestAtlas", transport=None
):
    async with httpx.AsyncClient(
        base_url=GITHUB_API_BASE_URL,
        timeout=http_timeout,
        follow_redirects=False,
        trust_env=False,
        transport=transport,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": user_agent,
            "Authorization": "Bearer " + access.github_token.get_secret_value(),
        },
    ) as client:
        try:
            yield CredentialedGitHubClient(client, repository, access.github_token)
        finally:
            client.headers.pop("Authorization", None)
