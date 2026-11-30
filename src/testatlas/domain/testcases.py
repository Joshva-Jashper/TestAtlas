from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from testatlas.domain.modules import RepositoryModuleMap

_REPOSITORY_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
_COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")
_CASE_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{0,79}$")
ShortText = Annotated[str, Field(min_length=1, max_length=500)]
StepText = Annotated[str, Field(min_length=1, max_length=1000)]

TestKind = Literal["browser", "api", "logic"]
Confidence = Literal["high", "medium", "low"]
ExpectationBasis = Literal["documented", "assumption", "clarification_needed"]


class CandidateTestCase(BaseModel):
    """A reviewable natural-language proposal; its steps are not executable code."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    case_id: str = Field(pattern=_CASE_ID_PATTERN.pattern)
    module_id: str = Field(min_length=1, max_length=1200)
    kind: TestKind
    goal: ShortText
    setup_assumptions: tuple[ShortText, ...] = Field(max_length=12)
    steps: tuple[StepText, ...] = Field(min_length=1, max_length=30)
    assertions: tuple[StepText, ...] = Field(min_length=1, max_length=20)
    expected_behavior: ShortText
    expectation_basis: ExpectationBasis
    expectation_evidence: tuple[ShortText, ...] = Field(max_length=10)
    rationale: str = Field(min_length=1, max_length=2000)
    confidence: Confidence

    @model_validator(mode="after")
    def require_evidence_for_documented_behavior(self) -> CandidateTestCase:
        if self.expectation_basis == "documented" and not self.expectation_evidence:
            raise ValueError("Documented expected behavior must include supporting evidence.")
        return self


class CandidateTestBatch(BaseModel):
    """Candidate tests bound to the exact repository, commit, and module inventory."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    repository: str = Field(pattern=_REPOSITORY_PATTERN.pattern)
    commit_sha: str = Field(pattern=_COMMIT_PATTERN.pattern)
    module_ids: tuple[str, ...] = Field(max_length=5000)
    candidates: tuple[CandidateTestCase, ...] = Field(max_length=500)

    @model_validator(mode="after")
    def validate_candidates(self) -> CandidateTestBatch:
        if len(self.module_ids) != len(set(self.module_ids)):
            raise ValueError("Candidate batch module references must be unique.")
        candidate_ids = [candidate.case_id for candidate in self.candidates]
        if len(candidate_ids) != len(set(candidate_ids)):
            raise ValueError("Candidate test case identifiers must be unique within a batch.")
        known_modules = set(self.module_ids)
        if any(candidate.module_id not in known_modules for candidate in self.candidates):
            raise ValueError("Every candidate test must reference a discovered module.")
        return self


def bind_candidates_to_inventory(
    inventory: RepositoryModuleMap,
    candidates: tuple[CandidateTestCase, ...],
) -> CandidateTestBatch:
    """Bind proposals to trusted discovery output and reject unknown module references."""
    return CandidateTestBatch(
        repository=inventory.repository,
        commit_sha=inventory.commit_sha,
        module_ids=tuple(module.module_id for module in inventory.modules),
        candidates=candidates,
    )
