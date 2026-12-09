"""Evidence-derived findings and unconfirmed hypotheses, never a root-cause verdict."""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class EvidenceFact(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    fact_id: str = Field(pattern=r"^[0-9a-f]{24}$")
    test_id: str | None = None
    kind: Literal["execution", "expectation", "observation", "artifact"]
    pointer: str
    text: str = Field(max_length=1800)


class Hypothesis(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    hypothesis_id: str
    title: str
    description: str
    checks: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    certainty: Literal["unconfirmed"] = "unconfirmed"


class EvidenceLink(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    artifact_id: str
    path: str
    url: str
    sha256: str


class CaseExplanation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    test_id: str
    title: str
    status: Literal["passed", "failed", "skipped", "not_run"]
    category: str
    summary: str
    expectation_basis: Literal["assumption", "documented"]
    evidence_ids: tuple[str, ...]
    hypotheses: tuple[Hypothesis, ...]
    artifacts: tuple[EvidenceLink, ...]


class FailureReport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal["1"] = "1"
    run_id: UUID
    attempt_id: UUID
    commit_sha: str
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    status: str
    summary: str
    safety_hold: bool
    facts: tuple[EvidenceFact, ...]
    run_hypotheses: tuple[Hypothesis, ...]
    cases: tuple[CaseExplanation, ...]
    limitations: tuple[str, ...] = (
        "Recorded mismatches are observations, not confirmed application defects.",
        "Screenshots, traces, logs and response bodies are not interpreted by this explanation.",
        "Timing, environment, test definition and application behavior "
        "need separate investigation.",
    )


FactID = Annotated[str, Field(pattern=r"^[0-9a-f]{24}$")]
HypothesisID = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,79}$")]


class HypothesisRanking(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    test_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{24}$")
    hypothesis_ids: tuple[HypothesisID, ...] = Field(min_length=1, max_length=3)
    evidence_ids: tuple[FactID, ...] = Field(min_length=1, max_length=10)


class FailureSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    rankings: tuple[HypothesisRanking, ...] = Field(max_length=10)


class SavedFailureRanking(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    run_id: UUID
    attempt_id: UUID
    report_digest: str
    provider: str
    model: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    rankings: tuple[HypothesisRanking, ...]


def bind_rankings(report, selection, *, provider, model):
    scopes = {
        None: report.run_hypotheses,
        **{case.test_id: case.hypotheses for case in report.cases},
    }
    seen = set()
    for choice in selection.rankings:
        if choice.test_id in seen or choice.test_id not in scopes:
            raise ValueError("Rankings must reference unique included scopes.")
        seen.add(choice.test_id)
        options = {item.hypothesis_id: item for item in scopes[choice.test_id]}
        if (
            len(set(choice.hypothesis_ids)) != len(choice.hypothesis_ids)
            or not set(choice.hypothesis_ids) <= options.keys()
        ):
            raise ValueError("Rankings can only select included hypotheses.")
        allowed = {ref for key in choice.hypothesis_ids for ref in options[key].evidence_ids}
        if (
            len(set(choice.evidence_ids)) != len(choice.evidence_ids)
            or not set(choice.evidence_ids) <= allowed
        ):
            raise ValueError("Rankings must cite evidence for their selected hypotheses.")
        core = {
            fact.fact_id
            for fact in report.facts
            if fact.test_id == choice.test_id
            and fact.kind == ("execution" if choice.test_id is None else "observation")
        }
        if not set(choice.evidence_ids) & core:
            raise ValueError("Rankings must cite an included execution or observation fact.")
    return SavedFailureRanking(
        run_id=report.run_id,
        attempt_id=report.attempt_id,
        report_digest=report.digest,
        provider=provider,
        model=model,
        rankings=selection.rankings,
    )
