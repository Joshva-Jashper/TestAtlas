import copy
import json

import pytest
from pydantic import ValidationError
from test_execution import pack
from test_ui_flows import analyzed

from testatlas.domain.ui_flow import UiFlow
from testatlas.sandbox.evidence import EvidenceRejected, validate_evidence
from testatlas.services.failure_explanations import valid_ui_stage
from testatlas.services.test_compilation import CompilationRequest, compile_plan, proposal_digest


def journey():
    return {
        "id": "profile",
        "title": "Edit and review profile",
        "path": "/start",
        "steps": [
            {"assertion": "text", "locator": {"by": "test_id", "name": "state"}, "value": "Empty"},
            {"action": "fill", "locator": {"by": "label", "name": "Name"}, "value": "Tester"},
            {"action": "click", "locator": {"by": "role", "role": "button", "name": "Save"}},
            {"assertion": "url", "path": "/review"},
            {"assertion": "text", "locator": {"by": "test_id", "name": "state"}, "value": "Tester"},
            {"action": "navigate", "path": "/done"},
            {"assertion": "text", "locator": {"by": "test_id", "name": "state"}, "value": "Tester"},
        ],
    }


def compile_journey(data=None):
    original, analysis, batch = analyzed({"version": 1, "flows": [data or journey()]})
    return compile_plan(
        original,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=(batch.proposals[0].case_id,),
            reviewed=True,
        ),
    )


def test_ordered_contract_survives_analysis_compilation_and_saved_roundtrip():
    plan = compile_journey()
    flow = plan.tests[0].ui_flow
    assert flow.action_count == 2 and flow.assertion_count == 4
    assert not flow.actions and not flow.assertions and len(flow.steps) == 7
    assert type(plan).model_validate_json(plan.model_dump_json()) == plan
    for stage in ("step:1:text", "step:4:url", "step:6:navigate", "navigation"):
        assert valid_ui_stage(plan.tests[0], stage)
    for stage in ("step:1:click", "step:8:text", "action:1:fill", "assertion:4:url"):
        assert not valid_ui_stage(plan.tests[0], stage)


@pytest.mark.parametrize(
    "path",
    [
        "//evil.test",
        "https://evil.test",
        "/../secret",
        "/a/./b",
        "/%2fadmin",
        "/a?q=x",
        "/a#b",
        "/a\\b",
        "",
    ],
)
@pytest.mark.parametrize("operation", ["navigate", "url"])
def test_navigation_and_url_checks_reject_unsafe_or_ambiguous_paths(path, operation):
    data = journey()
    data["steps"][5 if operation == "navigate" else 3]["path"] = path
    with pytest.raises(ValidationError):
        UiFlow.model_validate(data)


def test_journey_limits_and_ambiguous_programs_fail_closed():
    invalid = []
    mixed = journey()
    mixed["actions"] = [mixed["steps"][1]]
    invalid.append(mixed)
    for steps in (
        [],
        [journey()["steps"][1]],
        [journey()["steps"][0]],
        [journey()["steps"][1]] * 11 + [journey()["steps"][0]],
        [journey()["steps"][1]] + [journey()["steps"][0]] * 11,
        [journey()["steps"][1], journey()["steps"][0]] + [{"action": "navigate", "path": "/"}] * 6,
        [{"action": "evaluate", "value": "alert(1)"}],
        [{"assertion": "url", "path": "/", "locator": {"by": "label", "name": "Name"}}],
    ):
        invalid.append({**journey(), "steps": steps})
    for data in invalid:
        with pytest.raises(ValidationError):
            UiFlow.model_validate(data)
    huge = journey()
    huge["steps"] = [dict(huge["steps"][1], value="x" * 200)] * 10 + [huge["steps"][0]] * 10
    with pytest.raises(ValidationError, match="budget"):
        UiFlow.model_validate(huge)


def test_pass_requires_every_ordered_step_including_navigation():
    plan = compile_journey()
    case = plan.tests[0]
    result = {
        "run_id": str(plan.run_id),
        "attempt_id": str(plan.run_id),
        "commit_sha": plan.inventory.commit_sha,
        "tests": [{"test_id": case.test_id, "status": "passed"}],
    }
    observation = {
        "actual_http_status": 200,
        "body_visible": True,
        "duration_ms": 1,
        "ui_actions_completed": 2,
        "ui_assertions_passed": 4,
        "ui_steps_completed": 7,
    }

    def validate(changes):
        files = {
            "results.json": json.dumps(result).encode(),
            f"{case.test_id}/page.png": b"\x89PNG\r\n\x1a\nfixture",
            f"{case.test_id}/trace.zip": b"PK\x03\x04fixture",
            f"{case.test_id}/observation.json": json.dumps({**observation, **changes}).encode(),
        }
        return validate_evidence(pack(files), plan, 0, 1024**2)

    assert validate({}).outcomes[0].ui_steps_completed == 7
    for changes in (
        {"ui_steps_completed": 6},
        {"ui_steps_completed": 0},
        {"ui_assertions_passed": 3},
        {"ui_actions_completed": 1},
        {"ui_failed_step": "step:6:navigate"},
    ):
        with pytest.raises(EvidenceRejected):
            validate(changes)
    # Existing saved observations cannot claim that a new journey completed.
    old = copy.deepcopy(observation)
    old.pop("ui_steps_completed")
    with pytest.raises(EvidenceRejected):
        validate({"ui_steps_completed": old.get("ui_steps_completed", 0)})
