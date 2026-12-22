import io
import json
import tarfile
import zipfile
from uuid import uuid4

import pytest
from pydantic import ValidationError
from test_execution import pack
from test_preflight_service import make_plan

from testatlas.domain.dom_discovery import BrowserDiscoveryRequest, DomPageReport
from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.sandbox.evidence import EvidenceRejected, revalidate_bundle, validate_evidence
from testatlas.services.browser_discovery import discovery_plan, import_browser_evidence
from testatlas.services.hosted_suite import hosted_suite_tar
from testatlas.services.smoke_suite import export_smoke_bundle
from testatlas.services.test_compilation import CompilationRequest, compile_plan, proposal_digest


def browser_plan(paths=("/",)):
    return discovery_plan(make_plan(), BrowserDiscoveryRequest(paths=paths))


def dom_artifacts(plan, attempt_id, *, controls=None, override=None):
    case = plan.tests[0]
    controls = (
        [{"input_type": "text", "locator": {"by": "label", "name": "Name"}}]
        if controls is None
        else controls
    )
    report = {
        "profile": "live-dom-input-v1",
        "run_id": str(plan.run_id),
        "attempt_id": str(attempt_id),
        "commit_sha": plan.inventory.commit_sha,
        "test_id": case.test_id,
        "path": case.path,
        "total_controls": len(controls),
        "scanned_controls": len(controls),
        "excluded_controls": 0,
        "omitted_controls": 0,
        "controls": controls,
        **(override or {}),
    }
    return {
        "results.json": json.dumps(
            {
                "run_id": str(plan.run_id),
                "attempt_id": str(attempt_id),
                "commit_sha": plan.inventory.commit_sha,
                "tests": [{"test_id": case.test_id, "status": "passed"}],
            }
        ).encode(),
        f"{case.test_id}/observation.json": json.dumps(
            {
                "actual_http_status": 200,
                "body_visible": True,
                "dom_controls_found": len(controls),
                "duration_ms": 1,
            }
        ).encode(),
        f"{case.test_id}/dom.json": json.dumps(report).encode(),
        f"{case.test_id}/page.png": b"\x89PNG\r\n\x1a\nfixture",
        f"{case.test_id}/trace.zip": b"PK\x03\x04fixture",
    }


def browser_bundle(plan=None, *, controls=None):
    plan = plan or browser_plan()
    attempt_id = uuid4()
    bundle = validate_evidence(
        pack(dom_artifacts(plan, attempt_id, controls=controls)), plan, 0, 1024**2, attempt_id
    )
    attempt = ExecutionAttempt(
        attempt_id=attempt_id,
        run_id=plan.run_id,
        commit_sha=plan.inventory.commit_sha,
        status="succeeded",
        cleanup_confirmed=True,
        events=(ExecutionEvent(phase="collecting"),),
        outcomes=bundle.outcomes,
        artifacts=tuple(item for item, _ in bundle.artifacts),
    )
    content = {item.artifact_id: raw for item, raw in bundle.artifacts}
    return plan, attempt, bundle, lambda aid, key: content.get(key)


def test_inspection_plan_is_separate_from_functional_tests_and_stages_owned_reader():
    plan = browser_plan(("/", "/profile"))
    assert plan.suite_kind == "discovery" and plan.discovery_origin is not None
    assert all(case.discover_dom and case.ui_flow is None for case in plan.tests)
    with tarfile.open(fileobj=io.BytesIO(hosted_suite_tar(plan))) as archive:
        assert "dom_probe.py" in archive.getnames()
        compile(archive.extractfile("dom_probe.py").read(), "dom_probe.py", "exec")
    with zipfile.ZipFile(io.BytesIO(export_smoke_bundle(plan))) as archive:
        assert "dom_probe.py" in archive.namelist()
    for changes in (
        {"discovery_origin": None},
        {"suite_kind": "smoke"},
        {"tests": (plan.tests[0].model_copy(update={"kind": "api"}),)},
    ):
        with pytest.raises(ValidationError):
            SavedRunPlan.model_validate({**plan.model_dump(), **changes})


@pytest.mark.parametrize(
    "paths",
    [
        ("https://external.test",),
        ("//external.test",),
        ("/../admin",),
        ("/x?a=secret",),
        ("/" + "a" * 401,),
        ("/", "/"),
        ("/a", "/b", "/c", "/d"),
    ],
)
def test_discovery_paths_are_bounded_and_concrete(paths):
    with pytest.raises(ValidationError):
        BrowserDiscoveryRequest(paths=paths)


def test_verified_live_evidence_becomes_reviewed_assumptions_with_private_references():
    plan, attempt, bundle, read = browser_bundle()
    assert bundle.outcomes[0].dom_controls_found == 1
    assert revalidate_bundle(bundle, plan, 1024**2, attempt.attempt_id) == bundle
    analysis, batch = import_browser_evidence(plan, attempt, read)
    assert analysis.selected_files == () and analysis.facts[0].kind == "ui_observation"
    evidence = analysis.evidence[0]
    assert evidence.source_url.startswith(f"/api/v1/runs/{plan.run_id}/executions/")
    assert evidence.content_sha256 == next(
        m.sha256 for m, _ in bundle.artifacts if m.relative_path.endswith("dom.json")
    )
    assert batch.proposals[0].expectation_basis == "assumption"
    compiled = compile_plan(
        plan,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=(batch.proposals[0].case_id,),
            reviewed=True,
        ),
    )
    assert (
        compiled.suite_kind == "interaction"
        and compiled.tests[0].ui_flow.actions[0].value == "TestAtlas sample"
    )
    assert str(compiled.inventory.modules[-1].source_url).endswith(plan.inventory.commit_sha)
    assert compiled.tests[0].provenance.source_url == evidence.source_url


def test_empty_discovery_is_a_snapshot_not_coverage():
    plan, attempt, _, read = browser_bundle(controls=[])
    analysis, batch = import_browser_evidence(plan, attempt, read)
    assert not analysis.facts and not batch.proposals
    assert "0 controls captured" in analysis.warnings[0]


@pytest.mark.parametrize(
    "override",
    [
        {"attempt_id": str(uuid4())},
        {"commit_sha": "0" * 40},
        {"path": "/other"},
        {"total_controls": 2},
        {"scanned_controls": "1"},
        {"values": ["never allowed"]},
        {"controls": [{"input_type": "password", "locator": {"by": "label", "name": "Password"}}]},
        {
            "controls": [
                {"input_type": "text", "locator": {"by": "role", "role": "button", "name": "Save"}}
            ]
        },
        {
            "controls": [
                {"input_type": "text", "locator": {"by": "label", "name": "sk-" + "secret" * 5}}
            ]
        },
    ],
)
def test_untrusted_reports_reject_wrong_identity_shape_counts_and_credentials(override):
    plan = browser_plan()
    attempt_id = uuid4()
    with pytest.raises(EvidenceRejected):
        validate_evidence(
            pack(dom_artifacts(plan, attempt_id, override=override)), plan, 0, 1024**2, attempt_id
        )


def test_report_count_evidence_and_presence_are_required_for_success():
    plan = browser_plan()
    attempt_id = uuid4()
    entries = dom_artifacts(plan, attempt_id)
    case = plan.tests[0]
    observation = json.loads(entries[f"{case.test_id}/observation.json"])
    observation["dom_controls_found"] = 0
    bad = {**entries, f"{case.test_id}/observation.json": json.dumps(observation).encode()}
    with pytest.raises(EvidenceRejected, match="dom_observation"):
        validate_evidence(pack(bad), plan, 0, 1024**2, attempt_id)
    for suffix in ("dom.json", "trace.zip", "page.png"):
        without = {p: v for p, v in entries.items() if not p.endswith(suffix)}
        with pytest.raises(EvidenceRejected):
            validate_evidence(pack(without), plan, 0, 1024**2, attempt_id)
    # A functional test cannot smuggle a browser report into its artifacts.
    from test_execution import evidence_tar

    with pytest.raises(EvidenceRejected):
        validate_evidence(
            evidence_tar(make_plan(), extra={f"{make_plan().tests[0].test_id}/dom.json": b"{}"}),
            make_plan(),
            0,
            1024**2,
        )


def test_import_requires_completed_cleanup_and_unchanged_evidence():
    plan, attempt, bundle, read = browser_bundle()
    for changed in (
        attempt.model_copy(update={"cleanup_confirmed": False}),
        attempt.model_copy(update={"run_id": uuid4()}),
        attempt.model_copy(update={"artifacts": ()}),
    ):
        with pytest.raises(ValueError):
            import_browser_evidence(plan, changed, read)
    with pytest.raises(ValueError):
        import_browser_evidence(plan, attempt, lambda *args: b"changed")
    report = json.loads(
        next(raw for m, raw in bundle.artifacts if m.relative_path.endswith("dom.json"))
    )
    report["controls"].append(report["controls"][0])
    report.update(total_controls=2, scanned_controls=2)
    with pytest.raises(ValidationError):
        DomPageReport.model_validate_json(json.dumps(report))


@pytest.mark.parametrize("groups_error", [False, True])
def test_owned_probe_reads_metadata_without_filling_and_checks_identity(tmp_path, groups_error):
    import ast
    from urllib.parse import urlsplit

    from testatlas.services.dom_probe import DOM_PROBE_SOURCE

    class ProbeError(Exception):
        pass

    class Element:
        def __init__(self, description=None, visible=True, error=False):
            self.description, self.visible, self.error = description, visible, error

        def is_visible(self):
            return self.visible

        def is_enabled(self):
            return True

        def is_editable(self):
            return True

        def evaluate(self, expression, arg=None, **kwargs):
            if self.error:
                raise ProbeError()
            return self.description if arg is None else arg is self

        def dispose(self):
            self.disposed = True

    class Locator:
        def __init__(self, elements):
            self.elements = elements

        def count(self):
            return len(self.elements)

        def nth(self, index):
            return self.elements[index]

        def element_handle(self, **kwargs):
            return self.elements[0]

    candidate = Element({"input_type": "text", "name": "Name", "test_id": None})
    fallback = Element({"input_type": "email", "name": "Duplicate", "test_id": "unique"})
    elements = [candidate, Element(visible=False), Element(), fallback, Element(error=True)]

    class Page:
        url = "http://localhost/"

        def set_default_timeout(self, timeout):
            assert timeout == 1000

        def wait_for_timeout(self, timeout):
            assert timeout == 1500

        def locator(self, selector):
            assert selector == "input,textarea,select"
            return Locator(elements)

        def get_by_label(self, name, exact):
            return Locator([candidate] if name == "Name" else [candidate, fallback])

        def get_by_test_id(self, name):
            return Locator([fallback])

        def evaluate(self, expression, payload):
            assert payload["nodes"] == [candidate, fallback]
            if groups_error:
                raise ProbeError()
            return []

    # Only owned constants/functions are evaluated; no page scripts execute on this host.
    tree = ast.parse(DOM_PROBE_SOURCE)
    nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef | ast.Assign)]
    namespace = {"json": json, "urlsplit": urlsplit, "Error": ProbeError}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "owned-dom-reader", "exec"), namespace)
    plan = browser_plan()
    manifest = plan.model_dump(mode="json")
    case = plan.tests[0].model_dump(mode="json")
    found = namespace["inspect_page"](Page(), case, manifest, tmp_path)
    assert found == 2
    assert candidate.disposed and fallback.disposed
    report = json.loads((tmp_path / "dom.json").read_text())
    assert report["excluded_controls"] == 3 and "value" not in report["controls"][0]
    assert report["controls"][1]["locator"] == {"by": "test_id", "name": "unique"}
    page = Page()
    page.url = "http://localhost/redirect?private=value"
    with pytest.raises(AssertionError, match="Redirected"):
        namespace["inspect_page"](page, case, manifest, tmp_path)
