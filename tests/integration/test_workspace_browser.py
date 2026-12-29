"""Browser workflow against real dashboard endpoints and bounded mock GitHub metadata."""

import os
import socket
import threading
import time
from datetime import timedelta
from uuid import UUID, uuid4

import httpx
import pytest
import uvicorn
from pg_fixtures import owner_for

from testatlas.config import Settings
from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
from testatlas.main import create_app

pytestmark = pytest.mark.skipif(
    os.environ.get("TESTATLAS_DASHBOARD_BROWSER") != "1",
    reason="Opt-in dashboard browser check required",
)


def test_repository_intake_filters_setup_queue_mobile_and_errors(
    tmp_path, launch_dashboard_browser
):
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
        settings=Settings(
            run_access_token="x" * 32, workspace_owner_id=owner_for(tmp_path / "workspace")
        ),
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
            browser = launch_dashboard_browser(p)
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
                page.set_viewport_size({"width": 320, "height": 844})
                page.keyboard.press("Tab")
                playwright.expect(page.get_by_role("link", name="Skip to content")).to_be_focused()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
                page.keyboard.press("Enter")
                playwright.expect(page.locator("#workspace-content")).to_be_focused()
                page.keyboard.press("Tab")
                playwright.expect(
                    page.get_by_role("link", name="View worker status")
                ).to_be_focused()
                page.set_viewport_size({"width": 1440, "height": 1000})
                page.get_by_role("link", name="Evidence storage", exact=True).click()
                storage = page.locator("[data-storage-policy]")
                apply = page.get_by_role("button", name="Apply storage limit", exact=True)
                apply.click()
                playwright.expect(storage.locator("[role=status]")).to_contain_text(
                    "authorize the change before applying"
                )
                assert app.state.run_plan_store.owner_id is not None
                assert page.request.get(base + "/api/v1/evidence-storage").json()["revision"] == 0
                page.get_by_role("button", name="Use 100 MiB", exact=True).click()
                playwright.expect(
                    page.get_by_label("Evidence storage limit (bytes)")
                ).to_have_value("104857600")
                storage.locator("[name=reviewed]").check()
                with page.expect_navigation():
                    apply.click()
                playwright.expect(storage.locator("[data-storage-revision]")).to_have_text("1")
                assert (
                    page.request.post(
                        base + "/api/v1/evidence-storage",
                        data={"limit_bytes": 209715200, "expected_revision": 1},
                    ).status
                    == 200
                )
                storage.locator("[name=reviewed]").check()
                apply.click()
                playwright.expect(storage.locator("[role=status]")).to_contain_text(
                    "Policy changed elsewhere"
                )
                playwright.expect(apply).to_be_disabled()
                with page.expect_navigation():
                    page.get_by_role("button", name="Refresh status", exact=True).click()
                playwright.expect(
                    page.get_by_label("Evidence storage limit (bytes)")
                ).to_have_value("209715200")
                playwright.expect(storage.locator("[name=reviewed]")).not_to_be_checked()
                storage.locator("[name=reviewed]").check()
                page.evaluate(
                    "dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))"
                )
                playwright.expect(storage.locator("[name=reviewed]")).not_to_be_checked()
                page.get_by_role("button", name="Use 1 GiB", exact=True).click()
                storage.locator("[name=reviewed]").check()
                page.get_by_label("Evidence storage limit (bytes)").fill("104857600")
                playwright.expect(storage.locator("[name=reviewed]")).not_to_be_checked()
                marker = "private-storage-error-value"
                page.route(
                    "**/api/v1/evidence-storage",
                    lambda route: route.fulfill(status=500, json={"detail": marker}),
                )
                storage.locator("[name=reviewed]").check()
                apply.click()
                playwright.expect(storage.locator("[role=status]")).to_contain_text(
                    "Storage update could not be confirmed"
                )
                playwright.expect(storage.locator("[name=reviewed]")).not_to_be_checked()
                assert marker not in page.content()
                assert page.request.get(base + "/api/v1/evidence-storage").json()["revision"] == 2
                page.unroute("**/api/v1/evidence-storage")
                page.evaluate(
                    "document.querySelector('[data-storage-policy]').dataset.revision = "
                    "'9007199254740992'"
                )
                storage.locator("[name=reviewed]").check()
                apply.click()
                playwright.expect(storage.locator("[role=status]")).to_contain_text(
                    "cannot be edited safely"
                )
                assert page.request.get(base + "/api/v1/evidence-storage").json()["revision"] == 2
                page.get_by_role("link", name="Runs & repositories", exact=True).click()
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
                page.set_viewport_size({"width": 390, "height": 844})
                graph = page.get_by_role("region", name="UI and API module results", exact=True)
                playwright.expect(graph).to_have_attribute("tabindex", "0")
                graph.focus()
                playwright.expect(graph).to_be_focused()
                page.keyboard.press("ArrowRight")
                page.wait_for_function(
                    "() => document.querySelector('[aria-label=\"UI and API module results\"]')"
                    ".scrollLeft > 0"
                )
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
                page.set_viewport_size({"width": 1440, "height": 1000})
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
                more = page.get_by_role("button", name="Load older executions")
                history_status = page.locator("[data-history-status]")
                history_route = "**/executions?before=*"
                tail = page.request.get(
                    base
                    + f"/api/v1/runs/{run_id}/executions?before="
                    + more.get_attribute("data-before")
                ).json()
                assert len(tail["items"]) == 6
                marker = "private-history-error-value"
                page.route(
                    history_route, lambda route: route.fulfill(status=500, json={"detail": marker})
                )
                more.focus()
                page.keyboard.press("Enter")
                playwright.expect(history_status).to_contain_text(
                    "Older executions could not be loaded"
                )
                playwright.expect(more).to_be_focused()
                playwright.expect(page.locator("[data-history-items] > li")).to_have_count(20)
                assert marker not in page.content()
                page.unroute(history_route)
                page.route(
                    history_route,
                    lambda route: route.fulfill(
                        status=200,
                        json={
                            "items": [tail["items"][0], {"execution": {"attempt_id": "invalid"}}],
                            "next_before": None,
                        },
                    ),
                )
                page.keyboard.press("Enter")
                playwright.expect(history_status).to_contain_text(
                    "Older executions could not be loaded"
                )
                playwright.expect(more).to_be_focused()
                playwright.expect(page.locator("[data-history-items] > li")).to_have_count(20)
                page.unroute(history_route)
                page.route(
                    history_route,
                    lambda route: route.fulfill(
                        status=200,
                        json={
                            "items": [],
                            "next_before": None,
                        },
                    ),
                )
                page.keyboard.press("Enter")
                playwright.expect(history_status).to_have_text("No older executions.")
                playwright.expect(history_status).to_be_focused()
                playwright.expect(more).to_be_hidden()
                page.unroute(history_route)
                page.reload()
                pending = []
                page.evaluate("window.testHistoryHeld = false")

                def hold_history(route):
                    pending.append(route)
                    page.evaluate("window.testHistoryHeld = true")

                page.route(history_route, hold_history)
                more.focus()
                page.keyboard.press("Enter")
                page.wait_for_function("() => window.testHistoryHeld === true")
                module_search = page.get_by_label("Find a module")
                module_search.focus()
                pending[0].fulfill(status=200, json=tail)
                playwright.expect(page.locator("[data-history-items] > li")).to_have_count(26)
                playwright.expect(module_search).to_be_focused()
                page.unroute(history_route)
                page.reload()
                more.focus()
                page.keyboard.press("Enter")
                playwright.expect(page.locator("[data-history-items] > li")).to_have_count(26)
                playwright.expect(
                    page.locator("[data-history-items] > li").nth(20).locator("a").first
                ).to_be_focused()
                page.goto(base + "/dashboard/runs")
                page.get_by_label("Find a run").fill("absent")
                playwright.expect(page.get_by_text("No runs match your filters.")).to_be_visible()
                page.get_by_label("Find a run").fill("shop")
                page.get_by_label("Latest execution", exact=True).select_option("blocked")
                playwright.expect(page.locator("[data-run-row]:visible")).to_have_count(1)
                for number in range(1, 61):
                    archived = plan.model_copy(
                        update={
                            "run_id": UUID(int=number),
                            "created_at": plan.created_at - timedelta(days=1),
                            "repository_access": "private" if number == 1 else "public",
                            "inventory": plan.inventory.model_copy(
                                update={
                                    "repository": "example/archived-private"
                                    if number == 1
                                    else "example/archive",
                                }
                            ),
                        }
                    )
                    app.state.run_plan_store.save(archived)
                page.goto(base + "/dashboard/runs")
                playwright.expect(page.locator("[data-run-row]")).to_have_count(50)
                page.get_by_label("Find a run").fill("archive")
                page.get_by_role("link", name="Older saved runs", exact=True).click()
                older_url = page.url
                playwright.expect(page.locator("[data-run-row]")).to_have_count(11)
                playwright.expect(page.get_by_label("Find a run")).to_have_value("")
                playwright.expect(
                    page.get_by_role("link", name="Older saved runs", exact=True)
                ).to_have_count(0)
                page.get_by_label("Find a run").fill("archived-private")
                playwright.expect(page.locator("[data-run-row]:visible")).to_have_count(1)
                page.get_by_role("link", name="example/archived-private", exact=True).click()
                assert page.url.endswith("/dashboard/runs/" + str(UUID(int=1)))
                page.goto(older_url)
                page.set_viewport_size({"width": 390, "height": 844})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
                page.get_by_role("link", name="Back to latest runs", exact=True).click()
                playwright.expect(page.locator("[data-run-row]")).to_have_count(50)
                playwright.expect(page.get_by_label("Find a run")).to_have_value("")
                page.set_viewport_size({"width": 1440, "height": 1000})
                page.get_by_role("link", name="Queue & workers", exact=True).click()
                playwright.expect(
                    page.get_by_role("heading", name="Dispatch status")
                ).to_be_visible()
                playwright.expect(
                    page.get_by_role("heading", name="Workspace diagnostics", exact=True)
                ).to_be_visible()
                playwright.expect(page.locator("[data-workspace-status]")).to_contain_text(
                    "Runtime readiness has not been verified"
                )
                page.get_by_role("link", name="Getting started", exact=True).click()
                playwright.expect(
                    page.get_by_role("heading", name="What is supported today?")
                ).to_be_visible()
                page.set_viewport_size({"width": 390, "height": 844})
                for url in (
                    base + "/dashboard/runs",
                    older_url,
                    run_url,
                    base + "/dashboard/workers",
                    base + "/dashboard/storage",
                    base + "/dashboard/guide",
                ):
                    page.goto(url)
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
                    playwright.expect(
                        page.get_by_role("navigation", name="Workspace", exact=True)
                    ).to_be_visible()
                assert page.locator("script:not([src])").count() == 0 and not errors
                page.clock.install()
                page.goto(base + "/dashboard/workers")
                navigation = page.get_by_role("link", name="Runs & repositories", exact=True)
                navigation.focus()
                page.evaluate("window.keyboardPollSentinel = true")
                page.clock.fast_forward(6000)
                playwright.expect(navigation).to_be_focused()
                assert page.evaluate("window.keyboardPollSentinel === true")
                refresh = page.get_by_role("button", name="Refresh status", exact=True)
                refresh.focus()
                page.clock.fast_forward(3500)
                playwright.expect(refresh).to_be_focused()
                assert page.evaluate("window.keyboardPollSentinel === true") and not errors
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(10)
        listener.close()


def test_evidence_link_downloads_without_admin_credentials_or_token_in_server_urls(
    tmp_path, launch_dashboard_browser
):
    import json
    from hashlib import sha256
    from pathlib import Path

    from testatlas.domain.execution import StoredArtifact
    from testatlas.domain.execution import TestOutcome as Outcome
    from testatlas.domain.modules import discover_repository_modules
    from testatlas.domain.repository import GitHubRepositoryRef
    from testatlas.domain.setup import RepositorySetupPlan
    from testatlas.services.smoke_suite import build_run_plan

    playwright = pytest.importorskip("playwright.sync_api")
    app = create_app(
        settings=Settings(
            run_access_token="x" * 32,
            artifact_link_secret="s" * 48,
            workspace_owner_id=owner_for(tmp_path / "links-workspace"),
        ),
        github_transport=httpx.MockTransport(lambda request: httpx.Response(404)),
    )
    server_requests = []

    @app.middleware("http")
    async def record_url(request, call_next):
        server_requests.append((str(request.url), request.headers.get("referer")))
        return await call_next(request)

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
        plan = build_run_plan(
            uuid4(),
            discover_repository_modules(
                GitHubRepositoryRef("example", "fixture"), "a" * 40, ("app/api/users/route.ts",)
            ),
            RepositorySetupPlan(status="ready", commit_sha="a" * 40),
        )
        body = b'{"fixture":"private-evidence"}'
        artifact = StoredArtifact(
            artifact_id="a" * 32,
            relative_path=plan.tests[0].test_id + "/observation.json",
            media_type="application/json",
            size_bytes=len(body),
            sha256=sha256(body).hexdigest(),
        )
        attempt = ExecutionAttempt(
            attempt_id=uuid4(),
            run_id=plan.run_id,
            commit_sha=plan.inventory.commit_sha,
            status="failed",
            reason_code="tests_not_passed",
            cleanup_confirmed=True,
            events=(ExecutionEvent(phase="collecting"),),
            outcomes=(
                Outcome(
                    test_id=plan.tests[0].test_id,
                    status="failed",
                    actual_http_status=500,
                    error_code="assertion_failed",
                    duration_ms=1,
                ),
            ),
            artifacts=(artifact,),
        )
        app.state.run_plan_store.save(plan)
        app.state.run_plan_store.save_execution(attempt, ((artifact, body),))
        path = (
            f"/api/v1/runs/{plan.run_id}/executions/{attempt.attempt_id}/artifacts/"
            f"{artifact.artifact_id}"
        )
        with httpx.Client(base_url=base, trust_env=False) as client:
            issued = client.post(path + "/link", json={}, auth=("testatlas", "x" * 32))
            assert issued.status_code == 200
            link = issued.json()["download_url"]
        token = link.split("#grant=", 1)[1]
        with playwright.sync_playwright() as p:
            browser = launch_dashboard_browser(p)
            try:
                context = browser.new_context(accept_downloads=True)  # No owner credentials.
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(base + link)
                playwright.expect(
                    page.get_by_role("button", name="Download evidence")
                ).to_be_enabled()
                playwright.expect(page).to_have_url(base + "/evidence-download")
                assert token not in json.dumps(context.storage_state())
                assert page.evaluate("sessionStorage.length + localStorage.length") == 0
                with page.expect_download() as event:
                    page.get_by_role("button", name="Download evidence").click()
                download = event.value
                assert Path(download.path()).read_bytes() == body
                assert download.suggested_filename.endswith("-observation.json")
                playwright.expect(page.get_by_role("status")).to_have_text(
                    "Evidence download started."
                )
                assert all(
                    token not in url and token not in (referer or "")
                    for url, referer in server_requests
                )
                # Same-document fragment navigation must initialize a fresh page action too.
                page.goto(base + link)
                with page.expect_download() as repeated:
                    page.get_by_role("button", name="Download evidence").click()
                assert Path(repeated.value.path()).read_bytes() == body
                with httpx.Client(base_url=base, trust_env=False) as owner:
                    revoke = owner.post(
                        path + "/links/" + issued.json()["link_id"] + "/revoke",
                        auth=("testatlas", "x" * 32),
                    )
                    assert revoke.status_code == 200
                    fresh = owner.post(path + "/link", json={}, auth=("testatlas", "x" * 32))
                    assert fresh.status_code == 200
                page.goto(base + link)
                page.get_by_role("button", name="Download evidence").click()
                playwright.expect(page.get_by_role("status")).to_have_text(
                    "Evidence link is invalid, expired, or unavailable."
                )
                page.goto(base + fresh.json()["download_url"])
                with page.expect_download() as fresh_download:
                    page.get_by_role("button", name="Download evidence").click()
                assert Path(fresh_download.value.path()).read_bytes() == body
                app.state.artifact_grants.clock = lambda: time.time() + 301
                page.goto(base + fresh.json()["download_url"])
                page.get_by_role("button", name="Download evidence").click()
                playwright.expect(page.get_by_role("status")).to_have_text(
                    "Evidence link is invalid, expired, or unavailable."
                )
                page.goto(base + "/evidence-download#grant=invalid")
                playwright.expect(
                    page.get_by_role("button", name="Download evidence")
                ).to_be_disabled()
                playwright.expect(page.get_by_role("status")).to_have_text(
                    "Evidence link is invalid or expired."
                )
                assert not errors
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(10)
        listener.close()
