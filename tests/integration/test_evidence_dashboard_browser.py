"""Owner evidence controls against actual issuance, history, revocation and download APIs."""

import os
import socket
import threading
import time
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import uuid4

import httpx
import pytest
import uvicorn
from pg_fixtures import owner_for

from testatlas.config import Settings
from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent, StoredArtifact
from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.domain.setup import RepositorySetupPlan
from testatlas.main import create_app
from testatlas.services.evidence_retention import EvidenceRetention
from testatlas.services.smoke_suite import build_run_plan

pytestmark = pytest.mark.skipif(
    os.environ.get("TESTATLAS_DASHBOARD_BROWSER") != "1",
    reason="Opt-in dashboard browser check required",
)


@pytest.fixture
def evidence_workspace(tmp_path, launch_dashboard_browser):
    playwright = pytest.importorskip("playwright.sync_api")
    app = create_app(
        settings=Settings(
            run_access_token="x" * 32,
            artifact_link_secret="s" * 48,
            workspace_owner_id=owner_for(tmp_path / "evidence-workspace"),
        ),
        github_transport=httpx.MockTransport(lambda request: httpx.Response(404)),
    )
    urls = []

    @app.middleware("http")
    async def capture_url(request, call_next):
        urls.append((str(request.url), request.headers.get("referer", "")))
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
        body = b'{"fixture":"evidence"}'
        artifacts = tuple(
            StoredArtifact(
                artifact_id=character * 32,
                relative_path=plan.tests[0].test_id + "/" + name,
                media_type="application/json",
                size_bytes=len(body),
                sha256=sha256(body).hexdigest(),
            )
            for character, name in (("a", "observation.json"), ("b", "extra.json"))
        )
        old = datetime.now(UTC) - timedelta(days=40)
        attempt = ExecutionAttempt(
            attempt_id=uuid4(),
            run_id=plan.run_id,
            commit_sha=plan.inventory.commit_sha,
            status="failed",
            reason_code="tests_not_passed",
            cleanup_confirmed=True,
            events=(ExecutionEvent(phase="collecting", occurred_at=old),),
            artifacts=artifacts,
        )
        store = app.state.run_plan_store
        store.save(plan)
        store.save_execution(attempt, tuple((artifact, body) for artifact in artifacts))
        with store._connect() as db:
            db.execute("UPDATE evidence_retention_clocks SET saved_at=%s", (old.isoformat(),))
        root = (
            f"/api/v1/runs/{plan.run_id}/executions/{attempt.attempt_id}/artifacts/"
            + artifacts[0].artifact_id
        )
        with playwright.sync_playwright() as p:
            browser = launch_dashboard_browser(p)
            owner = browser.new_context(
                http_credentials={"username": "testatlas", "password": "x" * 32}
            )
            guest = p.request.new_context(base_url=base)
            page = owner.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(base + f"/dashboard/runs/{plan.run_id}")
            try:
                yield page, guest, app, attempt, root, base, body, urls, playwright.expect
                assert not errors
            finally:
                guest.dispose()
                browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()


def open_controls(page, expect):
    panel = page.locator("[data-evidence-links]").first
    panel.locator("summary").click()
    expect(panel.locator("[role=status]")).to_have_text("Link history refreshed.")
    return panel


def issue(panel, expect, seconds="60"):
    panel.get_by_label("Link lifetime").select_option(seconds)
    panel.locator("[name=share_evidence]").check()
    panel.get_by_role("button", name="Create temporary download link").click()
    expect(panel.locator("[data-issued-link]")).to_be_visible()
    expect(panel.get_by_role("button", name="Create temporary download link")).to_be_enabled()
    return panel.locator("[data-link-value]").input_value()


def redeem(guest, link):
    return guest.post(
        "/api/v1/evidence-downloads",
        headers={"Authorization": "Bearer " + link.split("#grant=", 1)[1]},
    )


def test_owner_consent_creation_independent_revocation_and_ephemeral_links(evidence_workspace):
    page, guest, app, _, root, base, body, urls, expect = evidence_workspace
    with app.state.run_plan_store._connect() as db:
        assert db.execute("SELECT count(*) FROM artifact_links").fetchone()[0] == 0
    panel = open_controls(page, expect)
    panel.get_by_role("button", name="Create temporary download link").click()
    expect(panel.locator("[data-issued-link]")).to_be_hidden()
    assert page.request.get(base + root + "/links").json()["links"] == []
    page.evaluate("""window.copiedLinks = []; Object.defineProperty(navigator, 'clipboard', {
      value: {writeText: async value => window.copiedLinks.push(value)}, configurable: true});""")
    first = issue(panel, expect)
    first_id = page.request.get(base + root + "/links").json()["links"][0]["link_id"]
    assert page.evaluate("window.copiedLinks") == []
    panel.get_by_role("button", name="Copy link", exact=True).click()
    expect(panel.locator("[role=status]")).to_contain_text("Link copied")
    assert page.evaluate("window.copiedLinks") == [first]
    assert first.startswith(base + "/evidence-download#grant=")
    assert redeem(guest, first).body() == body
    second = issue(panel, expect)
    assert first != second
    history = page.request.get(base + root + "/links").json()["links"]
    second_id = next(item["link_id"] for item in history if item["link_id"] != first_id)
    expect(panel.locator("[data-issued-link-id]")).to_have_text("Link ID: " + second_id)
    panel.locator(f'[data-link-id="{first_id}"] button').click()
    expect(panel.locator(f'[data-link-id="{first_id}"]')).to_contain_text("revoked")
    assert redeem(guest, first).status == 401 and redeem(guest, second).status == 200
    expect(panel.locator("[data-link-value]")).to_have_value(second)
    panel.locator(f'[data-link-id="{second_id}"] button').click()
    expect(panel.locator("[data-issued-link]")).to_be_hidden()
    assert redeem(guest, second).status == 401
    assert page.request.get(base + root).body() == body
    assert page.evaluate("[localStorage.length, sessionStorage.length]") == [0, 0]
    assert all("#grant=" not in url + referer for url, referer in urls)
    assert "#grant=" not in page.url
    issue(panel, expect)
    panel.get_by_role("button", name="Hide link", exact=True).click()
    expect(panel.locator("[data-link-value]")).to_have_value("")
    issue(panel, expect)
    panel.locator("summary").click()
    expect(panel.locator("[data-link-value]")).to_have_value("")
    panel.locator("summary").click()
    issue(panel, expect)
    page.evaluate("dispatchEvent(new PageTransitionEvent('pagehide'))")
    expect(panel.locator("[data-link-value]")).to_have_value("")
    issue(panel, expect)
    page.evaluate("dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))")
    expect(panel.locator("[data-link-value]")).to_have_value("")
    page.clock.install()
    issue(panel, expect, "30")
    page.clock.fast_forward(31000)
    expect(panel.locator("[data-issued-link]")).to_be_hidden()
    expect(panel.locator("[role=status]")).to_contain_text("expired")


def test_history_pagination_scope_retention_and_disabled_signing(evidence_workspace):
    page, guest, app, attempt, root, base, _, _, expect = evidence_workspace
    for _ in range(51):
        assert page.request.post(base + root + "/link", data={}).status == 200
    panel = open_controls(page, expect)
    expect(panel.locator("[data-link-id]")).to_have_count(50)
    panel.get_by_role("button", name="Load older links").click()
    expect(panel.locator("[data-link-id]")).to_have_count(51)
    expect(panel.get_by_role("button", name="Load older links")).to_be_hidden()
    other = page.locator("[data-evidence-links]").nth(1)
    other.locator("summary").click()
    expect(other.locator("[data-link-history]")).to_contain_text("No links have been issued")
    retention = EvidenceRetention(app.state.run_plan_store)
    retention.apply(attempt.attempt_id, retention.preview(attempt.attempt_id)["proof_digest"])
    app.state.artifact_grants = None
    page.reload()
    panel = open_controls(page, expect)
    expect(panel.locator("[data-evidence-issue]")).to_have_count(0)
    expect(panel).to_contain_text("evidence expired under retention")
    row = panel.locator("[data-link-id]").first
    link_id = row.get_attribute("data-link-id")
    row.get_by_role("button", name="Revoke link", exact=True).click()
    expect(panel.locator(f'[data-link-id="{link_id}"]')).to_contain_text("revoked")
    assert page.request.get(base + root).status == 410
    assert guest.get(base + root + "/links").status == 401
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), page.evaluate(
        """[...document.querySelectorAll('body *')].filter(element =>
        element.getBoundingClientRect().right > innerWidth + 1).slice(0, 15).map(element =>
        ({tag:element.tagName, className:element.className,
          width:element.getBoundingClientRect().width}))"""
    )


def test_older_attempt_controls_and_expired_comparison_links(evidence_workspace):
    page, guest, app, attempt, root, base, body, _, expect = evidence_workspace
    store = app.state.run_plan_store
    latest = attempt.model_copy(update={"attempt_id": uuid4()})
    store.save_execution(latest, tuple((artifact, body) for artifact in latest.artifacts))
    path = f"/dashboard/runs/{attempt.run_id}/executions/{attempt.attempt_id}"
    page.goto(base + path)
    expect(page.get_by_role("heading", name="Execution snapshot and comparison")).to_be_visible()
    panel = open_controls(page, expect)
    expect(panel).to_have_attribute("data-artifact-root", root)
    # Viewing an older execution never silently uses the latest attempt's bytes or links.
    link = issue(panel, expect)
    assert redeem(guest, link).body() == body
    link_id = page.request.get(base + root + "/links").json()["links"][0]["link_id"]
    latest_root = root.replace(str(attempt.attempt_id), str(latest.attempt_id))
    assert page.request.get(base + latest_root + "/links").json()["links"] == []
    retention = EvidenceRetention(store)
    retention.apply(attempt.attempt_id, retention.preview(attempt.attempt_id)["proof_digest"])
    page.reload()
    expect(page.locator("[data-evidence-inventory]")).to_contain_text(
        "Evidence files expired under retention"
    )
    expect(page.locator(f'a[href="{root}"]')).to_have_count(0)
    panel = open_controls(page, expect)
    expect(panel.locator("[data-evidence-issue]")).to_have_count(0)
    row = panel.locator(f'[data-link-id="{link_id}"]')
    row.get_by_role("button", name="Revoke link", exact=True).click()
    expect(panel.locator(f'[data-link-id="{link_id}"]')).to_contain_text("revoked")
    assert redeem(guest, link).status == 401
    assert page.request.get(base + root).status == 410
    assert page.request.get(base + latest_root).body() == body
    page.goto(
        base + f"/dashboard/runs/{attempt.run_id}/executions/{latest.attempt_id}"
        f"?baseline_attempt_id={attempt.attempt_id}"
    )
    expect(page.get_by_text("Baseline evidence files expired", exact=False)).to_be_visible()
    expect(page.locator(f'a[href="{root}"]')).to_have_count(0)
    expect(page.locator(f'a[href="{latest_root}"]').first).to_be_visible()
    assert page.request.get(base + root + "/links").json()["links"][0]["status"] == "revoked"
    assert page.evaluate("[localStorage.length, sessionStorage.length]") == [0, 0]
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


def test_issue_errors_do_not_render_response_secrets_or_external_urls(evidence_workspace):
    page, _, _, _, root, base, _, _, expect = evidence_workspace
    panel = open_controls(page, expect)
    secret = "response-only-sensitive-value"
    page.route(
        "**/artifacts/*/link", lambda route: route.fulfill(status=500, json={"detail": secret})
    )
    panel.locator("[name=share_evidence]").check()
    panel.get_by_role("button", name="Create temporary download link").click()
    expect(panel.locator("[role=status]")).to_contain_text("could not be confirmed")
    assert secret not in page.content()
    expect(panel.locator("[name=share_evidence]")).not_to_be_checked()
    page.unroute("**/artifacts/*/link")
    page.route(
        "**/artifacts/*/link",
        lambda route: route.fulfill(
            status=200,
            json={
                "download_url": "https://outside.example/#grant=" + secret,
                "link_id": "a" * 32,
                "expires_at": "2030-01-01T00:00:00Z",
            },
        ),
    )
    panel.locator("[name=share_evidence]").check()
    panel.get_by_role("button", name="Create temporary download link").click()
    expect(panel.get_by_role("button", name="Create temporary download link")).to_be_enabled()
    expect(panel.locator("[data-issued-link]")).to_be_hidden()
    assert secret not in page.content()
    page.unroute("**/artifacts/*/link")
    panel.get_by_role("button", name="Refresh link history").click()
    expect(panel.locator("[role=status]")).to_have_text("Link history refreshed.")
    assert page.request.get(base + root + "/links").json()["links"] == []

    pending = []
    page.route("**/artifacts/*/link", lambda route: pending.append(route))
    panel.locator("[name=share_evidence]").check()
    panel.get_by_role("button", name="Create temporary download link").click()
    expect(panel).to_have_attribute("aria-busy", "true")
    panel.locator("summary").click()
    assert len(pending) == 1
    pending[0].fulfill(
        status=200,
        json={
            "download_url": "/evidence-download#grant=" + secret,
            "link_id": "c" * 32,
            "expires_at": (datetime.now(UTC) + timedelta(seconds=60)).isoformat(),
        },
    )
    expect(panel).not_to_have_attribute("aria-busy", "true")
    panel.locator("summary").click()
    expect(panel.locator("[data-issued-link]")).to_be_hidden()
    expect(panel.locator("[data-link-value]")).to_have_value("")


def test_execution_report_download_opens_offline_without_network(evidence_workspace, tmp_path):
    page, guest, app, attempt, root, base, body, urls, expect = evidence_workspace
    store = app.state.run_plan_store
    plan = store.get(attempt.run_id)
    hostile_title = (
        '<script src="https://example.invalid/report.js">window.reportInjected=1</script>'
    )
    plan = plan.model_copy(
        update={
            "run_id": uuid4(),
            "tests": tuple(case.model_copy(update={"title": hostile_title}) for case in plan.tests),
        }
    )
    attempt = attempt.model_copy(update={"run_id": plan.run_id, "attempt_id": uuid4()})
    store.save(plan)
    store.save_execution(attempt)
    root = f"/dashboard/runs/{plan.run_id}"
    endpoint = f"/api/v1/runs/{attempt.run_id}/executions/{attempt.attempt_id}/report"
    assert guest.get(base + endpoint).status == 401
    for route in (root, root + f"/executions/{attempt.attempt_id}"):
        page.goto(base + route)
        with page.expect_download() as pending:
            page.get_by_role("link", name="Download execution report", exact=True).click()
            expect(page.locator("[data-report-status]")).to_have_text("Report download started.")
        download = pending.value
        assert download.suggested_filename == (
            f"testatlas-{attempt.run_id}-{attempt.attempt_id}.html"
        )
        destination = tmp_path / download.suggested_filename
        download.save_as(destination)
        text = destination.read_text()
        assert body.decode() not in text and "grant=" not in text
        offline = page.context.new_page()
        requests = []
        offline.on("request", lambda request, captured=requests: captured.append(request.url))
        offline.goto(destination.as_uri())
        expect(offline.get_by_role("heading", name="TestAtlas execution report")).to_be_visible()
        expect(offline.locator("dd").filter(has_text=str(attempt.attempt_id))).to_have_count(1)
        expect(offline.get_by_role("table", name="Recorded evidence metadata")).to_be_visible()
        expect(offline.get_by_text(hostile_title, exact=True)).to_have_count(len(plan.tests))
        assert offline.evaluate("() => window.reportInjected === undefined")
        assert offline.locator("script,img,link,iframe").count() == 0
        assert not [url for url in requests if url.startswith(("http:", "https:"))]
        assert offline.evaluate("() => document.styleSheets.length") == 1
        offline.close()
        expect(page.locator("[data-report-status]")).to_have_text("Report download started.")
    for status, content in ((503, "private-report-error"), (200, "x" * (2 * 1024 * 1024 + 1))):
        page.route(
            "**" + endpoint,
            lambda route, _request, code=status, body=content: route.fulfill(
                status=code, content_type="text/html", body=body
            ),
        )
        page.get_by_role("link", name="Download execution report", exact=True).click()
        expect(page.locator("[data-report-status]")).to_have_text(
            "Report download unavailable. Refresh and try again."
        )
        assert "private-report-error" not in page.locator("body").inner_text()
        expect(page.get_by_role("link", name="Download execution report")).not_to_have_attribute(
            "aria-disabled", "true"
        )
        page.unroute("**" + endpoint)
