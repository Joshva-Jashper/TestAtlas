"""Exercise exported API workflows with real Playwright against a disposable HTTP server."""

import copy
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


def test_exported_workflows_chain_requests_and_cleanup_after_failures(tmp_path):
    pytest.importorskip("playwright.sync_api")
    calls, resources = [], {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def handle_request(self):
            calls.append((self.command, self.path))
            parts = self.path.strip("/").split("/")
            variant = parts[1]
            key = (variant, "item-1")
            status, response = 200, None
            if self.command == "POST":
                resources[key] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                response = {"id": "item-1", **resources[key]}
                status = 201
                if variant == "badid":
                    response["id"] = "../escape"
                elif variant == "missingid":
                    response.pop("id")
                elif variant == "createfail":
                    status = 500
            elif self.command == "DELETE":
                if variant == "cleanup":
                    status = 500
                else:
                    status = 204 if resources.pop(key, None) is not None else 404
            elif self.command in {"PUT", "PATCH"}:
                resources[key].update(
                    json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                )
                response = resources[key]
            elif variant == "redirect":
                status = 302
            elif key not in resources:
                status = 404
            else:
                response = {**resources[key]}
                if variant == "wrong":
                    response["name"] = "sensitive-response-value-never-log"
                elif variant == "bool":
                    response["active"] = 1
            raw = json.dumps(response).encode() if response is not None else b""
            if self.command == "POST" and variant == "duplicate":
                raw = b'{"id":"first","id":"second"}'
            elif self.command == "POST" and variant == "large":
                raw = b'{"id":"item-1","padding":"' + b"x" * 65536 + b'"}'
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            if status == 302:
                self.send_header("Location", "/never-follow-this")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        do_POST = do_GET = do_PUT = do_PATCH = do_DELETE = handle_request

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        example = json.loads(
            (Path(__file__).parents[2] / "examples/testatlas.api.json").read_text()
        )["workflows"][0]
        flows = []
        for variant in (
            "good",
            "wrong",
            "bool",
            "cleanup",
            "badid",
            "missingid",
            "duplicate",
            "large",
            "redirect",
            "createfail",
        ):
            flow = copy.deepcopy(example)
            flow["id"] = variant
            for step in flow["steps"]:
                step["path"] = step["path"].replace("/api/items", "/api/" + variant)
            flow["cleanup"]["path"] = "/api/" + variant + "/{id}"
            if variant == "cleanup":
                flow["steps"] = flow["steps"][:2]
            elif variant == "bool":
                flow["steps"][1]["json_equals"] = {"active": True}
            flows.append(flow)
        sha = "a" * 40
        original = build_run_plan(
            uuid4(),
            discover_repository_modules(GitHubRepositoryRef("example", "app"), sha, ()),
            RepositorySetupPlan(commit_sha=sha, status="ready"),
        )
        analysis = analyze_sources(
            original,
            ("testatlas.api.json",),
            0,
            {"testatlas.api.json": json.dumps({"version": 1, "workflows": flows})},
        )
        batch = contract_proposals(analysis)
        assert len(batch.proposals) == len(flows)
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
        with zipfile.ZipFile(io.BytesIO(export_smoke_bundle(plan))) as archive:
            archive.extractall(tmp_path)  # Trusted platform-generated archive only.
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q"],
            cwd=tmp_path,
            env={**os.environ, "TESTATLAS_TARGET_URL": f"http://127.0.0.1:{server.server_port}"},
            capture_output=True,
            text=True,
            timeout=90,
        )
        assert result.returncode == 1, result.stdout + result.stderr
        assert "9 failed, 1 passed" in result.stdout
        assert "sensitive-response-value-never-log" not in result.stdout + result.stderr
        observed = {}
        for case in plan.tests:
            data = json.loads(
                (tmp_path / "evidence" / case.test_id / "observation.json").read_text()
            )
            observed[case.api_workflow.id] = data
        assert observed["good"]["api_steps_completed"] == 6
        assert observed["good"]["api_cleanup_status"] == "passed"
        assert observed["good"]["api_cleanup_http_status"] == 404
        assert observed["wrong"]["api_failed_step"] == "step:2:GET:json"
        assert observed["wrong"]["api_cleanup_status"] == "passed"
        assert observed["bool"]["api_failed_step"] == "step:2:GET:json"
        assert observed["bool"]["api_cleanup_status"] == "passed"
        assert observed["cleanup"]["api_steps_completed"] == 2
        assert observed["cleanup"]["api_failed_step"] is None
        assert observed["cleanup"]["api_cleanup_status"] == "failed"
        assert observed["badid"]["api_failed_step"] == "step:1:POST:capture"
        assert observed["missingid"]["api_cleanup_status"] == "unavailable"
        for variant in ("duplicate", "large"):
            assert observed[variant]["api_failed_step"] == "step:1:POST:json"
            assert observed[variant]["api_cleanup_status"] == "unavailable"
        assert observed["redirect"]["api_last_http_status"] == 302
        assert observed["redirect"]["api_failed_step"] == "step:2:GET:status"
        assert observed["redirect"]["api_cleanup_status"] == "passed"
        assert observed["createfail"]["api_failed_step"] == "step:1:POST:status"
        assert ("wrong", "item-1") not in resources and ("good", "item-1") not in resources
        assert ("cleanup", "item-1") in resources
        assert not any("never-follow" in path or "escape" in path for _, path in calls)
        assert not any(method == "DELETE" and "/badid/" in path for method, path in calls)
    finally:
        server.shutdown()
        thread.join(5)
        server.server_close()
