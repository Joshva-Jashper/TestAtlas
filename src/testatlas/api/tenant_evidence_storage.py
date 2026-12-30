"""Read-only, verified-account evidence capacity; never initialize or edit policy."""

import asyncio
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from testatlas.api.tenant_source_plans import OwnedStore
from testatlas.domain.workspace_status import EvidenceCapacity
from testatlas.services.evidence_storage import EvidenceStorage

router = APIRouter(tags=["personal evidence storage"])


class PersonalEvidenceCapacity(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    observed_at: datetime
    capacity: EvidenceCapacity | None


def read_personal_capacity(plans):
    with plans._connect(readonly=True) as db:
        # Fresh accounts have no policy until the worker initializes execution.
        # Do not invent a configured quota or initialize it from an observation.
        policy = db.execute("SELECT 1 FROM evidence_storage_policy WHERE slot=1").fetchone()
        capacity = EvidenceCapacity.model_validate(EvidenceStorage.read(db)) if policy else None
        return PersonalEvidenceCapacity(observed_at=datetime.now(UTC), capacity=capacity)


@router.get("/api/v2/evidence-storage", response_model=PersonalEvidenceCapacity)
async def evidence_storage(plans: OwnedStore):
    try:
        return await asyncio.to_thread(read_personal_capacity, plans)
    except Exception:
        raise HTTPException(503, "Evidence capacity unavailable. Refresh to try again.") from None
