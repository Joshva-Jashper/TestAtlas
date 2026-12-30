"""Explicit exact-attempt retention, bound to a verified personal workspace."""

import asyncio
from functools import partial
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from testatlas.api.tenant_reads import require_tenant_origin
from testatlas.api.tenant_source_plans import OwnedStore
from testatlas.services.evidence_retention import EvidenceRetention, RetentionRejected
from testatlas.services.worker_tasks import durable_write
from testatlas.services.workspace_status import ObservationStore

router = APIRouter(tags=["personal evidence retention"])


class RemoveEvidenceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    minimum_age_days: int = Field(default=30, strict=True, ge=1, le=3650)
    confirm_removal: bool

    @field_validator("confirm_removal", mode="before")
    @classmethod
    def explicit_confirmation(cls, value):
        if value is not True:
            raise ValueError("Explicit evidence removal confirmation is required.")
        return value


BLOCK_REASONS = {
    "evidence_already_purged": "Evidence was already removed under retention.",
    "terminal_cleanup_required": "The attempt must be terminal with cleanup confirmed.",
    "execution_still_owned": "A worker lease or active job still owns this attempt.",
    "retention_clock_unavailable": "No verified terminal-save age is available.",
    "retention_clock_uncertain": "The saved evidence age cannot be verified.",
    "evidence_too_recent": "Evidence is newer than the selected minimum age.",
    "artifact_inventory_mismatch": "Saved evidence inventory could not be verified.",
    "artifact_integrity_mismatch": "Saved evidence integrity could not be verified.",
    "execution_identity_mismatch": "The saved execution identity could not be verified.",
    "saved_plan_mismatch": "The saved plan identity could not be verified.",
}


@router.get("/api/v2/runs/{run_id}/executions/{attempt_id}/evidence-retention")
async def preview(
    run_id: UUID,
    attempt_id: UUID,
    plans: OwnedStore,
    minimum_age_days: int = Query(default=30, ge=1, le=3650),
):
    try:
        return await asyncio.to_thread(
            EvidenceRetention(ObservationStore(plans)).preview,
            attempt_id,
            minimum_age_days=minimum_age_days,
            expected_run_id=run_id,
        )
    except RetentionRejected as error:
        if str(error) == "execution_not_found":
            raise HTTPException(404, "Execution not found.") from None
        return {
            "run_id": run_id,
            "attempt_id": attempt_id,
            "status": "blocked",
            "reason": BLOCK_REASONS.get(str(error), "Evidence removal eligibility is unverified."),
        }
    except (ValueError, TypeError):
        raise HTTPException(409, "Saved retention metadata is inconsistent.") from None
    except Exception:
        raise HTTPException(503, "Evidence retention preview unavailable.") from None


@router.post("/api/v2/runs/{run_id}/executions/{attempt_id}/evidence-retention")
async def remove(
    run_id: UUID,
    attempt_id: UUID,
    payload: RemoveEvidenceRequest,
    request: Request,
    plans: OwnedStore,
):
    require_tenant_origin(request)
    try:
        return await durable_write(
            partial(
                EvidenceRetention(plans).apply,
                attempt_id,
                payload.expected_digest,
                minimum_age_days=payload.minimum_age_days,
                expected_run_id=run_id,
            )
        )
    except RetentionRejected as error:
        if str(error) == "execution_not_found":
            raise HTTPException(404, "Execution not found.") from None
        raise HTTPException(
            409, "Evidence removal conditions changed. Review a fresh preview."
        ) from None
    except (ValueError, TypeError):
        raise HTTPException(409, "Saved retention metadata is inconsistent.") from None
    except Exception:
        raise HTTPException(
            503, "Evidence removal could not be confirmed. Refresh the result."
        ) from None
