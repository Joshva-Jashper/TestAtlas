"""Small explicit JSON-shape subset, never arbitrary JSON Schema evaluation."""

import json
import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ResponseShape(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    type: Literal["object", "array", "string", "number", "integer", "boolean", "null"]
    nullable: bool | None = Field(default=None, strict=True, exclude_if=lambda v: v is None)
    properties: dict[str, "ResponseShape"] = Field(default_factory=dict)
    required: tuple[str, ...] = ()

    additional_properties: bool | None = Field(
        default=None, strict=True, exclude_if=lambda v: v is None
    )
    min_properties: int | None = Field(
        default=None, ge=0, le=1000, strict=True, exclude_if=lambda v: v is None
    )
    max_properties: int | None = Field(
        default=None, ge=0, le=1000, strict=True, exclude_if=lambda v: v is None
    )

    items: "ResponseShape | None" = Field(default=None, exclude_if=lambda v: v is None)
    min_items: int | None = Field(
        default=None, ge=0, le=1000, strict=True, exclude_if=lambda v: v is None
    )
    max_items: int | None = Field(
        default=None, ge=0, le=1000, strict=True, exclude_if=lambda v: v is None
    )

    enum: tuple[str | int | float | bool | None, ...] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    min_length: int | None = Field(
        default=None, ge=0, le=10000, strict=True, exclude_if=lambda v: v is None
    )
    max_length: int | None = Field(
        default=None, ge=0, le=10000, strict=True, exclude_if=lambda v: v is None
    )
    minimum: int | float | None = Field(default=None, exclude_if=lambda v: v is None)
    maximum: int | float | None = Field(default=None, exclude_if=lambda v: v is None)

    @field_validator("minimum", "maximum", mode="before")
    @classmethod
    def bounded_number(cls, value):
        if value is not None and (
            type(value) not in (int, float) or abs(value) > 1e12 or not math.isfinite(value)
        ):
            raise ValueError("Numeric bounds require finite bounded JSON numbers.")
        return value

    @field_validator("enum", mode="before")
    @classmethod
    def bounded_enum(cls, values):
        if values is None:
            return values
        if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= 16:
            raise ValueError("Enum requires one to sixteen scalar choices.")
        for value in values:
            if value is not None and type(value) not in (str, int, float, bool):
                raise ValueError("Enum choices must be scalar JSON values.")
            if isinstance(value, str) and (len(value) > 128 or not value.isprintable() and value):
                raise ValueError("Enum strings exceed the supported profile.")
            if type(value) in (int, float) and (abs(value) > 1e12 or not math.isfinite(value)):
                raise ValueError("Enum numbers exceed the supported profile.")
        if len(json.dumps(values, ensure_ascii=True)) > 512:
            raise ValueError("Enum choices exceed their serialized budget.")
        return values

    @model_validator(mode="after")
    def supported_shape(self):
        if self.type == "null" and self.nullable is not None:
            raise ValueError("A null-only shape cannot also declare nullable.")
        if any(
            v is not None
            for v in (self.additional_properties, self.min_properties, self.max_properties)
        ):
            if self.type != "object":
                raise ValueError("Object constraints require an object shape.")
            if (
                self.min_properties is not None
                and self.max_properties is not None
                and self.min_properties > self.max_properties
            ):
                raise ValueError("Object property bounds must be ordered.")
            if self.max_properties is not None and self.max_properties < len(self.required):
                raise ValueError("Object limit excludes required properties.")
            if (
                self.additional_properties is False
                and self.min_properties is not None
                and self.min_properties > len(self.properties)
            ):
                raise ValueError("Closed object cannot satisfy its minimum property count.")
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
        if any(v is not None for v in (self.min_length, self.max_length)):
            if self.type != "string" or (
                self.min_length is not None
                and self.max_length is not None
                and self.min_length > self.max_length
            ):
                raise ValueError("String length bounds require an ordered string schema.")
        if any(v is not None for v in (self.minimum, self.maximum)):
            if self.type not in {"integer", "number"}:
                raise ValueError("Numeric bounds require a numeric schema.")
            for bound in (self.minimum, self.maximum):
                if bound is not None and (abs(bound) > 1e12 or not math.isfinite(bound)):
                    raise ValueError("Numeric bounds exceed the supported profile.")
            if (
                self.minimum is not None
                and self.maximum is not None
                and self.minimum > self.maximum
            ):
                raise ValueError("Numeric bounds must be ordered.")
        if self.type == "integer" and (
            math.ceil(self.minimum if self.minimum is not None else -1e12)
            > math.floor(self.maximum if self.maximum is not None else 1e12)
        ):
            raise ValueError("Numeric bounds contain no integer.")
        if self.enum is not None:
            kinds = {
                "string": lambda v: isinstance(v, str),
                "boolean": lambda v: type(v) is bool,
                "null": lambda v: v is None,
                "number": lambda v: type(v) in (int, float),
                "integer": lambda v: type(v) is int or type(v) is float and v.is_integer(),
            }
            if self.type not in kinds:
                raise ValueError("Enum is supported only on scalar schemas.")
            seen = []
            for value in self.enum:
                permitted = kinds[self.type](value) or self.nullable is True and value is None
                if not permitted or value in seen:
                    raise ValueError("Enum choices must be unique and match the scalar type.")
                seen.append(value)
                if value is None:
                    continue
                if self.type == "string" and (
                    self.min_length is not None
                    and len(value) < self.min_length
                    or self.max_length is not None
                    and len(value) > self.max_length
                ):
                    raise ValueError("Enum choice violates string length bounds.")
                if self.type in {"number", "integer"} and (
                    self.minimum is not None
                    and value < self.minimum
                    or self.maximum is not None
                    and value > self.maximum
                ):
                    raise ValueError("Enum choice violates numeric bounds.")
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
