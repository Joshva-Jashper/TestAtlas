"""Opt-in tenant identity and owner-scoped PostgreSQL plans, separate from legacy routes."""

import asyncio
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import SecretStr

from testatlas.api.schemas import RepositoryInspectRequest
from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.repository import parse_github_repository_url
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.services.github_metadata import (
    GitHubRateLimited,
    GitHubUpstreamUnavailable,
    RepositoryUnavailable,
)
from testatlas.services.postgres_runs import PostgresRunStore
from testatlas.services.setup_inference import infer_repository_setup
from testatlas.services.smoke_suite import build_run_plan, export_smoke_bundle
from testatlas.services.supabase_identity import (
    AuthenticationRejected,
    IdentityUnavailable,
    SupabaseIdentity,
)
from testatlas.services.worker_tasks import durable_write

router = APIRouter(prefix="/api/v2", tags=["tenant plans"])
bearer = HTTPBearer(auto_error=False)


async def identity(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> SupabaseIdentity:
    verifier = request.app.state.tenant_identity_verifier
    if verifier is None:
        raise HTTPException(503, "Tenant authentication is not configured.")
    if credentials is None or len(request.headers.getlist("authorization")) != 1:
        raise HTTPException(401, "Authentication required.", headers={"WWW-Authenticate": "Bearer"})
    try:
        return await verifier.verify(SecretStr(credentials.credentials))
    except AuthenticationRejected:
        raise HTTPException(
            401, "Authentication rejected.", headers={"WWW-Authenticate": "Bearer"}
        ) from None
    except IdentityUnavailable:
        raise HTTPException(503, "Identity service unavailable.") from None


async def store(request: Request, user: Annotated[SupabaseIdentity, Depends(identity)]):
    factory = request.app.state.tenant_postgres_connection_factory
    if factory is None:
        raise HTTPException(503, "Tenant storage is not configured.")
    return PostgresRunStore(factory, user.user_id)


@router.get("/me")
async def me(user: Annotated[SupabaseIdentity, Depends(identity)]):
    return {"user_id": user.user_id}


@router.get("/runs")
async def runs(
    plans: Annotated[PostgresRunStore, Depends(store)],
    limit: Annotated[int, Query(ge=1, le=50)] = 50,
    before: UUID | None = None,
):
    try:
        items, next_before = await asyncio.to_thread(plans.list_page, limit=limit, before=before)
        return {"items": items, "next_before": next_before}
    except LookupError:
        raise HTTPException(404, "Run cursor not found.") from None
    except Exception:
        raise HTTPException(503, "Tenant storage unavailable.") from None


@router.get("/runs/{run_id}")
async def run(run_id: UUID, plans: Annotated[PostgresRunStore, Depends(store)]):
    try:
        plan = await asyncio.to_thread(plans.get, run_id)
    except Exception:
        raise HTTPException(503, "Tenant storage unavailable.") from None
    if plan is None:
        raise HTTPException(404, "Run not found.")
    return plan


@router.get("/runs/{run_id}/bundle")
async def bundle(run_id: UUID, plans: Annotated[PostgresRunStore, Depends(store)]):
    plan = await run(run_id, plans)
    try:
        content = await asyncio.to_thread(export_smoke_bundle, plan)
        if len(content) > 8 * 1024 * 1024:
            raise ValueError("Bundle exceeds the tenant download limit.")
    except Exception:
        raise HTTPException(503, "Tenant bundle unavailable.") from None
    return Response(
        content,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="testatlas-{run_id}.zip"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/runs", response_model=SavedRunPlan, status_code=201)
async def create_run(
    payload: RepositoryInspectRequest,
    request: Request,
    plans: Annotated[PostgresRunStore, Depends(store)],
):
    require_tenant_changes(request)
    client = request.app.state.github_metadata_client
    try:
        repository = parse_github_repository_url(payload.repository_url)
        async with asyncio.timeout(request.app.state.github_total_timeout_seconds):
            metadata = await client.inspect(repository)
            snapshot = await client.inspect_setup(repository, metadata.default_branch)
            paths = await client.list_commit_files(repository, snapshot.commit_sha)
        inventory = discover_repository_modules(repository, snapshot.commit_sha, paths)
        plan = build_run_plan(uuid4(), inventory, infer_repository_setup(snapshot))
    except ValueError:
        raise HTTPException(422, "Repository URL or plan is unsupported.") from None
    except RepositoryUnavailable:
        raise HTTPException(404, "Public repository unavailable.") from None
    except GitHubRateLimited:
        raise HTTPException(503, "Repository service rate limited.") from None
    except GitHubUpstreamUnavailable:
        raise HTTPException(502, "Repository service unavailable.") from None
    except TimeoutError:
        raise HTTPException(504, "Repository planning exceeded the time limit.") from None
    try:
        await durable_write(plans.save, plan)
    except Exception:
        raise HTTPException(503, "Tenant storage unavailable.") from None
    return plan


def require_tenant_changes(request):
    if not request.app.state.tenant_plan_creation_enabled:
        raise HTTPException(503, "Tenant plan creation is not enabled.")
    require_tenant_origin(request)


def require_tenant_origin(request):
    origin = request.headers.get("origin")
    if (
        len(request.headers.getlist("origin")) > 1
        or (origin is not None and origin != str(request.base_url).rstrip("/"))
        or (request.headers.get("sec-fetch-site") == "cross-site")
    ):
        raise HTTPException(403, "Cross-origin tenant changes are not allowed.")
