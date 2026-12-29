"""Explicitly consented, revision-bound personal AI drafting with request-only keys."""

import asyncio
from functools import partial
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field, field_validator
from pydantic_ai.exceptions import UsageLimitExceeded

from testatlas.ai.byok import SourcePlanningRequest, source_agent_for
from testatlas.ai.source_planning import generate_source_proposals, source_context
from testatlas.api.tenant_reads import require_tenant_changes
from testatlas.api.tenant_source_plans import OwnedStore, get_review, snapshot
from testatlas.services.test_compilation import proposal_digest
from testatlas.services.worker_tasks import durable_write

router = APIRouter(tags=["personal AI proposals"])


class ReviewedSourcePlanningRequest(SourcePlanningRequest):
    analysis_id: UUID
    proposal_digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("share_source_with_ai", mode="before")
    @classmethod
    def explicit_consent(cls, value):
        if value is not True:
            raise ValueError("Explicit source sharing consent is required.")
        return value


def contains_key(value, key):
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str) and key in item:
            return True
        if isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, (tuple, list)):
            pending.extend(item)
    return False


@router.get("/api/v2/source-providers")
async def providers(request: Request, plans: OwnedStore):
    return {
        "providers": [
            {"id": name, "protocol": endpoint.protocol}
            for name, endpoint in request.app.state.provider_registry.items()
        ],
        "key_storage": "request_only",
    }


@router.post("/api/v2/runs/{run_id}/source-proposals", status_code=201)
async def draft_proposals(
    run_id: UUID, payload: ReviewedSourcePlanningRequest, request: Request, plans: OwnedStore
):
    require_tenant_changes(request)
    _, analysis, previous = await snapshot(run_id, plans)
    if payload.analysis_id != analysis.analysis_id or payload.proposal_digest != proposal_digest(
        previous
    ):
        raise HTTPException(409, "Source review changed. Reload it before generating proposals.")
    registry = request.app.state.provider_registry
    endpoint = registry.get(payload.provider)
    if endpoint is None or (endpoint.protocol != "openai" and payload.api_format != "default"):
        raise HTTPException(422, "Select a registered provider and supported API format.")
    key = payload.api_key.get_secret_value()
    if (
        key in payload.model
        or key in payload.provider
        or contains_key(analysis.model_dump(mode="json"), key)
    ):
        raise HTTPException(422, "Provider credentials must be separate from source and model IDs.")
    try:
        source_context(analysis)
    except ValueError:
        raise HTTPException(413, "Analysis exceeds the supported AI context size.") from None
    try:
        async with asyncio.timeout(request.app.state.planning_total_timeout_seconds):
            injected = request.app.state.source_test_agent
            if injected is not None:
                batch = await generate_source_proposals(
                    analysis, injected, provider=payload.provider, model=payload.model
                )
            else:
                async with source_agent_for(payload, registry) as agent:
                    batch = await generate_source_proposals(
                        analysis, agent, provider=payload.provider, model=payload.model
                    )
            if contains_key(batch.model_dump(mode="json"), key):
                raise ValueError("Credential-bearing provider output.")
    except TimeoutError:
        raise HTTPException(
            504, "AI drafting exceeded the time limit. No proposals saved."
        ) from None
    except UsageLimitExceeded:
        raise HTTPException(502, "AI drafting exceeded its request or token budget.") from None
    except Exception:
        raise HTTPException(
            502, "Provider request or proposal validation failed. No proposals saved."
        ) from None
    try:
        await durable_write(
            partial(plans.save_source_proposals, batch, expected_digest=payload.proposal_digest)
        )
    except ValueError:
        raise HTTPException(
            409, "Source review changed. Reload it before generating proposals."
        ) from None
    except Exception:
        raise HTTPException(503, "Source review storage unavailable.") from None
    return await get_review(run_id, plans)
