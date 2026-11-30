from __future__ import annotations

import asyncio
from typing import Any

import pytest
from pydantic import ValidationError
from pydantic_ai.models.test import TestModel

from testatlas.ai.planning import (
    MAX_PLANNER_MODULES,
    CandidatePlanningLimitError,
    CandidateTestSet,
    build_candidate_test_agent,
    generate_candidate_tests,
)
from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.repository import GitHubRepositoryRef

COMMIT_SHA = "a" * 40
REPOSITORY = GitHubRepositoryRef(owner="example", name="shop")


def inventory(paths: tuple[str, ...] = ("src/components/Cart.tsx",)):
    return discover_repository_modules(REPOSITORY, COMMIT_SHA, paths)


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
                "rationale": "The discovered path suggests this is a UI component.",
                "confidence": "low",
            }
        ]
    }


def test_planner_uses_structured_output_and_rebinds_to_trusted_inventory() -> None:
    agent = build_candidate_test_agent(TestModel())
    with agent.override(model=TestModel(custom_output_args=candidate_output())):
        batch = asyncio.run(generate_candidate_tests(inventory(), agent=agent))

    assert batch.repository == "example/shop"
    assert batch.commit_sha == COMMIT_SHA
    assert batch.module_ids == ("component:src/components/Cart.tsx",)
    assert batch.candidates[0].module_id == batch.module_ids[0]
    assert batch.candidates[0].expectation_basis == "assumption"


def test_planner_rejects_model_references_to_unknown_modules() -> None:
    agent = build_candidate_test_agent(TestModel())
    output = candidate_output("page:src/pages/not-in-inventory.tsx")
    with agent.override(model=TestModel(custom_output_args=output)):
        with pytest.raises(ValidationError, match="discovered module"):
            asyncio.run(generate_candidate_tests(inventory(), agent=agent))


def test_planner_refuses_oversized_inventory_instead_of_silently_truncating() -> None:
    paths = tuple(f"src/components/Widget{index}.tsx" for index in range(MAX_PLANNER_MODULES + 1))
    agent = build_candidate_test_agent(TestModel())

    with pytest.raises(CandidatePlanningLimitError, match="at most"):
        asyncio.run(generate_candidate_tests(inventory(paths), agent=agent))


def test_planner_refuses_context_over_byte_limit_without_truncating() -> None:
    paths = tuple(
        "src/components/" + "nested/" * 120 + f"Widget{index}.tsx"
        for index in range(MAX_PLANNER_MODULES)
    )
    agent = build_candidate_test_agent(TestModel())

    with pytest.raises(CandidatePlanningLimitError, match="context limit"):
        asyncio.run(generate_candidate_tests(inventory(paths), agent=agent))


def test_planner_accepts_valid_long_module_ids() -> None:
    path = "src/components/" + "nested/" * 80 + "Cart.tsx"
    discovered = inventory((path,))
    module_id = discovered.modules[0].module_id
    agent = build_candidate_test_agent(TestModel())
    with agent.override(model=TestModel(custom_output_args=candidate_output(module_id))):
        result = asyncio.run(generate_candidate_tests(discovered, agent=agent))

    assert result.candidates[0].module_id == module_id


def test_path_only_planner_cannot_claim_documented_behavior_or_cite_sources() -> None:
    output = candidate_output()
    output["candidates"][0]["expectation_basis"] = "documented"
    output["candidates"][0]["expectation_evidence"] = ["README.md says so"]

    with pytest.raises(ValidationError, match="Path-only planning"):
        CandidateTestSet.model_validate(output)


def test_planner_returns_empty_batch_without_calling_model_for_empty_inventory() -> None:
    agent = build_candidate_test_agent(TestModel(custom_output_args={"candidates": []}))
    result = asyncio.run(generate_candidate_tests(inventory(()), agent=agent))

    assert result.candidates == ()
    assert result.module_ids == ()
    assert result.commit_sha == COMMIT_SHA
