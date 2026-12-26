"""Run exported platform-owned tests through real Playwright APIRequestContext on localhost."""

import io
import json
import os
import subprocess
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest

from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.domain.setup import RepositorySetupPlan
from testatlas.services.smoke_suite import build_run_plan, export_smoke_bundle
from testatlas.services.source_analysis import analyze_sources, contract_proposals
from testatlas.services.test_compilation import CompilationRequest, compile_plan, proposal_digest


def test_exported_contract_suite_uses_playwright_and_reports_shape_status_and_parse_failures(
    tmp_path,
):
    pytest.importorskip("playwright.sync_api")
    schema = {
        "type": "object",
        "required": ["id"],
        "properties": {"id": {"type": "integer"}, "optional": {"type": "string"}},
    }
    list_shape = {"type": "array", "items": schema, "minItems": 1, "maxItems": 2}
    nested_shape = {"type": "object", "required": ["items"], "properties": {"items": list_shape}}
    arrays = (
        "/list-good",
        "/list-missing",
        "/list-type",
        "/list-short",
        "/list-long",
        "/list-empty",
        "/list-nested",
    )
    scalars = (
        "/scalar-good",
        "/scalar-enum",
        "/scalar-short",
        "/scalar-long",
        "/scalar-low",
        "/scalar-high",
    )
    scalar_shape = {
        "type": "object",
        "required": ["state", "label", "amount", "quantity"],
        "properties": {
            "state": {"type": "string", "enum": ["ready", "done"]},
            "label": {"type": "string", "minLength": 2, "maxLength": 4},
            "amount": {"type": "number", "enum": [0.1, 0.2, 0.3]},
            "quantity": {"type": "integer", "minimum": 1, "maximum": 3},
        },
    }
    paths = (
        *scalars,
        *arrays,
        "/good",
        "/query",
        "/items/{id}",
        "/big-integer",
        "/missing",
        "/type",
        "/status",
        "/invalid",
        "/media",
        "/large",
        "/nan",
    )
    document = json.dumps(
        {
            "openapi": "3.1.0",
            "paths": {
                path: {
                    "get": {
                        "parameters": [
                            {
                                "name": "id",
                                "in": "path",
                                "required": True,
                                "schema": {"type": "string", "enum": ["item_2"]},
                            }
                        ]
                        if path == "/items/{id}"
                        else [
                            {
                                "name": "limit",
                                "in": "query",
                                "required": True,
                                "schema": {"type": "integer", "enum": [2]},
                            },
                            {
                                "name": "search",
                                "in": "query",
                                "required": True,
                                "schema": {"type": "string", "enum": ["a&b=#c ?"]},
                            },
                            {
                                "name": "enabled",
                                "in": "query",
                                "required": True,
                                "schema": {"type": "boolean"},
                            },
                        ]
                        if path == "/query"
                        else [],
                        "responses": {
                            "201": {
                                "content": {
                                    "application/json": {
                                        "schema": (
                                            scalar_shape
                                            if path in scalars
                                            else nested_shape
                                            if path == "/list-nested"
                                            else {"type": "array", "maxItems": 0, "items": schema}
                                            if path == "/list-empty"
                                            else list_shape
                                            if path in arrays
                                            else schema
                                        )
                                    }
                                }
                            }
                        },
                    }
                }
                for path in paths
            },
        }
    )
    original = build_run_plan(
        uuid4(),
        discover_repository_modules(
            GitHubRepositoryRef("example", "fixture"), "a" * 40, ("openapi.json",)
        ),
        RepositorySetupPlan(status="ready", commit_sha="a" * 40),
    )
    analysis = analyze_sources(original, ("openapi.json",), 0, {"openapi.json": document})
    batch = contract_proposals(analysis)
    selection = CompilationRequest(
        analysis_id=analysis.analysis_id,
        proposal_digest=proposal_digest(batch),
        case_ids=tuple(p.case_id for p in batch.proposals),
        reviewed=True,
    )
    plan = compile_plan(original, analysis, batch, selection)
    # Unselected optional property and mathematically integral JSON numbers are valid.
    responses = {
        "/good": b'{"id":1.0,"private":"sensitive-value-never-log"}',
        "/big-integer": b'{"id":1e999}',
        "/missing": b'{"private":"sensitive-value-never-log"}',
        "/type": b'{"id":true}',
        "/status": b'{"id":1}',
        "/invalid": b"not json",
        "/media": b'{"id":1}',
        "/large": b" " * 65537,
        "/nan": b'{"id":NaN}',
    }
    for path in scalars:
        body = {"state": "ready", "label": "ab", "amount": 0.1, "quantity": 2}
        body.update(
            {
                "/scalar-enum": {"state": "sensitive-value-never-log"},
                "/scalar-short": {"label": "a"},
                "/scalar-long": {"label": "abcde"},
                "/scalar-low": {"quantity": 0},
                "/scalar-high": {"quantity": 4},
            }.get(path, {})
        )
        responses[path] = json.dumps(body).encode()
    responses.update(
        {
            "/list-good": b'[{"id":1.0,"private":"sensitive-value-never-log"},{"id":2}]',
            "/list-missing": b'[{"id":1},{}]',
            "/list-type": b'[{"id":1},{"id":true}]',
            "/list-short": b"[]",
            "/list-long": b'[{"id":1},{"id":2},{"id":3}]',
            "/list-empty": b"[]",
            "/list-nested": b'{"items":[{"id":1},{}]}',
        }
    )
    responses["/items/item_2"] = b'{"id":1}'
    responses["/query"] = b'{"id":1}'
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append((self.command, self.path))
            parsed = urlsplit(self.path)
            path = parsed.path
            valid_query = path != "/query" or parse_qs(parsed.query) == {
                "limit": ["2"],
                "search": ["a&b=#c ?"],
                "enabled": ["true"],
            }
            self.send_response(400 if not valid_query else 200 if path == "/status" else 201)
            self.send_header(
                "Content-Type", "text/plain" if path == "/media" else "application/json"
            )
            self.end_headers()
            self.wfile.write(responses[path])

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with zipfile.ZipFile(io.BytesIO(export_smoke_bundle(plan))) as bundle:
            bundle.extractall(tmp_path)  # Trusted platform-generated archive only.
        env = {**os.environ, "TESTATLAS_TARGET_URL": f"http://127.0.0.1:{server.server_port}"}
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q"],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 1, result.stdout + result.stderr
        assert "17 failed, 7 passed" in result.stdout
        assert "sensitive-value-never-log" not in result.stdout + result.stderr
        assert {(method, urlsplit(path).path) for method, path in calls} == {
            ("GET", path.replace("{id}", "item_2")) for path in paths
        }
        errors = {
            "/scalar-enum": "$/state:enum",
            "/scalar-short": "$/label:min_length",
            "/scalar-long": "$/label:max_length",
            "/scalar-low": "$/quantity:minimum",
            "/scalar-high": "$/quantity:maximum",
            "/list-missing": "$/1/id:missing",
            "/list-type": "$/1/id:expected_integer",
            "/list-short": "$:min_items",
            "/list-long": "$:max_items",
            "/list-nested": "$/items/1/id:missing",
            "/missing": "$/id:missing",
            "/type": "$/id:expected_integer",
            "/invalid": "$:invalid_json",
            "/media": "$:content_type",
            "/large": "$:body_size",
            "/nan": "$:invalid_json",
        }
        for case in plan.tests:
            observed = json.loads(
                (tmp_path / "evidence" / case.test_id / "observation.json").read_text()
            )
            if case.path in {
                "/good",
                "/big-integer",
                "/query",
                "/items/item_2",
                "/list-good",
                "/list-empty",
                "/scalar-good",
            }:
                assert observed["actual_http_status"] == 201 and observed["json_shape_matches"]
                assert observed["error_code"] is None
            else:
                assert observed["error_code"] == "assertion_failed"
                if case.path in errors:
                    assert observed["json_error_path"] == errors[case.path]
    finally:
        server.shutdown()
        thread.join(5)
        server.server_close()


def test_exported_object_and_constant_contracts_report_only_reviewed_paths(tmp_path):
    pytest.importorskip("playwright.sync_api")
    closed = {
        "type": "object",
        "properties": {"id": {"type": "integer"}},
        "required": ["id"],
        "additionalProperties": False,
    }
    exact_total = {
        "type": "object",
        "required": ["total"],
        "properties": {"total": {"type": "integer", "const": 42}},
    }
    schemas = {
        "/constant-good": exact_total,
        "/constant-wrong": exact_total,
        "/constant-null": {"type": ["string", "null"], "const": None},
        "/constant-not-null": {"type": ["string", "null"], "const": None},
        "/object-good": closed,
        "/object-extra": closed,
        "/object-short": {"type": "object", "minProperties": 2},
        "/object-long": {"type": "object", "maxProperties": 1},
        "/object-empty": {
            "type": "object",
            "additionalProperties": False,
            "minProperties": 0,
            "maxProperties": 0,
        },
        "/object-open": {"type": "object", "additionalProperties": True},
        "/object-nested": {
            "type": "object",
            "properties": {"items": {"type": "array", "items": closed}},
        },
    }
    bodies = {
        "/constant-good": {"total": 42},
        "/constant-wrong": {"total": 41},
        "/constant-null": None,
        "/constant-not-null": "sensitive-extra-value",
        "/object-good": {"id": 1},
        "/object-extra": {"id": 1, "sensitive-extra-key": "sensitive-extra-value"},
        "/object-short": {"id": 1},
        "/object-long": {"id": 1, "sensitive-extra-key": "sensitive-extra-value"},
        "/object-empty": {},
        "/object-open": {"sensitive-extra-key": "sensitive-extra-value"},
        "/object-nested": {
            "items": [{"id": 1}, {"id": 2, "sensitive-extra-key": "sensitive-extra-value"}]
        },
    }
    original = build_run_plan(
        uuid4(),
        discover_repository_modules(
            GitHubRepositoryRef("example", "fixture"), "a" * 40, ("openapi.json",)
        ),
        RepositorySetupPlan(status="ready", commit_sha="a" * 40),
    )
    document = json.dumps(
        {
            "openapi": "3.1.0",
            "paths": {
                path: {
                    "get": {
                        "responses": {"200": {"content": {"application/json": {"schema": schema}}}}
                    }
                }
                for path, schema in schemas.items()
            },
        }
    )
    analysis = analyze_sources(original, ("openapi.json",), 0, {"openapi.json": document})
    batch = contract_proposals(analysis)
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
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(bodies[self.path]).encode())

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
            timeout=60,
        )
        assert result.returncode == 1, result.stdout + result.stderr
        assert "6 failed, 5 passed" in result.stdout
        assert "sensitive-extra-" not in result.stdout + result.stderr
        expected = {
            "/constant-wrong": "$/total:enum",
            "/constant-not-null": "$:enum",
            "/object-extra": "$:additional_properties",
            "/object-short": "$:min_properties",
            "/object-long": "$:max_properties",
            "/object-nested": "$/items/1:additional_properties",
        }
        for case in plan.tests:
            observed = json.loads(
                (tmp_path / "evidence" / case.test_id / "observation.json").read_text()
            )
            assert "sensitive-extra-" not in json.dumps(observed)
            if case.path in expected:
                assert observed["error_code"] == "assertion_failed"
                assert observed["json_error_path"] == expected[case.path]
                assert observed["json_shape_matches"] is False
            else:
                assert observed["error_code"] is None and observed["json_shape_matches"]
    finally:
        server.shutdown()
        thread.join(5)
        server.server_close()


def test_exported_header_inputs_use_real_request_headers_with_path_and_query_inputs(tmp_path):
    pytest.importorskip("playwright.sync_api")

    def parameter(name, location, value, required=True):
        return {
            "name": name,
            "in": location,
            "required": required,
            "schema": {"type": "integer" if type(value) is int else "string", "enum": [value]},
        }

    document = {
        "openapi": "3.1.0",
        "paths": {
            "/items/{id}": {
                "parameters": [
                    parameter("x-api-version", "header", 1),
                    parameter("Accept-Language", "header", "en-GB,en;q=0.8"),
                ],
                "get": {
                    "parameters": [
                        parameter("X-API-Version", "header", 2),
                        parameter("id", "path", "item_2"),
                        parameter("limit", "query", 2),
                        parameter("X-Request-ID", "header", "qa_2"),
                        parameter("X-Correlation-ID", "header", "a&b=#c"),
                    ],
                    "responses": {"200": {"description": "OK"}},
                },
            },
            "/optional": {
                "get": {
                    "parameters": [parameter("X-API-Version", "header", 2, False)],
                    "responses": {"200": {"description": "OK"}},
                }
            },
        },
    }
    original = build_run_plan(
        uuid4(),
        discover_repository_modules(
            GitHubRepositoryRef("example", "fixture"), "a" * 40, ("openapi.json",)
        ),
        RepositorySetupPlan(status="ready", commit_sha="a" * 40),
    )
    analysis = analyze_sources(
        original, ("openapi.json",), 0, {"openapi.json": json.dumps(document)}
    )
    batch = contract_proposals(analysis)
    assert len(batch.proposals) == 2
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
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            headers = {
                name: self.headers.get(name)
                for name in ("x-api-version", "accept-language", "x-request-id", "x-correlation-id")
            }
            calls.append((self.path, headers, self.headers.get("Authorization")))
            parsed = urlsplit(self.path)
            valid = headers["x-api-version"] == "2" and not self.headers.get("Authorization")
            if parsed.path != "/optional":
                valid = (
                    valid
                    and parsed.path == "/items/item_2"
                    and parse_qs(parsed.query) == {"limit": ["2"]}
                    and headers
                    == {
                        "x-api-version": "2",
                        "accept-language": "en-GB,en;q=0.8",
                        "x-request-id": "qa_2",
                        "x-correlation-id": "a&b=#c",
                    }
                )
            self.send_response(200 if valid else 400)
            self.end_headers()
            self.wfile.write(b"OK")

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
            timeout=60,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "2 passed" in result.stdout and len(calls) == 2
        assert {urlsplit(call[0]).path for call in calls} == {"/items/item_2", "/optional"}
        for case in plan.tests:
            observed = json.loads(
                (tmp_path / "evidence" / case.test_id / "observation.json").read_text()
            )
            assert observed["actual_http_status"] == 200 and observed["error_code"] is None
    finally:
        server.shutdown()
        thread.join(5)
        server.server_close()


def test_exported_nullable_contracts_distinguish_null_missing_and_invalid_values(tmp_path):
    pytest.importorskip("playwright.sync_api")
    nullable = {"type": "string", "nullable": True, "minLength": 2}
    required_note = {"type": "object", "required": ["note"], "properties": {"note": nullable}}
    nested = {
        "type": "object",
        "properties": {
            "items": {"type": "array", "items": {"type": ["string", "null"], "enum": [None, "ok"]}}
        },
    }
    cases = {
        "/nullable-flag": (nullable, None, None),
        "/numeric-value": ({"type": ["number", "null"], "enum": [0.1, None]}, 0.1, None),
        "/numeric-enum": ({"type": ["number", "null"], "enum": [0.1, None]}, 0.2, "$:enum"),
        "/nullable-union": ({"type": ["integer", "null"], "minimum": 1}, None, None),
        "/missing": (required_note, {}, "$/note:missing"),
        "/not-nullable": ({"type": "string", "nullable": False}, None, "$:expected_string"),
        "/enum-null": ({"type": "string", "nullable": True, "enum": ["ready"]}, None, "$:enum"),
        "/enum-present": (
            {"type": "string", "nullable": True, "enum": ["ready", None]},
            None,
            None,
        ),
        "/wrong-type": (
            nullable,
            {"sensitive-null-key": "sensitive-null-value"},
            "$:expected_string",
        ),
        "/wrong-length": (
            {"type": "string", "nullable": True, "minLength": 3},
            "xx",
            "$:min_length",
        ),
        "/nested": (nested, {"items": [None, "ok"]}, None),
        "/nested-failure": (nested, {"items": [None, 123]}, "$/items/1:expected_string"),
        "/required-present": (required_note, {"note": None}, None),
        "/empty-json": (nullable, None, "$:invalid_json"),
        "/literal-null": ({"type": "null"}, None, None),
    }
    original = build_run_plan(
        uuid4(),
        discover_repository_modules(
            GitHubRepositoryRef("example", "fixture"), "a" * 40, ("openapi.json",)
        ),
        RepositorySetupPlan(status="ready", commit_sha="a" * 40),
    )
    document = {
        "openapi": "3.1.0",
        "paths": {
            path: {
                "get": {
                    "responses": {"200": {"content": {"application/json": {"schema": values[0]}}}}
                }
            }
            for path, values in cases.items()
        },
    }
    analysis = analyze_sources(
        original, ("openapi.json",), 0, {"openapi.json": json.dumps(document)}
    )
    batch = contract_proposals(analysis)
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
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            if self.path != "/empty-json":
                self.wfile.write(json.dumps(cases[self.path][1]).encode())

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
            timeout=60,
        )
        assert result.returncode == 1, result.stdout + result.stderr
        assert "8 failed, 7 passed" in result.stdout
        assert "sensitive-null-" not in result.stdout + result.stderr
        for case in plan.tests:
            observed = json.loads(
                (tmp_path / "evidence" / case.test_id / "observation.json").read_text()
            )
            expected = cases[case.path][2]
            assert observed["actual_http_status"] == 200
            assert observed["json_error_path"] == expected
            assert observed["json_shape_matches"] is (expected is None)
            assert "sensitive-null-" not in json.dumps(observed)
    finally:
        server.shutdown()
        thread.join(5)
        server.server_close()
