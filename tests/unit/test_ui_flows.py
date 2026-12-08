import ast
import json
from urllib.parse import urlsplit

import pytest
from pydantic import ValidationError
from test_execution import pack
from test_source_analysis import plan

from testatlas.domain.run_plan import SavedRunPlan
from testatlas.domain.ui_flow import UiContractDocument, UiFlow
from testatlas.sandbox.evidence import EvidenceRejected, validate_evidence
from testatlas.services.smoke_suite import _TEST_SOURCE
from testatlas.services.source_analysis import (
    analyze_sources,
    contract_proposals,
    select_source_files,
)
from testatlas.services.test_compilation import (
    CompilationBlocked,
    CompilationRequest,
    compilation_preview,
    compile_case,
    compile_plan,
    proposal_digest,
)


def flow(**updates):
    return {
        "id": "greeting",
        "title": "Greeting form",
        "path": "/",
        "actions": [
            {"action": "fill", "locator": {"by": "label", "name": "Name"}, "value": "Tester"},
            {"action": "check", "locator": {"by": "role", "role": "checkbox", "name": "Agree"}},
            {"action": "uncheck", "locator": {"by": "role", "role": "checkbox", "name": "Agree"}},
            {"action": "click", "locator": {"by": "role", "role": "button", "name": "Save"}},
        ],
        "assertions": [
            {"assertion": "visible", "locator": {"by": "test_id", "name": "message"}},
            {
                "assertion": "text",
                "locator": {"by": "test_id", "name": "message"},
                "value": "Hello, Tester",
            },
            {"assertion": "value", "locator": {"by": "label", "name": "Name"}, "value": "Tester"},
        ],
        **updates,
    }


def analyzed(data=None):
    original = plan()
    content = json.dumps({"version": 1, "flows": [flow()]} if data is None else data)
    value = analyze_sources(original, ("testatlas.ui.json",), 0, {"testatlas.ui.json": content})
    return original, value, contract_proposals(value)


def compiled_ui():
    original, value, batch = analyzed()
    selection = CompilationRequest(
        analysis_id=value.analysis_id,
        proposal_digest=proposal_digest(batch),
        case_ids=(batch.proposals[0].case_id,),
        reviewed=True,
    )
    return compile_plan(original, value, batch, selection)


def test_ui_source_selection_contract_proposals_and_compilation():
    selected, omitted = select_source_files(
        plan(), ("README.md", "testatlas.ui.json", "openapi.json")
    )
    assert "testatlas.ui.json" in selected[:2] and omitted == 0
    original, value, batch = analyzed()
    fact = value.facts[0]
    assert fact.kind == "ui_contract" and fact.ui_flow.id == "greeting"
    assert batch.proposals[0].kind == "browser" and "fill control" in batch.proposals[0].steps[1]
    result = compiled_ui()
    test = result.tests[0]
    assert (
        test.kind == "ui"
        and test.ui_flow == fact.ui_flow
        and test.expectation_basis == "documented"
    )
    assert test.provenance.locator == "/flows/0"
    assert result.inventory.modules[-1].kind == "page"
    assert compilation_preview(value, batch)["cases"][0]["test"]["ui_flow"]["id"] == "greeting"
    assert original.run_id != result.run_id


@pytest.mark.parametrize(
    "change",
    [
        {"path": "https://evil.test"},
        {"path": "//evil.test"},
        {"path": "/../admin"},
        {"path": "/%2Fsecret"},
        {"actions": []},
        {"assertions": []},
        {"actions": [{"action": "evaluate", "locator": {"by": "test_id", "name": "x"}}]},
        {"actions": [{"action": "click", "locator": {"by": "css", "name": "#x"}}]},
        {"actions": [{"action": "click", "locator": {"by": "role", "name": "x"}}]},
        {"actions": [{"action": "fill", "locator": {"by": "label", "name": "x"}}]},
        {"actions": [{"action": "click", "locator": {"by": "label", "name": "x"}, "value": "bad"}]},
        {"assertions": [{"assertion": "text", "locator": {"by": "test_id", "name": "x"}}]},
        {
            "assertions": [
                {"assertion": "visible", "locator": {"by": "test_id", "name": "x"}, "value": "bad"}
            ]
        },
        {"script": "never run"},
    ],
)
def test_invalid_ui_programs_fail_closed(change):
    data = flow(**change)
    with pytest.raises(ValidationError):
        UiFlow.model_validate(data)
    _, value, batch = analyzed({"version": 1, "flows": [data]})
    assert not value.facts and not batch.proposals
    assert "unsupported UI contract" in value.warnings[0]


def test_document_limits_duplicate_ids_and_secret_values_are_not_stored_in_facts():
    with pytest.raises(ValidationError):
        UiContractDocument.model_validate({"version": 1, "flows": [flow(), flow()]})
    large = flow(
        actions=[
            {"action": "fill", "locator": {"by": "label", "name": "x" * 120}, "value": "x" * 200}
        ]
        * 10
    )
    with pytest.raises(ValidationError, match="budget"):
        UiFlow.model_validate(large)
    private = flow()
    private["actions"][0]["value"] = "sk-" + "private" * 10
    _, value, _ = analyzed({"version": 1, "flows": [private]})
    assert not value.facts and private["actions"][0]["value"] not in value.model_dump_json()


def test_ui_compiler_requires_exact_unredacted_evidence_and_rejects_kind_changes():
    _, value, batch = analyzed()
    proposal = batch.proposals[0]
    for changes in ({"kind": "api"},):
        with pytest.raises(CompilationBlocked):
            compile_case(value, proposal.model_copy(update=changes))
    for changes in (
        {"redacted": True},
        {"excerpt": "truncated"},
        {"excerpt": json.dumps(flow(title="Other"))},
    ):
        altered = value.model_copy(
            update={"evidence": (value.evidence[0], value.evidence[1].model_copy(update=changes))}
        )
        with pytest.raises(CompilationBlocked):
            compile_case(altered, proposal)
    compiled = compiled_ui()
    with pytest.raises(ValidationError):
        SavedRunPlan.model_validate(
            {
                **compiled.model_dump(),
                "tests": [compiled.tests[0].model_copy(update={"ui_flow": None})],
            }
        )
    with pytest.raises(ValidationError):
        SavedRunPlan.model_validate({**compiled.model_dump(), "suite_kind": "smoke"})


def test_ui_evidence_requires_completed_actions_assertions_and_captures():
    plan = compiled_ui()
    test = plan.tests[0]
    observation = {
        "actual_http_status": 200,
        "body_visible": True,
        "duration_ms": 1,
        "ui_actions_completed": 4,
        "ui_assertions_passed": 3,
        "ui_failed_step": None,
    }
    reports = {
        "run_id": str(plan.run_id),
        "attempt_id": str(plan.run_id),
        "commit_sha": plan.inventory.commit_sha,
        "tests": [{"test_id": test.test_id, "status": "passed"}],
    }
    files = {
        "results.json": json.dumps(reports).encode(),
        f"{test.test_id}/page.png": b"\x89PNG\r\n\x1a\nfixture",
        f"{test.test_id}/trace.zip": b"PK\x03\x04fixture",
    }

    def validate(observed, entries=files):
        return validate_evidence(
            pack({**entries, f"{test.test_id}/observation.json": json.dumps(observed).encode()}),
            plan,
            0,
            1024**2,
        )

    assert validate(observation).outcomes[0].ui_assertions_passed == 3
    for changes in (
        {"ui_actions_completed": 3},
        {"ui_assertions_passed": 2},
        {"ui_failed_step": "assertion:2:text"},
    ):
        with pytest.raises(EvidenceRejected, match="ui_observation"):
            validate({**observation, **changes})
    with pytest.raises(EvidenceRejected):
        validate(observation, {k: v for k, v in files.items() if not k.endswith("trace.zip")})


def test_owned_runtime_uses_literal_locators_and_records_exact_failed_step():
    # Execute only platform-owned helper definitions, with a deterministic browser double.
    tree = ast.parse(_TEST_SOURCE)
    helpers = ast.Module(
        body=[
            n
            for n in tree.body
            if isinstance(n, ast.FunctionDef)
            and n.name in {"ui_locator", "run_ui_flow", "ui_origin"}
        ],
        type_ignores=[],
    )
    calls = []

    class Locator:
        password = False
        fail = False

        def get_attribute(self, name):
            return "PASSWORD" if self.password else "text"

        def __getattr__(self, name):
            def call(*args, **kwargs):
                calls.append((name, args))
                if self.fail and name == "to_have_text":
                    raise AssertionError("mismatch")
                return self

            return call

    locator = Locator()
    page = Locator()
    page.get_by_role = lambda *args, **kwargs: locator
    page.get_by_label = lambda *args, **kwargs: locator
    page.get_by_test_id = lambda *args, **kwargs: locator
    namespace = {"expect": lambda item: item, "urlsplit": urlsplit}
    exec(compile(helpers, "owned-ui-helpers", "exec"), namespace)
    assert namespace["ui_origin"]("http://LOCALHOST:80/a") == namespace["ui_origin"](
        "http://localhost/b"
    )
    assert namespace["ui_origin"]("https://localhost") != namespace["ui_origin"]("http://localhost")
    assert namespace["ui_origin"]("https://user:pass@localhost") is None
    observed = {"ui_actions_completed": 0, "ui_assertions_passed": 0, "ui_failed_step": None}
    namespace["run_ui_flow"](page, UiFlow.model_validate(flow()).model_dump(mode="json"), observed)
    assert observed == {
        "ui_actions_completed": 4,
        "ui_assertions_passed": 3,
        "ui_failed_step": None,
    }
    assert {name for name, _ in calls} >= {
        "fill",
        "click",
        "check",
        "uncheck",
        "to_be_visible",
        "to_have_value",
    }
    locator.fail = True
    with pytest.raises(AssertionError):
        namespace["run_ui_flow"](
            page, UiFlow.model_validate(flow()).model_dump(mode="json"), observed
        )
    assert observed["ui_failed_step"] == "assertion:2:text"
    locator.password = True
    with pytest.raises(AssertionError, match="Password"):
        namespace["run_ui_flow"](
            page, UiFlow.model_validate(flow()).model_dump(mode="json"), observed
        )
