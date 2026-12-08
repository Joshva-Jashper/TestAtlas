"""Authenticated single-owner run planning. No execution is enabled here."""

import asyncio
import secrets
from html import escape
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from testatlas.api.schemas import RepositoryInspectRequest
from testatlas.domain.dashboard import DashboardTestCase, ModuleTestSummary, TestStatus
from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.preflight import PreflightAttempt
from testatlas.domain.repository import parse_github_repository_url
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.services.github_metadata import (
    GitHubRateLimited,
    GitHubUpstreamUnavailable,
    RepositoryUnavailable,
)
from testatlas.services.preflight import PreflightBusy
from testatlas.services.run_store import RunPlanStore
from testatlas.services.setup_inference import infer_repository_setup
from testatlas.services.smoke_suite import build_run_plan, export_smoke_bundle
from testatlas.web.dashboard import render_dashboard

_auth = HTTPBasic(auto_error=False)


def require_run_access(
    request: Request,
    credentials: Annotated[HTTPBasicCredentials | None, Depends(_auth)],
) -> None:
    token = request.app.state.run_access_token
    if token is None:
        raise HTTPException(503, "Run planning is disabled; configure a private run access token.")
    if credentials is None:
        raise HTTPException(401, "Sign in to view runs.", headers={"WWW-Authenticate": "Basic"})
    valid_user = secrets.compare_digest(credentials.username.encode(), b"testatlas")
    valid_password = secrets.compare_digest(
        credentials.password.encode(), token.get_secret_value().encode()
    )
    if not (valid_user and valid_password):
        raise HTTPException(401, "Invalid credentials.", headers={"WWW-Authenticate": "Basic"})


router = APIRouter(dependencies=[Depends(require_run_access)], tags=["runs"])


def _store(request: Request) -> RunPlanStore:
    return request.app.state.run_plan_store


async def _get(request: Request, run_id: UUID) -> SavedRunPlan:
    plan = await asyncio.to_thread(_store(request).get, run_id)
    if plan is None:
        raise HTTPException(404, "Run not found.")
    return plan


@router.post("/api/v1/runs", response_model=SavedRunPlan, status_code=201)
async def create_run(payload: RepositoryInspectRequest, request: Request) -> SavedRunPlan:
    try:
        repository = parse_github_repository_url(payload.repository_url)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    client = request.app.state.github_metadata_client
    try:
        async with asyncio.timeout(request.app.state.github_total_timeout_seconds):
            metadata = await client.inspect(repository)
            snapshot = await client.inspect_setup(repository, metadata.default_branch)
            paths = await client.list_commit_files(repository, snapshot.commit_sha)
    except TimeoutError as exc:
        raise HTTPException(504, "Run planning exceeded the time limit.") from exc
    except RepositoryUnavailable as exc:
        raise HTTPException(404, str(exc)) from exc
    except GitHubRateLimited as exc:
        raise HTTPException(503, str(exc)) from exc
    except GitHubUpstreamUnavailable as exc:
        raise HTTPException(502, str(exc)) from exc
    inventory = discover_repository_modules(repository, snapshot.commit_sha, paths)
    try:
        plan = build_run_plan(uuid4(), inventory, infer_repository_setup(snapshot))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    await asyncio.to_thread(_store(request).save, plan)
    return plan


@router.get("/api/v1/runs", response_model=list[SavedRunPlan])
async def list_runs(request: Request) -> list[SavedRunPlan]:
    return await asyncio.to_thread(_store(request).list_recent)


@router.get("/api/v1/runs/{run_id}", response_model=SavedRunPlan)
async def get_run(run_id: UUID, request: Request) -> SavedRunPlan:
    return await _get(request, run_id)


@router.get("/api/v1/runs/{run_id}/bundle")
async def get_bundle(run_id: UUID, request: Request) -> Response:
    plan = await _get(request, run_id)
    bundle = await asyncio.to_thread(export_smoke_bundle, plan)
    return Response(
        bundle,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="testatlas-{run_id}.zip"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


def _page(html: str) -> HTMLResponse:
    return HTMLResponse(
        html,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": (
                "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
                "form-action 'none'; frame-ancestors 'none'"
            ),
        },
    )


@router.get("/dashboard/runs", response_class=HTMLResponse, include_in_schema=False)
async def runs_page(request: Request) -> HTMLResponse:
    plans = await asyncio.to_thread(_store(request).list_recent)
    rows = "".join(
        f'<li><a href="/dashboard/runs/{plan.run_id}">'
        f"{escape(plan.inventory.repository)}</a> — {plan.created_at.isoformat()} "
        f"— {len(plan.tests)} smoke tests — not run</li>"
        for plan in plans
    )
    return _page(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        "<title>TestAtlas runs</title><h1>Saved run plans</h1>"
        f"<ul>{rows}</ul><p>No test executions have occurred.</p></html>"
    )


@router.get("/dashboard/runs/{run_id}", response_class=HTMLResponse, include_in_schema=False)
async def run_page(run_id: UUID, request: Request) -> HTMLResponse:
    plan = await _get(request, run_id)
    summaries = []
    for module in plan.inventory.modules:
        for kind in ("ui", "api"):
            tests = tuple(
                DashboardTestCase(
                    test_id=test.test_id, title=test.title, status=TestStatus(test.status)
                )
                for test in plan.tests
                if test.module_id == module.module_id and test.kind == kind
            )
            if tests:
                summaries.append(
                    ModuleTestSummary(
                        module_id=f"{kind}:{tests[0].test_id}",
                        module_name=f"{module.source_path} · {kind.upper()}",
                        tests=tests,
                    )
                )
    blockers = "".join(f"<li>{escape(value)}</li>" for value in plan.setup.blockers)
    limitations = "".join(f"<li>{escape(value)}</li>" for value in plan.limitations)
    preflight = await asyncio.to_thread(_store(request).latest_preflight, run_id)
    preflight_html = "<p>Application preflight: not requested.</p>"
    if preflight is not None:
        events = "".join(f"<li>{event.phase}</li>" for event in preflight.events)
        preflight_html = (
            f"<h3>Application preflight: {preflight.status}</h3>"
            f"<p>Reason: {preflight.reason_code or 'none'}. "
            f"Cleanup confirmed: {str(preflight.cleanup_confirmed).lower()}.</p>"
            f"<ol>{events}</ol><p>A ready preflight means temporary readiness was observed; "
            "its container has been removed. Smoke tests have not been executed.</p>"
        )
    details = (
        f'<section class="panel"><h2>{escape(plan.inventory.repository)}</h2>'
        f"<p>Commit: {plan.inventory.commit_sha} · Execution: not run</p>"
        f"<p>Setup: {plan.setup.status}. Discovered modules: {len(plan.inventory.modules)}. "
        "Only concrete page/API routes receive smoke tests; other modules remain uncovered.</p>"
        f"<ul>{blockers}</ul><ul>{limitations}</ul>{preflight_html}"
        f'<a href="/api/v1/runs/{plan.run_id}/bundle">Download executable smoke tests</a>'
        ' · <a href="/dashboard/runs">All runs</a></section>'
    )
    return _page(render_dashboard(summaries).replace("</header>", f"</header>{details}", 1))


@router.post("/api/v1/runs/{run_id}/preflight", response_model=PreflightAttempt, status_code=202)
async def start_preflight(run_id: UUID, request: Request) -> PreflightAttempt:
    plan = await _get(request, run_id)
    try:
        return await request.app.state.preflight_service.start(plan)
    except PreflightBusy as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/api/v1/runs/{run_id}/preflight", response_model=PreflightAttempt)
async def get_preflight(run_id: UUID, request: Request) -> PreflightAttempt:
    await _get(request, run_id)
    attempt = await asyncio.to_thread(_store(request).latest_preflight, run_id)
    if attempt is None:
        raise HTTPException(404, "No preflight has been requested.")
    return attempt


@router.post("/api/v1/runs/{run_id}/preflight/cancel")
async def cancel_preflight(run_id: UUID, request: Request) -> dict[str, bool]:
    await _get(request, run_id)
    cancelled = await request.app.state.preflight_service.cancel(run_id)
    if not cancelled:
        raise HTTPException(409, "No active preflight exists on this worker.")
    return {"cancelled": True}
