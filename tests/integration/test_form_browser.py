"""Execute grouped static form drafts and a cross-field retention failure."""

import io
import json
import os
import subprocess
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

import pytest

from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.domain.setup import RepositorySetupPlan
from testatlas.services.smoke_suite import build_run_plan, export_smoke_bundle
from testatlas.services.source_analysis import analyze_sources, contract_proposals
from testatlas.services.test_compilation import CompilationRequest, compile_plan, proposal_digest

pytestmark = pytest.mark.skipif(
    os.environ.get("TESTATLAS_DASHBOARD_BROWSER") != "1",
    reason="Opt-in real Chromium fixture required",
)


def test_form_journeys_recheck_all_fields_without_submitting_and_keep_failure_evidence(tmp_path):
    pytest.importorskip("playwright.sync_api")
    html = (Path(__file__).parents[1] / "fixtures/form-page.html").read_text()
    paths = ("public/good.html", "public/reset.html")
    original = build_run_plan(
        uuid4(),
        discover_repository_modules(GitHubRepositoryRef("example", "fixture"), "a" * 40, paths),
        RepositorySetupPlan(status="ready", commit_sha="a" * 40),
    )
    analysis = analyze_sources(original, paths, 0, dict.fromkeys(paths, html))
    batch = contract_proposals(analysis)
    selected = tuple(p.case_id for p in batch.proposals if "auto-form-" in p.module_id)
    assert len(selected) == 2 and len(batch.proposals) == 8
    plan = compile_plan(
        original,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=selected,
            reviewed=True,
        ),
    )
    submitted = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/submitted":
                submitted.append(True)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode())

        def do_POST(self):
            submitted.append(True)
            self.do_GET()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with zipfile.ZipFile(io.BytesIO(export_smoke_bundle(plan))) as bundle:
            bundle.extractall(tmp_path)
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q"],
            cwd=tmp_path,
            env={**os.environ, "TESTATLAS_TARGET_URL": f"http://127.0.0.1:{server.server_port}"},
            capture_output=True,
            text=True,
            timeout=90,
        )
        assert result.returncode == 1, result.stdout + result.stderr
        assert "1 failed, 1 passed" in result.stdout, result.stdout + result.stderr
        assert not submitted
        for case in plan.tests:
            assert case.expectation_basis == "assumption"
            assert case.ui_flow.action_count == 4 and case.ui_flow.assertion_count == 8
            observed = json.loads(
                (tmp_path / "evidence" / case.test_id / "observation.json").read_text()
            )
            assert observed["actual_http_status"] == 200 and observed["body_visible"]
            assert observed["ui_actions_completed"] == 4
            if case.path == "/good.html":
                assert (
                    observed["ui_assertions_passed"] == 8 and observed["ui_steps_completed"] == 12
                )
                assert observed["ui_failed_step"] is None
            else:
                assert observed["ui_assertions_passed"] == 5 and observed["ui_steps_completed"] == 9
                assert observed["ui_failed_step"] == "step:10:value"
            assert (tmp_path / "evidence" / case.test_id / "page.png").exists()
            assert (tmp_path / "evidence" / case.test_id / "trace.zip").exists()
    finally:
        server.shutdown()
        thread.join(5)
        server.server_close()


def test_rendered_form_membership_imports_then_executes_reviewed_retention_journeys(tmp_path):
    from hashlib import sha256

    from form_fixture import rendered_form_html

    from testatlas.domain.dom_discovery import BrowserDiscoveryRequest, validate_dom_report
    from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent, StoredArtifact
    from testatlas.domain.execution import TestOutcome as Outcome
    from testatlas.services.browser_discovery import discovery_plan, import_browser_evidence
    from testatlas.services.html_discovery import discover_html_inputs

    pytest.importorskip("playwright.sync_api")
    html = rendered_form_html()
    assert not discover_html_inputs("index.html", html)[0]
    source = build_run_plan(
        uuid4(),
        discover_repository_modules(
            GitHubRepositoryRef("example", "fixture"), "a" * 40, ("index.html",)
        ),
        RepositorySetupPlan(status="ready", commit_sha="a" * 40),
    )
    plan = discovery_plan(source, BrowserDiscoveryRequest(paths=("/good.html", "/reset.html")))
    submitted = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/submitted":
                submitted.append(True)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def run(run_plan, folder, expected_code):
        folder.mkdir()
        with zipfile.ZipFile(io.BytesIO(export_smoke_bundle(run_plan))) as bundle:
            bundle.extractall(folder)
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q"],
            cwd=folder,
            env={**os.environ, "TESTATLAS_TARGET_URL": f"http://127.0.0.1:{server.server_port}"},
            capture_output=True,
            text=True,
            timeout=90,
        )
        assert result.returncode == expected_code, result.stdout + result.stderr
        return folder / "evidence"

    try:
        evidence = run(plan, tmp_path / "inspect", 0)
        assert not submitted
        artifacts, data, outcomes = [], {}, []
        for case in plan.tests:
            raw = (evidence / case.test_id / "dom.json").read_bytes()
            report = validate_dom_report(raw, plan, case, plan.run_id)
            assert report.profile == "live-dom-control-v4" and len(report.controls) == 4
            assert [form.control_indices for form in report.forms] == [(0, 1, 2)]
            assert b"private-form-value" not in raw and b"not-copied" not in raw
            path = f"{case.test_id}/dom.json"
            metadata = StoredArtifact(
                artifact_id=sha256(path.encode()).hexdigest()[:32],
                relative_path=path,
                media_type="application/json",
                size_bytes=len(raw),
                sha256=sha256(raw).hexdigest(),
            )
            artifacts.append(metadata)
            data[metadata.artifact_id] = raw
            outcomes.append(
                Outcome(
                    test_id=case.test_id,
                    status="passed",
                    actual_http_status=200,
                    body_visible=True,
                    dom_controls_found=4,
                    duration_ms=1,
                )
            )
        attempt = ExecutionAttempt(
            attempt_id=plan.run_id,
            run_id=plan.run_id,
            commit_sha=plan.inventory.commit_sha,
            status="succeeded",
            cleanup_confirmed=True,
            events=(ExecutionEvent(phase="collecting"),),
            outcomes=tuple(outcomes),
            artifacts=tuple(artifacts),
        )
        analysis, batch = import_browser_evidence(plan, attempt, lambda aid, key: data[key])
        modules = {
            fact.module_id for fact in analysis.facts if fact.ui_flow.id.startswith("live-form-")
        }
        selected = tuple(p.case_id for p in batch.proposals if p.module_id in modules)
        assert len(selected) == 2 and len(batch.proposals) == 10
        compiled = compile_plan(
            plan,
            analysis,
            batch,
            CompilationRequest(
                analysis_id=analysis.analysis_id,
                proposal_digest=proposal_digest(batch),
                case_ids=selected,
                reviewed=True,
            ),
        )
        tested = run(compiled, tmp_path / "tested", 1)
        assert not submitted
        for case in compiled.tests:
            assert case.expectation_basis == "assumption"
            observed = json.loads((tested / case.test_id / "observation.json").read_text())
            assert observed["ui_actions_completed"] == 4
            assert observed["ui_assertions_passed"] == (8 if case.path == "/good.html" else 5)
            assert observed["ui_steps_completed"] == (12 if case.path == "/good.html" else 9)
            assert observed["ui_failed_step"] == (
                None if case.path == "/good.html" else "step:10:value"
            )
            assert (tested / case.test_id / "page.png").exists()
            assert (tested / case.test_id / "trace.zip").exists()
    finally:
        server.shutdown()
        thread.join(5)
        server.server_close()
