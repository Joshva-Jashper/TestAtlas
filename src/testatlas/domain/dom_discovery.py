"""Bounded observations: reviewed select values and unchecked checkbox state only."""

import re
from typing import Annotated, Literal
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
    input_type: Literal["text", "search", "email", "tel", "url", "textarea", "select", "checkbox"]
    locator: UiLocator
    option_value: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
        strict=True,
        exclude_if=lambda value: value is None,
    )
    initial_checked: bool | None = Field(
        default=None, strict=True, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def supported_locator(self):
        if self.locator.by not in {"label", "test_id"}:
            raise ValueError("DOM input discovery requires a label or test ID.")
        if (self.input_type == "select") != (self.option_value is not None):
            raise ValueError("Only select observations require an option value.")
        if (self.input_type == "checkbox" and self.initial_checked is not False) or (
            self.input_type != "checkbox" and self.initial_checked is not None
        ):
            raise ValueError("Only unchecked checkbox observations carry an initial checked state.")
        if self.option_value is not None and (
            not self.option_value.strip()
            or any(ord(c) < 32 or ord(c) == 127 for c in self.option_value)
            or re.search(
                r"password|passwd|secret|token|api.?key|credit|card.?number|otp|one.?time|verification.?code",
                self.option_value,
                re.I,
            )
        ):
            raise ValueError("Choice value exceeds the public option profile.")
        return self


class DomForm(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    control_indices: tuple[Annotated[int, Field(strict=True, ge=0, le=9)], ...] = Field(
        min_length=2, max_length=3
    )

    @model_validator(mode="after")
    def ordered_members(self):
        if tuple(sorted(set(self.control_indices))) != self.control_indices:
            raise ValueError("Form members must be distinct and ordered.")
        return self


class DomPageReport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    profile: Literal[
        "live-dom-input-v1", "live-dom-control-v2", "live-dom-control-v3", "live-dom-control-v4"
    ] = "live-dom-input-v1"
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

    forms: tuple[DomForm, ...] = Field(default=(), max_length=5, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def consistent_counts(self):
        UiFlow.concrete_path(self.path)
        if self.profile not in {"live-dom-control-v3", "live-dom-control-v4"} and any(
            control.input_type == "checkbox" for control in self.controls
        ):
            raise ValueError("Checkbox observations require the v3 control profile.")
        if self.profile == "live-dom-input-v1" and any(
            control.input_type == "select" for control in self.controls
        ):
            raise ValueError("Select observations require the v2 control profile.")
        if self.scanned_controls != min(
            self.total_controls, 100
        ) or self.total_controls != self.excluded_controls + self.omitted_controls + len(
            self.controls
        ):
            raise ValueError("DOM discovery counts are inconsistent.")
        if self.forms and self.profile != "live-dom-control-v4":
            raise ValueError("Form observations require the v4 control profile.")
        members = [index for form in self.forms for index in form.control_indices]
        if len(members) != len(set(members)) or any(
            index >= len(self.controls) for index in members
        ):
            raise ValueError("Form references must be disjoint and refer to captured controls.")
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
