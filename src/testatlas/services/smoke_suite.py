"""Deterministic, inspectable smoke suites; repository text is serialized as data."""

import io
import zipfile
from hashlib import sha256
from urllib.parse import urlsplit
from uuid import UUID

from testatlas.domain.modules import RepositoryModuleMap
from testatlas.domain.run_plan import SavedRunPlan, SmokeTest
from testatlas.domain.setup import RepositorySetupPlan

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
import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import sync_playwright, expect

PLAN = json.loads(Path(__file__).with_name("plan.json").read_text())
CASES = PLAN["tests"]


@pytest.mark.parametrize("case", CASES, ids=[case["test_id"] for case in CASES])
def test_smoke(case):
    base = os.environ.get("TESTATLAS_TARGET_URL", "")
    parsed = urlsplit(base)
    assert (parsed.scheme in {"http", "https"} and parsed.netloc
            and not parsed.username and not parsed.password
            and parsed.path in {"", "/"} and not parsed.query and not parsed.fragment), (
        "Set TESTATLAS_TARGET_URL to the origin of your authorized test application"
    )
    target = base.rstrip("/") + case["path"]
    with sync_playwright() as pw:
        if case["kind"] == "api":
            context = pw.request.new_context(timeout=15000, ignore_https_errors=False)
            try:
                response = context.get(target, max_redirects=0)
                assert response.status == 200, (
                    f"Expected HTTP 200; actual HTTP {response.status}; "
                    "expectation basis: assumption"
                )
            finally:
                context.dispose()
        else:
            browser = pw.chromium.launch()
            context = browser.new_context()
            context.tracing.start(screenshots=True, snapshots=True, sources=False)
            evidence = Path("evidence") / case["test_id"]
            evidence.mkdir(parents=True, exist_ok=True)
            page = context.new_page()
            try:
                response = page.goto(target, timeout=15000, wait_until="domcontentloaded")
                assert response is not None and response.status == 200, (
                    "Expected HTTP 200; actual "
                    + str(response.status if response else "no response")
                    + "; expectation basis: assumption"
                )
                expect(page.locator("body")).to_be_visible()
            finally:
                try:
                    page.screenshot(path=str(evidence / "page.png"), timeout=5000)
                finally:
                    context.tracing.stop(path=str(evidence / "trace.zip"))
                    browser.close()
"""


def export_smoke_bundle(plan: SavedRunPlan) -> bytes:
    """No target contact or code execution occurs while generating this archive."""
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("plan.json", plan.model_dump_json(indent=2))
        archive.writestr("test_smoke.py", _TEST_SOURCE)
        archive.writestr("requirements.txt", "pytest>=8,<9\nplaywright>=1.49,<2\n")
        archive.writestr("pytest.ini", "[pytest]\naddopts = --junitxml=evidence/junit.xml\n")
        archive.writestr(
            "README.md",
            """# TestAtlas smoke bundle

These are deterministic GET smoke checks generated from file paths, not AI behavioral tests.
Review plan.json and every HTTP 200 assumption before running against an authorized test
application. API methods are unknown; exclude endpoints where GET can change state.
Dynamic routes and modules without a known route are omitted. No tests means no coverage.
A blocked setup does not prevent manual export; resolve its blockers before execution.

Use a disposable environment. Install requirements.txt, then run:

    python -m playwright install chromium
    TESTATLAS_TARGET_URL=http://localhost:3000 pytest

This bundle does not clone, install, build, start, or isolate your application.
UI screenshots/traces and JUnit XML are saved under evidence/. Artifacts can contain sensitive
application data; review them before sharing. API response bodies and credentials are not saved.
Results are local files; dashboard upload/execution is a later milestone.
""",
        )
    return output.getvalue()
