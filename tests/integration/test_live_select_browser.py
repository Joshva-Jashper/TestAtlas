"""Execute the platform-owned inspection and reviewed export against rendered choices."""

import io
import json
import os
import subprocess
import sys
import threading
import zipfile
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

import pytest

from testatlas.domain.dom_discovery import BrowserDiscoveryRequest, validate_dom_report
from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent, StoredArtifact
from testatlas.domain.execution import TestOutcome as Outcome
from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.domain.setup import RepositorySetupPlan
from testatlas.services.browser_discovery import discovery_plan, import_browser_evidence
from testatlas.services.html_discovery import discover_html_inputs
from testatlas.services.smoke_suite import build_run_plan, export_smoke_bundle
from testatlas.services.test_compilation import CompilationRequest, compile_plan, proposal_digest

pytestmark = pytest.mark.skipif(
    os.environ.get("TESTATLAS_DASHBOARD_BROWSER") != "1",
    reason="Opt-in real Chromium fixture required",
)


def test_rendered_dropdown_inspection_is_read_only_then_reviewed_tests_select(tmp_path):
    pytest.importorskip("playwright.sync_api")
    options = '<option value="">Choose</option><option value="in">India</option>'
    fields = (
        f'<select aria-label="Country">{options}</select>'
        '<label>Region<select data-testid="region"><option value="">Choose</option>'
        '<option value="off" disabled>Disabled</option>'
        '<option value="i&amp;n">Region</option></select></label>'
        '<label>Name<input></label><label>Updates<input type="checkbox" '
        'value="checkbox-payload-not-report"></label>'
        '<input aria-label="Prefilled" value="private-value-do-not-report">'
    )
    excluded = [
        '<input type="checkbox" aria-label="Prechecked" checked>',
        '<input type="checkbox" aria-label="Required" required>',
        '<input type="checkbox" aria-label="Role box" role="checkbox">',
        '<input type="checkbox" aria-label="ARIA box" aria-checked="false">',
        '<input type="checkbox" id="mixed" aria-label="Mixed">',
        '<input type="checkbox" aria-label="Disabled box" disabled>',
        '<input type="checkbox" aria-label="Hidden box" hidden>',
        '<input type="checkbox" aria-label="Inline box" onchange="void(0)">',
        '<input type="checkbox" aria-label="Ambiguous box">' * 2,
        f'<select aria-label="Multiple" multiple>{options}</select>',
        f'<select aria-label="Sized" size="1">{options}</select>',
        f'<select aria-label="Disabled" disabled>{options}</select>',
        f'<select aria-label="Hidden" hidden>{options}</select>',
        f'<select aria-label="Role" role="combobox">{options}</select>',
        '<select aria-label="Default"><option value="in">India</option></select>',
        '<select aria-label="Chosen"><option value="">Choose</option>'
        '<option value="in" selected>India</option></select>',
        '<select aria-label="Missing"><option>Choose</option>'
        '<option value="in">India</option></select>',
        '<select aria-label="Sensitive"><option value="">Choose</option>'
        '<option value="secret">Choice</option></select>',
        '<select aria-label="Duplicate"><option value="">Choose</option>'
        '<option value="in">India</option>'
        '<option value="in">Other</option></select>',
        f'<select aria-label="Group"><optgroup label="Group">{options}</optgroup></select>',
        f"<label>Wrapped<select>{options}</select></label>",
        f'<select aria-label="Ambiguous">{options}</select>' * 2,
        f'<select aria-label="Inline" onchange="void(0)">{options}</select>',
    ]
    html = (
        '<html><body><main id="root"></main><script>setTimeout(()=>{'
        + (
            'document.getElementById("root").innerHTML='
            + json.dumps(fields + "".join(excluded))
            + ";"
            'document.getElementById("mixed").indeterminate=true;document.querySelectorAll("select,input[type=checkbox]").forEach(s=>s.addEventListener("change",()=>fetch("/changed")));'
        )
        + "},50);</script></body></html>"
    )
    assert not discover_html_inputs("index.html", html)[0]
    changed = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/changed":
                changed.append(True)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode())

        def log_message(self, *args):
            pass

    source = build_run_plan(
        uuid4(),
        discover_repository_modules(
            GitHubRepositoryRef("example", "fixture"), "a" * 40, ("index.html",)
        ),
        RepositorySetupPlan(status="ready", commit_sha="a" * 40),
    )
    plan = discovery_plan(source, BrowserDiscoveryRequest())
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def run_export(run, folder):
        folder.mkdir()
        with zipfile.ZipFile(io.BytesIO(export_smoke_bundle(run))) as bundle:
            bundle.extractall(folder)
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q"],
            cwd=folder,
            env={**os.environ, "TESTATLAS_TARGET_URL": f"http://127.0.0.1:{server.server_port}"},
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return folder / "evidence"

    try:
        evidence = run_export(plan, tmp_path / "inspect")
        assert not changed  # Inspection never selects or submits.
        case = plan.tests[0]
        raw = (evidence / case.test_id / "dom.json").read_bytes()
        report = validate_dom_report(raw, plan, case, plan.run_id)
        assert report.profile == "live-dom-control-v4"
        assert {c.locator.name for c in report.controls} == {"Country", "region", "Name", "Updates"}
        assert len(report.controls) == 4 and report.total_controls == 30
        assert report.excluded_controls == 26
        assert b"checkbox-payload-not-report" not in raw
        assert b"private-value-do-not-report" not in raw
        assert {c.option_value for c in report.controls if c.input_type == "select"} == {
            "in",
            "i&n",
        }
        assert (
            json.loads((evidence / case.test_id / "observation.json").read_text())[
                "dom_controls_found"
            ]
            == 4
        )
        path = f"{case.test_id}/dom.json"
        metadata = StoredArtifact(
            artifact_id=sha256(path.encode()).hexdigest()[:32],
            relative_path=path,
            media_type="application/json",
            size_bytes=len(raw),
            sha256=sha256(raw).hexdigest(),
        )
        attempt = ExecutionAttempt(
            attempt_id=plan.run_id,
            run_id=plan.run_id,
            commit_sha=plan.inventory.commit_sha,
            status="succeeded",
            cleanup_confirmed=True,
            events=(ExecutionEvent(phase="collecting"),),
            outcomes=(
                Outcome(
                    test_id=case.test_id,
                    status="passed",
                    actual_http_status=200,
                    body_visible=True,
                    dom_controls_found=4,
                    duration_ms=1,
                ),
            ),
            artifacts=(metadata,),
        )
        analysis, batch = import_browser_evidence(plan, attempt, lambda aid, key: raw)
        compiled = compile_plan(
            plan,
            analysis,
            batch,
            CompilationRequest(
                analysis_id=analysis.analysis_id,
                proposal_digest=proposal_digest(batch),
                case_ids=tuple(p.case_id for p in batch.proposals),
                reviewed=True,
            ),
        )
        assert len(compiled.tests) == 4
        assert all(case.expectation_basis == "assumption" for case in compiled.tests)
        tested = run_export(compiled, tmp_path / "tested")
        assert len(changed) == 4
        for case in compiled.tests:
            observed = json.loads((tested / case.test_id / "observation.json").read_text())
            checkbox = bool(case.ui_flow.steps)
            assert observed["ui_actions_completed"] == (2 if checkbox else 1)
            assert observed["ui_assertions_passed"] == (3 if checkbox else 1)
            if checkbox:
                assert observed["ui_steps_completed"] == 5
            assert observed["ui_failed_step"] is None
            assert (tested / case.test_id / "page.png").exists()
            assert (tested / case.test_id / "trace.zip").exists()
    finally:
        server.shutdown()
        thread.join(5)
        server.server_close()
