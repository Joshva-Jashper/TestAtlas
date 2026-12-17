"""Bounded synthetic query data, distinct from execution credentials."""

import json
import math
import re

from testatlas.domain.header_parameters import validate_headers

SECRET_NAME = re.compile(
    r"password|passwd|secret|token|api[_.-]?key|authorization|credential|session|cookie", re.I
)


def validate_query(values):
    if not isinstance(values, dict) or len(values) > 8:
        raise ValueError("Query data must be a bounded object.")
    for name, value in values.items():
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,63}", name)
            or name.lower() == "key"
            or SECRET_NAME.search(name)
        ):
            raise ValueError("Unsupported or credential-like query name.")
        if type(value) not in (str, int, float, bool):
            raise ValueError("Query values must be scalar JSON data.")
        if isinstance(value, str) and (
            not 1 <= len(value) <= 80 or any(not c.isprintable() for c in value)
        ):
            raise ValueError("Query strings exceed the supported profile.")
        if type(value) in (int, float) and (abs(value) > 1_000_000 or not math.isfinite(value)):
            raise ValueError("Query numbers exceed the supported profile.")
    if len(json.dumps(values, ensure_ascii=True)) > 512:
        raise ValueError("Query data exceeds its total byte budget.")
    return values


def query_parameters(
    path_parameters, operation_parameters, *, include_path=False, include_headers=False
):
    merged = {}
    for layer in (path_parameters, operation_parameters):
        if not isinstance(layer, list) or len(layer) > 12:
            raise ValueError("Unsupported parameter list.")
        seen = set()
        for item in layer:
            if not isinstance(item, dict) or "$ref" in item:
                raise ValueError("Parameter references are unsupported.")
            name, location = item.get("name"), item.get("in")
            if not isinstance(name, str) or location not in {"query", "header", "cookie", "path"}:
                raise ValueError("Unsupported parameter identity.")
            key = (location, name.lower() if location == "header" else name)
            if key in seen:
                raise ValueError("Duplicate parameter identity.")
            seen.add(key)
            merged[key] = item
    values = {}
    paths = {}
    headers = {}
    for (location, name), item in merged.items():
        required = item.get("required", False)
        if type(required) is not bool:
            raise ValueError("Required must be a boolean.")
        if location == "header" and include_headers:
            allowed = {
                "name",
                "in",
                "required",
                "schema",
                "style",
                "explode",
                "description",
                "deprecated",
                "example",
                "examples",
            }
            if (
                item.keys() - allowed
                or item.get("style", "simple") != "simple"
                or item.get("explode", False) is not False
                or item.get("deprecated", False) is not False
            ):
                raise ValueError("Unsupported header serialization.")
            value = synthetic_scalar(item.get("schema"))
            headers[name] = "true" if value is True else "false" if value is False else str(value)
            continue
        if location == "path" and include_path:
            allowed = {
                "name",
                "in",
                "required",
                "schema",
                "style",
                "explode",
                "description",
                "deprecated",
                "example",
                "examples",
            }
            if (
                item.keys() - allowed
                or required is not True
                or item.get("style", "simple") != "simple"
                or item.get("explode", False) is not False
                or item.get("deprecated", False) is not False
            ):
                raise ValueError("Unsupported path serialization.")
            schema = item.get("schema")
            if not isinstance(schema, dict) or schema.get("type") not in {"string", "integer"}:
                raise ValueError("Path inputs require string or integer identifiers.")
            paths[name] = synthetic_scalar(schema)
            continue
        if location != "query":
            if required or location == "path":
                raise ValueError("Required non-query parameters are unsupported.")
            continue
        allowed = {
            "name",
            "in",
            "required",
            "schema",
            "style",
            "explode",
            "allowReserved",
            "description",
            "deprecated",
            "example",
            "examples",
            "allowEmptyValue",
        }
        if (
            item.keys() - allowed
            or item.get("style", "form") != "form"
            or item.get("explode", True) is not True
            or item.get("allowReserved", False) is not False
            or item.get("allowEmptyValue", False) is not False
            or item.get("deprecated", False) is not False
        ):
            raise ValueError("Unsupported query serialization.")
        values[name] = synthetic_scalar(item.get("schema"))
    query = validate_query(values)
    if include_headers:
        return query, validate_path(paths), validate_headers(headers)
    return (query, validate_path(paths)) if include_path else query


def synthetic_scalar(schema):
    allowed = {
        "type",
        "enum",
        "minLength",
        "maxLength",
        "minimum",
        "maximum",
        "title",
        "description",
        "default",
        "example",
        "examples",
    }
    if not isinstance(schema, dict) or schema.keys() - allowed:
        raise ValueError("Unsupported query schema.")
    kind = schema.get("type")
    if kind not in {"string", "integer", "number", "boolean"}:
        raise ValueError("Unsupported query scalar type.")
    if kind != "string" and ("minLength" in schema or "maxLength" in schema):
        raise ValueError("String constraints require string type.")
    if kind not in {"integer", "number"} and ("minimum" in schema or "maximum" in schema):
        raise ValueError("Numeric constraints require numeric type.")
    low, high = schema.get("minimum", -1_000_000), schema.get("maximum", 1_000_000)
    if (
        type(low) not in (int, float)
        or type(high) not in (int, float)
        or abs(low) > 1_000_000
        or abs(high) > 1_000_000
        or not math.isfinite(low)
        or not math.isfinite(high)
        or low > high
    ):
        raise ValueError("Unsupported numeric bounds.")
    shortest, longest = schema.get("minLength", 1), schema.get("maxLength", 80)
    if (
        type(shortest) is not int
        or type(longest) is not int
        or not 0 <= shortest <= 80
        or not 1 <= longest <= 80
        or shortest > longest
    ):
        raise ValueError("Unsupported string bounds.")

    def valid(value):
        if kind == "string":
            return isinstance(value, str) and max(1, shortest) <= len(value) <= longest
        if kind == "boolean":
            return type(value) is bool
        if kind == "integer":
            return type(value) is int and low <= value <= high
        return type(value) in (int, float) and low <= value <= high and math.isfinite(value)

    if "enum" in schema:
        options = schema["enum"]
        if (
            not isinstance(options, list)
            or not 1 <= len(options) <= 16
            or not all(valid(v) for v in options)
        ):
            raise ValueError("Unsupported enum values.")
        return options[0]
    if kind == "string":
        return ("testatlas" * 10)[: max(1, shortest, min(9, longest))]
    if kind == "boolean":
        return True
    if kind == "integer":
        value = max(math.ceil(low), min(1, math.floor(high)))
        if not valid(value):
            raise ValueError("No integer within bounds.")
        return value
    return max(low, min(1, high))


def query_expectation(method, route, code, values):
    return f"A successful {method} {route} response uses HTTP {code}." + (
        " Uses reviewed synthetic query inputs." if values else ""
    )


def validate_path(values):
    validate_query(values)
    for value in values.values():
        if type(value) not in (str, int) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", str(value)):
            raise ValueError("Path inputs require safe identifier segments.")
    return values


def request_parameters(route, path_parameters, operation_parameters, *, include_headers=False):
    if include_headers:
        query, paths, headers = query_parameters(
            path_parameters, operation_parameters, include_path=True, include_headers=True
        )
        return query, paths, headers, concrete_path(route, paths)
    query, paths = query_parameters(path_parameters, operation_parameters, include_path=True)
    return query, paths, concrete_path(route, paths)


def concrete_path(route, paths):
    # Placeholders must occupy whole segments and have exactly one declared value.
    names = re.findall(r"\{([A-Za-z][A-Za-z0-9_.-]{0,63})\}", route)
    concrete = route
    for name in names:
        if name not in paths:
            raise ValueError("Missing path parameter declaration.")
        concrete = concrete.replace("{" + name + "}", str(paths[name]))
    if set(names) != set(paths) or any(
        "{" in segment and not re.fullmatch(r"\{[A-Za-z][A-Za-z0-9_.-]{0,63}\}", segment)
        for segment in route.split("/")
    ):
        raise ValueError("Path declarations must match whole route segments.")
    if (
        len(concrete) > 500
        or not re.fullmatch(r"/[A-Za-z0-9_./~-]*", concrete)
        or concrete.startswith("//")
        or any(p in {".", ".."} for p in concrete.split("/"))
    ):
        raise ValueError("Unsupported concrete request path.")
    return concrete


def request_expectation(method, route, code, query, paths, headers=None):
    return (
        query_expectation(method, route, code, query)
        + (" Uses reviewed synthetic path inputs." if paths else "")
        + (" Uses reviewed synthetic header inputs." if headers else "")
    )
