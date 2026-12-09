"""Declarative browser interactions: bounded data, no selectors or JavaScript programs."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class UiLocator(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    by: Literal["role", "label", "test_id"]
    name: str = Field(min_length=1, max_length=120)
    role: Literal["button", "textbox", "checkbox", "link", "heading", "status", "alert"] | None = (
        None
    )

    @model_validator(mode="after")
    def role_matches_strategy(self):
        if (self.by == "role") != (self.role is not None):
            raise ValueError("Role locators require a role; other strategies cannot supply one.")
        return self


class UiAction(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    action: Literal["fill", "click", "check", "uncheck"]
    locator: UiLocator
    value: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def fill_value(self):
        if (self.action == "fill") != (self.value is not None):
            raise ValueError("Only fill actions require a literal synthetic value.")
        return self


class UiAssertion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    assertion: Literal["visible", "text", "value"]
    locator: UiLocator
    value: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def expected_value(self):
        if (self.assertion != "visible") != (self.value is not None):
            raise ValueError("Text/value assertions require a literal expected value.")
        return self


class UiFlow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,79}$")
    title: str = Field(min_length=1, max_length=120)
    path: str = Field(max_length=400)
    actions: tuple[UiAction, ...] = Field(min_length=1, max_length=10)
    assertions: tuple[UiAssertion, ...] = Field(min_length=1, max_length=10)

    @field_validator("path")
    @classmethod
    def concrete_path(cls, value):
        if (
            len(value) > 400
            or not re.fullmatch(r"/[A-Za-z0-9_./~-]*", value)
            or value.startswith("//")
            or any(part in {".", ".."} for part in value.split("/"))
        ):
            raise ValueError("UI flows require a concrete same-origin path.")
        return value

    @model_validator(mode="after")
    def evidence_budget(self):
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
