"""Real Chromium state assertions in exported reviewed UI flows."""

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


def test_checked_unchecked_and_intermediate_states_have_real_completion_evidence(tmp_path):
    pytest.importorskip("playwright.sync_api")
    locator = {"by": "role", "role": "checkbox", "name": "Agree"}
    flows = []
    for name in (
        "check",
        "uncheck",
        "wrong-false",
        "wrong-true",
        "disabled",
        "ambiguous",
        "wrong-target",
    ):
        uncheck = name in {"uncheck", "wrong-true"}
        flows.append(
            {
                "id": name,
                "title": "Verify checkbox " + name,
                "path": "/" + name,
                "actions": [
                    {
                        "action": "uncheck" if uncheck else "check",
                        "locator": {"by": "label", "name": "Agree"}
                        if name == "wrong-target"
                        else locator,
                    }
                ],
                "assertions": [
                    {
                        "assertion": "checked",
                        "locator": locator,
                        "checked": uncheck if name.startswith("wrong-") else not uncheck,
                    }
                ],
            }
        )
    flows.append(
        {
            "id": "journey",
            "title": "Verify both states in order",
            "path": "/journey",
            "steps": [
                {"action": "check", "locator": locator},
                {"assertion": "checked", "locator": locator, "checked": True},
                {"action": "uncheck", "locator": locator},
                {"assertion": "checked", "locator": locator, "checked": False},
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
    assert len(batch.proposals) == 8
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

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            attrs = "checked" if self.path in {"/uncheck", "/wrong-true"} else ""
            if self.path == "/disabled":
                attrs = "disabled"
            field = f'<label>Agree<input type="checkbox" {attrs}></label>'
            if self.path == "/wrong-target":
                field = "<label>Agree<input></label>"
            if self.path == "/ambiguous":
                field += field
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(("<html><body>" + field + "</body></html>").encode())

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
            timeout=120,
        )
        assert result.returncode == 1, result.stdout + result.stderr
        assert "5 failed, 3 passed" in result.stdout, result.stdout + result.stderr
        for case in plan.tests:
            observed = json.loads(
                (tmp_path / "evidence" / case.test_id / "observation.json").read_text()
            )
            assert observed["actual_http_status"] == 200 and observed["body_visible"]
            if case.path in {"/check", "/uncheck"}:
                assert observed["ui_actions_completed"] == observed["ui_assertions_passed"] == 1
                assert observed["ui_failed_step"] is None
            elif case.path == "/journey":
                assert observed["ui_actions_completed"] == observed["ui_assertions_passed"] == 2
                assert observed["ui_steps_completed"] == 4 and observed["ui_failed_step"] is None
            elif case.path.startswith("/wrong-") and case.path != "/wrong-target":
                assert (
                    observed["ui_actions_completed"] == 1 and observed["ui_assertions_passed"] == 0
                )
                assert observed["ui_failed_step"] == "assertion:1:checked"
            else:
                assert observed["ui_actions_completed"] == observed["ui_assertions_passed"] == 0
                assert observed["ui_failed_step"] == "action:1:check"
            assert (tmp_path / "evidence" / case.test_id / "page.png").exists()
            assert (tmp_path / "evidence" / case.test_id / "trace.zip").exists()
    finally:
        server.shutdown()
        thread.join(5)
        server.server_close()
