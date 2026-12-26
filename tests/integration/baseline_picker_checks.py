"""Shared three-engine regression checks for the real comparison-page picker."""

from copy import deepcopy
from uuid import uuid4


def check_baseline_picker(page, plan, baseline, current, playwright, token):
    expect = playwright.expect
    origin = page.url.split("/dashboard/", 1)[0]
    url = f"{origin}/api/v1/runs/{plan.run_id}/executions"
    runs_url = origin + "/api/v1/runs"
    history = page.request.get(url).json()
    plans = page.request.get(runs_url).json()
    row = next(
        item
        for item in history["items"]
        if item["execution"]["attempt_id"] == str(baseline.attempt_id)
    )
    good = {"items": [row], "next_before": None}
    run = page.get_by_label("Saved baseline run", exact=True)
    attempt = page.get_by_label("Saved baseline execution", exact=True)
    run_id = page.get_by_label("Baseline run ID", exact=True)
    attempt_id = page.get_by_label("Baseline attempt ID", exact=True)
    status = page.locator("[data-baseline-status]")
    options = page.locator("[data-baseline-options]")

    # Clearing a selected baseline must not leave submittable stale exact IDs.
    run.select_option("")
    expect(run_id).to_have_value("")
    expect(attempt_id).to_have_value("")
    expect(attempt).to_be_disabled()
    assert not attempt_id.evaluate("node => node.checkValidity()")

    reply = {"body": good, "status": 200}

    def respond(route):
        route.fulfill(status=reply["status"], json=reply["body"])

    page.route(url, respond)
    wrong_run = deepcopy(row)
    wrong_run["execution"]["run_id"] = str(uuid4())
    bad_status = deepcopy(row)
    bad_status["execution"]["status"] = "do-not-display-baseline-detail"
    bad_time = deepcopy(row)
    bad_time["execution"]["started_at"] = "not-a-date"
    invalid = (
        {"items": [row, wrong_run], "next_before": None},
        {"items": [row, row], "next_before": None},
        {"items": [bad_status], "next_before": None},
        {"items": [bad_time], "next_before": None},
        {"items": [row], "next_before": str(uuid4())},
        {"items": [row] * 21, "next_before": None},
        {"items": "do-not-display-baseline-detail", "next_before": None},
    )
    for payload in invalid:
        reply["body"] = payload
        run.select_option("")
        run.select_option(str(plan.run_id))
        expect(status).to_contain_text("Saved executions could not be loaded")
        expect(attempt).to_be_disabled()
        expect(attempt.locator("option")).to_have_count(1)
        expect(attempt_id).to_have_value("")
        expect(options).to_have_attribute("aria-busy", "false")
        assert "do-not-display-baseline-detail" not in page.content()
    reply.update(status=503, body={"detail": "do-not-display-baseline-detail"})
    run.select_option("")
    run.select_option(str(plan.run_id))
    expect(status).to_contain_text("Saved executions could not be loaded")
    assert "do-not-display-baseline-detail" not in page.content()

    reply.update(status=200, body={"items": [], "next_before": None})
    run.select_option("")
    run.select_option(str(plan.run_id))
    expect(status).to_contain_text("No eligible executions")
    expect(attempt).to_be_disabled()
    running = deepcopy(row)
    running["execution"].update(attempt_id=str(uuid4()), status="running")
    current_row = next(
        item
        for item in history["items"]
        if item["execution"]["attempt_id"] == str(current.attempt_id)
    )
    reply["body"] = {"items": [current_row, running, row], "next_before": None}
    run.select_option("")
    run.select_option(str(plan.run_id))
    expect(status).to_contain_text("1 eligible execution loaded")
    expect(attempt.locator("option")).to_have_count(2)
    attempt.select_option(str(baseline.attempt_id))
    expect(attempt_id).to_have_value(str(baseline.attempt_id))
    page.unroute(url, respond)

    # Manual editing invalidates an in-flight picker response without stealing focus.
    pending = []

    def hold(route):
        pending.append(route)

    page.route(url, hold)
    # A superseded request cannot replace a newer successful selection.
    run.select_option("")
    with page.expect_request(url):
        run.select_option(str(plan.run_id))
    run.select_option("")
    with page.expect_request(url):
        run.select_option(str(plan.run_id))
    expect(options).to_have_attribute("aria-busy", "true")
    assert len(pending) == 2
    with page.expect_response(url):
        pending.pop().fulfill(json=good)
    expect(status).to_contain_text("1 eligible execution loaded")
    attempt.select_option(str(baseline.attempt_id))
    with page.expect_response(url) as old:
        pending.pop().fulfill(json={"items": [], "next_before": None})
    old.value.finished()
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    expect(status).to_contain_text("Baseline selected")
    expect(attempt_id).to_have_value(str(baseline.attempt_id))

    run.select_option("")
    with page.expect_request(url):
        run.select_option(str(plan.run_id))
    expect(options).to_have_attribute("aria-busy", "true")
    assert len(pending) == 1
    run_id.fill(str(plan.run_id))
    attempt_id.fill(str(baseline.attempt_id))
    expect(status).to_have_text("Using exact IDs below. Saved choices cleared.")
    with page.expect_response(url) as late:
        pending.pop().fulfill(status=200, json=good)
    late.value.finished()
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    expect(status).to_have_text("Using exact IDs below. Saved choices cleared.")
    expect(run).to_have_value("")
    expect(attempt).to_be_disabled()
    expect(attempt_id).to_have_value(str(baseline.attempt_id))
    expect(attempt_id).to_be_focused()
    page.unroute(url, hold)

    # Reject a malformed run list atomically; exact fields remain usable.
    def respond_runs(route):
        route.fulfill(json=reply["body"])

    page.route(runs_url, respond_runs)
    for payload in ([plans[0], plans[0]], [None], [plans[0]] * 51):
        reply["body"] = payload
        page.reload()
        expect(status).to_contain_text("Saved runs could not be loaded")
        expect(run).to_be_disabled()
        expect(run.locator("option")).to_have_count(1)
        expect(run_id).to_be_enabled()
        expect(attempt_id).to_be_enabled()
    reply["body"] = []
    page.reload()
    expect(status).to_contain_text("No eligible saved runs")
    expect(run).to_be_disabled()
    page.unroute(runs_url, respond_runs)

    page.route(runs_url, hold)
    page.reload()
    expect(status).to_contain_text("Loading saved runs")
    assert len(pending) == 1
    run_id.fill(str(plan.run_id))
    attempt_id.fill(str(baseline.attempt_id))
    with page.expect_response(runs_url) as late:
        pending.pop().fulfill(json=plans)
    late.value.finished()
    expect(run).to_be_enabled()
    expect(status).to_have_text("Using exact IDs below. Saved choices cleared.")
    expect(attempt_id).to_have_value(str(baseline.attempt_id))
    expect(attempt_id).to_be_focused()
    page.unroute(runs_url, hold)

    # The server-rendered exact-ID form also works when scripts are disabled.
    context = page.context.browser.new_context(
        java_script_enabled=False,
        http_credentials={"username": "testatlas", "password": token},
    )
    try:
        plain = context.new_page()
        plain.goto(page.url)
        plain.get_by_label("Baseline attempt ID", exact=True).fill(str(baseline.attempt_id))
        plain.get_by_role("button", name="Compare executions").click()
        expect(plain.get_by_role("heading", name="Observed changes")).to_be_visible()
    finally:
        context.close()
