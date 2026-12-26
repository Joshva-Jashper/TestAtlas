"""Opt-in browser check of the trusted dashboard using mocked source/model services."""

import base64
import hashlib
import json
import os
import socket
import threading
import time
from uuid import uuid4

import httpx
import pytest
import uvicorn
from baseline_picker_checks import check_baseline_picker

from testatlas.ai.source_planning import build_source_test_agent
from testatlas.config import Settings
from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.domain.setup import SetupSnapshot
from testatlas.main import create_app
from testatlas.services.run_store import RunPlanStore
from testatlas.services.setup_inference import infer_repository_setup
from testatlas.services.smoke_suite import build_run_plan

pytestmark = pytest.mark.skipif(
    os.environ.get("TESTATLAS_DASHBOARD_BROWSER") != "1",
    reason="Opt-in dashboard browser check required",
)


def test_source_review_byok_consent_and_key_clearing_in_browser(tmp_path, launch_dashboard_browser):
    from pydantic_ai.models.test import TestModel

    playwright = pytest.importorskip("playwright.sync_api")
    sha = "a" * 40
    raw = json.dumps(
        {
            "openapi": "3.1.0",
            "paths": {
                "/users": {
                    "get": {"responses": {"200": {"description": "<script>untrusted</script>"}}}
                }
            },
        }
    ).encode()

    def handle(request):
        if "/git/trees/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "sha": sha,
                    "truncated": False,
                    "tree": [
                        {"path": path, "mode": "100644", "type": "blob"}
                        for path in ("openapi.json", "index.html")
                    ],
                },
            )
        filename = request.url.path.rsplit("/", 1)[-1]
        assert filename in {"openapi.json", "index.html"}
        body = raw if filename == "openapi.json" else b"<label>Name<input></label>"
        assert request.url.params["ref"] == sha
        return httpx.Response(
            200,
            json={
                "type": "file",
                "path": filename,
                "encoding": "base64",
                "content": base64.b64encode(body).decode(),
                "sha": hashlib.sha1(
                    b"blob " + str(len(body)).encode() + b"\0" + body, usedforsecurity=False
                ).hexdigest(),
            },
        )

    token = "x" * 32
    database = tmp_path / "runs.sqlite3"
    plan = build_run_plan(
        uuid4(),
        discover_repository_modules(
            GitHubRepositoryRef("example", "shop"), sha, ("openapi.json", "app/api/ping/route.ts")
        ),
        infer_repository_setup(SetupSnapshot(commit_sha=sha, root_files=frozenset())),
    )
    RunPlanStore(database).save(plan)
    application = create_app(
        settings=Settings(run_access_token=token, run_database_path=database),
        github_transport=httpx.MockTransport(handle),
        source_test_agent=build_source_test_agent(TestModel(custom_output_args={"proposals": []})),
        failure_test_agent=DashboardRankingAgent(),
    )
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(application, log_level="error"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        assert server.started
        with playwright.sync_playwright() as p:
            browser = launch_dashboard_browser(p)
            try:
                context = browser.new_context(
                    http_credentials={"username": "testatlas", "password": token}
                )
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(f"http://127.0.0.1:{port}/dashboard/runs/{plan.run_id}")
                page.get_by_role("button", name="Analyze source at this commit").click()
                playwright.expect(
                    page.get_by_role("heading", name="Bring your own model")
                ).to_be_visible()
                playwright.expect(
                    page.get_by_role("heading", name="Proposed tests (2)")
                ).to_be_visible()
                assert page.locator("script:not([src])").count() == 0
                original_url = page.url
                compile_form = page.locator("[data-compile-form]")
                compile_form.locator("[name=case_select]").last.check()
                compile_form.locator("[name=reviewed]").check()
                page.get_by_role("button", name="Create executable test run").click()
                playwright.expect(
                    page.get_by_text("Reviewed interaction run derived from", exact=False)
                ).to_be_visible()
                assert page.url != original_url
                playwright.expect(
                    page.get_by_text("Suite: interaction.", exact=True)
                ).to_be_visible()
                playwright.expect(
                    page.get_by_text("No queue consumer has reported recently.", exact=False)
                ).to_be_visible()
                page.get_by_role("button", name="Queue saved tests without credentials").click()
                queue = page.locator("[data-queue-run]")
                playwright.expect(
                    queue.get_by_role("button", name="Request cancellation")
                ).to_be_visible()
                queue.get_by_role("button", name="Request cancellation").click()
                playwright.expect(queue.locator("p").filter(has_text="cancelled")).to_be_visible()
                page.get_by_role("button", name="Start isolated execution").click()
                playwright.expect(
                    page.get_by_text("Reason: execution_not_configured", exact=False)
                ).to_be_visible(timeout=10000)
                failure_form = page.locator("[data-failure-ai]")
                failure_form.locator("[name=model]").fill("my-failure-model")
                failure_form.locator("[name=api_key]").fill("dummy-failure-key")
                failure_form.get_by_role("button", name="Prioritize investigation checks").click()
                assert failure_form.locator("[name=api_key]").input_value() == "dummy-failure-key"
                failure_form.locator("[name=share_evidence_with_ai]").check()
                with page.expect_response(
                    lambda response: (
                        response.url.endswith("/explanation/ai")
                        and response.request.method == "POST"
                    )
                ) as prioritized:
                    failure_form.get_by_role(
                        "button", name="Prioritize investigation checks"
                    ).click()
                assert prioritized.value.status == 201
                playwright.expect(
                    page.get_by_text("AI prioritization:", exact=False)
                ).to_be_visible()
                assert page.locator("[data-failure-ai] [name=api_key]").input_value() == ""
                page.goto(original_url)
                page.get_by_role("button", name="Create browser discovery run").click()
                playwright.expect(page.get_by_text("Suite: discovery.", exact=True)).to_be_visible()
                inspection_id = page.url.rsplit("/", 1)[-1]
                seed_browser_report(application, inspection_id)
                page.reload()
                page.get_by_role("button", name="Draft tests from browser evidence").click()
                playwright.expect(
                    page.get_by_role("heading", name="Proposed tests (1)")
                ).to_be_visible()
                playwright.expect(
                    page.locator("[data-compile-form]")
                    .get_by_text("Browser-only field", exact=False)
                    .first
                ).to_be_visible()
                page.goto(original_url)
                page.locator("[name=model]").fill("my-exact-model-id")
                page.locator("[name=api_key]").fill("dummy-browser-key")
                button = page.get_by_role("button", name="Generate reviewable test proposals")
                button.click()  # Browser validation must require consent.
                assert page.locator("[name=api_key]").input_value() == "dummy-browser-key"
                page.locator("[name=share_source_with_ai]").check()
                with page.expect_response(
                    lambda r: r.url.endswith("/candidates") and r.request.method == "POST"
                ) as pending:
                    button.click()
                assert pending.value.status == 201
                playwright.expect(
                    page.get_by_role("heading", name="Proposed tests (0)")
                ).to_be_visible()
                assert page.locator("[name=api_key]").input_value() == ""
                assert page.evaluate("Object.keys(localStorage).length") == 0
                credential_panel = page.locator("[data-test-credentials]")
                credential_panel.locator("summary").click()
                bearer = credential_panel.locator("[data-api-bearer]").first
                bearer.fill("dummy-execution-token")
                page.get_by_role("button", name="Start isolated execution").click()
                assert bearer.input_value() == "dummy-execution-token"
                credential_panel.locator("[data-allow-test-credentials]").check()
                with page.expect_response(
                    lambda response: (
                        response.url.endswith("/executions") and response.request.method == "POST"
                    )
                ) as started:
                    page.get_by_role("button", name="Start isolated execution").click()
                assert started.value.status == 202
                playwright.expect(
                    page.get_by_text("Reason: execution_not_configured", exact=False)
                ).to_be_visible()
                assert page.locator("[data-api-bearer]").first.input_value() == ""
                assert "dummy-execution-token" not in page.content()
                baseline, current = seed_comparison_attempts(application, plan)
                page.goto(original_url)
                page.get_by_role("link", name=str(current.attempt_id), exact=True).click()
                playwright.expect(
                    page.get_by_role("heading", name="Execution snapshot and comparison")
                ).to_be_visible()
                page.get_by_label("Saved baseline run", exact=True).select_option(str(plan.run_id))
                page.get_by_label("Saved baseline execution", exact=True).select_option(
                    str(baseline.attempt_id)
                )
                playwright.expect(page.get_by_label("Baseline run ID", exact=True)).to_have_value(
                    str(plan.run_id)
                )
                playwright.expect(
                    page.get_by_label("Baseline attempt ID", exact=True)
                ).to_have_value(str(baseline.attempt_id))
                check_baseline_picker(page, plan, baseline, current, playwright, token)
                page.get_by_role("button", name="Compare executions").click()
                playwright.expect(
                    page.get_by_role("heading", name="Observed changes")
                ).to_be_visible()
                playwright.expect(page.get_by_text("New failure: 1", exact=False)).to_be_visible()
                assert "baseline_attempt_id=" in page.url
                assert page.locator("script:not([src])").count() == 0
                assert not errors
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(10)
        listener.close()


def seed_browser_report(application, identity):
    """Controlled dashboard result; actual browser capture is checked in Docker."""
    from uuid import UUID

    from testatlas.domain.dom_discovery import DomControl, DomPageReport
    from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent, StoredArtifact
    from testatlas.domain.execution import TestOutcome as Outcome
    from testatlas.domain.ui_flow import UiLocator

    store = application.state.run_plan_store
    plan = store.get(UUID(identity))
    case, attempt_id = plan.tests[0], uuid4()
    report = DomPageReport(
        run_id=plan.run_id,
        attempt_id=attempt_id,
        commit_sha=plan.inventory.commit_sha,
        test_id=case.test_id,
        path=case.path,
        total_controls=1,
        scanned_controls=1,
        excluded_controls=0,
        omitted_controls=0,
        controls=(
            DomControl(input_type="text", locator=UiLocator(by="label", name="Browser-only field")),
        ),
    )
    raw = report.model_dump_json().encode()
    path = f"{case.test_id}/dom.json"
    metadata = StoredArtifact(
        artifact_id=hashlib.sha256(path.encode()).hexdigest()[:32],
        relative_path=path,
        media_type="application/json",
        sha256=hashlib.sha256(raw).hexdigest(),
        size_bytes=len(raw),
    )
    attempt = ExecutionAttempt(
        attempt_id=attempt_id,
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
                duration_ms=1,
                dom_controls_found=1,
            ),
        ),
        artifacts=(metadata,),
    )
    store.save_execution(attempt, ((metadata, raw),))


def seed_comparison_attempts(application, plan):
    from datetime import UTC, datetime, timedelta

    from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
    from testatlas.domain.execution import TestOutcome as Outcome

    attempts = []
    for index, status in enumerate(("passed", "failed")):
        entry = ExecutionAttempt(
            attempt_id=uuid4(),
            run_id=plan.run_id,
            commit_sha=plan.inventory.commit_sha,
            status="succeeded" if status == "passed" else "failed",
            reason_code=None if status == "passed" else "tests_not_passed",
            cleanup_confirmed=True,
            events=(
                ExecutionEvent(
                    phase="collecting", occurred_at=datetime.now(UTC) + timedelta(seconds=index)
                ),
            ),
            outcomes=tuple(
                Outcome(
                    test_id=case.test_id,
                    status=status,
                    actual_http_status=200 if status == "passed" else 500,
                    duration_ms=10,
                    body_visible=case.kind == "ui",
                )
                for case in plan.tests
            ),
        )
        application.state.run_plan_store.save_execution(entry)
        attempts.append(entry)
    return attempts


class DashboardRankingAgent:
    async def run(self, *args, deps, **kwargs):
        from types import SimpleNamespace

        from testatlas.domain.failure_explanation import FailureSelection, HypothesisRanking

        fact = next(
            item for item in deps.facts if item.test_id is None and item.kind == "execution"
        )
        return SimpleNamespace(
            output=FailureSelection(
                rankings=(
                    HypothesisRanking(
                        test_id=None,
                        hypothesis_ids=(deps.run_hypotheses[0].hypothesis_id,),
                        evidence_ids=(fact.fact_id,),
                    ),
                )
            )
        )
