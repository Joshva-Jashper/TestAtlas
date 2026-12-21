"""Compact, non-executable form observations; programs are rebuilt by the platform."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from testatlas.domain.ui_flow import UiLocator


class FormControl(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["fill", "select_option", "checkbox"]
    locator: UiLocator
    value: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
        strict=True,
        exclude_if=lambda value: value is None,
    )

    @model_validator(mode="after")
    def supported_input(self):
        if self.locator.by not in {"label", "test_id"}:
            raise ValueError("Observed form controls require a label or test ID.")
        if (self.kind != "checkbox") != (self.value is not None):
            raise ValueError("Only editable field/choice observations carry a value.")
        return self
