from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

PreflightPhase = Literal[
    "reconciled",
    "queued",
    "checkout",
    "provisioning",
    "runtime",
    "dependencies",
    "install",
    "build",
    "starting",
    "readiness",
]


class PreflightEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    phase: PreflightPhase
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class PreflightAttempt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    attempt_id: UUID
    run_id: UUID
    commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    status: Literal["running", "ready", "failed", "blocked", "cancelled", "timed_out"] = "running"
    events: tuple[PreflightEvent, ...] = ()
    reason_code: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{0,63}$")
    source_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    cleanup_confirmed: bool = False

    @model_validator(mode="after")
    def require_terminal_reason(self):
        if self.status not in {"running", "ready"} and self.reason_code is None:
            raise ValueError("Unsuccessful preflights require a reason code.")
        return self
