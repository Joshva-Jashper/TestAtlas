"""Real Chromium execution of exported native-select contracts and ordered journeys."""

import io
import json
import os
import subprocess
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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


def test_native_selection_counts_failures_and_same_origin_journey_are_real_browser_results(
    tmp_path,
):
    pytest.importorskip("playwright.sync_api")
    locator = {"by": "label", "name": "Country"}
    role = {"by": "role", "role": "combobox", "name": "Country"}
    flows = []
    for name in (
        "good",
        "placeholder",
        "missing",
        "disabled",
        "multiple",
        "ambiguous",
        "wrong-target",
        "wrong-assertion",
        "escaped",
    ):
        value = (
            ""
            if name == "placeholder"
            else "missing"
            if name == "missing"
            else "i&n"
            if name == "escaped"
            else "in"
        )
        flows.append(
            {
                "id": name,
                "title": "Native choice " + name,
                "path": "/" + name,
                "actions": [
                    {
                        "action": "select_option",
                        "locator": role if name == "good" else locator,
                        "value": value,
                    }
                ],
                "assertions": [
                    {
                        "assertion": "value",
                        "locator": locator,
                        "value": "us" if name == "wrong-assertion" else value,
                    }
                ],
            }
        )
    flows.append(
        {
            "id": "journey",
            "title": "Persist country selection",
            "path": "/journey",
            "steps": [
                {"action": "select_option", "locator": role, "value": "in"},
                {"assertion": "value", "locator": role, "value": "in"},
                {"action": "click", "locator": {"by": "role", "role": "button", "name": "Next"}},
                {"assertion": "url", "path": "/review"},
                {"assertion": "value", "locator": role, "value": "in"},
            ],
        }
    )
    original = build_run_plan(
        uuid4(),
        discover_repository_modules(
            GitHubRepositoryRef("example", "fixture"), "a" * 40, ("testatlas.ui.json",)
        ),
        RepositorySetupPlan(status="ready", commit_sha="a" * 40),
    )
    analysis = analyze_sources(
        original,
        ("testatlas.ui.json",),
        0,
        {"testatlas.ui.json": json.dumps({"version": 1, "flows": flows})},
    )
    batch = contract_proposals(analysis)
    assert len(batch.proposals) == 10
    plan = compile_plan(
        original,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=tuple(p.case_id for p in batch.proposals),
            reviewed=True,
        ),
    )

    def field(identity="country", attrs=""):
        return (
            f'<label for="{identity}">Country</label><select id="{identity}" {attrs}>'
            '<option value="">Choose</option><option value="in">India</option>'
            '<option value="us">USA</option><option value="i&amp;n">Escaped</option></select>'
        )

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            control = field(
                attrs="disabled"
                if self.path == "/disabled"
                else "multiple"
                if self.path == "/multiple"
                else ""
            )
            if self.path == "/wrong-target":
                control = '<label for="country">Country</label><input id="country">'
            if self.path == "/ambiguous":
                control += field("country2")
            script = """<script>const c=document.getElementById('country');
              if(c.tagName==='SELECT')c.value=sessionStorage.getItem('country')||'';
              c.addEventListener('change',()=>sessionStorage.setItem('country',c.value));
              </script><button onclick="location.href='/review'">Next</button>"""
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(("<html><body>" + control + script + "</body></html>").encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with zipfile.ZipFile(io.BytesIO(export_smoke_bundle(plan))) as bundle:
            bundle.extractall(tmp_path)  # Platform-owned export only.
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q"],
            cwd=tmp_path,
            env={**os.environ, "TESTATLAS_TARGET_URL": f"http://127.0.0.1:{server.server_port}"},
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert result.returncode == 1, result.stdout + result.stderr
        assert "6 failed, 4 passed" in result.stdout, result.stdout + result.stderr
        for case in plan.tests:
            observed = json.loads(
                (tmp_path / "evidence" / case.test_id / "observation.json").read_text()
            )
            assert observed["actual_http_status"] == 200 and observed["body_visible"]
            if case.path in {"/good", "/placeholder", "/escaped"}:
                assert (
                    observed["ui_actions_completed"] == 1 and observed["ui_assertions_passed"] == 1
                )
                assert observed["ui_failed_step"] is None and observed["error_code"] is None
            elif case.path == "/journey":
                assert (
                    observed["ui_actions_completed"] == 2 and observed["ui_assertions_passed"] == 3
                )
                assert observed["ui_steps_completed"] == 5 and observed["ui_failed_step"] is None
            elif case.path == "/wrong-assertion":
                assert (
                    observed["ui_actions_completed"] == 1 and observed["ui_assertions_passed"] == 0
                )
                assert observed["ui_failed_step"] == "assertion:1:value"
            else:
                assert (
                    observed["ui_actions_completed"] == 0 and observed["ui_assertions_passed"] == 0
                )
                assert observed["ui_failed_step"] == "action:1:select_option"
            assert (tmp_path / "evidence" / case.test_id / "page.png").exists()
            assert (tmp_path / "evidence" / case.test_id / "trace.zip").exists()
    finally:
        server.shutdown()
        thread.join(5)
        server.server_close()


def test_static_dropdown_discovery_exports_executable_assumption_tests(tmp_path):
    pytest.importorskip("playwright.sync_api")
    html = """<html><body>
      <label for="country">Country</label><select id="country"><option value="">Choose</option>
      <option value="in">India</option></select>
      <label>Region<select data-testid="region"><option value="">Choose</option>
      <option value="off" disabled>Disabled</option>
      <option value="i&amp;n">Region</option></select></label>
      <label>Name<input></label><label>Updates<input type="checkbox"></label>
      <select aria-label="Unsupported" multiple><option value="x">X</option></select>
      </body></html>"""
    original = build_run_plan(
        uuid4(),
        discover_repository_modules(
            GitHubRepositoryRef("example", "fixture"), "a" * 40, ("index.html",)
        ),
        RepositorySetupPlan(status="ready", commit_sha="a" * 40),
    )
    analysis = analyze_sources(original, ("index.html",), 0, {"index.html": html})
    batch = contract_proposals(analysis)
    assert len(batch.proposals) == 4
    plan = compile_plan(
        original,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=tuple(p.case_id for p in batch.proposals),
            reviewed=True,
        ),
    )
    assert all(case.expectation_basis == "assumption" for case in plan.tests)
    assert (
        sum(
            bool(case.ui_flow.actions) and case.ui_flow.actions[0].action == "select_option"
            for case in plan.tests
        )
        == 2
    )

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode())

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
            timeout=60,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "4 passed" in result.stdout
        for case in plan.tests:
            observed = json.loads(
                (tmp_path / "evidence" / case.test_id / "observation.json").read_text()
            )
            checkbox = bool(case.ui_flow.steps)
            assert observed["ui_actions_completed"] == (2 if checkbox else 1)
            assert observed["ui_assertions_passed"] == (3 if checkbox else 1)
            if checkbox:
                assert observed["ui_steps_completed"] == 5
            assert observed["ui_failed_step"] is None and observed["error_code"] is None
            assert (tmp_path / "evidence" / case.test_id / "page.png").exists()
            assert (tmp_path / "evidence" / case.test_id / "trace.zip").exists()
    finally:
        server.shutdown()
        thread.join(5)
        server.server_close()
