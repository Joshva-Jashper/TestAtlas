"""Small explicit JSON-shape subset, never arbitrary JSON Schema evaluation."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ResponseShape(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    type: Literal["object", "array", "string", "number", "integer", "boolean", "null"]
    properties: dict[str, "ResponseShape"] = Field(default_factory=dict)
    required: tuple[str, ...] = ()

    @model_validator(mode="after")
    def supported_shape(self):
        if self.type != "object" and (self.properties or self.required):
            raise ValueError("Only object shapes can declare properties or required names.")
        if (
            len(set(self.required)) != len(self.required)
            or not set(self.required) <= self.properties.keys()
        ):
            raise ValueError("Required names must uniquely reference declared properties.")
        stack, count = [(self, 0)], 0
        while stack:
            shape, depth = stack.pop()
            count += 1
            if (
                count > 40
                or depth > 4
                or any(not name or len(name) > 100 for name in shape.properties)
            ):
                raise ValueError("JSON shape exceeds the supported depth/name/node budget.")
            stack.extend((child, depth + 1) for child in shape.properties.values())
        return self
