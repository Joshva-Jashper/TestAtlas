"""A bounded allowlist of non-credential scalar request headers."""

import json

from testatlas.domain.source_secrets import SECRET_VALUE

ALLOWED_HEADERS = frozenset(
    {"accept-language", "x-api-version", "x-request-id", "x-correlation-id"}
)


def validate_headers(values):
    if not isinstance(values, dict) or len(values) > 4:
        raise ValueError("Header inputs must be a bounded object.")
    normalized = {}
    for name, value in values.items():
        if (
            not isinstance(name, str)
            or not name.isascii()
            or name.lower() not in ALLOWED_HEADERS
            or name.lower() in normalized
        ):
            raise ValueError("Header name is unsupported or duplicated.")
        if (
            not isinstance(value, str)
            or not 1 <= len(value) <= 80
            or not value.isascii()
            or not value.isprintable()
            or value != value.strip()
            or SECRET_VALUE.search(value)
            or value.lower().startswith(("bearer ", "basic "))
        ):
            raise ValueError("Header value exceeds the non-credential profile.")
        normalized[name.lower()] = value
    if len(json.dumps(normalized, ensure_ascii=True)) > 512:
        raise ValueError("Header inputs exceed the serialized budget.")
    return normalized
