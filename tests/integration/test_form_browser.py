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
