from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from testatlas.domain.ui_flow import concrete_path

Confidence = Literal["high", "medium", "low"]
SetupStatus = Literal["ready", "needs_review", "unsupported"]


class SetupSnapshot(BaseModel):
    """Bounded, commit-pinned repository facts supplied to setup inference."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    root_files: frozenset[str]
    package_json: str | None = None
    nvmrc: str | None = None
    vite_config_path: str | None = None
    vite_config: str | None = None
    setup_config: str | None = None
    unreadable_files: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


class RedisDependency(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    type: Literal["redis"]
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$", max_length=30)


class ExpressSetupDeclaration(BaseModel):
    """Bounded readiness data; never command/environment overrides or remote probe URLs."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[1]
    profile: Literal["node-npm-express"]
    port: int = Field(strict=True, ge=1, le=65535)
    health_check_path: str = Field(min_length=1, max_length=400)
    services: tuple[RedisDependency, ...] = Field(
        default=(), max_length=1, exclude_if=lambda value: not value
    )

    @field_validator("version", mode="before")
    @classmethod
    def explicit_version(cls, value):
        if type(value) is not int or value != 1:
            raise ValueError("Setup declaration version must be integer 1.")
        return value

    _path = field_validator("health_check_path")(concrete_path)

    @model_validator(mode="after")
    def dependency_port(self):
        if self.services and self.port == 6379:
            raise ValueError("Application port must differ from the fixed Redis port.")
        return self


class SetupEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    field: str
    value: str
    source_path: str
    confidence: Confidence
    note: str | None = None


class RepositorySetupPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: SetupStatus
    profile: str | None = None
    commit_sha: str
    runtime: str | None = None
    runtime_version: str | None = None
    package_manager: str | None = None
    install_command: str | None = None
    build_command: str | None = None
    start_command: str | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    health_check_path: str | None = None
    services: tuple[RedisDependency, ...] = Field(
        default=(), max_length=1, exclude_if=lambda value: not value
    )
    evidence: tuple[SetupEvidence, ...] = ()
    blockers: tuple[str, ...] = ()
