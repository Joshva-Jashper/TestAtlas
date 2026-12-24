"""Authenticated bounded history and explicit execution snapshot comparisons."""

import asyncio
import sqlite3
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse

from testatlas.api.runs import _get, _page, _store, require_run_access
from testatlas.domain.execution_comparison import ExecutionComparison
from testatlas.services.execution_comparisons import compare_executions, reference
from testatlas.services.execution_report import execution_report
from testatlas.services.failure_explanations import build_failure_report
from testatlas.web.execution_comparisons import comparison_document
from testatlas.web.execution_report import REPORT_CSP, report_document

router = APIRouter(tags=["execution history"], dependencies=[Depends(require_run_access)])


async def selected(request, run_id, attempt_id):
    plan = await _get(request, run_id)
    try:
        attempt = await asyncio.to_thread(_store(request).get_execution, run_id, attempt_id)
        if attempt is None:
            raise HTTPException(404, "Execution not found.")
        if attempt.attempt_id != attempt_id:
            raise ValueError("Execution identity mismatch")
        report = build_failure_report(plan, attempt)
    except ValueError as exc:
        raise HTTPException(409, "Stored execution identity requires review.") from exc
    return plan, attempt, report


async def comparison_for(request, plan, attempt, baseline_run_id, baseline_attempt_id):
    before_plan, before, _ = await selected(
        request, baseline_run_id or plan.run_id, baseline_attempt_id
    )
    try:
        return compare_executions(before_plan, before, plan, attempt)
    except ValueError as exc:
        raise HTTPException(
            409,
            "Choose distinct terminal functional executions from the same repository, "
            "with supported suite sizes.",
        ) from exc


@router.get("/api/v1/runs/{run_id}/executions")
async def execution_history(
    run_id: UUID,
    request: Request,
    limit: int = Query(default=20, ge=1, le=50),
    before: UUID | None = None,
):
    plan = await _get(request, run_id)
    try:
        attempts = await asyncio.to_thread(
            _store(request).list_executions, run_id, limit=limit + 1, before=before
        )
        for attempt in attempts:
            build_failure_report(plan, attempt)
    except LookupError as exc:
        raise HTTPException(404, "Execution history cursor not found for this run.") from exc
    except ValueError as exc:
        raise HTTPException(409, "Stored execution identity requires review.") from exc
    more = len(attempts) > limit
    items = []
    for attempt in attempts[:limit]:
        counts = {
            status: sum(outcome.status == status for outcome in attempt.outcomes)
            for status in ("passed", "failed", "skipped")
        }
        counts["not_recorded"] = len(plan.tests) - len(attempt.outcomes)
        items.append(
            {
                "execution": reference(plan, attempt),
                "reason_code": attempt.reason_code,
                "counts": counts,
            }
        )
    return {"items": items, "next_before": str(attempts[limit - 1].attempt_id) if more else None}


@router.get(
    "/api/v1/runs/{run_id}/executions/{attempt_id}/comparison", response_model=ExecutionComparison
)
async def execution_comparison(
    run_id: UUID,
    attempt_id: UUID,
    baseline_attempt_id: UUID,
    request: Request,
    baseline_run_id: UUID | None = None,
):
    plan, attempt, _ = await selected(request, run_id, attempt_id)
    return await comparison_for(request, plan, attempt, baseline_run_id, baseline_attempt_id)


@router.get("/dashboard/runs/{run_id}/executions/{attempt_id}", include_in_schema=False)
async def execution_snapshot(
    run_id: UUID,
    attempt_id: UUID,
    request: Request,
    baseline_attempt_id: UUID | None = None,
    baseline_run_id: UUID | None = None,
):
    plan, attempt, report = await selected(request, run_id, attempt_id)
    if baseline_run_id is not None and baseline_attempt_id is None:
        raise HTTPException(422, "Select a baseline attempt as well as its run.")
    comparison = (
        await comparison_for(request, plan, attempt, baseline_run_id, baseline_attempt_id)
        if baseline_attempt_id is not None
        else None
    )
    try:
        current_purged = await asyncio.to_thread(_store(request).artifact_purge, attempt_id)
        baseline_purged = (
            await asyncio.to_thread(_store(request).artifact_purge, baseline_attempt_id)
            if comparison is not None
            else None
        )
    except (sqlite3.Error, OSError, ValueError, TypeError):
        raise HTTPException(
            503, "Evidence retention status unavailable. Refresh to retry."
        ) from None
    return _page(
        comparison_document(
            plan,
            attempt,
            report,
            baseline_run_id=baseline_run_id,
            baseline_attempt_id=baseline_attempt_id,
            comparison=comparison,
            current_purged=bool(current_purged),
            baseline_purged=bool(baseline_purged),
            links_configured=request.app.state.artifact_grants is not None,
        )
    )


@router.get("/api/v1/runs/{run_id}/executions/{attempt_id}/report")
async def download_execution_report(run_id: UUID, attempt_id: UUID, request: Request):
    try:
        report = await asyncio.to_thread(execution_report, _store(request).path, run_id, attempt_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, "Stored execution identity requires review.") from exc
    except (sqlite3.Error, OSError) as exc:
        raise HTTPException(503, "Execution report unavailable. Refresh to retry.") from exc
    return HTMLResponse(
        report_document(report),
        headers={
            "Content-Disposition": f'attachment; filename="testatlas-{run_id}-{attempt_id}.html"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": REPORT_CSP + "; frame-ancestors 'none'",
        },
    )
