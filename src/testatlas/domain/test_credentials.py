"""Ephemeral inputs for one reviewed execution; values never serialize into saved models."""

import json
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

SecretName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
TestID = Annotated[str, Field(pattern=r"^[0-9a-f]{24}$")]


def required_secrets(plan):
    return {
        step.secret_ref
        for case in plan.tests
        if case.ui_flow is not None
        for step in (case.ui_flow.steps or case.ui_flow.actions)
        if getattr(step, "secret_ref", None) is not None
    }


class TestCredentials(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    allow_test_credentials: Literal[True]
    values: dict[SecretName, SecretStr] = Field(
        default_factory=dict, max_length=10, repr=False, exclude=True
    )
    api_bearer: dict[TestID, SecretStr] = Field(
        default_factory=dict, max_length=25, repr=False, exclude=True
    )

    @field_validator("allow_test_credentials", mode="before")
    @classmethod
    def explicit_consent(cls, value):
        if value is not True:
            raise ValueError("Explicit credential-sharing consent is required.")
        return value

    @model_validator(mode="after")
    def bounded_values(self):
        if not self.values and not self.api_bearer:
            raise ValueError("Supply credentials for this execution.")
        for value in (*self.values.values(), *self.api_bearer.values()):
            text = value.get_secret_value()
            if (
                not text.strip()
                or not 1 <= len(text) <= 4096
                or any(ord(c) < 32 or ord(c) == 127 for c in text)
            ):
                raise ValueError("Credentials must be bounded nonblank printable values.")
        if any(
            not re.fullmatch(r"[A-Za-z0-9._~+/=-]+", value.get_secret_value())
            for value in self.api_bearer.values()
        ):
            raise ValueError("Bearer credentials must be valid token strings.")
        return self

    def bind(self, plan):
        cases = {case.test_id: case for case in plan.tests}
        if plan.suite_kind == "discovery" or set(self.values) != required_secrets(plan):
            raise ValueError("Supply exactly the named credentials required by the reviewed tests.")
        if (
            not {case.test_id for case in plan.tests if case.requires_bearer}
            <= self.api_bearer.keys()
        ):
            raise ValueError("Supply a bearer credential for each authenticated API test.")
        if any(key not in cases or cases[key].kind != "api" for key in self.api_bearer):
            raise ValueError("Bearer credentials must reference selected API tests.")
        return self

    def runner_bytes(self):
        return json.dumps(
            {
                "values": {key: value.get_secret_value() for key, value in self.values.items()},
                "api_bearer": {
                    key: value.get_secret_value() for key, value in self.api_bearer.items()
                },
            }
        ).encode()
