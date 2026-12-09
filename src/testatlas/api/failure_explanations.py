"""Authenticated structured explanations and explicitly opted-in BYOK prioritization."""

import asyncio
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request

from testatlas.ai.byok import source_agent_for
from testatlas.ai.failure_planning import (
    FailurePlanningRequest,
    build_failure_agent,
    failure_context,
    prioritize_failures,
)
from testatlas.api.runs import _get, _store, require_run_access
from testatlas.domain.failure_explanation import (
    SavedFailureRanking,
)
from testatlas.services.failure_explanations import build_failure_report, compatible_ranking
from testatlas.services.worker_tasks import durable_write

router = APIRouter(
    prefix="/api/v1/runs", tags=["failure explanations"], dependencies=[Depends(require_run_access)]
)


async def report_for(request, run_id, attempt_id):
    plan = await _get(request, run_id)
    attempt = await asyncio.to_thread(_store(request).get_execution, run_id, attempt_id)
    if attempt is None:
        raise HTTPException(404, "Execution not found.")
    try:
        return build_failure_report(plan, attempt)
    except ValueError as exc:
        raise HTTPException(409, "Stored execution identity does not match the run.") from exc


async def ranking_for(request, report):
    try:
        ranking = await asyncio.to_thread(
            _store(request).get_failure_ranking, report.run_id, report.attempt_id
        )
        return compatible_ranking(report, ranking)
    except ValueError:
        return None


@router.get("/{run_id}/executions/{attempt_id}/explanation")
async def explain_execution(run_id: UUID, attempt_id: UUID, request: Request):
    report = await report_for(request, run_id, attempt_id)
    return {"report": report, "ai": await ranking_for(request, report)}


@router.post(
    "/{run_id}/executions/{attempt_id}/explanation/ai",
    response_model=SavedFailureRanking,
    status_code=201,
)
async def prioritize_execution(
    run_id: UUID, attempt_id: UUID, payload: FailurePlanningRequest, request: Request
):
    report = await report_for(request, run_id, attempt_id)
    if payload.report_digest != report.digest:
        raise HTTPException(409, "Execution evidence changed; refresh before sharing it.")
    endpoint = request.app.state.provider_registry.get(payload.provider)
    if endpoint is None or endpoint.protocol != "openai" and payload.api_format != "default":
        raise HTTPException(422, "Select a registered provider and supported native/API format.")
    if report.status == "running" or not (
        report.run_hypotheses or any(case.hypotheses for case in report.cases)
    ):
        raise HTTPException(409, "No terminal failure hypotheses are available to prioritize.")
    try:
        failure_context(report)
    except ValueError as exc:
        raise HTTPException(
            413, "Evidence exceeds the bounded AI size/privacy profile; no request sent."
        ) from exc
    try:
        async with asyncio.timeout(request.app.state.planning_total_timeout_seconds):
            injected = request.app.state.failure_test_agent
            if injected is not None:
                ranking = await prioritize_failures(
                    report, injected, provider=payload.provider, model=payload.model
                )
            else:
                async with source_agent_for(
                    payload, request.app.state.provider_registry, agent_builder=build_failure_agent
                ) as agent:
                    ranking = await prioritize_failures(
                        report, agent, provider=payload.provider, model=payload.model
                    )
        if payload.api_key.get_secret_value() in ranking.model_dump_json():
            raise ValueError("Provider output must not contain the request credential.")
    except TimeoutError as exc:
        raise HTTPException(
            504, "AI prioritization exceeded the time limit; no ranking saved."
        ) from exc
    except Exception as exc:
        raise HTTPException(
            502, "Provider request or evidence-bound ranking validation failed."
        ) from exc
    try:
        await durable_write(_store(request).save_failure_ranking, ranking)
    except ValueError as exc:
        raise HTTPException(
            409, "Execution evidence changed; refresh before prioritizing."
        ) from exc
    return ranking
