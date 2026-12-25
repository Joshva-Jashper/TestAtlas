"""Owner-only API storage readiness, independent of workload admission."""

import asyncio

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from testatlas.api.runs import _store, require_run_access
from testatlas.services.api_readiness import storage_readable

router = APIRouter(tags=["health"], dependencies=[Depends(require_run_access)])


@router.get("/health/ready")
async def ready(request: Request):
    readable = await asyncio.to_thread(storage_readable, _store(request).path)
    return JSONResponse(
        {
            "status": "ready" if readable else "not_ready",
            "scope": "api_storage_readability",
            "reason_code": None if readable else "storage_unavailable",
            "execution_verified": False,
            "admission_guaranteed": False,
        },
        status_code=200 if readable else 503,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )
