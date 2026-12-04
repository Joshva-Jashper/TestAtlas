from __future__ import annotations

from typing import Any

import httpx
from fastapi.testclient import TestClient
from pydantic_ai.models.test import TestModel

from testatlas.ai.planning import build_candidate_test_agent
from testatlas.main import create_app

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


def candidate_output(module_id: str = "component:src/components/Cart.tsx") -> dict[str, Any]:
    return {
        "candidates": [
            {
                "case_id": "cart-count-updates",
                "module_id": module_id,
                "kind": "browser",
                "goal": "Check a user-visible cart interaction.",
                "setup_assumptions": ["A product can be selected."],
                "steps": ["Open a product page.", "Add the product to the cart."],
                "assertions": ["The cart displays the selected product."],
                "expected_behavior": "Adding a product displays it in the cart.",
                "expectation_basis": "assumption",
                "expectation_evidence": [],
                "rationale": "The source path suggests this could be a UI component.",
                "confidence": "low",
            }
        ]
    }


def github_handler(paths: tuple[str, ...], requests: list[httpx.Request] | None = None) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        if requests is not None:
            requests.append(request)
        if request.url.path == f"/repos/{REPOSITORY}":
            return httpx.Response(200, json=repository_payload())
        if request.url.path == f"/repos/{REPOSITORY}/commits":
            assert request.url.params["sha"] == "main"
            return httpx.Response(200, json=[{"sha": COMMIT_SHA}])
        if request.url.path == f"/repos/{REPOSITORY}/git/trees/{COMMIT_SHA}":
            return httpx.Response(
                200,
                json={
                    "sha": TREE_SHA,
                    "truncated": False,
                    "tree": [
                        {"path": path, "mode": "100644", "type": "blob", "size": 12}
                        for path in paths
                    ],
                },
            )
        return httpx.Response(404, json={"message": "Not Found"})

    return handler


def test_plan_endpoint_returns_candidate_batch_bound_to_discovered_commit() -> None:
    requests: list[httpx.Request] = []
    agent = build_candidate_test_agent(TestModel(custom_output_args=candidate_output()))
    app = create_app(
        github_transport=httpx.MockTransport(
            github_handler(("src/components/Cart.tsx", "README.md"), requests)
        ),
        candidate_test_agent=agent,
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/repositories/plan",
            json={"repository_url": f"https://github.com/{REPOSITORY}"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["repository"] == REPOSITORY
    assert body["commit_sha"] == COMMIT_SHA
    assert body["module_ids"] == ["component:src/components/Cart.tsx"]
    assert body["candidates"][0]["module_id"] == body["module_ids"][0]
    assert body["candidates"][0]["expectation_basis"] == "assumption"
    assert [request.url.host for request in requests] == ["api.github.com"] * 3
    assert all("/git/blobs/" not in request.url.path for request in requests)
    assert all("/contents/" not in request.url.path for request in requests)


def test_plan_endpoint_fails_closed_when_no_planner_is_configured() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=repository_payload())

    with TestClient(create_app(github_transport=httpx.MockTransport(handler))) as client:
        response = client.post(
            "/api/v1/repositories/plan",
            json={"repository_url": f"https://github.com/{REPOSITORY}"},
        )

    assert response.status_code == 503
    assert "not configured" in response.json()["detail"]
    assert calls == 0


def test_plan_endpoint_rejects_invalid_urls_before_calling_github() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=repository_payload())

    agent = build_candidate_test_agent(TestModel(custom_output_args={"candidates": []}))
    app = create_app(
        github_transport=httpx.MockTransport(handler),
        candidate_test_agent=agent,
    )
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/repositories/plan",
            json={"repository_url": "https://outside.example/acme/shop"},
        )

    assert response.status_code == 422
    assert calls == 0


def test_plan_endpoint_rejects_unknown_module_proposals_without_leaking_details() -> None:
    output = candidate_output("page:app/not-discovered.tsx")
    agent = build_candidate_test_agent(TestModel(custom_output_args=output))
    app = create_app(
        github_transport=httpx.MockTransport(github_handler(("src/components/Cart.tsx",))),
        candidate_test_agent=agent,
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/repositories/plan",
            json={"repository_url": f"https://github.com/{REPOSITORY}"},
        )

    assert response.status_code == 502
    assert "no candidate tests were returned" in response.json()["detail"]
    assert "not-discovered" not in response.text


def test_plan_endpoint_returns_empty_batch_when_inventory_has_no_modules() -> None:
    agent = build_candidate_test_agent(TestModel(custom_output_args={"candidates": []}))
    app = create_app(
        github_transport=httpx.MockTransport(github_handler(())),
        candidate_test_agent=agent,
    )
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/repositories/plan",
            json={"repository_url": f"https://github.com/{REPOSITORY}"},
        )

    assert response.status_code == 200
    assert response.json()["module_ids"] == []
    assert response.json()["candidates"] == []


def test_plan_endpoint_refuses_inventories_over_planner_module_limit() -> None:
    paths = tuple(f"src/components/Widget{index}.tsx" for index in range(41))
    agent = build_candidate_test_agent(TestModel(custom_output_args={"candidates": []}))
    app = create_app(
        github_transport=httpx.MockTransport(github_handler(paths)),
        candidate_test_agent=agent,
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/repositories/plan",
            json={"repository_url": f"https://github.com/{REPOSITORY}"},
        )

    assert response.status_code == 413
    assert "no partial plan was generated" in response.json()["detail"]
