"""Persistable first-milestone plans, never execution results."""

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from testatlas.domain.modules import RepositoryModuleMap
from testatlas.domain.setup import RepositorySetupPlan


class SmokeTest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    test_id: str = Field(pattern=r"^[0-9a-f]{24}$")
    module_id: str
    module_name: str
    kind: Literal["ui", "api"]
    path: str
    title: str
    expectation: str
    expectation_basis: Literal["assumption"] = "assumption"
    status: Literal["not_run", "blocked"] = "not_run"


class SavedRunPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: UUID
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    inventory: RepositoryModuleMap
    setup: RepositorySetupPlan
    tests: tuple[SmokeTest, ...]
    execution_status: Literal["not_run"] = "not_run"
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
        return self
