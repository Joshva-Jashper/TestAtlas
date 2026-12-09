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


def test_source_review_byok_consent_and_key_clearing_in_browser(tmp_path):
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
        discover_repository_modules(GitHubRepositoryRef("example", "shop"), sha, ("openapi.json",)),
        infer_repository_setup(SetupSnapshot(commit_sha=sha, root_files=frozenset())),
    )
    RunPlanStore(database).save(plan)
    application = create_app(
        settings=Settings(run_access_token=token, run_database_path=database),
        github_transport=httpx.MockTransport(handle),
        source_test_agent=build_source_test_agent(TestModel(custom_output_args={"proposals": []})),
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
            browser = p.chromium.launch()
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
                page.get_by_role("button", name="Start isolated execution").click()
                playwright.expect(
                    page.get_by_text("Reason: execution_not_configured", exact=False)
                ).to_be_visible(timeout=10000)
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
                assert not errors
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(10)
        listener.close()
