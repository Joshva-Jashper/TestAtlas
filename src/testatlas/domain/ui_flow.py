"""Declarative browser interactions: bounded data, no selectors or JavaScript programs."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def concrete_path(value):
    if (
        len(value) > 400
        or not re.fullmatch(r"/[A-Za-z0-9_./~-]*", value)
        or value.startswith("//")
        or any(part in {".", ".."} for part in value.split("/"))
    ):
        raise ValueError("UI flows require a concrete same-origin path.")
    return value


class UiLocator(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    by: Literal["role", "label", "test_id"]
    name: str = Field(min_length=1, max_length=120)
    role: (
        Literal["button", "textbox", "checkbox", "combobox", "link", "heading", "status", "alert"]
        | None
    ) = None

    @model_validator(mode="after")
    def role_matches_strategy(self):
        if (self.by == "role") != (self.role is not None):
            raise ValueError("Role locators require a role; other strategies cannot supply one.")
        return self


class UiAction(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    action: Literal["fill", "click", "check", "uncheck", "select_option"]
    locator: UiLocator
    value: str | None = Field(default=None, max_length=200)
    secret_ref: str | None = Field(
        default=None, pattern=r"^[a-z][a-z0-9_]{0,39}$", exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def fill_value(self):
        inputs = int(self.value is not None) + int(self.secret_ref is not None)
        if self.action == "select_option":
            if self.value is None or self.secret_ref is not None:
                raise ValueError(
                    "Selection requires one synthetic value and no credential reference."
                )
        elif inputs != (1 if self.action == "fill" else 0):
            raise ValueError(
                "Fill requires exactly one synthetic value or named credential reference."
            )
        return self


class UiAssertion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    assertion: Literal["visible", "text", "value", "checked"]
    locator: UiLocator
    value: str | None = Field(default=None, max_length=200)
    checked: bool | None = Field(default=None, strict=True, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def expected_value(self):
        if self.assertion == "checked":
            if self.checked is None or self.value is not None:
                raise ValueError(
                    "Checked assertions require one boolean checked state and no value."
                )
        elif self.checked is not None or (self.assertion != "visible") != (self.value is not None):
            raise ValueError("Text/value assertions require a literal expected value.")
        return self


class UiNavigation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    action: Literal["navigate"]
    path: str = Field(max_length=400)
    _path = field_validator("path")(concrete_path)


class UiUrlAssertion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    assertion: Literal["url"]
    path: str = Field(max_length=400)
    _path = field_validator("path")(concrete_path)


class UiFlow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,79}$")
    title: str = Field(min_length=1, max_length=120)
    path: str = Field(max_length=400)
    actions: tuple[UiAction, ...] = Field(default=(), max_length=10)
    assertions: tuple[UiAssertion, ...] = Field(default=(), max_length=10)
    steps: tuple[UiAction | UiAssertion | UiNavigation | UiUrlAssertion, ...] = Field(
        default=(), max_length=25
    )
    _path = field_validator("path")(concrete_path)

    concrete_path = staticmethod(concrete_path)

    @property
    def action_count(self):
        return (
            sum(isinstance(step, UiAction) for step in self.steps)
            if self.steps
            else len(self.actions)
        )

    @property
    def assertion_count(self):
        return (
            sum(isinstance(step, (UiAssertion, UiUrlAssertion)) for step in self.steps)
            if self.steps
            else len(self.assertions)
        )

    @model_validator(mode="after")
    def evidence_budget(self):
        if self.steps:
            if self.actions or self.assertions:
                raise ValueError("Choose ordered steps or legacy actions/assertions, not both.")
            if not 1 <= self.action_count <= 10 or not 1 <= self.assertion_count <= 10:
                raise ValueError("Journeys require one to ten control actions and assertions.")
            if sum(isinstance(step, UiNavigation) for step in self.steps) > 5:
                raise ValueError("Journeys allow at most five navigation steps.")
        elif not self.actions or not self.assertions:
            raise ValueError("UI flows require actions and assertions or an ordered journey.")
        if len(self.model_dump_json().encode()) > 3500:
            raise ValueError("UI flow exceeds the reviewable evidence budget.")
        return self


class UiContractDocument(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[1]
    flows: tuple[UiFlow, ...] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def unique_flows(self):
        if len({flow.id for flow in self.flows}) != len(self.flows):
            raise ValueError("UI flow IDs must be unique.")
        return self


def ui_expectation(flow):
    return f"UI flow {flow.id} loads HTTP 200 and satisfies its declared UI assertions."
