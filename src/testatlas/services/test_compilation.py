"""Compile reviewed contract data into platform-owned tests; never execute model text."""

import json
import re
from hashlib import sha256
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from testatlas.domain.modules import DiscoveredModule
from testatlas.domain.response_shape import ResponseShape
from testatlas.domain.run_plan import (
    CompilationOrigin,
    ContractProvenance,
    SavedRunPlan,
    SmokeTest,
)
from testatlas.domain.source_analysis import bind_source_proposals


class CompilationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    analysis_id: UUID
    proposal_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    case_ids: tuple[str, ...] = Field(min_length=1, max_length=25)
    reviewed: bool


class CompilationBlocked(ValueError):
    pass


def proposal_digest(batch):
    return sha256(batch.model_dump_json().encode()).hexdigest()


def _shape(raw):
    if not isinstance(raw, dict):
        raise CompilationBlocked("Response schema must be an explicit supported JSON shape.")
    allowed = {"type", "properties", "required", "title", "description", "example", "examples"}
    if raw.keys() - allowed:
        raise CompilationBlocked("Response schema uses unsupported constraints or references.")
    properties = raw.get("properties", {})
    if not isinstance(properties, dict):
        raise CompilationBlocked("Response properties must be an object.")
    return {
        "type": raw.get("type"),
        "required": raw.get("required", []),
        "properties": {name: _shape(value) for name, value in properties.items()},
    }


def compile_case(analysis, proposal):
    bind_source_proposals(analysis, (proposal,), provider="compiler", model="contract-v1")
    facts = {fact.fact_id: fact for fact in analysis.facts}
    evidence = {item.evidence_id: item for item in analysis.evidence}
    fact = facts.get(proposal.contract_fact_id)
    if proposal.expectation_basis != "documented" or fact is None or not fact.automatic_proposal:
        raise CompilationBlocked(
            "Only documented GET contracts without unresolved prerequisites compile."
        )
    if (
        fact.method != "GET"
        or not re.fullmatch(r"/[A-Za-z0-9_./~-]*", fact.route)
        or any(part in {".", ".."} for part in fact.route.split("/"))
        or fact.route.startswith("//")
    ):
        raise CompilationBlocked("This route needs explicit data or unsupported URL handling.")
    item = evidence[fact.evidence_id]
    if item.kind != "contract" or item.redacted:
        raise CompilationBlocked("Contract evidence is redacted or unavailable for compilation.")
    try:
        fragment = json.loads(item.excerpt)
        code = fragment["response_status"]
        if (
            fragment["method"] != fact.method
            or fragment["path"] != fact.route
            or not re.fullmatch(r"2\d\d", code)
            or fact.expected_behavior != f"A successful GET {fact.route} response uses HTTP {code}."
        ):
            raise ValueError("Contract mismatch")
        response = fragment["response"]
        content = response.get("content", {})
        if not isinstance(content, dict) or (content and set(content) != {"application/json"}):
            raise CompilationBlocked(
                "Only absent content or a single application/json response compiles."
            )
        shape = None
        if content:
            media = content["application/json"]
            if not isinstance(media, dict) or "schema" not in media:
                raise CompilationBlocked("JSON responses need an explicit supported schema.")
            shape = ResponseShape.model_validate(_shape(media["schema"]))
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        if isinstance(exc, CompilationBlocked):
            raise
        raise CompilationBlocked(
            "Contract evidence or JSON shape is incomplete or unsupported."
        ) from exc
    expectation = fact.expected_behavior
    if shape is not None:
        expectation += " JSON response matches the reviewed type/required-property shape."
    test = SmokeTest(
        test_id=sha256(
            (
                str(analysis.analysis_id)
                + proposal.case_id
                + proposal_digest_data(
                    fact.model_dump(mode="json"), shape.model_dump() if shape else None
                )
            ).encode()
        ).hexdigest()[:24],
        module_id=fact.module_id,
        module_name=item.source_path,
        kind="api",
        path=fact.route,
        title=f"API GET {fact.route} contract check",
        expectation=expectation,
        expectation_basis="documented",
        expected_http_status=int(code),
        response_shape=shape,
        provenance=ContractProvenance(
            case_id=proposal.case_id,
            fact_id=fact.fact_id,
            evidence_id=item.evidence_id,
            content_sha256=item.content_sha256,
            source_path=item.source_path,
            source_url=item.source_url,
            locator=item.locator,
        ),
    )
    module = DiscoveredModule(
        module_id=fact.module_id,
        name=f"GET {fact.route}",
        kind="api_endpoint",
        source_path=item.source_path,
        source_url=item.source_url,
        route_path=fact.route,
        confidence="high",
        evidence="Explicit pinned API contract; runtime behavior unverified.",
    )
    return test, module


def proposal_digest_data(*values):
    return json.dumps(values, sort_keys=True, separators=(",", ":"))


def compilation_preview(analysis, batch):
    cases = []
    for proposal in batch.proposals:
        try:
            test, _ = compile_case(analysis, proposal)
            cases.append(
                {
                    "case_id": proposal.case_id,
                    "supported": True,
                    "test": test.model_dump(mode="json"),
                    "reason": None,
                }
            )
        except CompilationBlocked as exc:
            cases.append(
                {"case_id": proposal.case_id, "supported": False, "test": None, "reason": str(exc)}
            )
        except (ValidationError, ValueError):
            # Repository/model text is never used as an error message.
            cases.append(
                {
                    "case_id": proposal.case_id,
                    "supported": False,
                    "test": None,
                    "reason": "Needs manual test design: unsupported contract, "
                    "route, schema or prerequisites.",
                }
            )
    return {
        "analysis_id": analysis.analysis_id,
        "proposal_digest": proposal_digest(batch),
        "cases": cases,
    }


def compile_plan(plan, analysis, batch, selection: CompilationRequest):
    if (
        not selection.reviewed
        or selection.analysis_id != analysis.analysis_id
        or selection.proposal_digest != proposal_digest(batch)
        or analysis.run_id != plan.run_id
        or batch.run_id != plan.run_id
        or analysis.commit_sha != plan.inventory.commit_sha
        or batch.commit_sha != analysis.commit_sha
        or batch.analysis_id != analysis.analysis_id
    ):
        raise CompilationBlocked(
            "Review the current analysis and proposal revision before compiling."
        )
    if len(selection.case_ids) != len(set(selection.case_ids)):
        raise CompilationBlocked("Select each proposal only once.")
    proposals = {proposal.case_id: proposal for proposal in batch.proposals}
    tests, modules = [], {m.module_id: m for m in plan.inventory.modules}
    for case_id in selection.case_ids:
        if case_id not in proposals:
            raise CompilationBlocked("A selected proposal is not in the current revision.")
        test, module = compile_case(analysis, proposals[case_id])
        tests.append(
            test.model_copy(
                update={"status": "not_run" if plan.setup.status == "ready" else "blocked"}
            )
        )
        modules[module.module_id] = module
    return SavedRunPlan(
        run_id=uuid4(),
        inventory=plan.inventory.model_copy(update={"modules": tuple(modules.values())}),
        setup=plan.setup,
        tests=tuple(tests),
        suite_kind="contract",
        compilation=CompilationOrigin(
            source_run_id=plan.run_id,
            analysis_id=analysis.analysis_id,
            proposal_digest=selection.proposal_digest,
        ),
        limitations=(
            "Only the selected GET status and supported JSON-shape checks are compiled.",
            "No business rules, mutation flows, UI interactions, or full JSON Schema coverage.",
            "Review server prefixes, application state and GET side effects before running.",
            "This immutable plan is not an execution result.",
        ),
    )
