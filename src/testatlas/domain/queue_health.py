"""Contact observations are not proof of execution health or cleanup."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class QueueHealth(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    observed_at: datetime
    queued_jobs: int = Field(ge=0)
    running_jobs: int = Field(ge=0)
    consumers_reporting: int = Field(ge=0, le=32)
    worker_slot: Literal["free", "reserved"]
    owner_contact: Literal[
        "not_applicable", "recent", "stale", "stopped", "untracked", "clock_uncertain"
    ]
    last_owner_heartbeat: datetime | None = None
    clock_warning: bool = False
    dispatch_state: Literal[
        "available", "no_consumer", "occupied", "owner_unobserved", "cleanup_hold"
    ]
    explanation: str
