"""Inspection plans and evidence-backed drafts. No browser or model runs on the API host."""

import json
from hashlib import sha256
from uuid import uuid4

from testatlas.domain.dom_discovery import BrowserDiscoveryRequest, validate_dom_report
from testatlas.domain.modules import DiscoveredModule
from testatlas.domain.run_plan import SavedRunPlan, SmokeTest
from testatlas.domain.source_analysis import (
    AnalysisModule,
    SourceAnalysis,
    SourceEvidence,
    SourceFact,
)
from testatlas.domain.ui_flow import UiFlow
from testatlas.services.html_discovery import _VALUES, checkbox_flow, observed_expectation
from testatlas.services.source_analysis import contract_proposals


def discovery_plan(parent, selection: BrowserDiscoveryRequest):
    modules = {module.module_id: module for module in parent.inventory.modules}
    probes = []
    for path in selection.paths:
        identity = sha256((parent.inventory.commit_sha + path).encode()).hexdigest()[:24]
        module_id = "browser-inspection:" + identity
        modules[module_id] = DiscoveredModule(
            module_id=module_id,
            name=f"Inspect {path}",
            kind="page",
            source_path="browser:" + path,
            source_url=f"https://github.com/{parent.inventory.repository}/commit/{parent.inventory.commit_sha}",
            route_path=path,
            confidence="low",
            evidence="User-selected browser inspection path.",
        )
        probes.append(
            SmokeTest(
                test_id=identity,
                module_id=module_id,
                module_name="browser:" + path,
                kind="ui",
                path=path,
                title=f"Inspect live browser controls at {path}",
                discover_dom=True,
                expectation=(
                    "Observe a reachable page and bounded editable controls; not a functional test."
                ),
                status="not_run" if parent.setup.status == "ready" else "blocked",
            )
        )
    return SavedRunPlan(
        repository_access=parent.repository_access,
        run_id=uuid4(),
        inventory=parent.inventory.model_copy(update={"modules": tuple(modules.values())}),
        setup=parent.setup,
        tests=tuple(probes),
        suite_kind="discovery",
        discovery_origin=parent.run_id,
        limitations=(
            "Discovery visits pages; it does not execute input actions "
            "or verify business behavior.",
            "A bounded browser snapshot may miss delayed, framed or dynamically changing controls.",
            "Visible empty fields, native choices and unchecked optional checkboxes "
            "require unique labels/test IDs.",
            "A successful inspection is not a functional test pass.",
        ),
    )


def import_browser_evidence(plan, attempt, read_artifact):
    if (
        plan.suite_kind != "discovery"
        or attempt.run_id != plan.run_id
        or (
            attempt.status != "succeeded"
            or not attempt.cleanup_confirmed
            or attempt.commit_sha != plan.inventory.commit_sha
        )
    ):
        raise ValueError("Only completed, cleaned-up browser inspection evidence can be imported.")
    evidence, facts, modules, notes = [], [], [], []
    for case in plan.tests:
        metadata = next(
            (
                item
                for item in attempt.artifacts
                if item.relative_path == f"{case.test_id}/dom.json"
            ),
            None,
        )
        if metadata is None:
            raise ValueError("Browser report missing.")
        raw = read_artifact(attempt.attempt_id, metadata.artifact_id)
        if (
            raw is None
            or len(raw) != metadata.size_bytes
            or sha256(raw).hexdigest() != metadata.sha256
        ):
            raise ValueError("Browser report integrity check failed.")
        report = validate_dom_report(raw, plan, case, attempt.attempt_id)
        source_url = (
            f"/api/v1/runs/{plan.run_id}/executions/{attempt.attempt_id}/artifacts/"
            f"{metadata.artifact_id}"
        )
        notes.append(
            f"{case.path}: {len(report.controls)} controls captured; "
            f"{report.excluded_controls} excluded; {report.omitted_controls} omitted."
        )
        for index, control in enumerate(report.controls):
            key = sha256((metadata.sha256 + str(index)).encode()).hexdigest()[:24]
            checking = control.input_type == "checkbox"
            selecting = control.input_type == "select"
            value = (
                None
                if checking
                else control.option_value
                if selecting
                else _VALUES["text" if control.input_type == "textarea" else control.input_type]
            )
            verb = "Choose" if selecting else "Edit"
            flow = (
                checkbox_flow(
                    "live-" + key,
                    f"Toggle {control.locator.name[:85]} (browser-observed)",
                    report.path,
                    control.locator.model_dump(),
                )
                if checking
                else UiFlow.model_validate(
                    {
                        "id": "live-" + key,
                        "title": f"{verb} {control.locator.name[:85]} (browser-observed)",
                        "path": report.path,
                        "actions": [
                            {
                                "action": "select_option" if selecting else "fill",
                                "locator": control.locator.model_dump(),
                                "value": value,
                            }
                        ],
                        "assertions": [
                            {
                                "assertion": "value",
                                "locator": control.locator.model_dump(),
                                "value": value,
                            }
                        ],
                    }
                )
            )
            module_id = "live-dom:" + key
            source_path = "browser:" + case.path
            fragment = json.dumps(
                {
                    "profile": "live-dom-checkbox-v1"
                    if checking
                    else "live-dom-select-v1"
                    if selecting
                    else "live-dom-input-v1",
                    "flow": flow.model_dump(mode="json"),
                }
            )
            modules.append(
                AnalysisModule(module_id=module_id, source_path=source_path, kind="ui_observation")
            )
            evidence.append(
                SourceEvidence(
                    evidence_id=key,
                    source_path=source_path,
                    source_url=source_url,
                    content_sha256=metadata.sha256,
                    kind="implementation",
                    locator=f"control:{index}",
                    excerpt=fragment,
                )
            )
            facts.append(
                SourceFact(
                    fact_id=key,
                    module_id=module_id,
                    kind="ui_observation",
                    method="GET",
                    route=case.path,
                    evidence_id=key,
                    expected_behavior=observed_expectation(flow),
                    automatic_proposal=True,
                    ui_flow=flow,
                )
            )
    notes.extend(
        (
            f"Observed in isolated execution {attempt.attempt_id} at commit {attempt.commit_sha}.",
            "Live control availability was observed; "
            "input behavior remains an assumption requiring review.",
            "No submit actions, authentication, framed controls "
            "or business workflows were inferred.",
        )
    )
    analysis = SourceAnalysis(
        analysis_id=uuid4(),
        run_id=plan.run_id,
        repository=plan.inventory.repository,
        commit_sha=plan.inventory.commit_sha,
        selected_files=(),
        omitted_file_count=0,
        modules=tuple(modules),
        evidence=tuple(evidence),
        facts=tuple(facts),
        warnings=tuple(notes),
    )
    return analysis, contract_proposals(analysis)
