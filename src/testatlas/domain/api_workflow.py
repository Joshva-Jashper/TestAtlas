"""Reviewed CRUD data for one disposable resource; no expressions, URLs or arbitrary code."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, model_validator

from testatlas.domain.ui_flow import concrete_path

Property = Annotated[str, Field(min_length=1, max_length=80)]
Scalar = StrictStr | StrictInt | StrictBool | None


class ApiStep(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    method: Literal["POST", "GET", "PUT", "PATCH", "DELETE"]
    path: str = Field(max_length=400)
    expected_status: int = Field(strict=True, ge=100, le=599)
    body: dict[Property, Scalar] | None = None
    json_equals: dict[Property, Scalar] = Field(default_factory=dict, max_length=10)
    capture_id_from: str | None = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,79}$")

    @model_validator(mode="after")
    def bounded_data(self):
        concrete_path(self.path.replace("/{id}", "/resource"))
        if self.path.count("{id}") > 1:
            raise ValueError("Only one complete resource-ID segment is supported.")
        if (self.method in {"POST", "PUT", "PATCH"}) != (self.body is not None):
            raise ValueError(
                "POST/PUT/PATCH require a synthetic JSON body; GET/DELETE cannot have one."
            )
        for fields in (self.body or {}, self.json_equals):
            if len(fields) > 10 or any(
                isinstance(value, str)
                and len(value) > 200
                or type(value) is int
                and abs(value) > 2**53 - 1
                for value in fields.values()
            ):
                raise ValueError("Workflow JSON exceeds the flat synthetic-data budget.")
        return self


class ApiCleanup(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    path: str = Field(max_length=400)
    expected_statuses: tuple[Annotated[int, Field(strict=True)], ...] = Field(
        min_length=1, max_length=3
    )

    @model_validator(mode="after")
    def cleanup_statuses(self):
        if len(set(self.expected_statuses)) != len(self.expected_statuses) or any(
            type(code) is not int or not (200 <= code < 300 or code == 404)
            for code in self.expected_statuses
        ):
            raise ValueError("Cleanup accepts explicit unique 2xx/404 statuses only.")
        return self


class ApiWorkflow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,79}$")
    title: str = Field(min_length=1, max_length=120)
    requires_bearer: bool = False
    steps: tuple[ApiStep, ...] = Field(min_length=2, max_length=8)
    cleanup: ApiCleanup

    @property
    def path(self):
        return self.steps[0].path

    @model_validator(mode="after")
    def resource_scope(self):
        first = self.steps[0]
        concrete_path(first.path)
        resource = first.path.rstrip("/") + "/{id}"
        if (
            first.method != "POST"
            or first.capture_id_from is None
            or not 200 <= first.expected_status < 300
        ):
            raise ValueError(
                "A workflow must first create and capture one resource with a successful POST."
            )
        if any(
            step.path != resource or step.capture_id_from is not None or step.method == "POST"
            for step in self.steps[1:]
        ):
            raise ValueError(
                "Later steps must address only the captured resource in the same collection."
            )
        if self.cleanup.path != resource:
            raise ValueError("Cleanup must DELETE only the captured resource.")
        if len(self.model_dump_json().encode()) > 3500:
            raise ValueError("API workflow exceeds the reviewable evidence budget.")
        return self


class ApiWorkflowDocument(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[1]
    workflows: tuple[ApiWorkflow, ...] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def unique_workflows(self):
        if len({flow.id for flow in self.workflows}) != len(self.workflows):
            raise ValueError("Workflow IDs must be unique.")
        return self


def api_workflow_expectation(flow):
    return f"API workflow {flow.id} satisfies its declared request checks and resource cleanup."


def valid_api_stage(case, stage):
    import re

    match = re.fullmatch(
        r"step:([1-8]):(POST|GET|PUT|PATCH|DELETE):(request|status|json|capture)", stage
    )
    if match is None or case.api_workflow is None:
        return False
    index, method, phase = match.groups()
    if int(index) > len(case.api_workflow.steps):
        return False
    step = case.api_workflow.steps[int(index) - 1]
    return (
        step.method == method
        and (phase != "capture" or step.capture_id_from is not None)
        and (phase != "json" or bool(step.capture_id_from or step.json_equals))
    )
