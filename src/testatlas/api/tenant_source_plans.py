"""Owner-bound source review; no operator authentication or execution fallback."""

import asyncio
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from testatlas.api.tenant_reads import require_tenant_changes, run, store
from testatlas.services.github_metadata import (
    GitHubRateLimited,
    GitHubUpstreamUnavailable,
    RepositoryUnavailable,
)
from testatlas.services.run_store import RunPlanStore
from testatlas.services.source_analysis import AnalysisLimit, contract_proposals
from testatlas.services.source_review import collect_source_analysis
from testatlas.services.test_compilation import (
    CompilationRequest,
    compilation_preview,
    compile_plan,
    proposal_digest,
)
from testatlas.services.worker_tasks import durable_write

router = APIRouter(prefix="/api/v2/runs", tags=["personal source review"])
OwnedStore = Annotated[RunPlanStore, Depends(store)]


class SourceReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


def public_plan(plan):
    if plan.repository_access != "public":
        raise HTTPException(409, "Private analysis requires request-only GitHub credentials.")


async def snapshot(run_id, plans):
    try:
        saved = await asyncio.to_thread(plans.get_source_review, run_id)
    except LookupError:
        raise HTTPException(
            404, "Saved source review unavailable. Analyze this run first."
        ) from None
    except (ValueError, TypeError):
        raise HTTPException(409, "Saved source review is inconsistent. Analyze again.") from None
    except Exception:
        raise HTTPException(503, "Source review storage unavailable.") from None
    return saved


@router.get("/{run_id}/source-review")
async def get_review(run_id: UUID, plans: OwnedStore):
    _, analysis, batch = await snapshot(run_id, plans)
    try:
        preview = await asyncio.to_thread(compilation_preview, analysis, batch)
    except Exception:
        raise HTTPException(409, "Saved proposals are inconsistent. Analyze again.") from None
    return {"analysis": analysis, "proposals": batch, "preview": preview}


@router.post("/{run_id}/source-review", status_code=201)
async def analyze(run_id: UUID, payload: SourceReviewRequest, request: Request, plans: OwnedStore):
    require_tenant_changes(request)
    parent = await run(run_id, plans)
    public_plan(parent)
    return await analyze_into_review(
        parent, request, plans, request.app.state.github_metadata_client
    )


async def analyze_into_review(parent, request, plans, client):
    try:
        analysis = await collect_source_analysis(
            parent,
            client,
            request.app.state.github_total_timeout_seconds,
        )
        batch = contract_proposals(analysis)
    except TimeoutError:
        raise HTTPException(504, "Source analysis exceeded the time limit.") from None
    except RepositoryUnavailable:
        raise HTTPException(404, "Source unavailable.") from None
    except GitHubRateLimited:
        raise HTTPException(503, "Source service rate limited.") from None
    except GitHubUpstreamUnavailable:
        raise HTTPException(502, "Source service unavailable.") from None
    except AnalysisLimit:
        raise HTTPException(413, "Source exceeds the supported analysis limits.") from None
    except (ValueError, TypeError):
        raise HTTPException(409, "Source could not be analyzed safely.") from None
    try:
        await durable_write(plans.save_analysis, analysis, batch)
    except Exception:
        raise HTTPException(503, "Source review storage unavailable.") from None
    # Re-read the committed revision in case another request refreshed it concurrently.
    return await get_review(parent.run_id, plans)


@router.post("/{run_id}/compile", status_code=201)
async def compile_review(
    run_id: UUID, payload: CompilationRequest, request: Request, plans: OwnedStore
):
    require_tenant_changes(request)
    parent, analysis, batch = await snapshot(run_id, plans)
    if payload.analysis_id != analysis.analysis_id or payload.proposal_digest != proposal_digest(
        batch
    ):
        raise HTTPException(409, "Source review changed. Reload it before compiling.")
    try:
        compiled = await asyncio.to_thread(compile_plan, parent, analysis, batch, payload)
    except ValueError:
        raise HTTPException(
            422, "Select supported proposals and confirm the current review."
        ) from None
    try:
        await durable_write(plans.save_compiled_plan, compiled)
    except ValueError:
        raise HTTPException(409, "Source review changed. Reload it before compiling.") from None
    except Exception:
        raise HTTPException(503, "Source review storage unavailable.") from None
    return compiled
