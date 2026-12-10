"""A durable request for one credential-free execution, distinct from its outcomes."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ExecutionJob(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    job_id: UUID
    run_id: UUID
    commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    created_at: datetime
    status: Literal["queued", "running", "succeeded", "failed", "blocked", "cancelled", "timed_out"]
    attempt_id: UUID | None = None
    cancel_requested: bool = False
    reason_code: str | None = None
    cleanup_confirmed: bool | None = None


class QueueExecutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
