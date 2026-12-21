"""Deterministic, inspectable smoke suites; repository text is serialized as data."""

import io
import zipfile
from hashlib import sha256
from urllib.parse import urlsplit
from uuid import UUID

from testatlas.domain.modules import RepositoryModuleMap
from testatlas.domain.run_plan import SavedRunPlan, SmokeTest
from testatlas.domain.setup import RepositorySetupPlan
from testatlas.services.api_workflow_runtime import API_WORKFLOW_SOURCE

MAX_SMOKE_TESTS = 200


def build_run_plan(
    run_id: UUID, inventory: RepositoryModuleMap, setup: RepositorySetupPlan
) -> SavedRunPlan:
    tests = []
    for module in inventory.modules:
        path = module.route_path
        if module.kind not in {"page", "api_endpoint"} or path is None:
            continue
        # Dynamic routes need test data; filenames are never executable URL instructions.
        parsed = urlsplit(path)
        if (
            not path.startswith("/")
            or path.startswith("//")
            or parsed.query
            or parsed.fragment
            or parsed.scheme
            or parsed.netloc
            or any(char in path for char in ":*[]\\")
            or any(ord(char) < 33 or ord(char) == 127 for char in path)
            or any(part in {".", ".."} for part in path.split("/"))
        ):
            continue
        if len(tests) >= MAX_SMOKE_TESTS:
            raise ValueError("Smoke suite exceeds 200 tests; no partial plan was saved.")
        kind = "ui" if module.kind == "page" else "api"
        tests.append(
            SmokeTest(
                test_id=sha256(module.module_id.encode()).hexdigest()[:24],
                module_id=module.module_id,
                module_name=module.source_path,
                kind=kind,
                path=path,
                title=f"{kind.upper()} GET {path} smoke check",
                expectation=("HTTP 200 and a visible body" if kind == "ui" else "HTTP 200"),
                status="not_run" if setup.status == "ready" else "blocked",
            )
        )
    return SavedRunPlan(run_id=run_id, inventory=inventory, setup=setup, tests=tuple(tests))


_TEST_SOURCE = """import json
from decimal import Decimal
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import Error, expect, sync_playwright

PLAN = json.loads(Path(__file__).with_name("plan.json").read_text())
CASES = PLAN["tests"]


def shape_error(value, schema, path="$", depth=0):
    if depth > 4:
        return path + ":shape_depth"
    kind = schema["type"]
    if value is None and schema.get("nullable") is True:
        if schema.get("enum") is not None and None not in schema["enum"]:
            return path + ":enum"
        return None
    valid = {
        "object": lambda: isinstance(value, dict),
        "array": lambda: isinstance(value, list),
        "string": lambda: isinstance(value, str),
        "boolean": lambda: isinstance(value, bool),
        "null": lambda: value is None,
        "number": lambda: type(value) is int or (isinstance(value, Decimal) and value.is_finite()),
        "integer": lambda: type(value) is int or (isinstance(value, Decimal)
                           and value.is_finite() and value == value.to_integral_value()),
    }[kind]()
    if not valid:
        return path + ":expected_" + kind
    if schema.get("enum") is not None:
        choices = schema["enum"]
        if kind in {"number", "integer"}:
            choices = [Decimal(str(choice)) for choice in choices if choice is not None]
        if value not in choices:
            return path + ":enum"
    if kind == "string":
        if schema.get("min_length") is not None and len(value) < schema["min_length"]:
            return path + ":min_length"
        if schema.get("max_length") is not None and len(value) > schema["max_length"]:
            return path + ":max_length"
    if kind in {"number", "integer"}:
        if schema.get("minimum") is not None and value < Decimal(str(schema["minimum"])):
            return path + ":minimum"
        if schema.get("maximum") is not None and value > Decimal(str(schema["maximum"])):
            return path + ":maximum"
    if kind == "array":
        low, high = schema.get("min_items"), schema.get("max_items")
        if low is not None and len(value) < low:
            return path + ":min_items"
        if high is not None and len(value) > high:
            return path + ":max_items"
        if schema.get("items") is not None:
            for index, entry in enumerate(value):
                failure = shape_error(entry, schema["items"], path + "/" + str(index), depth + 1)
                if failure:
                    return failure
    if kind == "object":
        low, high = schema.get("min_properties"), schema.get("max_properties")
        if low is not None and len(value) < low:
            return path + ":min_properties"
        if high is not None and len(value) > high:
            return path + ":max_properties"
        if schema.get("additional_properties") is False and any(
            name not in schema["properties"] for name in value
        ):
            # Unexpected response keys can contain secrets. Report only the reviewed object path.
            return path + ":additional_properties"
        for name in schema["required"]:
            if name not in value:
                return path + "/" + name.replace("~", "~0").replace("/", "~1") + ":missing"
        for name, child in schema["properties"].items():
            if name in value:
                failure = shape_error(value[name], child,
                    path + "/" + name.replace("~", "~0").replace("/", "~1"), depth + 1)
                if failure:
                    return failure
    return None



def ui_origin(url):
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or parsed.username or parsed.password:
        return None
    return (parsed.scheme, parsed.hostname, parsed.port or
            (443 if parsed.scheme == "https" else 80))


def ui_locator(page, definition):
    if definition["by"] == "role":
        return page.get_by_role(definition["role"], name=definition["name"], exact=True)
    if definition["by"] == "label":
        return page.get_by_label(definition["name"], exact=True)
    return page.get_by_test_id(definition["name"])


def run_ui_flow(page, flow, observed, secrets=None):
    journey = flow.get("steps", [])
    if journey:
        initial = urlsplit(page.url)
        origin = ui_origin(page.url)
        assert origin is not None, "Journey requires a supported origin"
        journey_base = initial.scheme + "://" + initial.netloc
        steps = [("step", index + 1, step) for index, step in enumerate(journey)]
        observed["ui_steps_completed"] = 0
    else:
        steps = [("action", index + 1, step) for index, step in enumerate(flow["actions"])]
        steps += [("assertion", index + 1, step)
                  for index, step in enumerate(flow["assertions"])]
    for kind, index, step in steps:
        operation = step.get("action", step.get("assertion"))
        observed["ui_failed_step"] = kind + ":" + str(index) + ":" + operation
        if journey:
            assert ui_origin(page.url) == origin, "Journey left the initial origin"
        if operation == "navigate":
            response = page.goto(journey_base + step["path"], timeout=15000,
                                 wait_until="domcontentloaded")
            assert response is not None and response.status == 200, (
                "Journey navigation needs HTTP 200"
            )
            expect(page.locator("body")).to_be_visible(timeout=5000)
        elif operation == "url":
            expect(page).to_have_url(journey_base + step["path"], timeout=5000)
            observed["ui_assertions_passed"] += 1
        else:
            locator = ui_locator(page, step["locator"])
            expect(locator).to_have_count(1, timeout=5000)
            if "action" in step:
                if operation == "fill":
                    reference = step.get("secret_ref")
                    is_password = (locator.get_attribute("type") or "").lower() == "password"
                    assert reference or not is_password, (
                        "Password fields require a named test credential"
                    )
                    value = (secrets or {}).get(reference) if reference else step["value"]
                    assert value is not None, "Required test credential is unavailable"
                    locator.fill(value, timeout=5000)
                elif operation == "select_option":
                    assert locator.get_attribute("multiple") is None, (
                        "Only single-select native controls are supported"
                    )
                    locator.select_option(value=step["value"], timeout=5000)
                elif operation == "click":
                    locator.click(timeout=5000)
                elif operation == "check":
                    locator.check(timeout=5000)
                else:
                    locator.uncheck(timeout=5000)
                observed["ui_actions_completed"] += 1
            else:
                if operation == "visible":
                    expect(locator).to_be_visible(timeout=5000)
                elif operation == "text":
                    expect(locator).to_have_text(step["value"], timeout=5000)
                elif operation == "checked":
                    if step["checked"]:
                        expect(locator).to_be_checked(timeout=5000)
                    else:
                        expect(locator).not_to_be_checked(timeout=5000)
                else:
                    expect(locator).to_have_value(step["value"], timeout=5000)
                observed["ui_assertions_passed"] += 1
        if journey:
            assert ui_origin(page.url) == origin, "Journey left the initial origin"
            observed["ui_steps_completed"] += 1
    observed["ui_failed_step"] = None


def reject_constant(value):
    raise ValueError("Non-finite numbers are not valid JSON")


@pytest.mark.parametrize("case", CASES, ids=[case["test_id"] for case in CASES])
def test_smoke(case):
    base = os.environ.get("TESTATLAS_TARGET_URL", "")
    parsed = urlsplit(base)
    assert (parsed.scheme in {"http", "https"} and parsed.netloc
            and not parsed.username and not parsed.password
            and parsed.path in {"", "/"} and not parsed.query and not parsed.fragment), (
        "Set TESTATLAS_TARGET_URL to the origin of your authorized test application"
    )
    evidence = Path(os.environ.get("TESTATLAS_EVIDENCE_DIR", "evidence")) / case["test_id"]
    evidence.mkdir(parents=True, exist_ok=True)
    restricted = PLAN.get("restricted_evidence", False)
    credential_path = os.environ.get("TESTATLAS_CREDENTIALS_FILE")
    credentials = {}
    if restricted:
        assert credential_path, "Test credentials are unavailable"
        credentials = json.loads(Path(credential_path).read_text())
    started = time.monotonic()
    observed = {"actual_http_status": None, "error_code": None,
                "duration_ms": 0, "body_visible": None,
                "json_shape_matches": None, "json_error_path": None, "dom_controls_found": None,
                "ui_actions_completed": 0, "ui_assertions_passed": 0, "ui_steps_completed": 0,
                "ui_failed_step": None, "api_steps_completed": 0, "api_failed_step": None,
                "api_last_http_status": None, "api_cleanup_status": "not_run",
                "api_cleanup_http_status": None}
    target = base.rstrip("/") + case["path"]
    try:
        with sync_playwright() as pw:
            if case["kind"] == "api":
                token = credentials.get("api_bearer", {}).get(case["test_id"])
                assert token or not case.get("requires_bearer"), (
                    "Required API credential is unavailable"
                )
                headers = dict(case.get("header_params", {}))
                if token:
                    headers["Authorization"] = "Bearer " + token
                context = pw.request.new_context(timeout=15000, ignore_https_errors=False,
                                                 extra_http_headers=headers)
                try:
                    if case.get("api_workflow"):
                        run_api_workflow(context, base, case["api_workflow"], observed)
                        return
                    params = {name: ("true" if value is True else "false" if value is False
                                     else str(value))
                              for name, value in case.get("query_params", {}).items()}
                    response = context.get(target, max_redirects=0, params=params or None)
                    observed["actual_http_status"] = response.status
                    expected_status = case.get("expected_http_status", 200)
                    assert response.status == expected_status, (
                        f"Expected HTTP {expected_status}; actual HTTP {response.status}; "
                        + "expectation basis: " + case["expectation_basis"]
                    )
                    if case.get("response_shape") is not None:
                        observed["json_shape_matches"] = False
                        observed["json_error_path"] = "$:invalid_json"
                        media = response.headers.get("content-type", "").split(";", 1)[0]
                        media = media.strip().lower()
                        observed["json_error_path"] = "$:content_type"
                        assert media == "application/json", "Expected application/json Content-Type"
                        observed["json_error_path"] = "$:body_size"
                        raw = response.body()
                        assert len(raw) <= 65536, "JSON response exceeds the validation size limit"
                        observed["json_error_path"] = "$:invalid_json"
                        try:
                            body = json.loads(raw, parse_float=Decimal,
                                              parse_constant=reject_constant)
                        except (ValueError, UnicodeError, RecursionError, ArithmeticError):
                            raise AssertionError("Response is not supported valid JSON") from None
                        error = shape_error(body, case["response_shape"])
                        observed["json_error_path"] = error
                        observed["json_shape_matches"] = error is None
                        assert error is None, "JSON response shape mismatch: " + str(error)
                finally:
                    context.dispose()
            else:
                browser = pw.chromium.launch(chromium_sandbox=True)
                context = (browser.new_context(accept_downloads=False, service_workers="block")
                           if case.get("ui_flow") or case.get("discover_dom")
                           else browser.new_context())
                if case.get("ui_flow") or case.get("discover_dom"):
                    origin = ui_origin(base)
                    def same_origin(route):
                        if ui_origin(route.request.url) == origin:
                            route.continue_()
                        else:
                            route.abort()
                    context.route("**/*", same_origin)
                if not restricted:
                    context.tracing.start(screenshots=True, snapshots=True, sources=False)
                page = context.new_page()
                try:
                    if case.get("ui_flow") or case.get("discover_dom"):
                        observed["ui_failed_step"] = "navigation"
                    response = page.goto(target, timeout=15000, wait_until="domcontentloaded")
                    observed["actual_http_status"] = response.status if response else None
                    assert response is not None and response.status == 200, (
                        "Expected HTTP 200; actual " + str(observed["actual_http_status"])
                        + "; expectation basis: " + case["expectation_basis"]
                    )
                    observed["body_visible"] = False
                    expect(page.locator("body")).to_be_visible(timeout=5000)
                    observed["body_visible"] = True
                    if case.get("discover_dom"):
                        from dom_probe import inspect_page
                        observed["dom_controls_found"] = inspect_page(page, case, PLAN, evidence)
                        observed["ui_failed_step"] = None
                    elif case.get("ui_flow"):
                        run_ui_flow(page, case["ui_flow"], observed, credentials.get("values", {}))
                finally:
                    try:
                        if not restricted:
                            try:
                                page.screenshot(path=str(evidence / "page.png"), timeout=5000)
                            except Error:
                                pass
                            context.tracing.stop(path=str(evidence / "trace.zip"))
                    finally:
                        browser.close()
    except AssertionError:
        observed["error_code"] = "assertion_failed"
        raise
    except Exception:
        observed["error_code"] = "browser_or_request_error"
        raise
    finally:
        observed["duration_ms"] = min(int((time.monotonic() - started) * 1000), 1800000)
        if restricted:
            observed["json_error_path"] = None
        (evidence / "observation.json").write_text(json.dumps(observed))
        credentials.clear()
"""


_TEST_SOURCE += "\n" + API_WORKFLOW_SOURCE


def export_smoke_bundle(plan: SavedRunPlan) -> bytes:
    """No target contact or code execution occurs while generating this archive."""
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("plan.json", plan.model_dump_json(indent=2))
        archive.writestr("test_smoke.py", _TEST_SOURCE)
        if any(case.discover_dom for case in plan.tests):
            from testatlas.services.dom_probe import DOM_PROBE_SOURCE

            archive.writestr("dom_probe.py", DOM_PROBE_SOURCE)
        archive.writestr("requirements.txt", "pytest>=8,<9\nplaywright>=1.49,<2\n")
        archive.writestr("pytest.ini", "[pytest]\naddopts = --junitxml=evidence/junit.xml\n")
        archive.writestr(
            "README.md",
            """# TestAtlas executable test bundle

Review plan.json before running against an authorized test application. Smoke suites use
path-derived HTTP 200 assumptions. Reviewed suites use pinned GET status expectations
a limited JSON type/required-property/item shape with reviewed scalar bounds and allowed values,
array length bounds,
declared UI flows, or explicit API resource workflows.
Review all API mutation payloads, ID paths and cleanup expectations in api_workflow.
Review ui_flow actions and
assertions before execution. Fill values must be synthetic public test data, never credentials.
Automatically inferred input flows are assumptions, not requirements. Review their served paths
and runtime behavior. UI screenshots/traces can capture entered values.
Provenance is stored in each test.
These are platform-owned Playwright/pytest templates; no AI-written code is executed.
Review mutation/cleanup side effects, server prefixes and application state. Unsupported schemas and
unselected proposals are not covered. No tests means no coverage.
A blocked setup does not prevent manual export; resolve its blockers before execution.

Use a disposable environment. Install requirements.txt, then run:

    python -m playwright install chromium
    TESTATLAS_TARGET_URL=http://localhost:3000 pytest

This bundle does not clone, install, build, start, or isolate your application.
UI screenshots/traces and JUnit XML are saved under evidence/. Artifacts can contain sensitive
application data; review them before sharing. API response bodies and credentials are not saved.
Results from this export stay local. Hosted execution uses the separate dedicated worker.
""",
        )
    return output.getvalue()
