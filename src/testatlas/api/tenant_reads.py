"""Opt-in tenant identity and read-only PostgreSQL plans, separate from legacy routes."""

import asyncio
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import SecretStr

from testatlas.services.postgres_runs import PostgresRunStore
from testatlas.services.supabase_identity import (
    AuthenticationRejected,
    IdentityUnavailable,
    SupabaseIdentity,
)

router = APIRouter(prefix="/api/v2", tags=["tenant reads"])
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
