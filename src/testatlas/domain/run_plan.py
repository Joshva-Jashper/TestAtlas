"""Persistable first-milestone plans, never execution results."""

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from testatlas.domain.modules import RepositoryModuleMap
from testatlas.domain.response_shape import ResponseShape
from testatlas.domain.setup import RepositorySetupPlan
from testatlas.domain.ui_flow import UiFlow


class CompilationOrigin(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    source_run_id: UUID
    analysis_id: UUID
    proposal_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    reviewed: Literal[True] = True


class ContractProvenance(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    case_id: str
    fact_id: str = Field(pattern=r"^[0-9a-f]{24}$")
    evidence_id: str = Field(pattern=r"^[0-9a-f]{24}$")
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_path: str
    source_url: str
    locator: str


class SmokeTest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    test_id: str = Field(pattern=r"^[0-9a-f]{24}$")
    module_id: str
    module_name: str
    kind: Literal["ui", "api"]
    path: str
    title: str
    expectation: str
    expectation_basis: Literal["assumption", "documented"] = "assumption"
    expected_http_status: int = Field(default=200, ge=200, le=299)
    response_shape: ResponseShape | None = None
    ui_flow: UiFlow | None = None
    provenance: ContractProvenance | None = None
    status: Literal["not_run", "blocked"] = "not_run"


class SavedRunPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: UUID
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    inventory: RepositoryModuleMap
    setup: RepositorySetupPlan
    tests: tuple[SmokeTest, ...]
    execution_status: Literal["not_run"] = "not_run"
    suite_kind: Literal["smoke", "contract", "interaction"] = "smoke"
    compilation: CompilationOrigin | None = None
    limitations: tuple[str, ...] = (
        "Smoke expectations are assumptions, not verified application requirements.",
        "Path-only discovery can miss modules and cannot establish API methods or schemas.",
        "This plan is not an execution result; "
        "consult its execution attempts for verified outcomes.",
    )

    @model_validator(mode="after")
    def require_same_commit(self) -> "SavedRunPlan":
        if self.setup.commit_sha != self.inventory.commit_sha:
            raise ValueError("Setup and inventory must refer to the same commit.")
        if self.suite_kind in {"contract", "interaction"}:
            if (
                self.compilation is None
                or not self.tests
                or any(
                    test.provenance is None
                    or (
                        test.expectation_basis != "documented"
                        and not (
                            self.suite_kind == "interaction"
                            and test.kind == "ui"
                            and test.expectation_basis == "assumption"
                        )
                    )
                    or (
                        test.kind == "ui"
                        and (
                            test.ui_flow is None
                            or test.response_shape is not None
                            or test.path != test.ui_flow.path
                            or test.expected_http_status != 200
                        )
                    )
                    or (test.kind == "api" and test.ui_flow is not None)
                    for test in self.tests
                )
            ):
                raise ValueError(
                    "Contract runs require reviewed provenance and matching API/UI definitions."
                )
        elif self.compilation is not None or any(
            test.provenance is not None
            or test.expectation_basis != "assumption"
            or test.response_shape is not None
            or test.ui_flow is not None
            or test.expected_http_status != 200
            for test in self.tests
        ):
            raise ValueError("Smoke runs cannot claim compiled contract expectations.")
        if len({test.test_id for test in self.tests}) != len(self.tests):
            raise ValueError("Executable test IDs must be unique.")
        return self
