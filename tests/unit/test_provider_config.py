from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider

from testatlas.ai.provider_config import (
    build_configured_candidate_test_agent,
    close_configured_candidate_test_agent,
)
from testatlas.config import Settings
from testatlas.main import create_app

_TEST_KEY = "test-only-key-never-sent"


def configured_settings() -> Settings:
    return Settings(
        ai_provider="openai",
        ai_model="test-model-name",
        openai_api_key=SecretStr(_TEST_KEY),
    )


def test_default_settings_leave_planner_unconfigured() -> None:
    settings = Settings(_env_file=None)

    assert settings.ai_provider is None
    assert settings.ai_model is None
    assert settings.openai_api_key is None
    assert build_configured_candidate_test_agent(settings) is None


@pytest.mark.parametrize(
    "values",
    [
        {"ai_provider": "openai"},
        {"ai_model": "test-model-name"},
        {"openai_api_key": "test-only-key"},
        {"ai_provider": "openai", "ai_model": "test-model-name"},
    ],
)
def test_partial_ai_configuration_is_rejected(values: dict[str, str]) -> None:
    with pytest.raises(ValidationError, match="AI configuration requires"):
        Settings(**values)


def test_blank_openai_key_is_rejected() -> None:
    with pytest.raises(ValidationError, match="OpenAI API key cannot be blank"):
        Settings(
            ai_provider="openai",
            ai_model="test-model-name",
            openai_api_key=SecretStr("  "),
        )


def test_environment_settings_are_secret_masked_and_build_an_openai_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TESTATLAS_AI_PROVIDER", "openai")
    monkeypatch.setenv("TESTATLAS_AI_MODEL", "test-model-name")
    monkeypatch.setenv("TESTATLAS_OPENAI_API_KEY", _TEST_KEY)
    settings = Settings(_env_file=None)

    assert settings.openai_api_key is not None
    assert _TEST_KEY not in repr(settings)
    assert _TEST_KEY not in settings.model_dump_json()

    agent = build_configured_candidate_test_agent(settings)
    assert agent is not None
    assert isinstance(agent.model, OpenAIChatModel)
    assert isinstance(agent.model.provider, OpenAIProvider)
    assert agent.model.provider.client.api_key == _TEST_KEY
    asyncio.run(close_configured_candidate_test_agent(agent))


def test_app_wires_server_configured_agent_without_calling_provider() -> None:
    app = create_app(settings=configured_settings())

    with TestClient(app) as client:
        assert client.get("/health/live").json() == {"status": "ok"}
        agent = app.state.candidate_test_agent
        assert agent is not None
        assert isinstance(agent.model, OpenAIChatModel)
