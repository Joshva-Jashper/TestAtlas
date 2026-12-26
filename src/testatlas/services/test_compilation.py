"""Compile reviewed contract data into platform-owned tests; never execute model text."""

import json
import re
from hashlib import sha256
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from testatlas.domain.api_workflow import ApiWorkflow, api_workflow_expectation
from testatlas.domain.modules import DiscoveredModule
from testatlas.domain.query_parameters import request_expectation, request_parameters
from testatlas.domain.response_shape import ResponseShape
from testatlas.domain.run_plan import (
    CompilationOrigin,
    ContractProvenance,
    SavedRunPlan,
    SmokeTest,
)
from testatlas.domain.source_analysis import bind_source_proposals
from testatlas.domain.ui_flow import UiFlow, ui_expectation
from testatlas.services.html_discovery import (
    checkbox_flow,
    form_journey,
    html_route,
    observation_profile,
    observed_expectation,
)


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


def _shape(raw, depth=0, budget=None):
    budget = [0] if budget is None else budget
    budget[0] += 1
    if depth > 4 or budget[0] > 40 or not isinstance(raw, dict):
        raise CompilationBlocked("Response schema exceeds the supported shape budget.")
    allowed = {
        "type",
        "nullable",
        "properties",
        "additionalProperties",
        "minProperties",
        "maxProperties",
        "required",
        "title",
        "description",
        "example",
        "examples",
        "items",
        "minItems",
        "maxItems",
        "enum",
        "const",
        "minLength",
        "maxLength",
        "minimum",
        "maximum",
    }
    if raw.keys() - allowed:
        raise CompilationBlocked("Response schema uses unsupported constraints or references.")
    kind = raw.get("type")
    nullable = raw.get("nullable")
    if "nullable" in raw and type(nullable) is not bool:
        raise CompilationBlocked("Nullable must be a boolean.")
    if isinstance(kind, list):
        if (
            len(kind) != 2
            or not all(isinstance(value, str) for value in kind)
            or len(set(kind)) != 2
            or "null" not in kind
            or nullable is False
        ):
            raise CompilationBlocked("Only one concrete type plus null is supported.")
        kind = next(value for value in kind if value != "null")
        if kind not in {"object", "array", "string", "number", "integer", "boolean"}:
            raise CompilationBlocked("Nullable union has an unsupported concrete type.")
        nullable = True
    properties = raw.get("properties", {})
    if not isinstance(properties, dict):
        raise CompilationBlocked("Response properties must be an object.")
    result = {
        "type": kind,
        "required": raw.get("required", []),
        "properties": {
            name: _shape(value, depth + 1, budget) for name, value in properties.items()
        },
    }
    if nullable is not None:
        result["nullable"] = nullable
    for source, target in (
        ("additionalProperties", "additional_properties"),
        ("minProperties", "min_properties"),
        ("maxProperties", "max_properties"),
    ):
        if source in raw:
            value = raw[source]
            valid = (
                type(value) is bool
                if source == "additionalProperties"
                else type(value) is int and 0 <= value <= 1000
            )
            if kind != "object" or not valid:
                raise CompilationBlocked("Object constraints exceed the supported profile.")
            result[target] = value
    if any(key in raw for key in ("items", "minItems", "maxItems")):
        if kind != "array":
            raise CompilationBlocked("Item schemas and length bounds require an array.")
        if "items" in raw:
            result["items"] = _shape(raw["items"], depth + 1, budget)
        for source, target in (("minItems", "min_items"), ("maxItems", "max_items")):
            if source in raw:
                value = raw[source]
                if type(value) is not int or not 0 <= value <= 1000:
                    raise CompilationBlocked("Array bounds require integers between zero and 1000.")
                result[target] = value
    for source, target in (
        ("enum", "enum"),
        ("minLength", "min_length"),
        ("maxLength", "max_length"),
        ("minimum", "minimum"),
        ("maximum", "maximum"),
    ):
        if source in raw:
            value = raw[source]
            if value is None:
                raise CompilationBlocked("Scalar constraints cannot be null.")
            result[target] = value
    if "const" in raw:
        # Validate every declared rule before narrowing an enum to an exact value.
        # Reuse the bounded singleton-enum representation in saved/exported plans.
        declared = ResponseShape.model_validate(result)
        exact = ResponseShape.model_validate({**result, "enum": [raw["const"]]})
        if declared.enum is not None and exact.enum[0] not in declared.enum:
            raise CompilationBlocked("Constant conflicts with the declared enum.")
        result["enum"] = exact.enum
    return result


def compile_case(analysis, proposal):
    bind_source_proposals(analysis, (proposal,), provider="compiler", model="contract-v1")
    facts = {fact.fact_id: fact for fact in analysis.facts}
    evidence = {item.evidence_id: item for item in analysis.evidence}
    fact = facts.get(proposal.contract_fact_id)
    if proposal.kind == "browser" and proposal.expectation_basis == "assumption":
        matches = [
            item
            for item in analysis.facts
            if item.kind == "ui_observation"
            and item.module_id == proposal.module_id
            and proposal.evidence_ids == (item.evidence_id,)
        ]
        if (
            len(matches) != 1
            or proposal.expected_behavior != matches[0].expected_behavior
            or proposal.assertions != (matches[0].expected_behavior,)
        ):
            raise CompilationBlocked(
                "Inferred UI tests must exactly match a discovered input fact."
            )
        return compile_ui_case(analysis, proposal, matches[0], evidence[matches[0].evidence_id])

    if fact is not None and fact.kind == "api_workflow":
        return compile_api_workflow(analysis, proposal, fact, evidence[fact.evidence_id])
    if fact is not None and fact.kind == "ui_contract":
        return compile_ui_case(analysis, proposal, fact, evidence[fact.evidence_id])
    if proposal.expectation_basis != "documented" or fact is None or not fact.automatic_proposal:
        raise CompilationBlocked(
            "Only documented GET contracts without unresolved prerequisites compile."
        )
    if fact.method != "GET":
        raise CompilationBlocked("Only GET contracts compile.")
    item = evidence[fact.evidence_id]
    if item.kind != "contract" or item.redacted:
        raise CompilationBlocked("Contract evidence is redacted or unavailable for compilation.")
    try:
        fragment = json.loads(item.excerpt)
        code = fragment["response_status"]
        parameter_evidence = fragment.get("query_parameters", {"path": [], "operation": []})
        if not isinstance(parameter_evidence, dict) or set(parameter_evidence) != {
            "path",
            "operation",
        }:
            raise CompilationBlocked("Query evidence is malformed.")
        query, path_values, headers, concrete = request_parameters(
            fact.route,
            parameter_evidence["path"],
            parameter_evidence["operation"],
            include_headers=True,
        )
        if headers != fact.header_params:
            raise CompilationBlocked("Header values do not match their pinned contract fact.")
        if json.dumps(path_values, sort_keys=True) != json.dumps(fact.path_params, sort_keys=True):
            raise CompilationBlocked("Path values do not match their pinned contract fact.")
        if json.dumps(query, sort_keys=True) != json.dumps(fact.query_params, sort_keys=True):
            raise CompilationBlocked("Query values do not match their pinned contract fact.")
        if (
            fragment["method"] != fact.method
            or fragment["path"] != fact.route
            or not re.fullmatch(r"2\d\d", code)
            or fact.expected_behavior
            != request_expectation("GET", fact.route, code, query, path_values, headers)
        ):
            raise ValueError("Contract mismatch")
        if fragment.get("auth") != (
            {"type": "http", "scheme": "bearer"} if fact.requires_bearer else None
        ):
            raise CompilationBlocked("Unsupported or mismatched authentication requirement.")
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
                    fact.model_dump(mode="json"),
                    {"shape": shape.model_dump() if shape else None, "query": query},
                )
            ).encode()
        ).hexdigest()[:24],
        module_id=fact.module_id,
        module_name=item.source_path,
        kind="api",
        path=concrete,
        title=f"API GET {fact.route} contract check",
        expectation=expectation,
        expectation_basis="documented",
        expected_http_status=int(code),
        response_shape=shape,
        query_params=query,
        header_params=headers,
        path_params=path_values,
        path_template=fact.route if path_values else None,
        requires_bearer=fact.requires_bearer,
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


def compile_api_workflow(analysis, proposal, fact, evidence):
    try:
        flow = ApiWorkflow.model_validate_json(evidence.excerpt)
        if (
            proposal.kind != "api"
            or evidence.kind != "contract"
            or evidence.redacted
            or not fact.automatic_proposal
            or flow != fact.api_workflow
            or fact.method != "POST"
            or fact.route != flow.path
            or fact.requires_bearer != flow.requires_bearer
            or fact.expected_behavior != api_workflow_expectation(flow)
        ):
            raise ValueError("Workflow mismatch")
    except (ValueError, TypeError) as exc:
        raise CompilationBlocked(
            "API workflow does not match its pinned reviewed evidence."
        ) from exc
    test = SmokeTest(
        test_id=sha256(
            (str(analysis.analysis_id) + proposal.case_id + flow.model_dump_json()).encode()
        ).hexdigest()[:24],
        module_id=fact.module_id,
        module_name=evidence.source_path,
        kind="api",
        path=flow.path,
        title=f"API workflow {flow.title}",
        expectation=fact.expected_behavior,
        expectation_basis="documented",
        expected_http_status=flow.steps[0].expected_status,
        api_workflow=flow,
        requires_bearer=flow.requires_bearer,
        provenance=ContractProvenance(
            case_id=proposal.case_id,
            fact_id=fact.fact_id,
            evidence_id=evidence.evidence_id,
            content_sha256=evidence.content_sha256,
            source_path=evidence.source_path,
            source_url=evidence.source_url,
            locator=evidence.locator,
        ),
    )
    module = DiscoveredModule(
        module_id=fact.module_id,
        name=flow.title,
        kind="api_endpoint",
        source_path=evidence.source_path,
        source_url=evidence.source_url,
        route_path=flow.path,
        confidence="high",
        evidence="Explicit pinned API workflow; runtime behavior unverified.",
    )
    return test, module


def compile_ui_case(analysis, proposal, fact, evidence):
    observed = fact.kind == "ui_observation"
    if (
        proposal.kind != "browser"
        or fact.ui_flow is None
        or evidence.redacted
        or evidence.kind != ("implementation" if observed else "contract")
        or not fact.automatic_proposal
    ):
        raise CompilationBlocked("UI tests require an explicit unredacted UI contract.")
    try:
        if observed:
            fragment = json.loads(evidence.excerpt)
            if fragment.get("profile") not in {
                "static-html-input-v1",
                "static-html-form-v1",
                "live-dom-form-v1",
                "static-html-select-v1",
                "live-dom-input-v1",
                "live-dom-select-v1",
                "static-html-checkbox-v1",
                "live-dom-checkbox-v1",
            }:
                raise ValueError("Unknown observation profile")
            if fragment["profile"] == "static-html-form-v1" and (
                set(fragment) != {"profile", "line", "id", "title", "path", "controls"}
                or type(fragment["line"]) is not int
                or fragment["line"] < 1
                or evidence.locator != f"line:{fragment['line']}:form:{fragment['id']}"
                or fragment["path"] != html_route(evidence.source_path)
            ):
                raise ValueError("Form observation metadata does not match its source location")
            if fragment["profile"] == "live-dom-form-v1" and (
                set(fragment) != {"profile", "form_index", "id", "title", "path", "controls"}
                or type(fragment["form_index"]) is not int
                or not 0 <= fragment["form_index"] < 5
                or evidence.locator != f"form:{fragment['form_index']}"
                or evidence.source_path != "browser:" + fragment["path"]
            ):
                raise ValueError("Live form observation does not match its artifact location")
            flow = (
                form_journey(
                    fragment["id"], fragment["title"], fragment["path"], fragment["controls"]
                )
                if fragment["profile"] in {"static-html-form-v1", "live-dom-form-v1"}
                else UiFlow.model_validate(fragment["flow"])
            )
            if fragment["profile"] in {"static-html-checkbox-v1", "live-dom-checkbox-v1"}:
                if not flow.steps or flow != checkbox_flow(
                    flow.id, flow.title, flow.path, flow.steps[0].locator.model_dump()
                ):
                    raise ValueError(
                        "Checkbox observations require the canonical state/toggle journey"
                    )
            if fragment["profile"] in {"static-html-select-v1", "live-dom-select-v1"} and (
                observation_profile(flow) != "static-html-select-v1"
                or flow.steps
                or len(flow.actions) != 1
                or len(flow.assertions) != 1
                or flow.assertions[0].assertion != "value"
                or flow.actions[0].value != flow.assertions[0].value
                or flow.actions[0].locator != flow.assertions[0].locator
            ):
                raise ValueError("Selection observation requires one matching action/value check")
            if fragment["profile"] in {
                "live-dom-input-v1",
                "live-dom-select-v1",
                "live-dom-checkbox-v1",
                "live-dom-form-v1",
            } and not re.fullmatch(
                rf"/api/v1/runs/{analysis.run_id}/executions/[0-9a-f-]{{36}}/artifacts/[0-9a-f]{{32}}",
                evidence.source_url,
            ):
                raise ValueError("Live observation requires an authenticated artifact reference")
        else:
            flow = UiFlow.model_validate_json(evidence.excerpt)
        if (
            flow != fact.ui_flow
            or fact.route != flow.path
            or fact.method != "GET"
            or fact.expected_behavior
            != (
                observed_expectation(flow, fragment.get("profile"))
                if observed
                else ui_expectation(flow)
            )
        ):
            raise ValueError("UI contract mismatch")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise CompilationBlocked(
            "UI evidence is incomplete or does not match the reviewed flow."
        ) from exc
    test = SmokeTest(
        test_id=sha256(
            (str(analysis.analysis_id) + proposal.case_id + flow.model_dump_json()).encode()
        ).hexdigest()[:24],
        module_id=fact.module_id,
        module_name=evidence.source_path,
        kind="ui",
        path=flow.path,
        title=f"UI {flow.title}",
        expectation=fact.expected_behavior,
        expectation_basis="assumption" if observed else "documented",
        ui_flow=flow,
        provenance=ContractProvenance(
            case_id=proposal.case_id,
            fact_id=fact.fact_id,
            evidence_id=evidence.evidence_id,
            content_sha256=evidence.content_sha256,
            source_path=evidence.source_path,
            source_url=evidence.source_url,
            locator=evidence.locator,
        ),
    )
    module = DiscoveredModule(
        module_id=fact.module_id,
        name=flow.title,
        kind="page",
        source_path=evidence.source_path,
        source_url=(
            f"https://github.com/{analysis.repository}/commit/{analysis.commit_sha}"
            if evidence.source_url.startswith("/api/v1/runs/")
            else evidence.source_url
        ),
        route_path=flow.path,
        confidence="low" if observed else "high",
        evidence="Observed UI input; behavior unverified."
        if observed
        else "Explicit pinned UI contract; runtime behavior unverified.",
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
        repository_access=plan.repository_access,
        run_id=uuid4(),
        inventory=plan.inventory.model_copy(update={"modules": tuple(modules.values())}),
        setup=plan.setup,
        tests=tuple(tests),
        suite_kind="interaction"
        if any(t.expectation_basis == "assumption" for t in tests)
        else "contract",
        compilation=CompilationOrigin(
            source_run_id=plan.run_id,
            analysis_id=analysis.analysis_id,
            proposal_digest=selection.proposal_digest,
        ),
        limitations=(
            "Only selected API contracts, declared API workflows and UI interactions are compiled.",
            "No inferred business rules, arbitrary code, "
            "authentication inference, or full schema coverage.",
            "Review paths, application state, synthetic input values and interaction side effects.",
            "This immutable plan is not an execution result.",
        ),
    )
