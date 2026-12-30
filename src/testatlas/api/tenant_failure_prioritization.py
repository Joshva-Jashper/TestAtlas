"""Consented, evidence-bound personal failure prioritization with request-only keys."""

import asyncio
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import field_validator
from pydantic_ai.exceptions import UsageLimitExceeded

from testatlas.ai.byok import source_agent_for
from testatlas.ai.failure_planning import (
    FailurePlanningRequest,
    build_failure_agent,
    failure_context,
    prioritize_failures,
)
from testatlas.api.tenant_ai_proposals import contains_key
from testatlas.api.tenant_execution_history import explanation
from testatlas.api.tenant_reads import require_tenant_origin
from testatlas.api.tenant_source_plans import OwnedStore
from testatlas.domain.failure_explanation import SavedFailureRanking
from testatlas.services.failure_explanations import compatible_ranking
from testatlas.services.worker_tasks import durable_write

router = APIRouter(tags=["personal failure prioritization"])


class ReviewedFailurePlanningRequest(FailurePlanningRequest):
    @field_validator("share_evidence_with_ai", mode="before")
    @classmethod
    def explicit_consent(cls, value):
        if value is not True:
            raise ValueError("Explicit evidence sharing consent is required.")
        return value


async def reviewed_report(run_id, attempt_id, plans):
    report = (await explanation(run_id, attempt_id, plans))["report"]
    if report.status == "running" or not (
        report.run_hypotheses or any(case.hypotheses for case in report.cases)
    ):
        raise HTTPException(409, "No terminal failure hypotheses are available to prioritize.")
    return report


def saved_ranking(plans, report):
    with plans._connect(readonly=True) as db:
        row = db.execute(
            "SELECT payload FROM failure_rankings WHERE run_id=%s AND attempt_id=%s",
            (str(report.run_id), str(report.attempt_id)),
        ).fetchone()
    if row is None:
        return None
    ranking = SavedFailureRanking.model_validate_json(row[0])
    if ranking.run_id != report.run_id or ranking.attempt_id != report.attempt_id:
        raise ValueError("Saved ranking identity mismatch.")
    return compatible_ranking(report, ranking)


@router.get("/api/v2/runs/{run_id}/executions/{attempt_id}/explanation/ai-context")
async def preview(run_id: UUID, attempt_id: UUID, plans: OwnedStore):
    report = await reviewed_report(run_id, attempt_id, plans)
    try:
        context = failure_context(report)
    except ValueError:
        raise HTTPException(413, "Failure metadata exceeds the AI size/privacy profile.") from None
    try:
        ranking = await asyncio.to_thread(saved_ranking, plans, report)
    except (ValueError, TypeError):
        raise HTTPException(
            409, "Saved prioritization is inconsistent. Refresh the explanation."
        ) from None
    except Exception:
        raise HTTPException(503, "Saved prioritization unavailable.") from None
    return {"report_digest": report.digest, "context": context, "ai": ranking}


@router.post("/api/v2/runs/{run_id}/executions/{attempt_id}/explanation/ai", status_code=201)
async def prioritize(
    run_id: UUID,
    attempt_id: UUID,
    payload: ReviewedFailurePlanningRequest,
    request: Request,
    plans: OwnedStore,
):
    require_tenant_origin(request)
    report = await reviewed_report(run_id, attempt_id, plans)
    if payload.report_digest != report.digest:
        raise HTTPException(409, "Failure metadata changed. Refresh and review before sharing.")
    registry = request.app.state.provider_registry
    endpoint = registry.get(payload.provider)
    if endpoint is None or (endpoint.protocol != "openai" and payload.api_format != "default"):
        raise HTTPException(422, "Select a registered provider and supported API format.")
    key = payload.api_key.get_secret_value()
    if (
        key in payload.model
        or key in payload.provider
        or contains_key(report.model_dump(mode="json"), key)
    ):
        raise HTTPException(
            422, "Provider credentials must be separate from metadata and model IDs."
        )
    try:
        failure_context(report)
    except ValueError:
        raise HTTPException(413, "Failure metadata exceeds the AI size/privacy profile.") from None
    try:
        async with asyncio.timeout(request.app.state.planning_total_timeout_seconds):
            injected = request.app.state.failure_test_agent
            if injected is not None:
                ranking = await prioritize_failures(
                    report, injected, provider=payload.provider, model=payload.model
                )
            else:
                async with source_agent_for(
                    payload, registry, agent_builder=build_failure_agent
                ) as agent:
                    ranking = await prioritize_failures(
                        report, agent, provider=payload.provider, model=payload.model
                    )
            if contains_key(ranking.model_dump(mode="json"), key):
                raise ValueError("Credential-bearing provider output.")
    except TimeoutError:
        raise HTTPException(504, "AI prioritization timed out. No ranking saved.") from None
    except UsageLimitExceeded:
        raise HTTPException(
            502, "AI prioritization exceeded its request or token budget."
        ) from None
    except Exception:
        raise HTTPException(
            502, "Provider request or evidence-bound ranking validation failed."
        ) from None
    try:
        await durable_write(plans.save_failure_ranking, ranking)
    except ValueError:
        raise HTTPException(409, "Failure metadata changed. Refresh before prioritizing.") from None
    except Exception:
        raise HTTPException(503, "Prioritization storage unavailable.") from None
    return ranking
