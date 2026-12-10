"""Browser workflow against real dashboard endpoints and bounded mock GitHub metadata."""

import os
import socket
import threading
import time
from uuid import UUID, uuid4

import httpx
import pytest
import uvicorn

from testatlas.config import Settings
from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
from testatlas.main import create_app

pytestmark = pytest.mark.skipif(
    os.environ.get("TESTATLAS_DASHBOARD_BROWSER") != "1",
    reason="Opt-in dashboard browser check required",
)


def test_repository_intake_filters_setup_queue_mobile_and_errors(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    sha = "a" * 40
    paths = ("app/page.tsx", "app/api/users/route.ts", "src/components/ProductCard.tsx")

    def handler(request):
        path = request.url.path
        if path == "/repos/example/shop":
            return httpx.Response(
                200,
                json=dict(
                    id=1,
                    name="shop",
                    full_name="example/shop",
                    html_url="https://github.com/example/shop",
                    default_branch="main",
                    private=False,
                    size=1,
                ),
            )
        if path.endswith("/commits"):
            return httpx.Response(200, json=[{"sha": sha}])
        if path.endswith("/contents"):
            return httpx.Response(200, json=[])
        if "/git/trees/" in path:
            return httpx.Response(
                200,
                json={
                    "sha": sha,
                    "truncated": False,
                    "tree": [{"path": p, "mode": "100644", "type": "blob"} for p in paths],
                },
            )
        return httpx.Response(404)

    app = create_app(
        settings=Settings(run_access_token="x" * 32, run_database_path=tmp_path / "runs.sqlite3"),
        github_transport=httpx.MockTransport(handler),
    )
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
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
                    http_credentials={"username": "testatlas", "password": "x" * 32},
                    viewport={"width": 1440, "height": 1000},
                )
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(base + "/")
                playwright.expect(page.get_by_text("Your first run starts here")).to_be_visible()
                page.get_by_label("GitHub repository URL").fill(
                    "https://github.com/example/missing"
                )
                page.get_by_role("button", name="Analyze repository").click()
                playwright.expect(
                    page.locator("[data-repository-intake] [role=status]")
                ).not_to_have_text("")
                playwright.expect(
                    page.get_by_role("button", name="Analyze repository")
                ).to_be_enabled()
                page.get_by_label("GitHub repository URL").fill("https://github.com/example/shop")
                page.get_by_role("button", name="Analyze repository").click()
                playwright.expect(
                    page.get_by_role("heading", name="example/shop", exact=True)
                ).to_be_visible()
                run_url = page.url
                page.get_by_label("Module type", exact=True).select_option("component")
                playwright.expect(page.locator("[data-inventory-row]:visible")).to_have_count(1)
                page.get_by_label("Find a module").fill("absent")
                playwright.expect(
                    page.get_by_text("No modules match your filters.")
                ).to_be_visible()
                page.get_by_label("Find a module").fill("")
                page.get_by_label("Module type", exact=True).select_option("all")
                playwright.expect(page.locator("[data-inventory-row]:visible")).to_have_count(3)
                page.get_by_role("button", name="Check application setup", exact=True).click()
                playwright.expect(
                    page.get_by_text("Reason: sandbox_not_configured.", exact=False)
                ).to_be_visible(timeout=15000)
                page.get_by_role("button", name="Queue saved tests without credentials").click()
                playwright.expect(
                    page.get_by_role("button", name="Request cancellation")
                ).to_be_visible()
                page.locator("[data-test-credentials] summary").click()
                password = page.locator("[data-api-bearer]").first
                password.fill("fixture-secret")
                # Idle refresh must preserve entered credentials rather than reload them away.
                page.wait_for_timeout(5500)
                assert password.input_value() == "fixture-secret"
                assert page.evaluate("localStorage.length === 0 && sessionStorage.length === 0")
                password.fill("")
                page.get_by_role("link", name="Queue & workers", exact=True).click()
                playwright.expect(
                    page.get_by_role("heading", name="Active queue requests")
                ).to_be_visible()
                page.get_by_role("button", name="Request cancellation").click()
                playwright.expect(page.get_by_text("No active queue requests.")).to_be_visible()
                page.goto(run_url)
                playwright.expect(
                    page.locator("[data-queue-run] p").filter(has_text="cancelled")
                ).to_be_visible()
                page.get_by_role("button", name="Start isolated execution").click()
                playwright.expect(
                    page.get_by_text("Reason: execution_not_configured.", exact=False)
                ).to_be_visible(timeout=15000)
                run_id = UUID(run_url.rsplit("/", 1)[-1])
                plan = app.state.run_plan_store.get(run_id)
                # Controlled terminal attempts exercise the real paginated history API and UI.
                for _ in range(25):
                    app.state.run_plan_store.save_execution(
                        ExecutionAttempt(
                            attempt_id=uuid4(),
                            run_id=run_id,
                            commit_sha=plan.inventory.commit_sha,
                            status="blocked",
                            reason_code="execution_not_configured",
                            cleanup_confirmed=True,
                            events=(ExecutionEvent(phase="queued"),),
                        )
                    )
                page.reload()
                page.get_by_role("button", name="Load older executions").click()
                playwright.expect(page.locator("[data-history-items] > li")).to_have_count(26)
                page.goto(base + "/dashboard/runs")
                page.get_by_label("Find a run").fill("absent")
                playwright.expect(page.get_by_text("No runs match your filters.")).to_be_visible()
                page.get_by_label("Find a run").fill("shop")
                page.get_by_label("Latest execution", exact=True).select_option("blocked")
                playwright.expect(page.locator("[data-run-row]:visible")).to_have_count(1)
                page.get_by_role("link", name="Queue & workers", exact=True).click()
                playwright.expect(
                    page.get_by_role("heading", name="Dispatch status")
                ).to_be_visible()
                page.get_by_role("link", name="Getting started", exact=True).click()
                playwright.expect(
                    page.get_by_role("heading", name="What is supported today?")
                ).to_be_visible()
                page.set_viewport_size({"width": 390, "height": 844})
                for url in (
                    base + "/dashboard/runs",
                    run_url,
                    base + "/dashboard/workers",
                    base + "/dashboard/guide",
                ):
                    page.goto(url)
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
                    playwright.expect(
                        page.get_by_role("navigation", name="Workspace", exact=True)
                    ).to_be_visible()
                assert page.locator("script:not([src])").count() == 0 and not errors
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(10)
        listener.close()
