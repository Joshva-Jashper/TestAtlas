"""Validated execution outcomes, distinct from proposed tests and setup readiness."""

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_EXECUTION_TESTS = 25


class TestOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    test_id: str = Field(pattern=r"^[0-9a-f]{24}$")
    status: Literal["passed", "failed", "skipped"]
    actual_http_status: int | None = Field(default=None, ge=100, le=599)
    body_visible: bool | None = None
    dom_controls_found: int | None = Field(default=None, ge=0, le=10)
    api_steps_completed: int = Field(default=0, ge=0, le=8)
    api_failed_step: str | None = Field(default=None, max_length=80)
    api_last_http_status: int | None = Field(default=None, ge=100, le=599)
    api_cleanup_status: Literal["not_run", "passed", "failed", "unavailable"] = "not_run"
    api_cleanup_http_status: int | None = Field(default=None, ge=100, le=599)
    ui_steps_completed: int = Field(default=0, ge=0, le=25)
    ui_actions_completed: int = Field(default=0, ge=0, le=10)
    ui_assertions_passed: int = Field(default=0, ge=0, le=10)
    ui_failed_step: str | None = Field(default=None, max_length=80)
    expected_http_status: int = Field(default=200, ge=200, le=299)
    json_shape_matches: bool | None = None
    json_error_path: str | None = Field(default=None, max_length=1200)
    error_code: Literal["assertion_failed", "browser_or_request_error", "runner_error"] | None = (
        None
    )
    duration_ms: int = Field(ge=0, le=1800000)

    @model_validator(mode="after")
    def passed_observation(self):
        if self.status == "passed" and (
            self.actual_http_status != self.expected_http_status
            or self.error_code is not None
            or self.json_shape_matches is False
            or self.json_error_path is not None
            or self.ui_failed_step is not None
            or self.api_failed_step is not None
            or self.api_cleanup_status in {"failed", "unavailable"}
        ):
            raise ValueError("Passed tests require matching observations without assertion errors.")
        return self


class StoredArtifact(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    artifact_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    relative_path: str = Field(max_length=512)
    media_type: Literal["application/json", "application/xml", "application/zip", "image/png"]
    size_bytes: int = Field(ge=1, le=5 * 1024**2)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class ExecutionEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    phase: Literal[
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
        "testing",
        "collecting",
    ]
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ExecutionAttempt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    attempt_id: UUID
    run_id: UUID
    commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    status: Literal["running", "succeeded", "failed", "blocked", "cancelled", "timed_out"] = (
        "running"
    )
    events: tuple[ExecutionEvent, ...] = Field(min_length=1, max_length=32)
    reason_code: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{0,63}$")
    restricted_evidence: bool = False
    cleanup_confirmed: bool = False
    source_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    outcomes: tuple[TestOutcome, ...] = Field(default=(), max_length=MAX_EXECUTION_TESTS)
    artifacts: tuple[StoredArtifact, ...] = Field(default=(), max_length=100)

    @model_validator(mode="after")
    def terminal_consistency(self):
        if self.status not in {"running", "succeeded"} and self.reason_code is None:
            raise ValueError("Unsuccessful execution needs a reason code.")
        if self.status == "succeeded" and (
            not self.cleanup_confirmed
            or not self.outcomes
            or any(test.status != "passed" for test in self.outcomes)
        ):
            raise ValueError("Success requires verified passed tests and confirmed cleanup.")
        return self
