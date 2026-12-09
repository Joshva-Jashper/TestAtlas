"""Request-scoped provider adapters. Keys never enter planning dependencies or storage."""

from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from testatlas.ai.source_planning import build_source_test_agent


@dataclass(frozen=True)
class ProviderEndpoint:
    protocol: Literal["openai", "anthropic", "google"]
    base_url: str


DEFAULT_ENDPOINTS = {
    "openai": ProviderEndpoint("openai", "https://api.openai.com/v1"),
    "anthropic": ProviderEndpoint("anthropic", "https://api.anthropic.com"),
    "google": ProviderEndpoint("google", "https://generativelanguage.googleapis.com"),
    "openrouter": ProviderEndpoint("openai", "https://openrouter.ai/api/v1"),
    "groq": ProviderEndpoint("openai", "https://api.groq.com/openai/v1"),
    "deepseek": ProviderEndpoint("openai", "https://api.deepseek.com/v1"),
    "together": ProviderEndpoint("openai", "https://api.together.xyz/v1"),
    "xai": ProviderEndpoint("openai", "https://api.x.ai/v1"),
}


class ModelCredentials(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    provider: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,39}$")
    model: str = Field(min_length=1, max_length=200)
    api_key: SecretStr = Field(repr=False, exclude=True)
    api_format: Literal["default", "chat", "responses"] = "default"

    @field_validator("api_key")
    @classmethod
    def require_key(cls, value):
        key = value.get_secret_value()
        if not key or key != key.strip() or len(key) > 8192 or any(ord(c) < 32 for c in key):
            raise ValueError("Supply a nonblank provider key within the supported length.")
        return value

    @field_validator("model")
    @classmethod
    def require_model(cls, value):
        if any(c.isspace() or ord(c) < 32 for c in value):
            raise ValueError("Supply the provider's exact model ID without whitespace.")
        return value


class SourcePlanningRequest(ModelCredentials):
    share_source_with_ai: Literal[True]


def provider_registry(custom: dict[str, str] | None = None):
    result = dict(DEFAULT_ENDPOINTS)
    import re

    for name, url in (custom or {}).items():
        parsed = urlsplit(url)
        if (
            not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", name)
            or name in result
            or parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "Custom providers need a unique ID and a credential-free HTTPS base URL."
            )
        _ = parsed.port  # Reject malformed ports before any model request.
        result[name] = ProviderEndpoint("openai", url.rstrip("/"))
    return result


@asynccontextmanager
async def source_agent_for(
    payload: ModelCredentials, registry, *, transport=None, agent_builder=build_source_test_agent
):
    from anthropic import AsyncAnthropic
    from google import genai
    from google.genai.types import HttpOptions, HttpRetryOptions
    from openai import AsyncOpenAI
    from pydantic_ai.models.anthropic import AnthropicModel
    from pydantic_ai.models.google import GoogleModel
    from pydantic_ai.models.openai import OpenAIChatModel, OpenAIResponsesModel
    from pydantic_ai.providers.anthropic import AnthropicProvider
    from pydantic_ai.providers.google import GoogleProvider
    from pydantic_ai.providers.openai import OpenAIProvider

    endpoint = registry.get(payload.provider)
    if endpoint is None:
        raise ValueError("Provider is not registered on this server.")
    if endpoint.protocol != "openai" and payload.api_format != "default":
        raise ValueError("This provider uses its native API format.")
    http = httpx.AsyncClient(
        timeout=30, follow_redirects=False, trust_env=False, transport=transport
    )
    client = None
    try:
        key = payload.api_key.get_secret_value()
        if endpoint.protocol == "openai":
            client = AsyncOpenAI(
                api_key=key, base_url=endpoint.base_url, http_client=http, max_retries=0
            )
            provider = OpenAIProvider(openai_client=client)
            model_type = (
                OpenAIResponsesModel if payload.api_format == "responses" else OpenAIChatModel
            )
            model = model_type(payload.model, provider=provider)
        elif endpoint.protocol == "anthropic":
            client = AsyncAnthropic(
                api_key=key, base_url=endpoint.base_url, http_client=http, max_retries=0
            )
            model = AnthropicModel(
                payload.model, provider=AnthropicProvider(anthropic_client=client)
            )
        else:
            client = genai.Client(
                api_key=key,
                vertexai=False,
                http_options=HttpOptions(
                    base_url=endpoint.base_url,
                    httpx_async_client=http,
                    timeout=30000,
                    retry_options=HttpRetryOptions(attempts=1),
                ),
            )
            model = GoogleModel(payload.model, provider=GoogleProvider(client=client))
        yield agent_builder(model)
    finally:
        try:
            if client is not None:
                if endpoint.protocol == "google":
                    await client.aio.aclose()
                    client.close()
                else:
                    await client.close()
        finally:
            await http.aclose()
