"""Private planning with verified tenant ownership and request-only GitHub access."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Request

from testatlas.api.private_repositories import inspect_private_repository
from testatlas.api.tenant_reads import require_tenant_changes, run
from testatlas.api.tenant_source_plans import OwnedStore, analyze_into_review
from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.services.private_github import (
    PrivateGitHubAccess,
    PrivateRepositoryRequest,
    private_client,
)
from testatlas.services.worker_tasks import durable_write

router = APIRouter(tags=["personal private repositories"])


@router.post("/api/v2/private-repositories/runs", status_code=201)
async def create_private_plan(
    payload: PrivateRepositoryRequest, request: Request, plans: OwnedStore
):
    require_tenant_changes(request)
    plan = await inspect_private_repository(payload, request)
    try:
        await durable_write(plans.save, plan)
    except Exception:
        raise HTTPException(503, "Tenant storage unavailable.") from None
    return plan


@router.post("/api/v2/runs/{run_id}/private-source-review", status_code=201)
async def analyze_private_plan(
    run_id: UUID, payload: PrivateGitHubAccess, request: Request, plans: OwnedStore
):
    require_tenant_changes(request)
    parent = await run(run_id, plans)
    if parent.repository_access != "private":
        raise HTTPException(409, "Use public source analysis for this saved plan.")
    repository = GitHubRepositoryRef(*parent.inventory.repository.split("/"))
    async with private_client(request, repository, payload) as client:
        return await analyze_into_review(parent, request, plans, client)
