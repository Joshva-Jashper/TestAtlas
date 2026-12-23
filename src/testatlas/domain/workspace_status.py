"""Configuration and saved observations, never a runtime admission guarantee."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from testatlas.domain.queue_health import QueueHealth


class EvidenceCapacity(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    limit_bytes: int = Field(gt=0)
    revision: int = Field(ge=0)
    used_bytes: int = Field(ge=0)
    available_bytes: int = Field(ge=0)
    artifact_count: int = Field(ge=0)
    over_limit: bool


class WorkspaceStatus(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    observed_at: datetime
    scope: Literal["configuration_and_saved_observations"] = "configuration_and_saved_observations"
    runtime_verified: Literal[False] = False
    admission_guaranteed: Literal[False] = False
    execution_assessment: Literal[
        "attention_required", "busy", "configuration_observed", "no_execution_route_observed"
    ]
    preflight_configured: bool
    immediate_execution_configured: bool
    evidence_links_configured: bool
    queue: QueueHealth
    evidence: EvidenceCapacity
    reasons: tuple[
        Literal[
            "storage_capacity",
            "cleanup_reconciliation",
            "clock_uncertain",
            "worker_slot_reserved",
            "immediate_execution_unconfigured",
            "no_recent_queue_consumer",
            "evidence_links_optional",
        ],
        ...,
    ] = Field(max_length=7)
