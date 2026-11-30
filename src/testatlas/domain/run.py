from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Final
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class RunStatus(StrEnum):
    QUEUED = "queued"
    PREPARING = "preparing"
    RUNNING = "running"
    COLLECTING = "collecting"
    CANCELLATION_REQUESTED = "cancellation_requested"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"


TERMINAL_RUN_STATUSES: Final[frozenset[RunStatus]] = frozenset(
    {
        RunStatus.SUCCEEDED,
        RunStatus.FAILED,
        RunStatus.BLOCKED,
        RunStatus.CANCELLED,
        RunStatus.TIMED_OUT,
    }
)

_ALLOWED_TRANSITIONS: Final[dict[RunStatus, frozenset[RunStatus]]] = {
    RunStatus.QUEUED: frozenset({RunStatus.PREPARING, RunStatus.CANCELLED, RunStatus.TIMED_OUT}),
    RunStatus.PREPARING: frozenset(
        {
            RunStatus.RUNNING,
            RunStatus.CANCELLATION_REQUESTED,
            RunStatus.FAILED,
            RunStatus.BLOCKED,
            RunStatus.TIMED_OUT,
        }
    ),
    RunStatus.RUNNING: frozenset(
        {
            RunStatus.COLLECTING,
            RunStatus.CANCELLATION_REQUESTED,
            RunStatus.FAILED,
            RunStatus.BLOCKED,
            RunStatus.TIMED_OUT,
        }
    ),
    RunStatus.COLLECTING: frozenset(
        {
            RunStatus.CANCELLATION_REQUESTED,
            RunStatus.SUCCEEDED,
            RunStatus.FAILED,
            RunStatus.BLOCKED,
            RunStatus.TIMED_OUT,
        }
    ),
    RunStatus.CANCELLATION_REQUESTED: frozenset(
        {RunStatus.CANCELLED, RunStatus.FAILED, RunStatus.TIMED_OUT}
    ),
    RunStatus.SUCCEEDED: frozenset(),
    RunStatus.FAILED: frozenset(),
    RunStatus.BLOCKED: frozenset(),
    RunStatus.CANCELLED: frozenset(),
    RunStatus.TIMED_OUT: frozenset(),
}
_REPOSITORY_PATTERN = r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$"
_COMMIT_PATTERN = r"^[0-9a-f]{40}$"
_REASON_CODE_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"
_REASONS_REQUIRED = frozenset({RunStatus.FAILED, RunStatus.BLOCKED, RunStatus.TIMED_OUT})


def _require_aware_datetime(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Run timestamps must include a timezone.")
    return value


class RunTransition(BaseModel):
    """An audit-safe state change; reason_code is not a free-form error message."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    from_status: RunStatus
    to_status: RunStatus
    occurred_at: datetime
    reason_code: str | None = Field(default=None, pattern=_REASON_CODE_PATTERN)

    _validate_timestamp = field_validator("occurred_at")(_require_aware_datetime)

    @model_validator(mode="after")
    def require_failure_reason(self) -> RunTransition:
        if self.to_status not in _ALLOWED_TRANSITIONS[self.from_status]:
            raise ValueError("Run transition history contains an illegal state change.")
        if self.to_status in _REASONS_REQUIRED and self.reason_code is None:
            raise ValueError("Failed, blocked, and timed-out transitions need a reason code.")
        return self


class RunLifecycle(BaseModel):
    """Immutable, commit-pinned run state, independent of storage or execution."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: UUID
    repository: str = Field(pattern=_REPOSITORY_PATTERN)
    commit_sha: str = Field(pattern=_COMMIT_PATTERN)
    status: RunStatus = RunStatus.QUEUED
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    transitions: tuple[RunTransition, ...] = ()

    _validate_timestamps = field_validator("created_at", "updated_at")(_require_aware_datetime)

    @model_validator(mode="after")
    def validate_transition_history(self) -> RunLifecycle:
        if self.updated_at < self.created_at:
            raise ValueError("A run cannot be updated before it was created.")
        if not self.transitions:
            if self.status != RunStatus.QUEUED:
                raise ValueError("A run without transition history must be queued.")
            return self

        expected_status = RunStatus.QUEUED
        previous_time = self.created_at
        for transition in self.transitions:
            if transition.from_status != expected_status:
                raise ValueError("Run transition history is not contiguous.")
            if transition.to_status not in _ALLOWED_TRANSITIONS[expected_status]:
                raise ValueError("Run transition history contains an illegal state change.")
            if transition.occurred_at < previous_time:
                raise ValueError("Run transition timestamps must be monotonic.")
            expected_status = transition.to_status
            previous_time = transition.occurred_at
        if expected_status != self.status or previous_time != self.updated_at:
            raise ValueError("Run status and updated timestamp must match the transition history.")
        return self

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_RUN_STATUSES


def transition_run(
    run: RunLifecycle,
    to_status: RunStatus,
    *,
    occurred_at: datetime | None = None,
    reason_code: str | None = None,
) -> RunLifecycle:
    """Return a new run value after validating one legal, monotonic state transition."""
    try:
        target_status = RunStatus(to_status)
    except ValueError as exc:
        raise ValueError("Unknown run status.") from exc
    timestamp = occurred_at or datetime.now(UTC)
    _require_aware_datetime(timestamp)
    if target_status not in _ALLOWED_TRANSITIONS[run.status]:
        raise ValueError(f"Run cannot transition from {run.status.value} to {target_status.value}.")
    if timestamp < run.updated_at:
        raise ValueError("Run transition timestamps must be monotonic.")

    transition = RunTransition(
        from_status=run.status,
        to_status=target_status,
        occurred_at=timestamp,
        reason_code=reason_code,
    )
    return RunLifecycle(
        run_id=run.run_id,
        repository=run.repository,
        commit_sha=run.commit_sha,
        status=target_status,
        created_at=run.created_at,
        updated_at=timestamp,
        transitions=(*run.transitions, transition),
    )
