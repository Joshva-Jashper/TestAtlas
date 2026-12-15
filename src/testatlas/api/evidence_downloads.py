"""Unauthenticated bridge and capability-authenticated file redemption, never link issuance."""

import asyncio

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from testatlas.api.artifact_files import artifact_response, load_artifact
from testatlas.services.artifact_grants import InvalidArtifactGrant
from testatlas.web.evidence_download import download_page

router = APIRouter(tags=["evidence"])


def grant_service(request):
    service = request.app.state.artifact_grants
    if service is None:
        raise HTTPException(503, "Evidence links are not configured.")
    return service


@router.get("/evidence-download", response_class=HTMLResponse, include_in_schema=False)
async def evidence_download_page():
    html, csp = download_page()
    return HTMLResponse(
        html,
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": csp,
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/api/v1/evidence-downloads")
async def redeem_evidence(request: Request):
    service = grant_service(request)
    origin = request.headers.get("origin")
    if origin is not None and origin != str(request.base_url).rstrip("/"):
        raise HTTPException(403, "Cross-origin evidence downloads are not allowed.")
    authorization = request.headers.get("authorization", "")
    try:
        if not authorization.startswith("Bearer "):
            raise InvalidArtifactGrant("Evidence link is invalid or expired.")
        claims = service.verify(authorization[7:])
        if claims.version == 2 and not await asyncio.to_thread(
            request.app.state.artifact_links.active, claims
        ):
            raise InvalidArtifactGrant("Evidence link is invalid or expired.")
    except InvalidArtifactGrant:
        raise HTTPException(
            401, "Evidence link is invalid or expired.", headers={"WWW-Authenticate": "Bearer"}
        ) from None
    artifact, content = await load_artifact(
        request.app.state.run_plan_store,
        claims.run_id,
        claims.attempt_id,
        claims.artifact_id,
        expected_metadata=claims.metadata_sha256,
    )
    return artifact_response(artifact, content)
