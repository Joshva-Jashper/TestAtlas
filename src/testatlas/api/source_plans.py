"""Authenticated, explicitly opted-in source-aware test planning."""

import asyncio
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from pydantic_ai.exceptions import UsageLimitExceeded

from testatlas.ai.byok import SourcePlanningRequest, source_agent_for
from testatlas.ai.source_planning import generate_source_proposals, source_context
from testatlas.api.runs import _get, _store, require_run_access
from testatlas.domain.dom_discovery import BrowserDiscoveryRequest
from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.domain.source_analysis import SourceAnalysis, SourceProposalBatch
from testatlas.services.github_metadata import (
    GitHubRateLimited,
    GitHubUpstreamUnavailable,
    RepositoryUnavailable,
    read_in_parallel,
)
from testatlas.services.source_analysis import (
    AnalysisLimit,
    analyze_sources,
    contract_proposals,
    select_source_files,
)
from testatlas.services.test_compilation import CompilationRequest
from testatlas.services.worker_tasks import durable_write

router = APIRouter(
    prefix="/api/v1/runs", tags=["source planning"], dependencies=[Depends(require_run_access)]
)


@router.get("/providers")
async def list_providers(request: Request):
    return {
        "providers": [
            {"id": name, "protocol": endpoint.protocol}
            for name, endpoint in request.app.state.provider_registry.items()
        ],
        "model_selection": "Use the provider's exact model ID; structured "
        "output support is required.",
        "key_storage": "request_only",
    }


@router.post("/{run_id}/analysis", response_model=SourceAnalysis, status_code=201)
async def analyze_run(run_id: UUID, request: Request) -> SourceAnalysis:
    plan = await _get(request, run_id)
    if plan.repository_access == "private":
        raise HTTPException(409, "Private analysis requires request-only GitHub credentials.")
    return await analyze_with_client(plan, request, request.app.state.github_metadata_client)


async def analyze_with_client(plan, request, client):
    repository = GitHubRepositoryRef(*plan.inventory.repository.split("/"))
    try:
        async with asyncio.timeout(request.app.state.github_total_timeout_seconds):
            paths = await client.list_commit_files(repository, plan.inventory.commit_sha)
            selected, omitted = select_source_files(plan, paths)
            semaphore = asyncio.Semaphore(4)

            async def read(path):
                async with semaphore:
                    return await client.read_source_file(
                        repository, plan.inventory.commit_sha, path
                    )

            contents = await read_in_parallel(*(read(path) for path in selected))
        analysis = analyze_sources(
            plan, selected, omitted, dict(zip(selected, contents, strict=True))
        )
        await durable_write(_store(request).save_analysis, analysis, contract_proposals(analysis))
        return analysis
    except TimeoutError as exc:
        raise HTTPException(504, "Source analysis exceeded the time limit.") from exc
    except RepositoryUnavailable as exc:
        raise HTTPException(404, str(exc)) from exc
    except GitHubRateLimited as exc:
        raise HTTPException(503, str(exc)) from exc
    except GitHubUpstreamUnavailable as exc:
        raise HTTPException(502, str(exc)) from exc
    except AnalysisLimit as exc:
        raise HTTPException(413, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, "Source analysis changed; refresh and try again.") from exc


@router.get("/{run_id}/analysis", response_model=SourceAnalysis)
async def get_analysis(run_id: UUID, request: Request) -> SourceAnalysis:
    await _get(request, run_id)
    analysis = await asyncio.to_thread(_store(request).get_analysis, run_id)
    if analysis is None:
        raise HTTPException(404, "Analyze this run before generating source-backed proposals.")
    return analysis


@router.get("/{run_id}/candidates", response_model=SourceProposalBatch)
async def get_source_candidates(run_id: UUID, request: Request) -> SourceProposalBatch:
    await _get(request, run_id)
    batch = await asyncio.to_thread(_store(request).get_source_proposals, run_id)
    if batch is None:
        raise HTTPException(404, "No source-backed proposals are available.")
    return batch


@router.post("/{run_id}/candidates", response_model=SourceProposalBatch, status_code=201)
async def plan_from_source(run_id: UUID, payload: SourcePlanningRequest, request: Request):
    analysis = await get_analysis(run_id, request)
    if payload.provider not in request.app.state.provider_registry:
        raise HTTPException(422, "Select a provider registered on this server.")
    endpoint = request.app.state.provider_registry[payload.provider]
    if endpoint.protocol != "openai" and payload.api_format != "default":
        raise HTTPException(422, "This provider requires its native API format.")
    try:
        source_context(analysis)
    except ValueError as exc:
        raise HTTPException(
            413, "Analysis exceeds the bounded AI context size; no request was sent."
        ) from exc
    try:
        async with asyncio.timeout(request.app.state.planning_total_timeout_seconds):
            injected = request.app.state.source_test_agent
            if injected is not None:
                batch = await generate_source_proposals(
                    analysis, injected, provider=payload.provider, model=payload.model
                )
            else:
                async with source_agent_for(payload, request.app.state.provider_registry) as agent:
                    batch = await generate_source_proposals(
                        analysis, agent, provider=payload.provider, model=payload.model
                    )
    except TimeoutError as exc:
        raise HTTPException(
            504, "AI planning exceeded the time limit; the key was not saved."
        ) from exc
    except UsageLimitExceeded as exc:
        raise HTTPException(502, "AI planning exceeded its request or token budget.") from exc
    except Exception as exc:
        # Provider errors may contain echoed credentials. Never return/log their raw text here.
        raise HTTPException(
            502, "Provider request or structured response validation failed; no proposals saved."
        ) from exc

    try:
        await durable_write(_store(request).save_source_proposals, batch)
    except ValueError as exc:
        raise HTTPException(409, "Source analysis changed; refresh and try again.") from exc
    return batch


@router.get("/{run_id}/compilation")
async def preview_compilation(run_id: UUID, request: Request):
    from testatlas.services.test_compilation import compilation_preview

    analysis = await get_analysis(run_id, request)
    batch = await get_source_candidates(run_id, request)
    return compilation_preview(analysis, batch)


@router.post("/{run_id}/compile", response_model=SavedRunPlan, status_code=201)
async def compile_tests(run_id: UUID, payload: CompilationRequest, request: Request):
    from testatlas.services.test_compilation import compile_plan, proposal_digest

    plan = await _get(request, run_id)
    analysis = await get_analysis(run_id, request)
    batch = await get_source_candidates(run_id, request)
    if payload.analysis_id != analysis.analysis_id or payload.proposal_digest != proposal_digest(
        batch
    ):
        raise HTTPException(409, "Source review changed; refresh before compiling.")
    try:
        compiled = compile_plan(plan, analysis, batch, payload)
    except ValueError as exc:
        raise HTTPException(
            422, "Selected proposals require review or unsupported test design."
        ) from exc
    try:
        await durable_write(_store(request).save_compiled_plan, compiled)
    except ValueError as exc:
        raise HTTPException(409, "Source review changed; refresh before compiling.") from exc
    return compiled


class BrowserEvidenceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    attempt_id: UUID


@router.post("/{run_id}/browser-discovery", response_model=SavedRunPlan, status_code=201)
async def create_browser_discovery(
    run_id: UUID, payload: BrowserDiscoveryRequest, request: Request
):
    from testatlas.services.browser_discovery import discovery_plan

    parent = await _get(request, run_id)
    plan = discovery_plan(parent, payload)
    await durable_write(_store(request).save, plan)
    return plan


@router.post("/{run_id}/browser-candidates", response_model=SourceAnalysis, status_code=201)
async def draft_browser_candidates(run_id: UUID, payload: BrowserEvidenceRequest, request: Request):
    from testatlas.services.browser_discovery import import_browser_evidence

    plan = await _get(request, run_id)
    attempt = await asyncio.to_thread(_store(request).get_execution, run_id, payload.attempt_id)
    if attempt is None:
        raise HTTPException(404, "Browser discovery execution not found.")
    try:
        analysis, batch = await asyncio.to_thread(
            import_browser_evidence, plan, attempt, _store(request).read_artifact
        )
    except ValueError as exc:
        raise HTTPException(
            409, "Completed browser evidence is unavailable or failed validation."
        ) from exc
    await durable_write(_store(request).save_analysis, analysis, batch)
    return analysis
