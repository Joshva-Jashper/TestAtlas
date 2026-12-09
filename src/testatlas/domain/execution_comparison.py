"""Read-only comparisons of saved definitions and recorded outcomes."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from testatlas.domain.execution import TestOutcome
from testatlas.domain.failure_explanation import EvidenceLink

Change = Literal[
    "new_failure",
    "recovered",
    "still_failing",
    "still_passing",
    "inconclusive",
    "definition_changed",
    "added",
    "removed",
    "ambiguous",
]


class ExecutionReference(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    run_id: UUID
    attempt_id: UUID
    commit_sha: str
    status: str
    started_at: datetime
    cleanup_confirmed: bool
    restricted_evidence: bool
    explanation_url: str
    snapshot_digest: str


class ComparedTest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    test_id: str
    title: str
    definition: dict[str, Any]
    definition_digest: str
    outcome: TestOutcome | None
    artifacts: tuple[EvidenceLink, ...]


class CaseComparison(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["ui", "api"]
    module_id: str
    path: str
    change: Change
    baseline: tuple[ComparedTest, ...]
    current: tuple[ComparedTest, ...]
    duration_change_ms: int | None = None


class ExecutionComparison(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal["1"] = "1"
    repository: str
    baseline: ExecutionReference
    current: ExecutionReference
    same_commit: bool
    setup_changed: bool
    credential_profile_changed: bool
    counts: dict[str, int]
    cases: tuple[CaseComparison, ...]
    notes: tuple[str, ...] = (
        "Status changes are observations, not confirmed code regressions, fixes or flakiness.",
        "Only identical saved check definitions with passed/failed outcomes are compared directly.",
        "Runtime state, worker configuration and execution-only credential values "
        "cannot be reconstructed from these records.",
        "Duration differences are single observations, not performance conclusions.",
        "Artifact contents are not interpreted; "
        "existing private download routes verify available bytes.",
    )
