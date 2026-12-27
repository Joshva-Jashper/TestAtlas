"""Private dashboard wiring with real metadata/analysis and intercepted worker responses.

Sandbox checkout and execution remain covered by the dedicated Docker fixtures.
"""

import base64
import hashlib
import json
import os
import socket
import threading
import time
from uuid import UUID, uuid4

import httpx
import pytest
import uvicorn
from pg_fixtures import dump_store, owner_for

from testatlas.config import Settings
from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
from testatlas.domain.preflight import PreflightAttempt, PreflightEvent
from testatlas.main import create_app

pytestmark = pytest.mark.skipif(
    os.environ.get("TESTATLAS_DASHBOARD_BROWSER") != "1",
    reason="Opt-in dashboard browser check required",
)
TOKEN = "github_pat_" + "p" * 70
ACCESS = {"github_token": TOKEN, "allow_private_source": True}
REPOSITORY = "https://github.com/example/vault"
SHA = "a" * 40


@pytest.fixture
def workspace(tmp_path, launch_dashboard_browser):
    playwright = pytest.importorskip("playwright.sync_api")
    calls = []
    raw = json.dumps(
        {"openapi": "3.1.0", "paths": {"/users": {"get": {"responses": {"200": {}}}}}}
    ).encode()

    def handle(request):
        calls.append(request)
        path = request.url.path
        private = "/vault" in path
        if private and request.headers.get("authorization") != "Bearer " + TOKEN:
            return httpx.Response(404)
        if path in ("/repos/example/vault", "/repos/example/public"):
            name = "vault" if private else "public"
            return httpx.Response(
                200,
                json={
                    "id": 1,
                    "name": name,
                    "full_name": "example/" + name,
                    "html_url": "https://github.com/example/" + name,
                    "default_branch": "main",
                    "private": private,
                    "size": 1,
                },
            )
        if path.endswith("/commits"):
            return httpx.Response(200, json=[{"sha": SHA}])
        if path.endswith("/contents"):
            return httpx.Response(200, json=[])
        if "/git/trees/" in path:
            return httpx.Response(
                200,
                json={
                    "sha": SHA,
                    "truncated": False,
                    "tree": [{"path": "openapi.json", "mode": "100644", "type": "blob"}],
                },
            )
        assert path.endswith("/contents/openapi.json") and request.url.params["ref"] == SHA
        return httpx.Response(
            200,
            json={
                "path": "openapi.json",
                "type": "file",
                "size": len(raw),
                "encoding": "base64",
                "content": base64.b64encode(raw).decode(),
                "sha": hashlib.sha1(
                    b"blob " + str(len(raw)).encode() + b"\0" + raw, usedforsecurity=False
                ).hexdigest(),
            },
        )

    app = create_app(
        settings=Settings(
            run_access_token="x" * 32, workspace_owner_id=owner_for(tmp_path / "workspace")
        ),
        github_transport=httpx.MockTransport(handle),
    )
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    base = f"http://127.0.0.1:{listener.getsockname()[1]}"
    server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        assert server.started
        with playwright.sync_playwright() as p:
            browser = launch_dashboard_browser(p)
            context = browser.new_context(
                http_credentials={"username": "testatlas", "password": "x" * 32}
            )
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            try:
                yield page, base, app, calls, playwright.expect
                assert not errors
                assert TOKEN.encode() not in dump_store(app.state.run_plan_store)
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()


def supply_access(page):
    page.get_by_label("GitHub token for this request").fill(TOKEN)
    page.locator("[data-private-consent]").check()


def private_intake(page, base, expect):
    page.goto(base + "/dashboard/runs")
    page.get_by_label("GitHub repository URL").fill(REPOSITORY)
    page.get_by_label("Repository visibility").select_option("private")
    page.set_viewport_size({"width": 390, "height": 844})
    supply_access(page)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    with page.expect_navigation():
        page.get_by_role("button", name="Analyze repository").click()
    expect(page.get_by_role("heading", name="Private repository", exact=True)).to_be_visible()
    expect(page.locator("[data-github-token]")).to_have_value("")
    expect(page.locator("[data-queue-action=enqueue]")).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    page.set_viewport_size({"width": 1280, "height": 900})


def test_intake_consent_errors_visibility_and_no_credential_restoration(workspace):
    page, base, _, calls, expect = workspace
    page.goto(base + "/dashboard/runs")
    page.get_by_label("GitHub repository URL").fill(REPOSITORY)
    page.get_by_label("Repository visibility").select_option("private")
    page.get_by_label("GitHub token for this request").fill(TOKEN)
    page.get_by_role("button", name="Analyze repository").click()
    assert not calls
    expect(page.locator("[data-github-token]")).to_have_value(TOKEN)
    captured = []

    def fail(route):
        captured.append(route.request.post_data_json)
        # Even an upstream response that reflects a credential must not enter the DOM.
        route.fulfill(status=422, json={"detail": TOKEN})

    page.route("**/api/v1/private-repositories/runs", fail)
    page.locator("[data-private-consent]").check()
    page.get_by_role("button", name="Analyze repository").click()
    expect(page.locator("[data-repository-intake] [role=status]")).to_contain_text(
        "Private repository request failed"
    )
    assert captured == [{"repository_url": REPOSITORY, **ACCESS}]
    expect(page.locator("[data-github-token]")).to_have_value("")
    expect(page.locator("[data-private-consent]")).not_to_be_checked()
    assert TOKEN not in page.content() and TOKEN not in page.url
    assert page.evaluate("[localStorage.length, sessionStorage.length]") == [0, 0]
    supply_access(page)
    page.evaluate("dispatchEvent(new PageTransitionEvent('pagehide'))")
    expect(page.locator("[data-github-token]")).to_have_value("")
    supply_access(page)
    page.evaluate("dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))")
    expect(page.locator("[data-github-token]")).to_have_value("")
    supply_access(page)
    page.get_by_label("Repository visibility").select_option("public")
    expect(page.locator("[data-private-access]")).to_be_hidden()
    page.get_by_label("GitHub repository URL").fill("https://github.com/example/public")
    with page.expect_request("**/api/v1/runs") as request, page.expect_navigation():
        page.get_by_role("button", name="Analyze repository").click()
    assert request.value.post_data_json == {"repository_url": "https://github.com/example/public"}
    expect(page.locator("[data-private-run]")).to_have_count(0)


def test_private_analysis_compilation_setup_and_separate_execution_credentials(workspace):
    page, base, _, _, expect = workspace
    private_intake(page, base, expect)
    analyze = page.locator("[data-analyze-source]")
    analyze.click()
    expect(analyze).to_be_enabled()
    expect(page.locator("[data-private-consent]")).not_to_be_checked()
    supply_access(page)
    with page.expect_request("**/private-analysis") as request, page.expect_navigation():
        analyze.click()
    assert request.value.post_data_json == ACCESS
    page.locator("[name=case_select]").first.check()
    page.locator("[name=reviewed]").check()
    with page.expect_navigation():
        page.get_by_role("button", name="Create executable test run").click()
    expect(page.get_by_role("heading", name="Private repository", exact=True)).to_be_visible()
    supply_access(page)
    with page.expect_request("**/private-preflight") as request, page.expect_navigation():
        page.get_by_role("button", name="Check application setup", exact=True).click()
    assert request.value.post_data_json == ACCESS
    expect(page.get_by_text("sandbox_not_configured", exact=False)).to_be_visible()
    page.locator("[data-test-credentials] summary").click()
    bearer = page.locator("[data-api-bearer]").first
    bearer.fill("disposable-application-token")
    page.locator("[data-allow-test-credentials]").check()
    supply_access(page)
    captured = []

    def fail(route):
        captured.append(route.request.post_data_json)
        route.fulfill(status=500, json={"detail": TOKEN})

    page.route("**/private-executions", fail)
    page.get_by_role("button", name="Start isolated execution").click()
    expect(page.locator("[data-execution-run] [role=status]")).to_contain_text(
        "Execution request failed"
    )
    assert captured == [
        {
            **ACCESS,
            "test_credentials": {
                "allow_test_credentials": True,
                "values": {},
                "api_bearer": {
                    bearer.get_attribute("data-api-bearer"): "disposable-application-token"
                },
            },
        }
    ]
    expect(bearer).to_have_value("")
    expect(page.locator("[data-github-token]")).to_have_value("")
    assert TOKEN not in page.content()
    page.unroute("**/private-executions", fail)
    supply_access(page)
    with page.expect_request("**/private-executions") as request, page.expect_navigation():
        page.get_by_role("button", name="Start isolated execution").click()
    assert request.value.post_data_json == ACCESS
    expect(page.get_by_text("execution_not_configured", exact=False).first).to_be_visible()


def test_private_browser_discovery_redirect_busy_recovery_and_credential_free_cancel(workspace):
    page, base, app, _, expect = workspace
    private_intake(page, base, expect)
    run_id = UUID(page.url.rsplit("/", 1)[-1])
    store = app.state.run_plan_store
    draft = store.get(run_id).model_copy(update={"run_id": uuid4()})
    store.save(draft)
    received = []
    busy = True

    def discovery(route):
        received.append(route.request.post_data_json)
        if busy:
            route.fulfill(
                status=409, json={"detail": {"run_id": str(draft.run_id), "message": TOKEN}}
            )
        else:
            route.fulfill(status=202, json={"plan": {"run_id": str(draft.run_id)}, "attempt": {}})

    page.route("**/private-browser-discovery", discovery)
    supply_access(page)
    page.locator("[data-browser-plan] button").click()
    recovery = page.get_by_role("link", name="Open saved inspection and retry with a fresh token")
    expect(recovery).to_have_attribute("href", "/dashboard/runs/" + str(draft.run_id))
    assert TOKEN not in page.content()
    expect(page.locator("[data-github-token]")).to_have_value("")
    busy = False
    supply_access(page)
    with page.expect_navigation():
        page.locator("[data-browser-plan] button").click()
    assert received == [{**ACCESS, "selection": {"paths": ["/"]}}] * 2
    expect(page).to_have_url(base + "/dashboard/runs/" + str(draft.run_id))
    store.save_preflight(
        PreflightAttempt(
            attempt_id=uuid4(),
            run_id=draft.run_id,
            commit_sha=SHA,
            events=(PreflightEvent(phase="queued"),),
        )
    )
    store.save_execution(
        ExecutionAttempt(
            attempt_id=uuid4(),
            run_id=draft.run_id,
            commit_sha=SHA,
            status="running",
            events=(ExecutionEvent(phase="queued"),),
        )
    )
    page.reload()
    requests = []

    def cancel(route):
        requests.append(route.request.post_data)
        route.fulfill(status=409, json={"detail": TOKEN})

    page.route("**/executions/cancel", cancel)
    page.get_by_role("button", name="Cancel execution", exact=True).click()
    expect(page.locator("[data-execution-run] [role=status]")).to_contain_text(
        "Execution request failed"
    )
    assert requests == [None]
    assert TOKEN not in page.content()
    # Preserve entered access during cancellation; never send it to the cancel route.
    supply_access(page)
    page.get_by_role("button", name="Cancel execution", exact=True).click()
    expect(page.get_by_role("button", name="Cancel execution", exact=True)).to_be_enabled()
    assert requests == [None, None]
    expect(page.locator("[data-github-token]")).to_have_value(TOKEN)

    page.route("**/preflight/cancel", cancel)
    page.get_by_role("button", name="Cancel setup check", exact=True).click()
    expect(page.locator("[data-preflight-run] [role=status]")).to_contain_text(
        "Setup request failed"
    )
    assert requests == [None, None, None]
    expect(page.locator("[data-github-token]")).to_have_value(TOKEN)
