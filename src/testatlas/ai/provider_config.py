from __future__ import annotations

from pydantic_ai import Agent
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider

from testatlas.ai.planning import (
    CandidateTestSet,
    build_candidate_test_agent,
)
from testatlas.config import Settings
from testatlas.domain.modules import RepositoryModuleMap

ConfiguredCandidateTestAgent = Agent[RepositoryModuleMap, CandidateTestSet]


def build_configured_candidate_test_agent(
    settings: Settings,
) -> ConfiguredCandidateTestAgent | None:
    """Build the server-wide planner from validated secret settings, without making a call."""
    if settings.ai_provider is None:
        return None

    # Settings enforces all-or-none configuration, so these fields are non-null here.
    if settings.ai_model is None or settings.openai_api_key is None:
        raise RuntimeError("Validated AI provider settings are incomplete.")

    provider = OpenAIProvider(api_key=settings.openai_api_key.get_secret_value())
    model = OpenAIChatModel(settings.ai_model, provider=provider)
    return build_candidate_test_agent(model)


async def close_configured_candidate_test_agent(
    agent: ConfiguredCandidateTestAgent,
) -> None:
    """Close the OpenAI SDK client owned by an agent built with this module."""
    model = agent.model
    if isinstance(model, OpenAIChatModel) and isinstance(model.provider, OpenAIProvider):
        await model.provider.client.close()
