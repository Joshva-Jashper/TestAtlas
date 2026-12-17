"""Persistable first-milestone plans, never execution results."""

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from testatlas.domain.api_workflow import ApiWorkflow
from testatlas.domain.header_parameters import validate_headers
from testatlas.domain.modules import RepositoryModuleMap
from testatlas.domain.query_parameters import concrete_path, validate_path, validate_query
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
    requires_bearer: bool = False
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
    path_template: str | None = Field(default=None, max_length=500, exclude_if=lambda v: v is None)
    response_shape: ResponseShape | None = None
    api_workflow: ApiWorkflow | None = Field(default=None, exclude_if=lambda value: value is None)
    ui_flow: UiFlow | None = None
    discover_dom: bool = False
    provenance: ContractProvenance | None = None
    status: Literal["not_run", "blocked"] = "not_run"

    @model_validator(mode="after")
    def query_scope(self):
        if (self.query_params or self.path_params or self.header_params) and (
            self.kind != "api" or self.api_workflow is not None
        ):
            raise ValueError("Request parameters require a standalone API GET check.")
        if self.path_params:
            if concrete_path(self.path_template or "", self.path_params) != self.path:
                raise ValueError("Path inputs must match the template and concrete request path.")
        elif self.path_template is not None:
            raise ValueError("Path templates require reviewed path inputs.")
        return self


class SavedRunPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    repository_access: Literal["public", "private"] = Field(
        default="public", exclude_if=lambda value: value == "public"
    )
    run_id: UUID
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    inventory: RepositoryModuleMap
    setup: RepositorySetupPlan
    tests: tuple[SmokeTest, ...]
    execution_status: Literal["not_run"] = "not_run"
    suite_kind: Literal["smoke", "contract", "interaction", "discovery"] = "smoke"
    compilation: CompilationOrigin | None = None
    discovery_origin: UUID | None = None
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
        if any(test.requires_bearer and test.kind != "api" for test in self.tests):
            raise ValueError("Bearer authentication is limited to API tests.")
        for case in self.tests:
            if case.api_workflow is not None and (
                self.suite_kind not in {"contract", "interaction"}
                or case.kind != "api"
                or case.ui_flow is not None
                or case.response_shape is not None
                or case.path != case.api_workflow.path
                or case.expected_http_status != case.api_workflow.steps[0].expected_status
                or case.requires_bearer != case.api_workflow.requires_bearer
            ):
                raise ValueError("API workflows require matching reviewed API definitions.")
        if self.suite_kind == "discovery":
            for case in self.tests:
                UiFlow.concrete_path(case.path)
            if len({case.path for case in self.tests}) != len(self.tests):
                raise ValueError("Discovery paths must be unique.")
            if (
                self.discovery_origin is None
                or self.compilation is not None
                or not 1 <= len(self.tests) <= 3
                or any(
                    not test.discover_dom
                    or test.kind != "ui"
                    or test.ui_flow is not None
                    or test.provenance is not None
                    or test.response_shape is not None
                    or test.expectation_basis != "assumption"
                    or test.expected_http_status != 200
                    for test in self.tests
                )
            ):
                raise ValueError("Discovery runs require bounded UI inspection definitions.")
        elif self.discovery_origin is not None or any(test.discover_dom for test in self.tests):
            raise ValueError("Only discovery runs can inspect the live DOM.")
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
        elif self.suite_kind != "discovery" and (
            self.compilation is not None
            or any(
                test.provenance is not None
                or test.query_params
                or test.path_params
                or test.expectation_basis != "assumption"
                or test.response_shape is not None
                or test.ui_flow is not None
                or test.expected_http_status != 200
                for test in self.tests
            )
        ):
            raise ValueError("Smoke runs cannot claim compiled contract expectations.")
        if len({test.test_id for test in self.tests}) != len(self.tests):
            raise ValueError("Executable test IDs must be unique.")
        return self
