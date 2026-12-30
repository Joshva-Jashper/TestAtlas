"""Personal execution history, evidence-derived explanations and offline report export."""

import asyncio
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse

from testatlas.api.tenant_execution import owned_attempt
from testatlas.api.tenant_reads import run
from testatlas.api.tenant_source_plans import OwnedStore
from testatlas.services.execution_identity import validate_execution_identity
from testatlas.services.execution_report import execution_report
from testatlas.services.failure_explanations import build_failure_report
from testatlas.services.personal_execution_comparison import execution_comparison
from testatlas.services.personal_execution_history import execution_history
from testatlas.web.execution_report import REPORT_CSP, report_document

router = APIRouter(tags=["personal execution history"])


@router.get("/api/v2/runs/{run_id}/executions/{attempt_id}/comparison")
async def comparison(
    run_id: UUID,
    attempt_id: UUID,
    baseline_attempt_id: UUID,
    plans: OwnedStore,
    baseline_run_id: UUID | None = None,
):
    try:
        return await asyncio.to_thread(
            execution_comparison,
            plans,
            run_id,
            attempt_id,
            baseline_attempt_id,
            baseline_run_id=baseline_run_id,
        )
    except LookupError:
        raise HTTPException(404, "Comparison run or attempt not found.") from None
    except (ValueError, TypeError):
        raise HTTPException(
            409,
            "Choose distinct terminal functional attempts from the same repository; "
            "saved identities must be consistent.",
        ) from None
    except Exception:
        raise HTTPException(503, "Execution comparison unavailable.") from None


@router.get("/api/v2/runs/{run_id}/executions")
async def history(
    run_id: UUID,
    plans: OwnedStore,
    limit: int = Query(default=20, ge=1, le=50),
    before: UUID | None = None,
):
    try:
        return await asyncio.to_thread(execution_history, plans, run_id, limit=limit, before=before)
    except LookupError:
        raise HTTPException(404, "Execution history or cursor not found.") from None
    except (ValueError, TypeError):
        raise HTTPException(409, "Saved execution history is inconsistent.") from None
    except Exception:
        raise HTTPException(503, "Execution history unavailable.") from None


@router.get("/api/v2/runs/{run_id}/executions/{attempt_id}/explanation")
async def explanation(run_id: UUID, attempt_id: UUID, plans: OwnedStore):
    attempt = await owned_attempt(run_id, attempt_id, plans)
    plan = await run(run_id, plans)
    try:
        report = await asyncio.to_thread(build_failure_report, plan, attempt)
        expired = await asyncio.to_thread(plans.artifact_purge, attempt_id)
        cases = tuple(
            case.model_copy(
                update={
                    "artifacts": ()
                    if expired is not None
                    else tuple(
                        link.model_copy(
                            update={
                                "url": f"/api/v2/runs/{run_id}/executions/{attempt_id}/artifacts/"
                                + link.artifact_id
                            }
                        )
                        for link in case.artifacts
                    )
                }
            )
            for case in report.cases
        )
        return {
            "report": report.model_copy(update={"cases": cases}),
            "evidence_expired": expired is not None,
        }
    except (ValueError, TypeError):
        raise HTTPException(409, "Saved execution explanation is inconsistent.") from None
    except Exception:
        raise HTTPException(503, "Execution explanation unavailable.") from None


@router.get("/api/v2/runs/{run_id}/executions/{attempt_id}/report")
async def download_report(run_id: UUID, attempt_id: UUID, plans: OwnedStore):
    try:
        report = await asyncio.to_thread(
            execution_report, plans, run_id, attempt_id, validate=validate_execution_identity
        )
        document = report_document(report)
    except LookupError:
        raise HTTPException(404, "Execution report not found.") from None
    except (ValueError, TypeError):
        raise HTTPException(409, "Saved execution report is inconsistent.") from None
    except Exception:
        raise HTTPException(503, "Execution report unavailable.") from None
    return HTMLResponse(
        document,
        headers={
            "Content-Disposition": f'attachment; filename="testatlas-{run_id}-{attempt_id}.html"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": REPORT_CSP + "; frame-ancestors 'none'",
        },
    )
