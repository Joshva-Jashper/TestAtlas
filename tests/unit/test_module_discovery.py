from __future__ import annotations

import pytest
from pydantic import ValidationError

from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.repository import GitHubRepositoryRef

COMMIT_SHA = "a" * 40
REPOSITORY = GitHubRepositoryRef(owner="example", name="shop")


def test_discovers_conventional_modules_with_path_evidence_and_confidence() -> None:
    paths = (
        "app/page.tsx",
        "app/(marketing)/pricing/page.tsx",
        "app/blog/[slug]/page.tsx",
        "app/api/orders/route.ts",
        "app/users/route.ts",
        "pages/index.tsx",
        "pages/api/users/[id].ts",
        "src/components/Checkout Button.tsx",
        "src/api/client.ts",
        "src/services/payment.py",
        "tests/e2e/checkout.spec.ts",
        "README.md",
        "src/unclassified.tsx",
    )

    inventory = discover_repository_modules(REPOSITORY, COMMIT_SHA, paths)
    modules = {module.source_path: module for module in inventory.modules}

    assert inventory.repository == "example/shop"
    assert inventory.commit_sha == COMMIT_SHA
    assert inventory.scanned_file_count == len(paths)
    assert modules["app/page.tsx"].route_path == "/"
    assert modules["app/(marketing)/pricing/page.tsx"].route_path == "/pricing"
    assert modules["app/blog/[slug]/page.tsx"].route_path == "/blog/:slug"
    assert modules["app/api/orders/route.ts"].route_path == "/api/orders"
    assert modules["app/users/route.ts"].kind == "api_endpoint"
    assert modules["app/users/route.ts"].route_path == "/users"
    assert modules["pages/index.tsx"].route_path == "/"
    assert modules["pages/api/users/[id].ts"].route_path == "/api/users/:id"
    assert modules["src/components/Checkout Button.tsx"].kind == "component"
    assert modules["src/components/Checkout Button.tsx"].confidence == "medium"
    assert modules["src/api/client.ts"].kind == "api_endpoint"
    assert modules["src/api/client.ts"].confidence == "low"
    assert modules["src/services/payment.py"].kind == "service"
    assert modules["tests/e2e/checkout.spec.ts"].kind == "existing_test"
    assert modules["tests/e2e/checkout.spec.ts"].confidence == "high"
    assert "README.md" not in modules
    assert "src/unclassified.tsx" not in modules


def test_module_links_are_pinned_to_commit_and_encode_path_segments() -> None:
    inventory = discover_repository_modules(
        REPOSITORY,
        COMMIT_SHA,
        ("src/components/Checkout Button.tsx",),
    )

    module = inventory.modules[0]
    assert str(module.source_url) == (
        f"https://github.com/example/shop/blob/{COMMIT_SHA}/src/components/Checkout%20Button.tsx"
    )
    assert module.source_path == "src/components/Checkout Button.tsx"
    assert "file paths only" in inventory.warnings[0]


def test_invalid_repository_paths_are_rejected() -> None:
    for path in ("../secret.ts", "/src/page.tsx", "src\\page.tsx", "src//page.tsx"):
        with pytest.raises(ValueError, match="normalized relative"):
            discover_repository_modules(REPOSITORY, COMMIT_SHA, (path,))


def test_module_map_rejects_non_commit_identifiers() -> None:
    with pytest.raises(ValidationError, match="commit_sha"):
        discover_repository_modules(REPOSITORY, "main", ("src/pages/index.tsx",))
