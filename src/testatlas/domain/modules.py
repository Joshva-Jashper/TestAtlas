from __future__ import annotations

import re
from typing import Literal
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field, HttpUrl

from testatlas.domain.repository import GitHubRepositoryRef

ModuleKind = Literal["page", "component", "api_endpoint", "service", "existing_test"]
Confidence = Literal["high", "medium", "low"]
_SOURCE_EXTENSIONS = {
    ".astro",
    ".cjs",
    ".cts",
    ".html",
    ".js",
    ".jsx",
    ".mjs",
    ".mts",
    ".py",
    ".svelte",
    ".ts",
    ".tsx",
    ".vue",
}
_TEST_FILE_PATTERN = re.compile(r"(^|[._-])(test|spec)([._-]|$)", re.IGNORECASE)


class DiscoveredModule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    module_id: str = Field(min_length=1, max_length=1200)
    name: str = Field(min_length=1, max_length=500)
    kind: ModuleKind
    source_path: str = Field(min_length=1, max_length=1024)
    source_url: HttpUrl
    route_path: str | None = Field(default=None, max_length=1024)
    confidence: Confidence
    evidence: str = Field(min_length=1, max_length=500)


class RepositoryModuleMap(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    repository: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
    commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    modules: tuple[DiscoveredModule, ...] = ()
    scanned_file_count: int = Field(ge=0)
    warnings: tuple[str, ...] = ()


def _route_path(parts: list[str]) -> str:
    route_parts: list[str] = []
    for part in parts:
        if part in {"", "index"} or (part.startswith("(") and part.endswith(")")):
            continue
        if part.startswith("[[...") and part.endswith("]]"):
            route_parts.append("*" + part[5:-2])
        elif part.startswith("[...") and part.endswith("]"):
            route_parts.append("*" + part[4:-1])
        elif part.startswith("[") and part.endswith("]"):
            route_parts.append(":" + part[1:-1])
        else:
            route_parts.append(part)
    return "/" + "/".join(route_parts)


def _validate_repository_path(path: str) -> None:
    if (
        not path
        or path.startswith("/")
        or "\\" in path
        or any(ord(char) < 32 or ord(char) == 127 for char in path)
        or any(part in {"", ".", ".."} for part in path.split("/"))
    ):
        raise ValueError("Module discovery requires normalized relative repository paths.")


def _classify_path(path: str) -> tuple[ModuleKind, Confidence, str | None, str] | None:
    parts = path.split("/")
    filename = parts[-1]
    dot = filename.rfind(".")
    if dot <= 0 or filename[dot:].lower() not in _SOURCE_EXTENSIONS:
        return None

    stem = filename[:dot]
    lower_parts = [part.lower() for part in parts]
    if "__tests__" in lower_parts or "tests" in lower_parts or _TEST_FILE_PATTERN.search(filename):
        return (
            "existing_test",
            "high",
            None,
            "Test directory or test/spec filename convention; content was not read.",
        )

    app_prefix: list[str] | None = None
    if len(parts) >= 2 and parts[0] == "app":
        app_prefix = parts[1:-1]
    elif len(parts) >= 3 and parts[:2] == ["src", "app"]:
        app_prefix = parts[2:-1]
    if app_prefix is not None and stem.lower() == "page":
        return (
            "page",
            "high",
            _route_path(app_prefix),
            "Framework-conventional app/page file path; route derived from directories only.",
        )
    if app_prefix is not None and stem.lower() == "route":
        return (
            "api_endpoint",
            "high",
            _route_path(app_prefix),
            "Framework-conventional app route-handler path; route derived from directories only.",
        )

    pages_index = next(
        (index for index, part in enumerate(lower_parts[:-1]) if part == "pages"),
        None,
    )
    if pages_index is not None:
        page_parts = parts[pages_index + 1 : -1]
        if page_parts and page_parts[0].lower() == "api":
            route_parts = [*page_parts, *([] if stem.lower() == "index" else [stem])]
            return (
                "api_endpoint",
                "high",
                _route_path(route_parts),
                "Framework-conventional pages/api file path; route derived from directories only.",
            )
        if stem.lower() not in {"_app", "_document", "_error"}:
            return (
                "page",
                "high",
                _route_path([*page_parts, stem]),
                "Framework-conventional pages file path; route derived from directories only.",
            )

    if "api" in lower_parts[:-1]:
        return (
            "api_endpoint",
            "low",
            None,
            "API-named directory convention only; endpoint URL was not inferred.",
        )
    if "routes" in lower_parts[:-1]:
        return (
            "page",
            "medium",
            None,
            "Route-oriented source directory; URL requires source/config analysis.",
        )
    if "components" in lower_parts[:-1]:
        return (
            "component",
            "medium",
            None,
            "Component-oriented source directory; component role inferred from path only.",
        )
    if "services" in lower_parts[:-1]:
        return (
            "service",
            "low",
            None,
            "Service-oriented source directory; behavior was not inspected.",
        )
    return None


def discover_repository_modules(
    repository: GitHubRepositoryRef,
    commit_sha: str,
    paths: tuple[str, ...],
) -> RepositoryModuleMap:
    """Infer a conservative module inventory from validated paths, never source contents."""
    modules: list[DiscoveredModule] = []
    for path in sorted(set(paths), key=str.casefold):
        _validate_repository_path(path)
        classification = _classify_path(path)
        if classification is None:
            continue
        kind, confidence, route_path, evidence = classification
        encoded_path = quote(path, safe="/")
        modules.append(
            DiscoveredModule(
                module_id=f"{kind}:{path}",
                name=path.rsplit("/", maxsplit=1)[-1],
                kind=kind,
                source_path=path,
                source_url=(
                    f"https://github.com/{repository.owner}/{repository.name}/blob/"
                    f"{commit_sha}/{encoded_path}"
                ),
                route_path=route_path,
                confidence=confidence,
                evidence=evidence,
            )
        )

    return RepositoryModuleMap(
        repository=repository.full_name,
        commit_sha=commit_sha,
        modules=tuple(modules),
        scanned_file_count=len(paths),
        warnings=(
            "Discovery uses file paths only; component roles, route configuration, and behavior "
            "need later source analysis.",
        ),
    )
