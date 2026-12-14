"""Small explicit JSON-shape subset, never arbitrary JSON Schema evaluation."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ResponseShape(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    type: Literal["object", "array", "string", "number", "integer", "boolean", "null"]
    properties: dict[str, "ResponseShape"] = Field(default_factory=dict)
    required: tuple[str, ...] = ()

    items: "ResponseShape | None" = Field(default=None, exclude_if=lambda v: v is None)
    min_items: int | None = Field(
        default=None, ge=0, le=1000, strict=True, exclude_if=lambda v: v is None
    )
    max_items: int | None = Field(
        default=None, ge=0, le=1000, strict=True, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def supported_shape(self):
        if self.type != "object" and (self.properties or self.required):
            raise ValueError("Only object shapes can declare properties or required names.")
        if (
            len(set(self.required)) != len(self.required)
            or not set(self.required) <= self.properties.keys()
        ):
            raise ValueError("Required names must uniquely reference declared properties.")
        if self.type != "array" and any(
            v is not None for v in (self.items, self.min_items, self.max_items)
        ):
            raise ValueError("Only array shapes can declare items or length bounds.")
        if (
            self.min_items is not None
            and self.max_items is not None
            and self.min_items > self.max_items
        ):
            raise ValueError("Array length bounds must be ordered.")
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
            if shape.items is not None:
                stack.append((shape.items, depth + 1))
        return self
