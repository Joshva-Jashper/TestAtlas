"""Owner-scoped queue control and verified saved results; no API-process execution."""

import asyncio
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path, Request

from testatlas.api.artifact_files import artifact_response, load_artifact
from testatlas.api.tenant_reads import require_tenant_origin, run
from testatlas.api.tenant_source_plans import OwnedStore
from testatlas.domain.execution_job import QueueExecutionRequest
from testatlas.services.artifact_grants import metadata_digest
from testatlas.services.execution_jobs import ExecutionJobStore, QueueFull
from testatlas.services.worker_tasks import durable_write
from testatlas.services.workspace_status import ObservationStore, read_queue

router = APIRouter(tags=["personal execution"])


@router.get("/api/v2/execution-status")
async def status(request: Request, plans: OwnedStore):
    try:
        queue = await asyncio.to_thread(read_queue, plans)
    except Exception:
        raise HTTPException(503, "Execution observations unavailable.") from None
    return {"enabled": request.app.state.tenant_execution_enabled, "queue": queue}


@router.post("/api/v2/runs/{run_id}/jobs", status_code=202)
async def enqueue(
    run_id: UUID, payload: QueueExecutionRequest, request: Request, plans: OwnedStore
):
    require_tenant_origin(request)
    if not request.app.state.tenant_execution_enabled:
        raise HTTPException(503, "Personal execution is not enabled.")
    parent = await run(run_id, plans)
    if parent.repository_access == "private":
        raise HTTPException(
            409, "Private checkout requires request-only access and cannot be queued."
        )
    try:
        return await durable_write(ExecutionJobStore(plans, initialize=False).enqueue, parent)
    except QueueFull:
        raise HTTPException(429, "Execution queue is full. Try again after jobs finish.") from None
    except ValueError:
        raise HTTPException(
            422, "This plan requires immediate credentials or a supported suite."
        ) from None
    except Exception:
        raise HTTPException(503, "Execution queue unavailable.") from None


@router.get("/api/v2/runs/{run_id}/jobs")
async def jobs(run_id: UUID, plans: OwnedStore):
    await run(run_id, plans)
    try:
        items = await asyncio.to_thread(
            ExecutionJobStore(ObservationStore(plans), initialize=False).list_recent, run_id
        )
    except Exception:
        raise HTTPException(503, "Execution jobs unavailable.") from None
    return {"items": items}


@router.get("/api/v2/runs/{run_id}/jobs/{job_id}")
async def job(run_id: UUID, job_id: UUID, plans: OwnedStore):
    await run(run_id, plans)
    try:
        item = await asyncio.to_thread(
            ExecutionJobStore(ObservationStore(plans), initialize=False).get, run_id, job_id
        )
    except Exception:
        raise HTTPException(503, "Execution job unavailable.") from None
    if item is None:
        raise HTTPException(404, "Execution job not found.")
    return item


@router.post("/api/v2/runs/{run_id}/jobs/{job_id}/cancel")
async def cancel(
    run_id: UUID, job_id: UUID, payload: QueueExecutionRequest, request: Request, plans: OwnedStore
):
    # Cancellation remains available after admissions are disabled.
    require_tenant_origin(request)
    await run(run_id, plans)
    try:
        item = await durable_write(
            ExecutionJobStore(plans, initialize=False).request_cancel, run_id, job_id
        )
    except Exception:
        raise HTTPException(503, "Execution cancellation unavailable.") from None
    if item is None:
        raise HTTPException(404, "Execution job not found.")
    return item


async def owned_attempt(run_id, attempt_id, plans):
    parent = await run(run_id, plans)
    try:
        attempt = await asyncio.to_thread(plans.get_execution, run_id, attempt_id)
    except Exception:
        raise HTTPException(503, "Execution result unavailable.") from None
    if attempt is None:
        raise HTTPException(404, "Execution result not found.")
    ids = [item.test_id for item in attempt.outcomes]
    known = {item.test_id: item for item in parent.tests}
    if (
        attempt.run_id != run_id
        or attempt.attempt_id != attempt_id
        or attempt.commit_sha != parent.inventory.commit_sha
        or len(ids) != len(set(ids))
        or not set(ids) <= known.keys()
        or (attempt.status == "succeeded" and set(ids) != known.keys())
        or any(
            item.expected_http_status != known[item.test_id].expected_http_status
            for item in attempt.outcomes
            if item.test_id in known
        )
        or len({a.artifact_id for a in attempt.artifacts}) != len(attempt.artifacts)
    ):
        raise HTTPException(409, "Saved execution identity is inconsistent.")
    return attempt


@router.get("/api/v2/runs/{run_id}/executions/{attempt_id}")
async def result(run_id: UUID, attempt_id: UUID, plans: OwnedStore):
    attempt = await owned_attempt(run_id, attempt_id, plans)
    try:
        expired = await asyncio.to_thread(plans.artifact_purge, attempt_id)
    except Exception:
        raise HTTPException(503, "Evidence status unavailable.") from None
    return {"attempt": attempt, "evidence_expired": expired is not None}


@router.get("/api/v2/runs/{run_id}/executions/{attempt_id}/artifacts/{artifact_id}")
async def artifact(
    run_id: UUID,
    attempt_id: UUID,
    artifact_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")],
    plans: OwnedStore,
):
    attempt = await owned_attempt(run_id, attempt_id, plans)
    expected = next((a for a in attempt.artifacts if a.artifact_id == artifact_id), None)
    if expected is None:
        raise HTTPException(404, "Evidence not found.")
    try:
        metadata, content = await load_artifact(
            plans, run_id, attempt_id, artifact_id, expected_metadata=metadata_digest(expected)
        )
    except HTTPException as error:
        if error.status_code == 401:
            raise HTTPException(409, "Evidence metadata changed. Refresh the result.") from None
        raise
    except Exception:
        raise HTTPException(503, "Evidence unavailable.") from None
    return artifact_response(metadata, content)
