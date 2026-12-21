"""Bounded static reading: no imports, eval, compilation, shell, or reference fetching."""

import ast
import json
import re
from hashlib import sha256
from urllib.parse import quote
from uuid import uuid4

from testatlas.domain.api_workflow import ApiWorkflowDocument, api_workflow_expectation
from testatlas.domain.query_parameters import request_expectation, request_parameters
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.domain.source_analysis import (
    AnalysisModule,
    SourceAnalysis,
    SourceEvidence,
    SourceFact,
    SourceProposal,
    bind_source_proposals,
)
from testatlas.domain.source_secrets import SECRET_VALUE as _SECRET
from testatlas.domain.ui_flow import UiContractDocument, ui_expectation
from testatlas.services.html_discovery import (
    discover_html_tests,
    html_route,
    observation_profile,
    observed_expectation,
)

MAX_SOURCE_FILES = 8
MAX_SOURCE_FILE_BYTES = 24 * 1024
MAX_FACTS = 64
MAX_CONTRACT_OPERATIONS = 32
_CONTRACT_NAMES = {"openapi.json", "swagger.json", "testatlas.ui.json", "testatlas.api.json"}
_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}


class AnalysisLimit(ValueError):
    pass


def safe_source_path(path: str) -> bool:
    parts = path.split("/")
    lower = path.lower()
    return (
        bool(path)
        and len(path.encode()) <= 512
        and not path.startswith("/")
        and "\\" not in path
        and not any(part in {"", ".", ".."} or part.startswith(".") for part in parts)
        and not any(ord(c) < 32 or ord(c) == 127 for c in path)
        and not any(
            word in lower
            for word in ("node_modules/", "vendor/", "credentials", "secrets", "private_key")
        )
    )


def select_source_files(plan: SavedRunPlan, paths: tuple[str, ...]):
    module_paths = {module.source_path for module in plan.inventory.modules}

    def priority(path):
        basename = path.rsplit("/", 1)[-1].lower()
        if basename in _CONTRACT_NAMES:
            return 0
        if path.lower() in {"readme.md", "requirements.md", "docs/requirements.md"}:
            return 1
        return 2

    candidates = sorted(
        {
            path
            for path in paths
            if safe_source_path(path)
            and (
                path.rsplit("/", 1)[-1].lower() in _CONTRACT_NAMES
                or path.lower() in {"readme.md", "requirements.md", "docs/requirements.md"}
                or path.endswith(".html")
                and html_route(path) is not None
                or path in module_paths
                and path.rsplit(".", 1)[-1].lower()
                in {"py", "js", "jsx", "ts", "tsx", "html", "vue", "svelte"}
            )
        },
        key=lambda path: (priority(path), path),
    )
    return tuple(candidates[:MAX_SOURCE_FILES]), max(0, len(candidates) - MAX_SOURCE_FILES)


def _digest(value: str) -> str:
    return sha256(value.encode()).hexdigest()[:24]


def _route(value) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= 400
        and value.startswith("/")
        and not value.startswith("//")
        and not any(c in value for c in "?#\\\r\n")
        and all(ord(c) >= 32 for c in value)
    )


def _has_ref(value) -> bool:
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            if "$ref" in item:
                return True
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return False


def analyze_sources(
    plan: SavedRunPlan, selected_files, omitted: int, contents: dict[str, str | None]
):
    evidence, facts, modules, warnings = [], [], {}, []
    source_modules = {module.source_path: module for module in plan.inventory.modules}
    operation_count = 0

    def add_evidence(path, content, kind, locator, excerpt):
        sanitized = _SECRET.sub("[REDACTED]", excerpt)
        digest = sha256(content.encode()).hexdigest()
        item = SourceEvidence(
            evidence_id=_digest(path + digest + locator),
            source_path=path,
            source_url=(
                f"https://github.com/{plan.inventory.repository}/blob/"
                f"{plan.inventory.commit_sha}/{quote(path, safe='/')}"
            ),
            content_sha256=digest,
            kind=kind,
            locator=locator,
            excerpt=sanitized[:4000],
            redacted=sanitized != excerpt,
        )
        evidence.append(item)
        return item.evidence_id

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate contract key")
            result[key] = value
        return result

    for path in selected_files:
        content = contents.get(path)
        if content is None:
            warnings.append(f"{path}: unavailable or above the text-size limit.")
            continue
        if len(content.encode()) > MAX_SOURCE_FILE_BYTES:
            raise AnalysisLimit("Source file exceeds the bounded analysis profile.")
        base = source_modules.get(path)
        module_id = base.module_id if base else f"source:{path}"
        modules[module_id] = AnalysisModule(
            module_id=module_id, source_path=path, kind=base.kind if base else "source_context"
        )
        add_evidence(
            path,
            content,
            "context",
            "excerpt:lines-1-60",
            "\n".join(content.splitlines()[:60])[:4000],
        )
        if path.rsplit("/", 1)[-1].lower() == "testatlas.ui.json":
            try:
                document = UiContractDocument.model_validate(
                    json.loads(content, object_pairs_hook=unique_object)
                )
                if _SECRET.search(document.model_dump_json()):
                    raise ValueError("Credential-like literals cannot become UI contracts.")
                for index, flow in enumerate(document.flows):
                    identifier = f"ui-contract:{path}:{flow.id}"
                    modules[identifier] = AnalysisModule(
                        module_id=identifier, source_path=path, kind="ui_contract"
                    )
                    fragment = flow.model_dump_json()
                    ref = add_evidence(path, content, "contract", f"/flows/{index}", fragment)
                    facts.append(
                        SourceFact(
                            fact_id=_digest(identifier + fragment),
                            module_id=identifier,
                            kind="ui_contract",
                            method="GET",
                            route=flow.path,
                            evidence_id=ref,
                            expected_behavior=ui_expectation(flow),
                            automatic_proposal=True,
                            ui_flow=flow,
                        )
                    )
            except (ValueError, TypeError, RecursionError):
                warnings.append(f"{path}: unsupported UI contract or credential-like test data.")
        elif path.rsplit("/", 1)[-1].lower() == "testatlas.api.json":
            try:
                document = ApiWorkflowDocument.model_validate(
                    json.loads(content, object_pairs_hook=unique_object)
                )
                if _SECRET.search(document.model_dump_json()):
                    raise ValueError("Credential-like workflow data is unsupported.")
                for index, flow in enumerate(document.workflows):
                    identifier = f"api-workflow:{path}:{flow.id}"
                    modules[identifier] = AnalysisModule(
                        module_id=identifier, source_path=path, kind="api_workflow"
                    )
                    fragment = flow.model_dump_json()
                    ref = add_evidence(path, content, "contract", f"/workflows/{index}", fragment)
                    facts.append(
                        SourceFact(
                            fact_id=_digest(identifier + fragment),
                            module_id=identifier,
                            kind="api_workflow",
                            method="POST",
                            route=flow.path,
                            evidence_id=ref,
                            expected_behavior=api_workflow_expectation(flow),
                            requires_bearer=flow.requires_bearer,
                            automatic_proposal=True,
                            api_workflow=flow,
                        )
                    )
            except (ValueError, TypeError, RecursionError):
                warnings.append(f"{path}: unsupported API workflow or credential-like test data.")
        elif path.rsplit("/", 1)[-1].lower() in _CONTRACT_NAMES:
            try:
                document = json.loads(content, object_pairs_hook=unique_object)
                if not isinstance(document, dict) or not re.fullmatch(
                    r"3\.[01]\.\d+", str(document.get("openapi", ""))
                ):
                    warnings.append(f"{path}: only OpenAPI 3.0/3.1 JSON contracts are supported.")
                    continue
                paths = document.get("paths", {})
                if not isinstance(paths, dict):
                    warnings.append(f"{path}: paths must be a JSON object.")
                    continue
                for route, path_item in paths.items():
                    if not _route(route) or not isinstance(path_item, dict):
                        warnings.append(f"{path}: unsupported path entry.")
                        continue
                    for method, operation in path_item.items():
                        if method not in _METHODS:
                            continue
                        operation_count += 1
                        if operation_count > MAX_CONTRACT_OPERATIONS:
                            raise AnalysisLimit(
                                "Contract exceeds 32 operations; no partial analysis saved."
                            )
                        if (
                            not isinstance(operation, dict)
                            or _has_ref(operation)
                            or "$ref" in path_item
                        ):
                            warnings.append(
                                f"{path}: {method.upper()} {route} needs reference or shape review."
                            )
                            continue
                        responses = operation.get("responses")
                        if not isinstance(responses, dict):
                            warnings.append(
                                f"{path}: operation lacks a supported responses object."
                            )
                            continue
                        success = sorted(code for code in responses if re.fullmatch(r"2\d\d", code))
                        if (
                            len(success) != 1
                            or "2XX" in responses
                            or "default" in responses
                            or not isinstance(responses[success[0]], dict)
                        ):
                            warnings.append(f"{path}: operation needs one explicit success status.")
                            continue
                        code = success[0]
                        identifier = f"contract:{path}:{method}:{route}"
                        modules[identifier] = AnalysisModule(
                            module_id=identifier, source_path=path, kind="api_contract"
                        )
                        pointer = route.replace("~", "~0").replace("/", "~1")
                        locator = f"/paths/{pointer}/{method}/responses/{code}"
                        security = operation.get("security", document.get("security", []))
                        bearer = supported_bearer(document, security)
                        path_parameters = path_item.get("parameters", [])
                        op_parameters = operation.get("parameters", [])
                        try:
                            query, path_values, headers, _ = request_parameters(
                                route, path_parameters, op_parameters, include_headers=True
                            )
                            if _SECRET.search(json.dumps([query, path_values, headers])):
                                raise ValueError("Credential-like query value.")
                            supported_parameters = True
                        except ValueError:
                            query = {}
                            path_values = {}
                            headers = {}
                            supported_parameters = False
                            warnings.append(
                                f"{path}: {method.upper()} {route} has unsupported parameters."
                            )
                        fragment = json.dumps(
                            {
                                "auth": {"type": "http", "scheme": "bearer"} if bearer else None,
                                "method": method.upper(),
                                "path": route,
                                "response_status": code,
                                "response": responses[code],
                                **(
                                    {
                                        "query_parameters": {
                                            "path": path_parameters,
                                            "operation": op_parameters,
                                        }
                                    }
                                    if path_parameters != [] or op_parameters != []
                                    else {}
                                ),
                            },
                            ensure_ascii=True,
                        )
                        ref = add_evidence(path, content, "contract", locator, fragment)
                        expected = request_expectation(
                            method.upper(), route, code, query, path_values, headers
                        )
                        eligible = (
                            method == "get"
                            and isinstance(security, list)
                            and (not security or bearer)
                            and supported_parameters
                            and not operation.get("requestBody")
                        )
                        facts.append(
                            SourceFact(
                                fact_id=_digest(identifier + code),
                                module_id=identifier,
                                kind="api_contract",
                                method=method.upper(),
                                route=route,
                                evidence_id=ref,
                                expected_behavior=expected,
                                automatic_proposal=eligible,
                                requires_bearer=bearer,
                                query_params=query,
                                path_params=path_values,
                                header_params=headers,
                            )
                        )
            except (json.JSONDecodeError, RecursionError, TypeError, ValueError) as exc:
                if isinstance(exc, AnalysisLimit):
                    raise
                warnings.append(
                    f"{path}: contract could not be analyzed within the supported profile."
                )
        elif path.endswith(".html"):
            observations, notes = discover_html_tests(path, content)
            warnings.extend(f"{path}: {note}" for note in notes)
            used_locations = set()
            for flow, line, form_controls in observations:
                if _SECRET.search(flow.model_dump_json()):
                    warnings.append(f"{path}: credential-like control label omitted.")
                    continue
                identifier = f"ui-observation:{path}:{flow.id}"
                modules[identifier] = AnalysisModule(
                    module_id=identifier, source_path=path, kind="ui_observation"
                )
                profile = "static-html-form-v1" if form_controls else observation_profile(flow)
                if form_controls:
                    fragment = json.dumps(
                        {
                            "profile": profile,
                            "line": line,
                            "id": flow.id,
                            "title": flow.title,
                            "path": flow.path,
                            "controls": [item.model_dump(mode="json") for item in form_controls],
                        },
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                else:
                    fragment = json.dumps(
                        {
                            "profile": profile,
                            "line": line,
                            "flow": flow.model_dump(mode="json"),
                        }
                    )
                control = (
                    "form"
                    if form_controls
                    else "select"
                    if profile == "static-html-select-v1"
                    else "checkbox"
                    if profile == "static-html-checkbox-v1"
                    else "input"
                )
                location = f"line:{line}:{control}"
                if form_controls or location in used_locations:
                    location += ":" + flow.id
                used_locations.add(location)
                ref = add_evidence(path, content, "implementation", location, fragment)
                facts.append(
                    SourceFact(
                        fact_id=_digest(identifier + fragment),
                        module_id=identifier,
                        kind="ui_observation",
                        method="GET",
                        route=flow.path,
                        evidence_id=ref,
                        expected_behavior=observed_expectation(flow, profile),
                        automatic_proposal=True,
                        ui_flow=flow,
                    )
                )
        elif path.endswith(".py"):
            try:
                tree = ast.parse(content)
                nodes = list(ast.walk(tree))
                if len(nodes) > 5000:
                    warnings.append(f"{path}: Python AST node limit reached.")
                    continue
                for node in nodes:
                    if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                        continue
                    for decorator in node.decorator_list:
                        if not (
                            isinstance(decorator, ast.Call)
                            and isinstance(decorator.func, ast.Attribute)
                            and decorator.func.attr in _METHODS
                            and decorator.args
                            and isinstance(decorator.args[0], ast.Constant)
                            and _route(decorator.args[0].value)
                        ):
                            continue
                        route, method = decorator.args[0].value, decorator.func.attr.upper()
                        ref = add_evidence(
                            path,
                            content,
                            "implementation",
                            f"lines:{decorator.lineno}-{decorator.end_lineno}",
                            "\n".join(
                                content.splitlines()[decorator.lineno - 1 : decorator.end_lineno]
                            )[:1000],
                        )
                        facts.append(
                            SourceFact(
                                fact_id=_digest(path + str(decorator.lineno)),
                                module_id=module_id,
                                kind="python_route",
                                method=method,
                                route=route,
                                evidence_id=ref,
                                expected_behavior=(
                                    f"Decorator literal {method} {route}; "
                                    "runtime prefixes and behavior are unverified."
                                ),
                            )
                        )
            except (SyntaxError, ValueError, RecursionError):
                warnings.append(f"{path}: Python source could not be parsed statically.")
        if len(facts) > MAX_FACTS or len(evidence) > 80 or len(modules) > 40:
            raise AnalysisLimit(
                "Source analysis exceeds fact/context limits; no partial analysis saved."
            )
    if len(warnings) > 98:
        raise AnalysisLimit(
            "Source analysis exceeds the warning budget; no partial analysis saved."
        )
    warnings.append(
        "Static declarations and code excerpts do not prove runtime behavior "
        "or business requirements."
    )
    warnings.append(
        "External/local references, YAML contracts, JavaScript semantic "
        "analysis, and requirements inference are not implemented."
    )
    return SourceAnalysis(
        analysis_id=uuid4(),
        run_id=plan.run_id,
        repository=plan.inventory.repository,
        commit_sha=plan.inventory.commit_sha,
        selected_files=selected_files,
        omitted_file_count=omitted,
        modules=tuple(modules.values()),
        evidence=tuple(evidence),
        facts=tuple(facts),
        warnings=tuple(warnings),
    )


def supported_bearer(document, security):
    if (
        not isinstance(security, list)
        or len(security) != 1
        or not isinstance(security[0], dict)
        or len(security[0]) != 1
    ):
        return False
    name, scopes = next(iter(security[0].items()))
    components = document.get("components", {})
    if not isinstance(components, dict):
        return False
    schemes = components.get("securitySchemes", {})
    scheme = schemes.get(name) if isinstance(schemes, dict) else None
    return (
        scopes == []
        and isinstance(scheme, dict)
        and scheme.get("type") == "http"
        and scheme.get("scheme") == "bearer"
        and "$ref" not in scheme
    )


def contract_proposals(analysis: SourceAnalysis):
    proposals = tuple(
        SourceProposal(
            case_id="contract-" + fact.fact_id,
            module_id=fact.module_id,
            kind="browser" if fact.ui_flow else "api",
            goal=(
                fact.ui_flow.title
                if fact.ui_flow
                else fact.api_workflow.title
                if fact.api_workflow
                else f"Check the documented success response for {fact.method} {fact.route}."
            ),
            setup_assumptions=(
                "Resolve the documented server base URL and prepare required application state.",
                "Review interaction side effects; use synthetic public test data only.",
            ),
            steps=(
                (
                    f"Open {fact.route}.",
                    *(
                        f"Perform ordered step {index + 1}: "
                        f"{getattr(step, 'action', None) or getattr(step, 'assertion', None)}."
                        if fact.ui_flow.steps
                        else f"{step.action} control {step.locator.name}."
                        for index, step in enumerate(fact.ui_flow.steps or fact.ui_flow.actions)
                    ),
                    "Check the declared UI assertions.",
                )
                if fact.ui_flow
                else (
                    *(
                        f"{step.method} {step.path}; expect HTTP {step.expected_status}."
                        for step in fact.api_workflow.steps
                    ),
                    "Attempt the declared resource cleanup, including after a failed check.",
                )
                if fact.api_workflow
                else (
                    f"Send a valid {fact.method} request to {fact.route}.",
                    "Inspect the response status.",
                )
            ),
            assertions=(fact.expected_behavior,),
            expected_behavior=fact.expected_behavior,
            expectation_basis="assumption" if fact.kind == "ui_observation" else "documented",
            expectation_evidence=() if fact.kind == "ui_observation" else (fact.evidence_id,),
            rationale=(
                "Inferred from static HTML; input behavior and served path need review."
                if fact.kind == "ui_observation"
                else "Derived from an explicit source contract; runtime behavior is unverified."
            ),
            confidence="low" if fact.kind == "ui_observation" else "high",
            evidence_ids=(fact.evidence_id,),
            contract_fact_id=None if fact.kind == "ui_observation" else fact.fact_id,
        )
        for fact in analysis.facts
        if fact.automatic_proposal
    )
    return bind_source_proposals(
        analysis, proposals, provider="deterministic", model="source-contract"
    )
