import asyncio
import json

import httpx
import pytest
from pydantic import ValidationError
from pydantic_ai.exceptions import ModelHTTPError
from test_source_analysis import analysis

from testatlas.ai.byok import SourcePlanningRequest, provider_registry, source_agent_for
from testatlas.ai.source_planning import generate_source_proposals
from testatlas.config import Settings

KEY = "dummy-key-that-must-not-be-persisted"


def payload(**changes):
    return SourcePlanningRequest.model_validate(
        {
            "share_source_with_ai": True,
            "provider": "openai",
            "model": "some/model:exact-id",
            "api_key": KEY,
            **changes,
        }
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"share_source_with_ai": False},
        {"api_key": ""},
        {"api_key": " "},
        {"api_key": "line\nbreak"},
        {"api_key": "x" * 8193},
        {"model": "bad model"},
        {"base_url": "https://unapproved.test"},
        {"provider": "bad/provider"},
    ],
)
def test_invalid_inputs_rejected_without_key_in_error(changes):
    with pytest.raises(ValidationError) as error:
        payload(**changes)
    assert KEY not in str(error.value)


def test_key_excluded_from_repr_and_serialization():
    value = payload()
    assert KEY not in repr(value)
    assert KEY not in value.model_dump_json()
    assert value.api_key.get_secret_value() == KEY
    assert value.model == "some/model:exact-id"


@pytest.mark.parametrize(
    "custom",
    [
        {"openai": "https://override.test"},
        {"bad/name": "https://x.test"},
        {"custom": "http://x.test/v1"},
        {"custom": "https://user:password@x.test"},
        {"custom": "https://x.test?key=abc"},
        {"custom": "https://x.test#fragment"},
        {"custom": "https://x.test:bad/v1"},
    ],
)
def test_registry_rejects_unsafe_or_reserved_endpoints(custom):
    with pytest.raises(ValueError):
        provider_registry(custom)
    with pytest.raises(ValidationError):
        Settings(ai_compatible_endpoints=custom)


@pytest.mark.parametrize(
    "provider,api_format,host,path",
    [
        ("openai", "default", "api.openai.com", "/v1/chat/completions"),
        ("openai", "responses", "api.openai.com", "/v1/responses"),
        ("anthropic", "default", "api.anthropic.com", "/v1/messages"),
        ("google", "default", "generativelanguage.googleapis.com", ":generateContent"),
        ("groq", "chat", "api.groq.com", "/openai/v1/chat/completions"),
        ("custom", "default", "approved.test", "/v1/chat/completions"),
    ],
)
def test_native_and_compatible_adapters_use_request_key_model_and_close_clients(
    provider, api_format, host, path, monkeypatch
):
    monkeypatch.setenv("OPENAI_API_KEY", "ambient-key-must-not-be-used")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "ambient-key-must-not-be-used")
    monkeypatch.setenv("GOOGLE_API_KEY", "ambient-key-must-not-be-used")
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(401, json={"error": {"message": "mock rejection"}})

    class RecordingTransport(httpx.MockTransport):
        closed = False

        async def aclose(self):
            self.closed = True
            await super().aclose()

    transport = RecordingTransport(handle)
    registry = provider_registry({"custom": "https://approved.test/v1"})

    async def run():
        async with source_agent_for(
            payload(provider=provider, api_format=api_format), registry, transport=transport
        ) as agent:
            with pytest.raises(ModelHTTPError):
                await generate_source_proposals(analysis(), agent, provider=provider, model="exact")

    asyncio.run(run())
    assert len(requests) == 1
    request = requests[0]
    assert request.url.host == host and path in request.url.path
    if provider == "google":
        assert request.headers["x-goog-api-key"] == KEY
        assert "some/model:exact-id" in str(request.url)
    else:
        header = "x-api-key" if provider == "anthropic" else "authorization"
        assert KEY in request.headers[header]
        assert json.loads(request.content)["model"] == "some/model:exact-id"
    assert transport.closed


def test_unknown_provider_and_wrong_native_format_rejected_before_request():
    async def run():
        for value in (payload(provider="unknown"), payload(provider="google", api_format="chat")):
            with pytest.raises(ValueError):
                async with source_agent_for(value, provider_registry()):
                    pytest.fail("Must not create a provider request")

    asyncio.run(run())
