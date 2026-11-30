from __future__ import annotations

from typing import Any

import httpx
from fastapi.testclient import TestClient

from testatlas.main import create_app
from testatlas.services.github_metadata import MAX_TREE_BYTES, MAX_TREE_ENTRIES

REPOSITORY = "example/shop"
COMMIT_SHA = "a" * 40
TREE_SHA = "b" * 40


def repository_payload() -> dict[str, Any]:
    return {
        "id": 123,
        "name": "shop",
        "full_name": REPOSITORY,
        "html_url": f"https://github.com/{REPOSITORY}",
        "description": "Fixture repository",
        "default_branch": "main",
        "language": "TypeScript",
        "private": False,
        "archived": False,
        "size": 1,
    }


def tree_entry(path: str, *, mode: str = "100644", kind: str = "blob") -> dict[str, Any]:
    return {"path": path, "mode": mode, "type": kind, "sha": TREE_SHA, "size": 12}


def tree_payload(
    *, truncated: bool = False, entries: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    if entries is None:
        entries = [
            tree_entry("app/page.tsx"),
            tree_entry("app/api/users/route.ts"),
            tree_entry("src/components/Cart.tsx"),
            tree_entry("tests/ui/cart.spec.ts"),
            tree_entry("README.md"),
            tree_entry("src/components/link.tsx", mode="120000"),
            tree_entry("vendor/submodule", mode="160000", kind="commit"),
        ]
    return {"sha": TREE_SHA, "tree": entries, "truncated": truncated}


def make_client(handler: Any) -> TestClient:
    return TestClient(create_app(github_transport=httpx.MockTransport(handler)))


def successful_handler(requests: list[httpx.Request] | None = None) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        if requests is not None:
            requests.append(request)
        if request.url.path == f"/repos/{REPOSITORY}":
            return httpx.Response(200, json=repository_payload())
        if request.url.path == f"/repos/{REPOSITORY}/commits":
            assert request.url.params["sha"] == "main"
            assert request.url.params["per_page"] == "1"
            return httpx.Response(200, json=[{"sha": COMMIT_SHA}])
        if request.url.path == f"/repos/{REPOSITORY}/git/trees/{COMMIT_SHA}":
            assert request.url.params["recursive"] == "1"
            return httpx.Response(200, json=tree_payload())
        return httpx.Response(404, json={"message": "Not Found"})

    return handler


def test_discovery_returns_commit_pinned_path_only_modules() -> None:
    requests: list[httpx.Request] = []
    with make_client(successful_handler(requests)) as client:
        response = client.post(
            "/api/v1/repositories/discover",
            json={"repository_url": f"https://github.com/{REPOSITORY}"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["repository"] == REPOSITORY
    assert body["commit_sha"] == COMMIT_SHA
    assert body["scanned_file_count"] == 5
    modules = {module["source_path"]: module for module in body["modules"]}
    assert modules["app/page.tsx"]["kind"] == "page"
    assert modules["app/page.tsx"]["route_path"] == "/"
    assert modules["app/api/users/route.ts"]["route_path"] == "/api/users"
    assert modules["src/components/Cart.tsx"]["confidence"] == "medium"
    assert modules["tests/ui/cart.spec.ts"]["kind"] == "existing_test"
    assert all(
        module["source_url"].startswith("https://github.com/example/shop/blob/")
        for module in modules.values()
    )
    assert [request.url.host for request in requests] == ["api.github.com"] * 3
    assert all("/contents/" not in request.url.path for request in requests)
    assert all("/git/blobs/" not in request.url.path for request in requests)


def test_discovery_rejects_invalid_repository_urls_before_network_access() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=repository_payload())

    with make_client(handler) as client:
        response = client.post(
            "/api/v1/repositories/discover",
            json={"repository_url": "https://not-github.example/owner/repo"},
        )

    assert response.status_code == 422
    assert calls == 0


def test_truncated_tree_is_rejected_instead_of_returning_a_partial_map() -> None:
    handler = successful_handler()

    def truncated_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(f"/git/trees/{COMMIT_SHA}"):
            return httpx.Response(200, json=tree_payload(truncated=True, entries=[]))
        return handler(request)

    with make_client(truncated_handler) as client:
        response = client.post(
            "/api/v1/repositories/discover",
            json={"repository_url": f"https://github.com/{REPOSITORY}"},
        )

    assert response.status_code == 502
    assert "no partial module map" in response.json()["detail"]


def test_tree_entry_limit_is_enforced_without_returning_partial_modules() -> None:
    entries = [
        tree_entry(f"src/components/Widget{index}.tsx") for index in range(MAX_TREE_ENTRIES + 1)
    ]
    handler = successful_handler()

    def oversized_tree_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(f"/git/trees/{COMMIT_SHA}"):
            return httpx.Response(200, json=tree_payload(entries=entries))
        return handler(request)

    with make_client(oversized_tree_handler) as client:
        response = client.post(
            "/api/v1/repositories/discover",
            json={"repository_url": f"https://github.com/{REPOSITORY}"},
        )

    assert response.status_code == 502
    assert response.json()["detail"] == "GitHub returned an invalid repository file tree."


def test_unsafe_tree_paths_are_rejected_without_disclosure() -> None:
    handler = successful_handler()
    bad_entries = [tree_entry("../outside/page.tsx")]

    def invalid_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(f"/git/trees/{COMMIT_SHA}"):
            return httpx.Response(200, json=tree_payload(entries=bad_entries))
        return handler(request)

    with make_client(invalid_handler) as client:
        response = client.post(
            "/api/v1/repositories/discover",
            json={"repository_url": f"https://github.com/{REPOSITORY}"},
        )

    assert response.status_code == 502
    assert response.json()["detail"] == "GitHub returned an invalid repository file tree."
    assert "outside" not in response.text


def test_tree_response_byte_limit_is_enforced() -> None:
    handler = successful_handler()

    def oversized_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(f"/git/trees/{COMMIT_SHA}"):
            return httpx.Response(200, content=b" " * (MAX_TREE_BYTES + 1))
        return handler(request)

    with make_client(oversized_handler) as client:
        response = client.post(
            "/api/v1/repositories/discover",
            json={"repository_url": f"https://github.com/{REPOSITORY}"},
        )

    assert response.status_code == 502
    assert response.json()["detail"] == "GitHub returned data larger than the inspection limit."
