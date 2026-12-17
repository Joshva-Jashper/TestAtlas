"""Commit-bound source observations, contract expectations, and reviewable proposals."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from testatlas.domain.api_workflow import ApiWorkflow
from testatlas.domain.header_parameters import validate_headers
from testatlas.domain.query_parameters import validate_path, validate_query
from testatlas.domain.testcases import CandidateTestCase
from testatlas.domain.ui_flow import UiFlow


class SourceEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    evidence_id: str = Field(pattern=r"^[0-9a-f]{24}$")
    source_path: str = Field(min_length=1, max_length=1024)
    source_url: str = Field(max_length=6500)
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    kind: Literal["contract", "implementation", "context"]
    locator: str = Field(max_length=1500)
    excerpt: str = Field(max_length=4000)
    redacted: bool = False


class SourceFact(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    fact_id: str = Field(pattern=r"^[0-9a-f]{24}$")
    module_id: str = Field(min_length=1, max_length=1200)
    kind: Literal["api_contract", "python_route", "ui_contract", "ui_observation", "api_workflow"]
    method: str = Field(max_length=10)
    route: str = Field(max_length=500)
    evidence_id: str = Field(pattern=r"^[0-9a-f]{24}$")
    expected_behavior: str = Field(max_length=500)
    requires_bearer: bool = False
    automatic_proposal: bool = False
    header_params: dict[str, str] = Field(default_factory=dict, exclude_if=lambda value: not value)
    _headers = field_validator("header_params", mode="before")(validate_headers)
    query_params: dict[str, str | int | float | bool] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )
    _query = field_validator("query_params", mode="before")(validate_query)
    path_params: dict[str, str | int] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )
    _path = field_validator("path_params", mode="before")(validate_path)
    api_workflow: ApiWorkflow | None = None
    ui_flow: UiFlow | None = None


class AnalysisModule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    module_id: str = Field(min_length=1, max_length=1200)
    source_path: str = Field(max_length=1024)
    kind: str = Field(max_length=40)


class SourceAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    analysis_id: UUID
    run_id: UUID
    repository: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
    commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    selected_files: tuple[str, ...] = Field(max_length=8)
    omitted_file_count: int = Field(ge=0)
    modules: tuple[AnalysisModule, ...] = Field(max_length=40)
    evidence: tuple[SourceEvidence, ...] = Field(max_length=80)
    facts: tuple[SourceFact, ...] = Field(max_length=64)
    warnings: tuple[str, ...] = Field(max_length=100)

    @model_validator(mode="after")
    def validate_references(self):
        evidence_ids = [item.evidence_id for item in self.evidence]
        module_ids = [item.module_id for item in self.modules]
        fact_ids = [item.fact_id for item in self.facts]
        if any(len(ids) != len(set(ids)) for ids in (evidence_ids, module_ids, fact_ids)):
            raise ValueError("Analysis identifiers must be unique.")
        if any(
            f.evidence_id not in evidence_ids or f.module_id not in module_ids for f in self.facts
        ):
            raise ValueError("Facts must reference included evidence and modules.")
        return self


class SourceProposal(CandidateTestCase):
    evidence_ids: tuple[str, ...] = Field(min_length=1, max_length=10)
    contract_fact_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{24}$")


class SourceProposalBatch(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    analysis_id: UUID
    run_id: UUID
    commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    provider: str = Field(max_length=80)
    model: str = Field(max_length=200)
    proposals: tuple[SourceProposal, ...] = Field(max_length=100)


def bind_source_proposals(analysis: SourceAnalysis, proposals, *, provider: str, model: str):
    evidence = {item.evidence_id: item for item in analysis.evidence}
    facts = {item.fact_id: item for item in analysis.facts}
    modules = {item.module_id: item for item in analysis.modules}
    ids = [item.case_id for item in proposals]
    if len(ids) != len(set(ids)):
        raise ValueError("Proposal IDs must be unique.")
    for proposal in proposals:
        if proposal.module_id not in modules or not set(proposal.evidence_ids) <= evidence.keys():
            raise ValueError("Proposal references unknown source evidence or modules.")
        if any(
            evidence[ref].source_path != modules[proposal.module_id].source_path
            for ref in proposal.evidence_ids
        ):
            raise ValueError("Proposal citations must belong to its source module.")
        if proposal.expectation_basis == "documented":
            fact = facts.get(proposal.contract_fact_id)
            if (
                fact is None
                or fact.kind not in {"api_contract", "ui_contract", "api_workflow"}
                or fact.module_id != proposal.module_id
                or fact.evidence_id not in proposal.evidence_ids
                or proposal.expected_behavior != fact.expected_behavior
                or proposal.assertions != (fact.expected_behavior,)
                or proposal.expectation_evidence != (fact.evidence_id,)
            ):
                raise ValueError(
                    "Documented expectations must exactly match an included contract fact."
                )
        elif proposal.contract_fact_id is not None or proposal.expectation_evidence:
            raise ValueError("Unverified expectations cannot claim contract evidence.")
    return SourceProposalBatch(
        analysis_id=analysis.analysis_id,
        run_id=analysis.run_id,
        commit_sha=analysis.commit_sha,
        provider=provider,
        model=model,
        proposals=proposals,
    )
