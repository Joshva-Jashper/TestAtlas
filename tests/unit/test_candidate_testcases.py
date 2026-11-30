from __future__ import annotations

import pytest
from pydantic import ValidationError

from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.domain.testcases import (
    CandidateTestBatch,
    CandidateTestCase,
    bind_candidates_to_inventory,
)

COMMIT_SHA = "a" * 40
REPOSITORY = GitHubRepositoryRef(owner="example", name="shop")


def candidate(**overrides: object) -> CandidateTestCase:
    values: dict[str, object] = {
        "case_id": "cart-adds-item",
        "module_id": "component:src/components/Cart.tsx",
        "kind": "browser",
        "goal": "Check that a shopper can add an item to the cart.",
        "setup_assumptions": ("A product is available.",),
        "steps": ("Open the product page.", "Choose Add to cart."),
        "assertions": ("The cart shows one item.",),
        "expected_behavior": "Adding an available item updates the cart count.",
        "expectation_basis": "assumption",
        "expectation_evidence": (),
        "rationale": "This exercises the cart interaction associated with the discovered module.",
        "confidence": "medium",
    }
    values.update(overrides)
    return CandidateTestCase.model_validate(values)


def inventory():
    return discover_repository_modules(
        REPOSITORY,
        COMMIT_SHA,
        ("src/components/Cart.tsx", "src/services/cart.py"),
    )


def test_candidate_batch_is_bound_to_discovered_inventory_and_commit() -> None:
    batch = bind_candidates_to_inventory(inventory(), (candidate(),))

    assert batch.repository == "example/shop"
    assert batch.commit_sha == COMMIT_SHA
    assert batch.module_ids == (
        "component:src/components/Cart.tsx",
        "service:src/services/cart.py",
    )
    assert batch.candidates[0].module_id in batch.module_ids
    assert batch.candidates[0].expectation_basis == "assumption"


def test_candidate_steps_are_natural_language_and_model_is_immutable() -> None:
    test_case = candidate()

    with pytest.raises(ValidationError, match="frozen"):
        test_case.goal = "Changed after validation"  # type: ignore[misc]
    assert "Open the product page." in test_case.steps


def test_unknown_module_reference_cannot_be_bound_to_inventory() -> None:
    test_case = candidate(module_id="page:src/pages/unknown.tsx")

    with pytest.raises(ValidationError, match="discovered module"):
        bind_candidates_to_inventory(inventory(), (test_case,))


def test_batch_rejects_duplicate_case_ids_and_module_ids() -> None:
    duplicate = candidate(case_id="cart-adds-item")
    with pytest.raises(ValidationError, match="identifiers must be unique"):
        bind_candidates_to_inventory(inventory(), (candidate(), duplicate))

    with pytest.raises(ValidationError, match="module references must be unique"):
        CandidateTestBatch(
            repository="example/shop",
            commit_sha=COMMIT_SHA,
            module_ids=("component:src/components/Cart.tsx",) * 2,
            candidates=(),
        )


def test_candidate_requires_steps_assertions_and_an_explicit_expectation_basis() -> None:
    for invalid in (
        {"steps": ()},
        {"assertions": ()},
        {"expectation_basis": "certain"},
        {"unexpected": "extra fields are forbidden"},
    ):
        with pytest.raises(ValidationError):
            candidate(**invalid)


def test_documented_expectations_require_supporting_evidence() -> None:
    with pytest.raises(ValidationError, match="supporting evidence"):
        candidate(expectation_basis="documented")

    documented = candidate(
        expectation_basis="documented",
        expectation_evidence=("README.md: cart count updates after adding a product",),
    )
    assert documented.expectation_evidence
