"""Bounded untrusted browser observations; values and page HTML are never part of this schema."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from testatlas.domain.ui_flow import UiFlow, UiLocator


class BrowserDiscoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: tuple[str, ...] = Field(default=("/",), min_length=1, max_length=3)

    @model_validator(mode="after")
    def concrete_paths(self):
        for path in self.paths:
            UiFlow.concrete_path(path)
        if len(set(self.paths)) != len(self.paths):
            raise ValueError("Discovery paths must be unique.")
        return self


class DomControl(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    input_type: Literal["text", "search", "email", "tel", "url", "textarea"]
    locator: UiLocator

    @model_validator(mode="after")
    def supported_locator(self):
        if self.locator.by not in {"label", "test_id"}:
            raise ValueError("DOM input discovery requires a label or test ID.")
        return self


class DomPageReport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    profile: Literal["live-dom-input-v1"] = "live-dom-input-v1"
    run_id: UUID
    attempt_id: UUID
    commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    test_id: str = Field(pattern=r"^[0-9a-f]{24}$")
    path: str = Field(max_length=400)
    total_controls: int = Field(ge=0, le=500)
    scanned_controls: int = Field(ge=0, le=100)
    excluded_controls: int = Field(ge=0, le=100)
    omitted_controls: int = Field(ge=0, le=500)
    controls: tuple[DomControl, ...] = Field(max_length=10)

    @model_validator(mode="after")
    def consistent_counts(self):
        UiFlow.concrete_path(self.path)
        if self.scanned_controls != min(
            self.total_controls, 100
        ) or self.total_controls != self.excluded_controls + self.omitted_controls + len(
            self.controls
        ):
            raise ValueError("DOM discovery counts are inconsistent.")
        locators = [control.locator.model_dump_json() for control in self.controls]
        if len(locators) != len(set(locators)):
            raise ValueError("DOM control locators must be unique.")
        return self


def validate_dom_report(raw, plan, case, attempt_id):
    from testatlas.services.source_analysis import _SECRET

    if len(raw) > 64 * 1024 or _SECRET.search(raw.decode("utf-8")):
        raise ValueError("DOM report exceeds its size/privacy profile.")
    report = DomPageReport.model_validate_json(raw)
    if (
        report.run_id != plan.run_id
        or report.attempt_id != attempt_id
        or report.commit_sha != plan.inventory.commit_sha
        or report.test_id != case.test_id
        or report.path != case.path
    ):
        raise ValueError("DOM report identity does not match its saved run.")
    return report
