"""Real account UI + PostgreSQL owner isolation; mocked Supabase Auth and GitHub traffic."""

import base64
import hashlib
import io
import json
import os
import socket
import threading
import time
import zipfile
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import httpx
import pytest
import uvicorn
from pg_fixtures import owner_for, seed_execution_jobs, store_for
from test_postgres_runs import plan

from testatlas.ai.source_planning import SourceProposalSet
from testatlas.config import Settings
from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent, StoredArtifact
from testatlas.domain.execution import TestOutcome as Outcome
from testatlas.domain.failure_explanation import FailureSelection, HypothesisRanking
from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.main import create_app
from testatlas.services.execution_jobs import ExecutionJobStore
from testatlas.services.smoke_suite import build_run_plan
from testatlas.services.source_analysis import contract_proposals

pytestmark = pytest.mark.skipif(
    os.environ.get("TESTATLAS_DASHBOARD_BROWSER") != "1",
    reason="Account browser acceptance required",
)
REF = "a" * 20
PASSWORD = "private-fixture-password-9371"
MODEL_KEY = "request-only-browser-model-key"
FAILURE_KEY = "request-only-browser-failure-key"
RECOVERY_HASH = "fixture-recovery-hash-1234567890"


@pytest.fixture
def account_browser(tmp_path, launch_dashboard_browser):
    playwright = pytest.importorskip("playwright.sync_api")
    owners = [owner_for(tmp_path / name) for name in ("a", "b")]
    seeds = [plan(i + 1) for i in range(2)]
    inventory = discover_repository_modules(
        GitHubRepositoryRef("example", "fixture"), "a" * 40, ("app/page.tsx",)
    )
    saved = [
        build_run_plan(seed.run_id, inventory, seed.setup).model_copy(
            update={"created_at": seed.created_at}
        )
        for seed in seeds
    ]
    for owner, item in zip(owners, saved, strict=True):
        store_for(owner).save(item)
    tokens, calls, state = (
        {},
        [],
        {
            "short": False,
            "logout_error": False,
            "password": PASSWORD,
            "recovery_requests": [],
            "password_updates": [],
            "oauth_authorizations": [],
            "oauth_exchanges": [],
            "github_reads": [],
        },
    )

    def user(owner):
        return {
            "id": str(owner),
            "role": "authenticated",
            "aud": "authenticated",
            "is_anonymous": False,
        }

    def session(index, *, refresh=False):
        payload = {"sub": str(owners[index]), "exp": int(time.time()) + 3600, "jti": len(tokens)}
        encoded = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
        token = "eyJhbGciOiJIUzI1NiJ9." + encoded + ".fixture"
        tokens[token] = owners[index]
        state["token" + str(index)] = token
        ttl = 1 if state["short"] and not refresh else 3600
        return {
            "access_token": token,
            "refresh_token": f"refresh-{index}",
            "token_type": "bearer",
            "expires_in": ttl,
            "expires_at": int(time.time()) + ttl,
            "user": user(owners[index]),
        }

    def identity(request):
        if state.get("identity_error"):
            return httpx.Response(401)
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        return (
            httpx.Response(200, json=user(tokens[token]))
            if token in tokens
            else httpx.Response(401)
        )

    from private_repository_fixture import app_for

    private_app, private_calls, private_state = app_for(tmp_path / "private")
    state["private_calls"] = private_calls
    state["private_state"] = private_state

    def github(request):
        state["github_reads"].append(request.url.path)
        if request.url.path.startswith("/repos/example/vault"):
            return private_app.state.github_transport.handle_request(request)
        if request.url.path == "/repos/example/fixture":
            return httpx.Response(
                200,
                json={
                    "id": 1,
                    "name": "fixture",
                    "full_name": "example/fixture",
                    "html_url": "https://github.com/example/fixture",
                    "default_branch": "main",
                    "private": False,
                    "size": 1,
                },
            )
        assert "/repos/example/fixture/" in request.url.path
        if request.url.path.endswith("/commits"):
            assert request.url.params["sha"] == "main"
            return httpx.Response(200, json=[{"sha": "a" * 40}])
        if request.url.path.endswith("/contents"):
            assert request.url.params["ref"] == "a" * 40
            return httpx.Response(200, json=[])
        if "/git/trees/" in request.url.path:
            assert request.url.path.endswith("a" * 40)
            return httpx.Response(
                200,
                json={
                    "sha": "b" * 40,
                    "truncated": False,
                    "tree": [{"path": "openapi.json", "mode": "100644", "type": "blob"}],
                },
            )
        assert request.url.path.endswith("/contents/openapi.json")
        assert request.url.params["ref"] == "a" * 40
        content = json.dumps(
            {
                "openapi": "3.1.0",
                "info": {"description": "<img src=x onerror=alert(1)>"},
                "paths": {"/users": {"get": {"responses": {"200": {"description": "OK"}}}}},
            }
        ).encode()
        return httpx.Response(
            200,
            json={
                "type": "file",
                "path": "openapi.json",
                "encoding": "base64",
                "content": base64.b64encode(content).decode(),
                "sha": hashlib.sha1(
                    b"blob " + str(len(content)).encode() + b"\0" + content, usedforsecurity=False
                ).hexdigest(),
            },
        )

    state["ai_calls"] = []
    state["failure_calls"] = []

    class FailureAgent:
        async def run(self, *args, deps, **kwargs):
            state["failure_calls"].append(deps)
            if state.get("failure_error"):
                raise RuntimeError(FAILURE_KEY)
            case = next(item for item in deps.cases if item.hypotheses)
            observation = next(
                f.fact_id
                for f in deps.facts
                if f.test_id == case.test_id and f.kind == "observation"
            )
            return SimpleNamespace(
                output=FailureSelection(
                    rankings=(
                        HypothesisRanking(
                            test_id=case.test_id,
                            hypothesis_ids=(case.hypotheses[0].hypothesis_id,),
                            evidence_ids=(observation,),
                        ),
                    )
                )
            )

    class DraftAgent:
        async def run(self, *args, **kwargs):
            analysis = kwargs["deps"]
            state["ai_calls"].append(analysis)
            if state.get("ai_error"):
                raise RuntimeError(MODEL_KEY)
            return SimpleNamespace(
                output=SourceProposalSet(
                    proposals=tuple(
                        p.model_copy(update={"goal": "AI draft: " + p.goal})
                        for p in contract_proposals(analysis).proposals
                    )
                )
            )

    app = create_app(
        failure_test_agent=FailureAgent(),
        source_test_agent=DraftAgent(),
        settings=Settings(
            _env_file=None,
            tenant_project_ref=REF,
            tenant_publishable_key="sb_publishable_fixture",
            tenant_password_recovery_enabled=True,
            tenant_oauth_providers=("github", "google"),
        ),
        github_transport=httpx.MockTransport(github),
    )
    app.state.tenant_execution_enabled = True

    def finish_queued_fixture():
        # Controlled saved-result fixture, not a claim of application/container execution.
        own = store_for(owners[0])
        queue = ExecutionJobStore(own)
        job_id, parent = queue.next_plan()
        attempt = ExecutionAttempt(
            attempt_id=uuid4(),
            run_id=parent.run_id,
            commit_sha=parent.inventory.commit_sha,
            events=(ExecutionEvent(phase="queued"),),
        )
        queue.claim(UUID(job_id), parent, attempt)
        raw = b'{"controlled_browser_fixture":true}'
        artifact = StoredArtifact(
            artifact_id="c" * 32,
            relative_path="results.json",
            media_type="application/json",
            size_bytes=len(raw),
            sha256=hashlib.sha256(raw).hexdigest(),
        )
        finished = attempt.model_copy(
            update={
                "status": "succeeded",
                "cleanup_confirmed": True,
                "outcomes": tuple(
                    Outcome(
                        test_id=t.test_id, status="passed", actual_http_status=200, duration_ms=1
                    )
                    for t in parent.tests
                ),
                "artifacts": (artifact,),
            }
        )
        own.save_execution(finished, ((artifact, raw),))
        own.release_worker(attempt.attempt_id)
        return raw

    def seed_history_fixture(count=23):
        # Synthetic direct attempts, deliberately not attached to queue jobs.
        own = store_for(owners[0])
        own.initialize_executions()
        attempts = []
        for index in range(count):
            failed = index == count - 1
            attempt = ExecutionAttempt(
                attempt_id=UUID(int=100 + index),
                run_id=saved[0].run_id,
                commit_sha=saved[0].inventory.commit_sha,
                status="failed" if failed else "succeeded",
                reason_code="test_failed" if failed else None,
                cleanup_confirmed=True,
                events=(
                    ExecutionEvent(phase="testing", occurred_at=datetime(2026, 12, 29, tzinfo=UTC)),
                ),
                outcomes=tuple(
                    Outcome(
                        test_id=t.test_id,
                        status="failed" if failed else "passed",
                        actual_http_status=500 if failed else 200,
                        duration_ms=1,
                        error_code="assertion_failed" if failed else None,
                    )
                    for t in saved[0].tests
                ),
            )
            own.save_execution(attempt)
            attempts.append(attempt.attempt_id)
        return attempts

    state["seed_history_fixture"] = seed_history_fixture
    state["finish_queued_fixture"] = finish_queued_fixture

    def seed_jobs_fixture():
        return seed_execution_jobs(store_for(owners[0]), saved[0])

    state["seed_jobs_fixture"] = seed_jobs_fixture

    def seed_inspection_fixture(*, private=False, components=30):
        own = store_for(owners[0])
        paths = (
            "app/page.tsx",
            "app/reports/page.tsx",
            "app/api/health/route.ts",
            "components/Status.tsx",
            "services/health.ts",
            "tests/health.test.ts",
            *(f"components/Module{i:02}.tsx" for i in range(components)),
        )
        inventory = discover_repository_modules(
            GitHubRepositoryRef("example", "fixture"), "a" * 40, paths
        )
        parent = saved[0]
        enriched = build_run_plan(parent.run_id, inventory, parent.setup).model_copy(
            update={
                "created_at": parent.created_at,
                "repository_access": "private" if private else "public",
            }
        )
        with own._connect() as db:
            db.execute(
                "UPDATE run_plans SET payload=%s WHERE id=%s",
                (enriched.model_dump_json(), str(parent.run_id)),
            )
        saved[0] = enriched
        return own, enriched

    state["seed_inspection_fixture"] = seed_inspection_fixture

    def seed_retention_fixture():
        # Old, owned synthetic result; no live application or user capture is removed.
        own = store_for(owners[0])
        own.initialize_executions()
        old = datetime.now(UTC) - timedelta(days=40)
        raw = b'{"controlled_retention_fixture":true}'
        artifact = StoredArtifact(
            artifact_id="d" * 32,
            relative_path="results.json",
            media_type="application/json",
            size_bytes=len(raw),
            sha256=hashlib.sha256(raw).hexdigest(),
        )
        attempt = ExecutionAttempt(
            attempt_id=uuid4(),
            run_id=saved[0].run_id,
            commit_sha=saved[0].inventory.commit_sha,
            status="succeeded",
            cleanup_confirmed=True,
            events=(ExecutionEvent(phase="testing", occurred_at=old),),
            outcomes=tuple(
                Outcome(test_id=t.test_id, status="passed", actual_http_status=200, duration_ms=1)
                for t in saved[0].tests
            ),
            artifacts=(artifact,),
        )
        own.save_execution(attempt, ((artifact, raw),))
        with own._connect() as db:
            db.execute(
                "UPDATE evidence_retention_clocks SET saved_at=%s WHERE attempt_id=%s",
                (old.isoformat(), str(attempt.attempt_id)),
            )
        return own, attempt, artifact, raw

    state["seed_retention_fixture"] = seed_retention_fixture
    app.state.tenant_plan_creation_enabled = True
    app.state.tenant_postgres_connection_factory = store_for(owners[0]).connection_factory
    app.state.tenant_identity_verifier._transport = httpx.MockTransport(identity)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    base = f"http://127.0.0.1:{listener.getsockname()[1]}"
    server = uvicorn.Server(uvicorn.Config(app, log_level="critical"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        assert server.started
        with playwright.sync_playwright() as p:
            browser = launch_dashboard_browser(p)
            context = browser.new_context(accept_downloads=True)

            def auth(route):
                request = route.request
                headers = {
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Headers": "*",
                    "Access-Control-Allow-Methods": "POST,PUT,GET,OPTIONS",
                    "content-type": "application/json",
                }
                if request.method == "OPTIONS":
                    route.fulfill(status=204, headers=headers)
                    return
                if urlsplit(request.url).path.endswith("/authorize"):
                    query = parse_qs(urlsplit(request.url).query)
                    assert query["provider"][0] in {"github", "google"}
                    assert query["code_challenge_method"] == ["s256"]
                    assert "scopes" not in query
                    redirect = query["redirect_to"][0]
                    assert redirect.startswith(base + "/account/oauth/callback?state=")
                    code = "fixture-oauth-code-" + str(len(state["oauth_authorizations"]))
                    state["oauth_authorizations"].append(
                        {
                            "redirect": redirect,
                            "code": code,
                            "challenge": query["code_challenge"][0],
                            "used": False,
                        }
                    )
                    if state.get("oauth_hold"):
                        route.fulfill(
                            content_type="text/html", body="<h1>Fixture provider consent</h1>"
                        )
                    else:
                        destination = redirect + (
                            "&error=access_denied&error_description=private-provider-detail"
                            if state.get("oauth_denied")
                            else "#error=access_denied&error_description=private-provider-detail"
                            if state.get("oauth_denied_fragment")
                            else "&code=" + code
                        )
                        # WebKit cannot fulfill intercepted redirects. Navigate the
                        # controlled provider document just as its completed UI would.
                        route.fulfill(
                            content_type="text/html",
                            body="<script>location.replace("
                            + json.dumps(destination)
                            + ")</script>",
                        )
                    return
                assert request.headers["apikey"] == "sb_publishable_fixture"
                calls.append(request.url)
                if "grant_type=pkce" in request.url:
                    body = request.post_data_json
                    item = next(
                        item
                        for item in state["oauth_authorizations"]
                        if item["code"] == body["auth_code"]
                    )
                    challenge = (
                        base64.urlsafe_b64encode(
                            hashlib.sha256(body["code_verifier"].encode()).digest()
                        )
                        .decode()
                        .rstrip("=")
                    )
                    assert challenge == item["challenge"]
                    invalid = item["used"] or state.get("oauth_exchange_error")
                    item["used"] = True
                    state["oauth_exchanges"].append(body)
                    route.fulfill(
                        status=400 if invalid else 200,
                        json={"msg": "private-provider-detail"}
                        if invalid
                        else session(state.get("oauth_owner", 0)),
                        headers=headers,
                    )
                elif "/recover" in request.url:
                    state["recovery_requests"].append(request.post_data_json)
                    assert request.url.startswith(f"https://{REF}.supabase.co/auth/v1/recover")
                    route.fulfill(
                        status=429 if state.get("recovery_error") else 200,
                        json={"msg": "private-upstream-detail"}
                        if state.get("recovery_error")
                        else {},
                        headers=headers,
                    )
                elif "/verify" in request.url:
                    assert request.post_data_json["token_hash"] == RECOVERY_HASH
                    assert request.post_data_json["type"] == "recovery"
                    invalid = state.get("recovery_used") or state.get("recovery_expired")
                    state["recovery_used"] = True
                    route.fulfill(
                        status=403 if invalid else 200,
                        json={"msg": "private-upstream-detail"} if invalid else session(0),
                        headers=headers,
                    )
                elif "/user" in request.url and request.method == "PUT":
                    state["password_updates"].append(request.post_data_json)
                    assert request.headers["authorization"] == "Bearer " + state["token0"]
                    error = state.get("update_error", 0)
                    if not error:
                        state["password"] = request.post_data_json["password"]
                    route.fulfill(
                        status=error or 200,
                        json={"msg": "private-upstream-detail"} if error else user(owners[0]),
                        headers=headers,
                    )
                elif "/signup" in request.url:
                    route.fulfill(json={"user": user(owners[0])}, headers=headers)
                elif "/logout" in request.url:
                    assert "scope=local" in request.url
                    route.fulfill(
                        status=503 if state["logout_error"] else 204,
                        body="" if not state["logout_error"] else "{}",
                        headers=headers,
                    )
                elif "grant_type=refresh_token" in request.url:
                    index = int(request.post_data_json["refresh_token"].split("-")[1])
                    route.fulfill(json=session(index, refresh=True), headers=headers)
                elif "grant_type=password" in request.url:
                    body = request.post_data_json
                    if body["password"] != state["password"]:
                        route.fulfill(
                            status=400, json={"msg": "private-upstream-detail"}, headers=headers
                        )
                    else:
                        index = 1 if body["email"].startswith("b@") else 0
                        route.fulfill(json=session(index), headers=headers)
                else:
                    raise AssertionError("Unexpected Auth request")

            context.route(f"https://{REF}.supabase.co/auth/v1/**", auth)
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            try:
                state["app"] = app
                yield page, base, saved, calls, state
                assert not errors
            finally:
                context.close()
                browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()


def login(page, base, email="a@example.com"):
    page.goto(base + "/login")
    form = page.locator("#login-form")
    form.get_by_label("Email", exact=True).fill(email)
    form.get_by_label("Password", exact=True).fill(PASSWORD)
    form.get_by_role("button", name="Sign in", exact=True).click()
    page.locator("#personal-workspace").wait_for(state="visible")


def test_registration_owned_bundle_logout_and_account_switch(account_browser):
    from playwright.sync_api import expect

    page, base, saved, calls, state = account_browser
    page.goto(base + "/register")
    form = page.locator("#register-form")
    form.get_by_label("Email", exact=True).fill("a@example.com")
    form.get_by_label("Password", exact=True).fill(PASSWORD)
    form.get_by_label("Confirm password", exact=True).fill(PASSWORD + "different")
    form.get_by_role("button", name="Create account", exact=True).click()
    expect(page.get_by_role("status")).to_have_text("Passwords must match.")
    assert not calls
    form.get_by_label("Confirm password", exact=True).fill(PASSWORD)
    form.get_by_role("button", name="Create account", exact=True).click()
    expect(page.get_by_role("status")).to_contain_text("Check your email")
    expect(form.get_by_label("Password", exact=True)).to_have_value("")
    login(page, base)
    expect(page.locator("#personal-plans li")).to_have_count(1)
    assert page.evaluate("Object.keys(localStorage)") == []
    assert page.evaluate("Object.keys(sessionStorage)") == []
    with page.expect_download() as download:
        page.get_by_role("button", name="Download bundle").click()
    from pathlib import Path

    with zipfile.ZipFile(io.BytesIO(Path(download.value.path()).read_bytes())) as archive:
        assert json.loads(archive.read("plan.json"))["run_id"] == str(saved[0].run_id)
    state["logout_error"] = True
    page.get_by_role("button", name="Sign out", exact=True).click()
    expect(page.get_by_role("status")).to_contain_text("revocation could not be confirmed")
    expect(page.locator("#personal-plans li")).to_have_count(0)
    login(page, base, "b@example.com")
    with page.expect_download() as second:
        page.get_by_role("button", name="Download bundle").click()
    with zipfile.ZipFile(io.BytesIO(Path(second.value.path()).read_bytes())) as archive:
        assert json.loads(archive.read("plan.json"))["run_id"] == str(saved[1].run_id)
    page.reload()
    expect(page.locator("#personal-workspace")).to_be_hidden()


def test_refresh_and_invalid_credentials_are_handled_privately(account_browser):
    from playwright.sync_api import expect

    page, base, _, calls, state = account_browser
    page.goto(base + "/login#access_token=untrusted&refresh_token=not-accepted")
    expect(page.get_by_role("status")).to_contain_text("Sign in to continue")
    assert "#" not in page.url and not calls
    form = page.locator("#login-form")
    form.get_by_label("Email", exact=True).fill("a@example.com")
    form.get_by_label("Password", exact=True).fill("wrong")
    form.get_by_role("button", name="Sign in", exact=True).click()
    expect(page.get_by_role("status")).to_contain_text("Unable to sign in or register")
    assert "private-upstream-detail" not in page.content()
    state["short"] = True
    login(page, base)
    expect(page.locator("#personal-plans li")).to_have_count(1)
    assert any("grant_type=refresh_token" in url for url in calls)
    page.set_viewport_size({"width": 320, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


def test_personal_source_review_rejects_stale_selection_and_saves_owned_plan(account_browser):
    from pathlib import Path

    from playwright.sync_api import expect

    page, base, saved, _, state = account_browser
    login(page, base)
    page.get_by_role("button", name="Review source", exact=True).click()
    expect(page.locator("#source-status")).to_contain_text("No saved review")
    page.get_by_role("button", name="Analyze pinned source", exact=True).click()
    expect(page.locator("#source-status")).to_contain_text("Select up to 25")
    assert not page.locator("#source-evidence img").count()
    page.get_by_role("button", name="View cited source").first.click()
    expect(page.locator("#source-evidence details[open]")).to_have_count(1)
    case = page.locator("#source-proposals input:not([disabled])").first
    case.check()
    save = page.get_by_role("button", name="Save reviewed plan", exact=True)
    expect(save).to_be_disabled()
    page.locator("#source-reviewed").check()
    expect(save).to_be_enabled()
    refreshed = page.request.post(
        base + f"/api/v2/runs/{saved[0].run_id}/source-review",
        data={},
        headers={"Authorization": "Bearer " + state["token0"]},
    )
    assert refreshed.status == 201
    save.click()
    expect(page.locator("#source-status")).to_contain_text("Reload the review")
    expect(save).to_be_disabled()
    expect(page.locator("#personal-plans li")).to_have_count(1)
    page.get_by_role("button", name="Reload saved review", exact=True).click()
    expect(page.locator("#source-status")).to_contain_text("Select up to 25")
    expect(page.locator("#source-reviewed")).not_to_be_checked()
    page.locator("#source-proposals input:not([disabled])").first.check()
    page.locator("#source-reviewed").check()
    save.click()
    expect(page.locator("#personal-plans li")).to_have_count(2)
    expect(page.get_by_role("status").first).to_have_text("Reviewed plan saved. No tests were run.")
    with page.expect_download() as download:
        page.locator("#personal-plans li").first.get_by_role(
            "button", name="Download bundle"
        ).click()
    with zipfile.ZipFile(Path(download.value.path())) as archive:
        compiled = json.loads(archive.read("plan.json"))
        assert compiled["compilation"]["source_run_id"] == str(saved[0].run_id)
        assert compiled["suite_kind"] == "contract" and compiled["tests"]
    expect(page.locator("#personal-plans>li[data-selected=true]")).to_have_attribute(
        "data-run-id", compiled["run_id"]
    )
    page.get_by_role("button", name="Sign out", exact=True).click()
    expect(page.locator("#source-review")).to_be_hidden()
    assert page.locator("#source-evidence details").count() == 0
    login(page, base, "b@example.com")
    expect(page.locator("#personal-plans li")).to_have_count(1)


def test_private_intake_review_compilation_and_account_switch(account_browser):
    from pathlib import Path

    from playwright.sync_api import expect
    from private_repository_fixture import TOKEN

    page, base, _, _, state = account_browser
    login(page, base)
    form = page.locator("#plan-form")
    form.get_by_label("Repository access").select_option("private")
    form.get_by_label("GitHub repository URL").fill("https://github.com/example/vault")
    token = form.get_by_label("GitHub token for intake")
    token.fill(TOKEN)
    consent = form.locator("input[type=checkbox]")
    form.get_by_role("button", name="Create plan", exact=True).click()
    assert not state["private_calls"]  # Native form validation requires consent.
    consent.check()
    form.get_by_role("button", name="Create plan", exact=True).click()
    expect(page.locator("#personal-plans li")).to_have_count(2)
    expect(token).to_have_value("")
    expect(consent).not_to_be_checked()
    private = page.locator("#personal-plans li").filter(has_text="example/vault")
    expect(private).to_contain_text("[private]")
    private.get_by_role("button", name="Review source", exact=True).click()
    expect(page.locator("#source-status")).to_contain_text("No saved review")
    review_token = page.get_by_label("GitHub token for source review")
    review_token.fill(TOKEN)
    page.locator("#review-private-consent").check()
    page.get_by_role("button", name="Analyze pinned source", exact=True).click()
    expect(page.locator("#source-status")).to_contain_text("Select up to 25")
    expect(review_token).to_have_value("")
    expect(page.locator("#review-private-consent")).not_to_be_checked()
    before = len(state["private_calls"])
    page.get_by_role("button", name="Reload saved review", exact=True).click()
    expect(page.locator("#source-status")).to_contain_text("Select up to 25")
    ai = page.locator("#ai-proposal-form")
    ai.get_by_label("Exact model ID").fill("fixture-model")
    ai.get_by_label("Provider API key").fill(MODEL_KEY)
    ai.locator("input[type=checkbox]").check()
    ai.get_by_role("button", name="Generate AI proposals", exact=True).click()
    expect(page.locator("#source-proposals")).to_contain_text("AI draft:")
    expect(ai.get_by_label("Provider API key")).to_have_value("")
    expect(ai.locator("input[type=checkbox]")).not_to_be_checked()
    assert state["ai_calls"][0].repository == "example/vault"
    page.locator("#source-proposals input:not([disabled])").first.check()
    page.locator("#source-reviewed").check()
    page.get_by_role("button", name="Save reviewed plan", exact=True).click()
    expect(page.locator("#personal-plans li")).to_have_count(3)
    assert len(state["private_calls"]) == before
    with page.expect_download() as download:
        page.locator("#personal-plans li").first.get_by_role(
            "button", name="Download bundle"
        ).click()
    with zipfile.ZipFile(Path(download.value.path())) as archive:
        saved = json.loads(archive.read("plan.json"))
        assert saved["repository_access"] == "private" and saved["compilation"]
        assert TOKEN.encode() not in b"".join(archive.read(n) for n in archive.namelist())
    assert page.evaluate("Object.keys(localStorage)") == []
    assert page.evaluate("Object.keys(sessionStorage)") == []
    assert TOKEN not in page.url
    page.set_viewport_size({"width": 320, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    page.get_by_role("button", name="Sign out", exact=True).click()
    expect(form.get_by_label("GitHub repository URL")).to_have_value("")
    expect(form.get_by_label("Repository access")).to_have_value("public")
    expect(page.locator("#source-review")).to_be_hidden()
    assert page.locator("#source-evidence details").count() == 0
    login(page, base, "b@example.com")
    expect(page.locator("#personal-plans li")).to_have_count(1)
    expect(page.locator("#personal-plans")).not_to_contain_text("example/vault")


def test_personal_ai_consent_failure_recovery_and_key_clearing(account_browser):
    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    login(page, base)
    page.get_by_role("button", name="Review source", exact=True).click()
    page.get_by_role("button", name="Analyze pinned source", exact=True).click()
    expect(page.locator("#source-status")).to_contain_text("Select up to 25")
    expect(page.locator("#source-proposals")).not_to_contain_text("undefined")
    ai = page.locator("#ai-proposal-form")
    ai.get_by_label("AI provider", exact=True).select_option("anthropic")
    expect(ai.get_by_label("API format", exact=True)).to_be_disabled()
    ai.get_by_label("AI provider", exact=True).select_option("openai")
    ai.get_by_label("API format", exact=True).select_option("responses")
    ai.get_by_label("Exact model ID").fill("exact-fixture-model-id")
    key = ai.get_by_label("Provider API key")
    key.fill(MODEL_KEY)
    consent = ai.locator("input[type=checkbox]")
    generate = ai.get_by_role("button", name="Generate AI proposals", exact=True)
    generate.click()
    assert not state["ai_calls"]
    consent.check()
    state["ai_error"] = True
    generate.click()
    expect(page.locator("#source-status")).to_contain_text("Reload the saved review")
    expect(key).to_have_value("")
    expect(consent).not_to_be_checked()
    expect(generate).to_be_disabled()
    assert MODEL_KEY not in page.locator("body").inner_text()
    page.get_by_role("button", name="Reload saved review", exact=True).click()
    expect(page.locator("#source-status")).to_contain_text("Select up to 25")
    expect(page.locator("#source-proposals")).not_to_contain_text("AI draft:")
    state["ai_error"] = False
    ai.get_by_label("Exact model ID").fill("exact-fixture-model-id")
    key.fill(MODEL_KEY)
    consent.check()
    generate.click()
    expect(page.locator("#source-proposals")).to_contain_text("AI draft:")
    expect(page.locator("#source-summary")).to_contain_text("openai / exact-fixture-model-id")
    expect(key).to_have_value("")
    expect(consent).not_to_be_checked()
    expect(page.locator("#source-reviewed")).not_to_be_checked()
    assert len(state["ai_calls"]) == 2
    key.fill(MODEL_KEY)
    page.get_by_role("button", name="Close review", exact=True).click()
    expect(key).to_have_value("")
    assert page.evaluate("Object.keys(localStorage)") == []
    assert page.evaluate("Object.keys(sessionStorage)") == []
    assert MODEL_KEY not in page.url
    page.get_by_role("button", name="Sign out", exact=True).click()
    login(page, base, "b@example.com")
    expect(page.locator("#source-review")).to_be_hidden()
    expect(page.locator("#personal-plans li")).to_have_count(1)


def test_personal_queue_cancel_result_evidence_and_account_switch(account_browser):
    from pathlib import Path

    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    login(page, base)
    page.get_by_role("button", name="Execution", exact=True).click()
    expect(page.locator("#execution-status")).to_contain_text("No jobs yet")
    expect(page.locator("#worker-contact")).to_contain_text("No queue consumer")
    queue = page.get_by_role("button", name="Queue tests", exact=True)
    queue.click()
    expect(page.locator("#execution-jobs li")).to_have_count(1)
    expect(page.locator("#execution-jobs")).to_contain_text("queued")
    assert page.locator("#execution-result").inner_text() == ""
    page.get_by_role("button", name="Cancel job", exact=True).click()
    expect(page.locator("#execution-jobs")).to_contain_text("cancelled")
    queue.click()
    expect(page.locator("#execution-jobs li")).to_have_count(2)
    content = state["finish_queued_fixture"]()
    page.get_by_role("button", name="Refresh jobs", exact=True).click()
    expect(page.locator("#execution-jobs")).to_contain_text("succeeded")
    page.get_by_role("button", name="View result", exact=True).click()
    expect(page.locator("#execution-result")).to_contain_text("Result: succeeded")
    expect(page.locator("#execution-result")).to_contain_text("Cleanup confirmed: true")
    with page.expect_download() as downloaded:
        page.get_by_role("button", name="Download evidence results.json", exact=True).click()
    assert Path(downloaded.value.path()).read_bytes() == content
    page.set_viewport_size({"width": 320, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    page.get_by_role("button", name="Sign out", exact=True).click()
    expect(page.locator("#execution-workspace")).to_be_hidden()
    assert page.locator("#execution-result").inner_text() == ""
    login(page, base, "b@example.com")
    page.get_by_role("button", name="Execution", exact=True).click()
    expect(page.locator("#execution-jobs li")).to_have_count(0)


def test_personal_jobs_pages_reach_and_cancel_old_pending_request(account_browser):
    from playwright.sync_api import expect

    page, base, saved, _, state = account_browser
    ids = state["seed_jobs_fixture"]()
    login(page, base)
    page.get_by_role("button", name="Execution", exact=True).click()
    rows, older = (
        page.locator("#execution-jobs li"),
        page.get_by_role("button", name="Load older jobs", exact=True),
    )
    expect(rows).to_have_count(20)
    expect(page.get_by_role("button", name="Cancel job", exact=True)).to_have_count(0)
    older.click()
    expect(rows).to_have_count(40)
    expect(rows.nth(20)).to_be_focused()
    older.click()
    expect(rows).to_have_count(43)
    expect(older).to_be_hidden()
    expect(rows.nth(40)).to_be_focused()
    assert rows.evaluate_all("nodes => nodes.map(node => node.dataset.job)") == list(
        map(str, reversed(ids))
    )
    expect(page.locator("#execution-history li")).to_have_count(0)
    assert page.locator("#execution-result").inner_text() == ""
    page.set_viewport_size({"width": 320, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    page.get_by_role("button", name="Cancel job", exact=True).click()
    expect(rows).to_have_count(20)
    response = page.request.get(
        base + "/api/v2/runs/" + str(saved[0].run_id) + "/jobs/" + str(ids[0]),
        headers={"Authorization": "Bearer " + state["token0"]},
    )
    assert response.status == 200 and response.json()["status"] == "cancelled"
    page.get_by_role("button", name="Sign out", exact=True).click()
    login(page, base, "b@example.com")
    page.get_by_role("button", name="Execution", exact=True).click()
    expect(rows).to_have_count(0)
    expect(older).to_be_hidden()


@pytest.mark.parametrize("fault", ["unavailable", "duplicate", "cursor", "foreign"])
def test_personal_jobs_reject_incomplete_or_inconsistent_pages_and_retry(account_browser, fault):
    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    ids = state["seed_jobs_fixture"]()
    login(page, base)
    page.get_by_role("button", name="Execution", exact=True).click()
    expect(page.locator("#execution-jobs li")).to_have_count(20)

    def corrupt(route):
        if fault == "unavailable":
            route.fulfill(status=503, json={"detail": "unavailable"})
            return
        response = route.fetch()
        body = response.json()
        if fault == "duplicate":
            body["items"][0]["job_id"] = str(ids[-1])
        elif fault == "cursor":
            body["next_before"] = str(uuid4())
        else:
            body["items"][0]["run_id"] = str(uuid4())
        route.fulfill(response=response, json=body)

    pattern = "**/api/v2/runs/*/jobs?before=*"
    page.route(pattern, corrupt)
    older = page.get_by_role("button", name="Load older jobs", exact=True)
    older.click()
    expect(page.locator("#execution-status")).to_contain_text("Jobs unavailable")
    expect(page.locator("#execution-jobs li")).to_have_count(20)
    expect(older).to_be_enabled()
    page.unroute(pattern, corrupt)
    older.click()
    expect(page.locator("#execution-jobs li")).to_have_count(40)


@pytest.mark.parametrize("action", ["close", "sign_out", "refresh", "switch_plan"])
def test_late_job_page_cannot_restore_closed_or_replaced_workspace(account_browser, action):
    from playwright.sync_api import expect

    page, base, saved, _, state = account_browser
    other = None
    if action == "switch_plan":
        own, parent = state["seed_inspection_fixture"](components=0)
        other = parent.model_copy(update={"run_id": uuid4(), "created_at": datetime.now(UTC)})
        own.save(other)
    state["seed_jobs_fixture"]()
    login(page, base)
    page.locator('#personal-plans li[data-run-id="' + str(saved[0].run_id) + '"]').get_by_role(
        "button", name="Execution", exact=True
    ).click()
    expect(page.locator("#execution-jobs li")).to_have_count(20)
    held = []

    def hold(route):
        response = route.fetch()
        assert response.status == 200
        held.append((route, response))
        page.locator("#execution-workspace").evaluate("node => node.dataset.pageHeld = 'true'")

    page.route("**/api/v2/runs/*/jobs?before=*", hold)
    page.get_by_role("button", name="Load older jobs", exact=True).click()
    expect(page.locator("#execution-workspace")).to_have_attribute("data-page-held", "true")
    if action == "switch_plan":
        page.get_by_role("navigation", name="Repository workflow").get_by_role(
            "button", name="Repositories", exact=True
        ).click()
        page.locator('#personal-plans li[data-run-id="' + str(other.run_id) + '"]').get_by_role(
            "button", name="Execution", exact=True
        ).click()
        expect(page.locator("#execution-status")).to_contain_text("No jobs yet")
    else:
        page.get_by_role(
            "button",
            name={"close": "Close execution", "sign_out": "Sign out", "refresh": "Refresh jobs"}[
                action
            ],
            exact=True,
        ).click()
    if action == "refresh":
        expect(page.locator("#execution-jobs li")).to_have_count(20)
        expect(page.locator("#execution-status")).to_contain_text("Jobs loaded")
    route, response = held.pop()
    route.fulfill(response=response)
    page.evaluate(
        "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
    )
    expect(page.locator("#execution-jobs li")).to_have_count(20 if action == "refresh" else 0)
    if action in ("close", "sign_out"):
        expect(page.locator("#execution-workspace")).to_be_hidden()
        expect(page.get_by_role("button", name="Load older jobs", exact=True)).to_be_hidden()
    if action == "sign_out":
        login(page, base, "b@example.com")
        page.get_by_role("button", name="Execution", exact=True).click()
        expect(page.locator("#execution-jobs li")).to_have_count(0)


def test_personal_history_pages_direct_attempts_explains_and_exports(account_browser):
    from pathlib import Path

    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    attempts = state["seed_history_fixture"]()
    login(page, base)
    page.get_by_role("button", name="Execution", exact=True).click()
    expect(page.locator("#execution-jobs li")).to_have_count(0)
    expect(page.locator("#execution-history li")).to_have_count(20)
    older = page.get_by_role("button", name="Load older attempts", exact=True)
    older.click()
    expect(page.locator("#execution-history li")).to_have_count(23)
    expect(older).to_be_hidden()
    assert (
        len(
            set(
                page.locator("#execution-history li").evaluate_all(
                    "rows => rows.map(row => row.dataset.attempt)"
                )
            )
        )
        == 23
    )
    page.get_by_role("button", name="Open attempt " + str(attempts[-1]), exact=True).click()
    expect(page.locator("#execution-result")).to_contain_text("Result: failed")
    page.get_by_role("button", name="Show explanation", exact=True).click()
    expect(page.locator("#execution-explanation")).to_contain_text("Recorded observations")
    expect(page.locator("#execution-explanation")).to_contain_text("Unconfirmed:")
    expect(page.locator("#execution-explanation")).to_contain_text(
        "not confirmed application defects"
    )
    with page.expect_download() as downloaded:
        page.get_by_role("button", name="Download execution report", exact=True).click()
    html = Path(downloaded.value.path()).read_text()
    assert "TestAtlas execution report" in html and str(attempts[-1]) in html
    assert "<script" not in html and "Raw captures" in html
    page.set_viewport_size({"width": 320, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    page.get_by_role("button", name="Refresh history", exact=True).click()
    expect(page.locator("#execution-history li")).to_have_count(20)
    page.get_by_role("button", name="Sign out", exact=True).click()
    expect(page.locator("#execution-workspace")).to_be_hidden()
    assert page.locator("#execution-history li").count() == 0
    assert page.locator("#execution-result").inner_text() == ""
    login(page, base, "b@example.com")
    page.get_by_role("button", name="Execution", exact=True).click()
    expect(page.locator("#execution-history-status")).to_contain_text("No saved attempts yet")


def test_workbench_desktop_mobile_and_keyboard_layout(account_browser):
    from pathlib import Path

    from playwright.sync_api import expect

    page, base, _, _, _ = account_browser
    output = os.environ.get("TESTATLAS_DESIGN_OUTPUT")
    page.set_viewport_size({"width": 1440, "height": 1000})
    page.goto(base + "/login")
    expect(page.get_by_role("button", name="Sign in", exact=True)).to_be_enabled()
    if output:
        Path(output).mkdir(parents=True, exist_ok=True)
        page.screenshot(
            path=str(Path(output) / "01-login-desktop.png"), full_page=True, animations="disabled"
        )
    login(page, base)
    workspace = page.locator("#personal-workspace")
    expect(workspace).to_be_visible()
    expect(page.locator("#personal-plans li")).to_have_count(1)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    if output:
        page.screenshot(
            path=str(Path(output) / "02-workbench-desktop.png"),
            full_page=True,
            animations="disabled",
        )
    page.set_viewport_size({"width": 320, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    page.get_by_role("button", name="Review source", exact=True).click()
    expect(page.locator("#source-heading")).to_be_focused()
    page.get_by_role("button", name="Analyze pinned source", exact=True).click()
    expect(page.locator("#source-status")).to_contain_text("Select up to 25")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    if output:
        page.screenshot(
            path=str(Path(output) / "03-workbench-mobile.png"),
            full_page=True,
            animations="disabled",
        )
    page.get_by_role("button", name="Sign out", exact=True).click()
    expect(workspace).to_be_hidden()


def recovery(page, base):
    page.goto(base + "/account#type=recovery&token_hash=" + RECOVERY_HASH)
    page.get_by_role("button", name="Continue password reset", exact=True).click()
    page.locator("#recovery-password-form").wait_for(state="visible")


def test_recovery_request_does_not_disclose_account_existence(account_browser):
    from playwright.sync_api import expect

    page, base, _, calls, state = account_browser
    messages = []
    for email, error in (("a@example.com", False), ("missing@example.com", True)):
        state["recovery_error"] = error
        page.goto(base + "/login")
        expect(page.get_by_role("status")).to_contain_text("Sign in to open your workspace")
        login_email = page.locator("#login-form").get_by_label("Email", exact=True)
        login_email.fill(email)
        page.get_by_role("link", name="Skip to account").focus()
        page.keyboard.press("Enter")
        expect(login_email).to_have_value(email)
        page.get_by_role("button", name="Forgot password?", exact=True).click()
        form = page.locator("#recovery-request-form")
        form.get_by_label("Email", exact=True).fill(email)
        form.get_by_role("button", name="Send reset email", exact=True).click()
        expect(page.get_by_role("status")).to_contain_text("If this account can receive")
        messages.append(page.get_by_role("status").inner_text())
        expect(form.get_by_label("Email", exact=True)).to_have_value("")
        expect(page.locator("#personal-workspace")).to_be_hidden()
    assert messages[0] == messages[1]
    assert [item["email"] for item in state["recovery_requests"]] == [
        "a@example.com",
        "missing@example.com",
    ]
    assert all("redirect_to=" in url for url in calls)
    assert "private-upstream-detail" not in page.content()


def test_recovery_requires_confirmation_updates_password_and_never_loads_plans(account_browser):
    from playwright.sync_api import expect

    page, base, _, calls, state = account_browser
    workspace_requests = []
    page.on(
        "request",
        lambda request: (
            workspace_requests.append(request.url)
            if "/api/v2/" in request.url and not request.url.endswith("/auth/config")
            else None
        ),
    )
    page.goto(base + "/account#type=recovery&token_hash=" + RECOVERY_HASH)
    expect(page.get_by_role("status")).to_contain_text("Confirm your password reset")
    assert page.url == base + "/account" and not calls
    page.get_by_role("button", name="Continue password reset", exact=True).click()
    form = page.locator("#recovery-password-form")
    expect(form).to_be_visible()
    expect(page.locator("#personal-workspace")).to_be_hidden()
    form.get_by_label("New password", exact=True).fill("new-private-password-9371")
    form.get_by_label("Confirm new password", exact=True).fill("does-not-match-9371")
    form.get_by_role("button", name="Save new password", exact=True).click()
    expect(page.get_by_role("status")).to_have_text("Passwords must match.")
    assert not state["password_updates"]
    state["update_error"] = 422
    form.get_by_label("Confirm new password", exact=True).fill("new-private-password-9371")
    form.get_by_role("button", name="Save new password", exact=True).click()
    expect(page.get_by_role("status")).to_contain_text("Try a different password")
    expect(form.get_by_label("New password", exact=True)).to_have_value("")
    assert "private-upstream-detail" not in page.content()
    state["update_error"] = 0
    form.get_by_label("New password", exact=True).fill("new-private-password-9371")
    form.get_by_label("Confirm new password", exact=True).fill("new-private-password-9371")
    form.get_by_role("button", name="Save new password", exact=True).click()
    expect(page.get_by_role("status")).to_have_text(
        "Password changed. Sign in with your new password."
    )
    expect(page.locator("#login-form")).to_be_visible()
    expect(form).to_be_hidden()
    assert state["password"] == "new-private-password-9371"
    assert not workspace_requests
    assert page.evaluate("Object.keys(localStorage)") == []
    assert page.evaluate("Object.keys(sessionStorage)") == []
    # Supabase owns link consumption; replay must not authorize another password change.
    page.goto(base + "/account#type=recovery&token_hash=" + RECOVERY_HASH)
    expect(page.get_by_role("status")).to_contain_text("Confirm your password reset")
    page.get_by_role("button", name="Continue password reset", exact=True).click()
    expect(page.get_by_role("status")).to_contain_text("Reset link unavailable or expired")
    expect(form).to_be_hidden()
    expect(page.locator("#personal-workspace")).to_be_hidden()
    # A completed reset must also change the credential accepted on normal sign-in.
    login_form = page.locator("#login-form")
    login_form.get_by_label("Email", exact=True).fill("a@example.com")
    login_form.get_by_label("Password", exact=True).fill(PASSWORD)
    login_form.get_by_role("button", name="Sign in", exact=True).click()
    expect(page.get_by_role("status")).to_contain_text("Unable to sign in")
    login_form.get_by_label("Password", exact=True).fill("new-private-password-9371")
    login_form.get_by_role("button", name="Sign in", exact=True).click()
    expect(page.locator("#personal-workspace")).to_be_visible()


@pytest.mark.parametrize("failure", ["recovery_expired", "update_expired", "logout_error"])
def test_recovery_failure_and_revocation_are_explicit(account_browser, failure):
    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    if failure == "recovery_expired":
        state[failure] = True
        page.goto(base + "/account#type=recovery&token_hash=" + RECOVERY_HASH)
        page.get_by_role("button", name="Continue password reset", exact=True).click()
        expect(page.get_by_role("status")).to_contain_text("Reset link unavailable or expired")
        assert not state["password_updates"]
    else:
        recovery(page, base)
        state["update_error"] = 401 if failure == "update_expired" else 0
        state["logout_error"] = failure == "logout_error"
        form = page.locator("#recovery-password-form")
        form.get_by_label("New password", exact=True).fill("new-private-password-9371")
        form.get_by_label("Confirm new password", exact=True).fill("new-private-password-9371")
        form.get_by_role("button", name="Save new password", exact=True).click()
        expect(page.get_by_role("status")).to_contain_text(
            "Reset session expired"
            if failure == "update_expired"
            else "Remote session revocation could not be confirmed"
        )
    expect(page.locator("#recovery-password-form")).to_be_hidden()
    expect(page.locator("#login-form")).to_be_visible()
    expect(page.locator("#personal-workspace")).to_be_hidden()
    page.reload()
    expect(page.locator("#personal-workspace")).to_be_hidden()


@pytest.mark.parametrize(
    "suffix",
    [
        "#type=signup&token_hash=" + RECOVERY_HASH,
        "#type=recovery&token_hash=short",
        "#type=recovery&token_hash=" + RECOVERY_HASH + "&token_hash=" + RECOVERY_HASH,
        "?token_hash=" + RECOVERY_HASH + "&type=recovery",
        "#access_token=untrusted&refresh_token=untrusted&type=recovery",
    ],
)
def test_untrusted_recovery_urls_are_scrubbed_without_auth_requests(account_browser, suffix):
    from playwright.sync_api import expect

    page, base, _, calls, _ = account_browser
    page.goto(base + "/account" + suffix)
    expect(page.get_by_role("status")).to_contain_text("Sign in to continue")
    assert page.url == base + "/account" and not calls
    expect(page.locator("#recovery-confirm")).to_be_hidden()
    expect(page.locator("#personal-workspace")).to_be_hidden()


def test_recovery_disabled_configuration_cannot_exchange_a_link(account_browser):
    from playwright.sync_api import expect

    page, base, _, calls, _ = account_browser
    page.route(
        "**/api/v2/auth/config",
        lambda route: route.fulfill(
            json={
                "url": f"https://{REF}.supabase.co",
                "publishable_key": "sb_publishable_fixture",
                "plan_creation_enabled": True,
                "password_recovery_enabled": False,
                "oauth_providers": [],
            }
        ),
    )
    page.goto(base + "/account#type=recovery&token_hash=" + RECOVERY_HASH)
    expect(page.get_by_role("status")).to_contain_text("Password recovery is not available")
    expect(page.get_by_role("button", name="Forgot password?", exact=True)).to_be_hidden()
    expect(page.locator("#recovery-confirm")).to_be_hidden()
    expect(page.locator("#login-form")).to_be_visible()
    expect(page.locator("#oauth-options")).to_be_hidden()
    assert not calls and page.url == base + "/account"


@pytest.mark.parametrize("provider,owner", [("GitHub", 0), ("Google", 1)])
def test_oauth_pkce_opens_only_online_verified_owned_plans(account_browser, provider, owner):
    from playwright.sync_api import expect

    page, base, saved, _, state = account_browser
    state["oauth_owner"] = owner
    page.goto(base + "/login")
    password = page.locator("#login-form").get_by_label("Password", exact=True)
    password.fill("unused-password-before-provider-choice")
    with page.expect_popup():
        page.get_by_role("button", name="Continue with " + provider, exact=True).click()
    expect(page.locator("#personal-workspace")).to_be_visible()
    expect(password).to_have_value("")
    expect(page.locator("#personal-plans li")).to_have_count(1)
    assert len(state["oauth_exchanges"]) == 1
    expect(page.locator("#personal-plans")).to_contain_text(str(saved[owner].run_id))
    expect(page.locator("#personal-plans")).not_to_contain_text(str(saved[1 - owner].run_id))
    assert page.evaluate("Object.keys(localStorage)") == []
    assert page.evaluate("Object.keys(sessionStorage)") == []
    page.get_by_role("button", name="Sign out", exact=True).click()
    expect(page.locator("#personal-plans li")).to_have_count(0)
    page.reload()
    expect(page.locator("#personal-workspace")).to_be_hidden()


def held_oauth(page, base, state):
    from playwright.sync_api import expect

    state["oauth_hold"] = True
    page.goto(base + "/login")
    with page.expect_popup() as opened:
        page.get_by_role("button", name="Continue with GitHub", exact=True).click()
    popup = opened.value
    expect(popup.get_by_role("heading")).to_have_text("Fixture provider consent")
    return popup, state["oauth_authorizations"][-1]


def test_oauth_ignores_wrong_window_origin_and_state_before_accepting_real_callback(
    account_browser,
):
    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    popup, item = held_oauth(page, base, state)
    nonce = parse_qs(urlsplit(item["redirect"]).query)["state"][0]
    message = {"type": "testatlas-oauth", "state": nonce, "code": item["code"]}
    page.evaluate("data => window.postMessage(data, location.origin)", message)
    popup.evaluate(
        "({data, origin}) => opener.postMessage(data, origin)", {"data": message, "origin": base}
    )
    popup.evaluate(
        "url => location.replace(url)",
        base + "/account/oauth/callback?state=" + "b" * 64 + "&code=" + item["code"],
    )
    expect(popup.get_by_role("status")).to_contain_text("Return to the original")
    assert not state["oauth_exchanges"]
    expect(page.locator("#personal-workspace")).to_be_hidden()
    popup.evaluate("url => location.replace(url)", item["redirect"] + "&code=" + item["code"])
    expect(page.locator("#personal-workspace")).to_be_visible()
    assert len(state["oauth_exchanges"]) == 1


@pytest.mark.parametrize("ending", ["close", "cancel", "timeout"])
def test_oauth_closed_cancelled_or_expired_popup_can_be_retried(account_browser, ending):
    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    if ending == "timeout":
        page.clock.install()
    popup, _ = held_oauth(page, base, state)
    if ending == "close":
        popup.close()
    elif ending == "cancel":
        page.get_by_role("button", name="Cancel provider sign-in", exact=True).click()
    else:
        page.clock.fast_forward(300001)
    expect(page.get_by_role("status")).to_contain_text(
        "cancelled" if ending == "cancel" else "ended or timed out"
    )
    expect(page.get_by_role("button", name="Continue with GitHub", exact=True)).to_be_enabled()
    expect(page.locator("#personal-workspace")).to_be_hidden()
    assert not state["oauth_exchanges"]
    state["oauth_hold"] = False
    with page.expect_popup():
        page.get_by_role("button", name="Continue with GitHub", exact=True).click()
    expect(page.locator("#personal-workspace")).to_be_visible()


@pytest.mark.parametrize(
    "failure", ["oauth_denied", "oauth_denied_fragment", "oauth_exchange_error", "identity_error"]
)
def test_oauth_failure_does_not_expose_upstream_details_or_personal_data(account_browser, failure):
    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    state[failure] = True
    page.goto(base + "/register")
    with page.expect_popup():
        page.get_by_role("button", name="Continue with Google", exact=True).click()
    expect(page.get_by_role("status")).to_contain_text(
        "not completed" if failure.startswith("oauth_denied") else "could not be verified"
    )
    expect(page.locator("#personal-workspace")).to_be_hidden()
    expect(page.locator("#personal-plans li")).to_have_count(0)
    assert "private-provider-detail" not in page.content()
    assert page.evaluate("Object.keys(localStorage)") == []
    assert page.evaluate("Object.keys(sessionStorage)") == []


def test_oauth_popup_blocked_does_not_start_authorization(account_browser):
    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    page.goto(base + "/login")
    page.evaluate("window.open = () => null")
    page.get_by_role("button", name="Continue with GitHub", exact=True).click()
    expect(page.get_by_role("status")).to_contain_text("Allow popups")
    assert not state["oauth_authorizations"] and not state["oauth_exchanges"]


@pytest.mark.parametrize(
    "query",
    [
        "?state=" + "b" * 64 + "&code=standalone-code",
        "?state=" + "b" * 64 + "&state=" + "b" * 64 + "&code=standalone-code",
        "#access_token=untrusted&refresh_token=untrusted",
    ],
)
def test_standalone_oauth_callback_scrubs_urls_without_authentication(account_browser, query):
    from playwright.sync_api import expect

    page, base, _, calls, state = account_browser
    page.goto(base + "/account/oauth/callback" + query)
    expect(page.get_by_role("status")).to_contain_text("Restart sign-in")
    assert page.url == base + "/account/oauth/callback"
    assert not calls and not state["oauth_exchanges"]
    assert "standalone-code" not in page.content()


def test_personal_comparison_selects_history_pages_and_preserves_observations(account_browser):
    from pathlib import Path

    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    attempts = state["seed_history_fixture"]()
    login(page, base)
    page.get_by_role("button", name="Execution", exact=True).click()
    expect(page.locator("#execution-history li")).to_have_count(20)
    baseline = page.get_by_label("Baseline attempt", exact=True)
    selected = page.get_by_label("Current attempt", exact=True)
    compare = page.get_by_role("button", name="Compare attempts", exact=True)
    expect(compare).to_be_disabled()
    # The oldest attempt is not selected implicitly from an unseen history page.
    assert str(attempts[0]) not in baseline.locator("option").evaluate_all(
        "items => items.map(item => item.value)"
    )
    page.get_by_role("button", name="Load older attempts", exact=True).click()
    expect(baseline.locator("option")).to_have_count(24)
    baseline.select_option(str(attempts[0]))
    selected.select_option(str(attempts[0]))
    expect(compare).to_be_disabled()
    selected.select_option(str(attempts[-1]))
    compare.click()
    expect(page.locator("#comparison-status")).to_have_text(
        "Saved comparison loaded. No tests were run."
    )
    result = page.locator("#execution-comparison")
    expect(result).to_contain_text("New failure:")
    expect(result).to_contain_text("not confirmed code regressions")
    expect(result).to_contain_text(str(attempts[0]))
    expect(result).to_contain_text(str(attempts[-1]))
    page.get_by_role("button", name="Open baseline result", exact=True).click()
    expect(page.locator("#execution-result")).to_contain_text("Result: succeeded")
    page.get_by_role("button", name="Open current result", exact=True).click()
    expect(page.locator("#execution-result")).to_contain_text("Result: failed")
    output = os.environ.get("TESTATLAS_DESIGN_OUTPUT")
    if output:
        Path(output).mkdir(parents=True, exist_ok=True)
        page.locator("#comparison-workspace").screenshot(
            path=str(Path(output) / "04-comparison-desktop.png")
        )
    page.set_viewport_size({"width": 320, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    if output:
        page.locator("#comparison-workspace").screenshot(
            path=str(Path(output) / "05-comparison-mobile.png")
        )
    selected.select_option(str(attempts[1]))
    expect(result).to_be_empty()
    compare.click()
    expect(result).to_contain_text("Still passing:")
    page.get_by_role("button", name="Clear comparison", exact=True).click()
    expect(result).to_be_empty()
    expect(compare).to_be_disabled()
    baseline.select_option(str(attempts[0]))
    selected.select_option(str(attempts[1]))
    page.get_by_role("button", name="Refresh history", exact=True).click()
    expect(baseline.locator("option")).to_have_count(21)
    expect(baseline).to_have_value("")
    expect(selected).to_have_value("")
    page.get_by_role("button", name="Sign out", exact=True).click()
    expect(result).to_be_empty()
    login(page, base, "b@example.com")
    page.get_by_role("button", name="Execution", exact=True).click()
    expect(baseline.locator("option")).to_have_count(1)
    expect(compare).to_be_disabled()


@pytest.mark.parametrize("action", ["clear", "close"])
def test_late_comparison_response_cannot_restore_cleared_state(account_browser, action):
    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    attempts = state["seed_history_fixture"](3)
    login(page, base)
    page.get_by_role("button", name="Execution", exact=True).click()
    expect(page.locator("#comparison-baseline option")).to_have_count(4)
    held = []
    page.route(
        "**/comparison?baseline_attempt_id=*", lambda route: held.append((route, route.fetch()))
    )
    page.get_by_label("Baseline attempt", exact=True).select_option(str(attempts[0]))
    page.get_by_label("Current attempt", exact=True).select_option(str(attempts[-1]))
    page.get_by_role("button", name="Compare attempts", exact=True).click()
    expect(page.locator("#comparison-status")).to_contain_text("Loading saved comparison")
    page.get_by_role(
        "button", name="Clear comparison" if action == "clear" else "Close execution", exact=True
    ).click()
    assert held
    route, response = held.pop()
    with page.expect_response("**/comparison?baseline_attempt_id=*") as delivered:
        route.fulfill(response=response)
    delivered.value.finished()
    # Let the fulfilled JSON and its render microtasks run before checking the guard.
    page.evaluate(
        "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
    )
    expect(page.locator("#execution-comparison")).to_be_empty()
    expect(page.locator("#comparison-status")).to_have_text("")


def open_failure_review(page, base, state):
    from playwright.sync_api import expect

    attempts = state["seed_history_fixture"](3)
    login(page, base)
    page.get_by_role("button", name="Execution", exact=True).click()
    page.get_by_role("button", name="Open attempt " + str(attempts[-1]), exact=True).click()
    page.get_by_role("button", name="Show explanation", exact=True).click()
    expect(page.locator("#execution-explanation")).to_contain_text("Recorded observations")
    return attempts


def fill_failure_review(page):
    page.get_by_label("Exact model ID for failure review", exact=True).fill(
        "fixture-priority-model"
    )
    page.get_by_label("Failure review API key", exact=True).fill(FAILURE_KEY)
    page.locator("#failure-ai-consent").check()


def test_personal_ai_failure_ordering_is_opt_in_persisted_and_advisory(account_browser):
    from pathlib import Path

    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    open_failure_review(page, base, state)
    assert not state["failure_calls"]
    page.get_by_role("button", name="Review AI prioritization", exact=True).click()
    expect(page.locator("#failure-ai-workspace pre")).to_contain_text("UNTRUSTED OBSERVATION DATA")
    submit = page.get_by_role("button", name="Prioritize hypotheses", exact=True)
    expect(submit).to_be_disabled()
    fill_failure_review(page)
    submit.click()
    expect(page.locator("#failure-ai-status")).to_have_text(
        "Advisory ranking saved. No outcomes changed and no tests ran."
    )
    expect(page.locator("#failure-ai-key")).to_have_value("")
    expect(page.locator("#failure-ai-consent")).not_to_be_checked()
    expect(page.locator("#failure-ai-ranking")).to_contain_text("AI order 1 · Unconfirmed:")
    expect(page.locator("#execution-result")).to_contain_text("Result: failed")
    assert len(state["failure_calls"]) == 1
    assert FAILURE_KEY not in state["failure_calls"][0].model_dump_json()
    page.get_by_role("button", name="Show explanation", exact=True).click()
    page.get_by_role("button", name="Review AI prioritization", exact=True).click()
    expect(page.locator("#failure-ai-ranking")).to_contain_text("AI prioritization — unconfirmed")
    assert len(state["failure_calls"]) == 1
    fill_failure_review(page)
    page.get_by_label("AI provider for failure review", exact=True).select_option("google")
    expect(page.locator("#failure-ai-key")).to_have_value("")
    expect(page.locator("#failure-ai-consent")).not_to_be_checked()
    expect(page.get_by_label("Failure review API format", exact=True)).to_be_disabled()
    output = os.environ.get("TESTATLAS_DESIGN_OUTPUT")
    if output:
        Path(output).mkdir(parents=True, exist_ok=True)
        page.locator("#failure-ai-workspace").screenshot(
            path=str(Path(output) / "06-failure-priorities-desktop.png")
        )
    page.set_viewport_size({"width": 320, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    if output:
        page.locator("#failure-ai-workspace").screenshot(
            path=str(Path(output) / "07-failure-priorities-mobile.png")
        )
    key = page.locator("#failure-ai-key")
    key.fill(FAILURE_KEY)
    handle = key.element_handle()
    page.get_by_role("button", name="Close execution", exact=True).click()
    assert handle.evaluate("node => node.value") == ""
    assert page.evaluate("Object.keys(localStorage)") == []
    assert page.evaluate("Object.keys(sessionStorage)") == []
    page.get_by_role("button", name="Sign out", exact=True).click()
    login(page, base, "b@example.com")
    assert page.locator("#failure-ai-workspace").count() == 0


def test_personal_failure_provider_errors_keep_observations_and_clear_key(account_browser):
    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    open_failure_review(page, base, state)
    page.get_by_role("button", name="Review AI prioritization", exact=True).click()
    expect(page.locator("#failure-ai-key")).to_be_visible()
    state["failure_error"] = True
    fill_failure_review(page)
    page.get_by_role("button", name="Prioritize hypotheses", exact=True).click()
    expect(page.locator("#failure-ai-status")).to_contain_text("Prioritization unavailable")
    expect(page.locator("#failure-ai-key")).to_have_value("")
    expect(page.locator("#failure-ai-consent")).not_to_be_checked()
    expect(page.locator("#execution-explanation")).to_contain_text("Recorded observations")
    assert FAILURE_KEY not in page.content()


@pytest.mark.parametrize("stage", ["preview", "ranking"])
def test_late_failure_review_responses_cannot_restore_closed_result(account_browser, stage):
    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    open_failure_review(page, base, state)
    held = []
    pattern = "**/explanation/ai-context" if stage == "preview" else "**/explanation/ai"

    def hold_response(route):
        response = route.fetch()
        assert response.status == (200 if stage == "preview" else 201)
        held.append((route, response))
        page.locator("#execution-explanation").evaluate(
            "node => node.dataset.failureResponseHeld = 'true'"
        )

    page.route(pattern, hold_response)
    page.get_by_role("button", name="Review AI prioritization", exact=True).click()
    if stage == "ranking":
        expect(page.locator("#failure-ai-key")).to_be_visible()
        fill_failure_review(page)
        page.get_by_role("button", name="Prioritize hypotheses", exact=True).click()
        expect(page.locator("#failure-ai-status")).to_contain_text("Requesting advisory")
    else:
        expect(page.locator("#failure-ai-status")).to_contain_text("Loading metadata review")
    expect(page.locator("#execution-explanation")).to_have_attribute(
        "data-failure-response-held", "true"
    )
    page.get_by_role("button", name="Close execution", exact=True).click()
    assert held
    route, response = held.pop()
    with page.expect_response(pattern) as delivered:
        route.fulfill(response=response)
    delivered.value.finished()
    page.evaluate(
        "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
    )
    assert page.locator("#failure-ai-workspace").count() == 0
    assert page.locator("#execution-result").inner_text() == ""


def test_personal_evidence_capacity_refresh_and_account_isolation(account_browser):
    from pathlib import Path

    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    login(page, base)
    storage = page.locator("#personal-storage")
    storage.locator("summary").click()
    expect(page.locator("#storage-status")).to_contain_text("No evidence policy")
    expect(page.locator("#storage-observation")).to_be_empty()
    page.get_by_role("button", name="Execution", exact=True).click()
    expect(page.locator("#execution-status")).to_contain_text("No jobs yet")
    page.get_by_role("button", name="Queue tests", exact=True).click()
    expect(page.locator("#execution-jobs li")).to_have_count(1)
    raw = state["finish_queued_fixture"]()
    page.get_by_role("button", name="Refresh capacity", exact=True).click()
    expect(page.locator("#storage-status")).to_contain_text("Evidence capacity observed")
    expect(page.locator("#storage-observation")).to_contain_text(str(len(raw)) + " bytes")
    expect(page.locator("#storage-observation")).to_contain_text("Artifacts stored: 1")
    expect(page.get_by_role("meter", name="Stored evidence usage")).to_have_attribute(
        "value", str(len(raw))
    )
    assert page.locator("#storage-observation dl").inner_text().count("bytes") == 3
    assert raw.decode() not in storage.inner_text()
    output = os.environ.get("TESTATLAS_DESIGN_OUTPUT")
    page.set_viewport_size({"width": 1440, "height": 1000})
    if output:
        Path(output).mkdir(parents=True, exist_ok=True)
        storage.screenshot(path=str(Path(output) / "08-evidence-capacity-desktop.png"))
    page.set_viewport_size({"width": 320, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    if output:
        storage.screenshot(path=str(Path(output) / "09-evidence-capacity-mobile.png"))
    page.get_by_role("button", name="Sign out", exact=True).click()
    expect(page.locator("#storage-observation")).to_be_empty()
    login(page, base, "b@example.com")
    expect(storage).not_to_have_attribute("open", "")
    storage.locator("summary").click()
    expect(page.locator("#storage-status")).to_contain_text("No evidence policy")
    expect(page.locator("#storage-observation")).to_be_empty()


@pytest.mark.parametrize("mode", ["full", "over_limit", "malformed", "error"])
def test_personal_capacity_attention_and_refresh_recovery(account_browser, mode):
    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    state["seed_history_fixture"](1)
    login(page, base)
    storage = page.locator("#personal-storage")
    storage.locator("summary").click()
    expect(page.locator("#storage-status")).to_contain_text("Evidence capacity observed")

    def respond(route):
        response = route.fetch()
        data = response.json()
        capacity = data["capacity"]
        capacity.update(
            used_bytes=capacity["limit_bytes"] + (mode == "over_limit"),
            available_bytes=0,
            over_limit=mode == "over_limit",
        )
        if mode == "malformed":
            capacity["used_bytes"] = "private-database-detail"
        route.fulfill(status=503 if mode == "error" else 200, json=data)

    page.route("**/api/v2/evidence-storage", respond)
    page.get_by_role("button", name="Refresh capacity", exact=True).click()
    expected = (
        "No evidence capacity is available"
        if mode == "full"
        else "Usage exceeds"
        if mode == "over_limit"
        else "Evidence capacity unavailable"
    )
    expect(page.locator("#storage-status")).to_contain_text(expected)
    if mode in {"malformed", "error"}:
        expect(page.locator("#storage-observation")).to_be_empty()
    assert "private-database-detail" not in storage.inner_text()
    expect(page.get_by_role("button", name="Refresh capacity", exact=True)).to_be_enabled()
    page.unroute("**/api/v2/evidence-storage", respond)
    page.get_by_role("button", name="Refresh capacity", exact=True).click()
    expect(page.locator("#storage-status")).to_contain_text("Evidence capacity observed")
    expect(page.locator("#storage-observation")).to_contain_text("0 bytes")


@pytest.mark.parametrize("action", ["close", "sign_out"])
def test_late_capacity_cannot_restore_closed_or_signed_out_observation(account_browser, action):
    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    state["seed_history_fixture"](1)
    login(page, base)
    held = []

    def hold(route):
        response = route.fetch()
        assert response.status == 200
        held.append((route, response))
        page.locator("#personal-storage").evaluate("node => node.dataset.responseHeld = 'true'")

    page.route("**/api/v2/evidence-storage", hold)
    storage = page.locator("#personal-storage")
    storage.locator("summary").click()
    expect(storage).to_have_attribute("data-response-held", "true")
    if action == "close":
        storage.locator("summary").click()
    else:
        page.get_by_role("button", name="Sign out", exact=True).click()
        expect(page.locator("#personal-workspace")).to_be_hidden()
    route, response = held.pop()
    route.fulfill(response=response)
    page.evaluate(
        "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
    )
    expect(page.locator("#storage-observation")).to_be_empty()
    expect(page.locator("#storage-status")).to_be_empty()
    if action == "sign_out":
        page.unroute("**/api/v2/evidence-storage", hold)
        login(page, base, "b@example.com")
        storage.locator("summary").click()
        expect(page.locator("#storage-status")).to_contain_text("No evidence policy")


def open_retention_result(page, base, state):
    seeded = state["seed_retention_fixture"]()
    login(page, base)
    page.get_by_role("button", name="Execution", exact=True).click()
    page.get_by_role("button", name="Open attempt " + str(seeded[1].attempt_id), exact=True).click()
    page.locator("#evidence-retention summary").click()
    return seeded


def test_personal_reviewed_removal_preserves_outcomes_and_refreshes_capacity(account_browser):
    from pathlib import Path

    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    own, attempt, artifact, raw = open_retention_result(page, base, state)
    storage = page.locator("#personal-storage")
    storage.locator("summary").click()
    expect(page.locator("#storage-observation")).to_contain_text("Artifacts stored: 1")
    panel = page.locator("#evidence-retention")
    preview = panel.get_by_role("button", name="Preview evidence removal", exact=True)
    preview.click()
    expect(page.locator("#retention-preview")).to_contain_text("Bytes to remove: " + str(len(raw)))
    expect(page.locator("#retention-preview")).to_contain_text(str(attempt.attempt_id))
    remove = panel.get_by_role("button", name="Remove reviewed evidence", exact=True)
    expect(remove).to_be_disabled()
    consent = page.locator("#retention-confirm")
    consent.check()
    page.locator("#retention-age").fill("31")
    expect(page.locator("#retention-preview")).to_be_empty()
    expect(consent).not_to_be_checked()
    expect(remove).to_be_hidden()
    preview.click()
    expect(page.locator("#retention-preview")).to_contain_text("Minimum age: 31 days")
    # Re-preview does not require or reuse removal confirmation.
    preview.click()
    expect(page.locator("#retention-status")).to_contain_text("explicitly authorize")
    consent.check()
    panel.locator("summary").click()
    expect(consent).not_to_be_checked()
    panel.locator("summary").click()
    expect(page.locator("#retention-preview")).to_be_empty()
    preview.click()
    expect(page.locator("#retention-preview")).to_contain_text("Minimum age: 31 days")
    page.set_viewport_size({"width": 1440, "height": 1000})
    output = os.environ.get("TESTATLAS_DESIGN_OUTPUT")
    if output:
        Path(output).mkdir(parents=True, exist_ok=True)
        panel.screenshot(path=str(Path(output) / "10-evidence-retention-desktop.png"))
    page.set_viewport_size({"width": 320, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    if output:
        panel.screenshot(path=str(Path(output) / "11-evidence-retention-mobile.png"))
    consent.check()
    remove.click()
    expect(page.locator("#execution-result")).to_contain_text("Evidence expired under retention.")
    expect(page.locator("#execution-result")).to_contain_text(": passed")
    expect(page.locator("#evidence-retention")).to_have_count(0)
    expect(page.locator("#storage-observation")).to_contain_text("Artifacts stored: 0")
    assert own.get_execution(attempt.run_id, attempt.attempt_id) == attempt
    assert own.read_artifact(attempt.attempt_id, artifact.artifact_id) is None
    response = page.request.get(
        base
        + "/api/v2/runs/"
        + str(attempt.run_id)
        + "/executions/"
        + str(attempt.attempt_id)
        + "/artifacts/"
        + artifact.artifact_id,
        headers={"Authorization": "Bearer " + state["token0"]},
    )
    assert response.status == 410


def test_personal_retention_recent_block_and_stale_review_preserve_evidence(account_browser):
    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    own, attempt, artifact, raw = open_retention_result(page, base, state)
    preview = page.get_by_role("button", name="Preview evidence removal", exact=True)
    page.locator("#retention-age").fill("3650")
    preview.click()
    expect(page.locator("#retention-status")).to_contain_text("Evidence is newer")
    expect(page.locator("#retention-preview")).to_be_empty()
    page.locator("#retention-age").fill("30")
    preview.click()
    expect(page.locator("#retention-preview")).to_contain_text("Review evidence removal")
    with own._connect() as db:
        db.execute(
            "UPDATE evidence_retention_clocks SET saved_at=%s WHERE attempt_id=%s",
            ((datetime.now(UTC) - timedelta(days=39)).isoformat(), str(attempt.attempt_id)),
        )
    page.locator("#retention-confirm").check()
    page.get_by_role("button", name="Remove reviewed evidence", exact=True).click()
    expect(page.locator("#retention-status")).to_contain_text("conditions changed")
    expect(page.locator("#retention-confirm")).not_to_be_checked()
    expect(page.locator("#retention-preview")).to_be_empty()
    expect(page.get_by_role("button", name="Remove reviewed evidence", exact=True)).to_be_hidden()
    assert own.artifact_purge(attempt.attempt_id) is None
    assert own.read_artifact(attempt.attempt_id, artifact.artifact_id) == raw
    page.get_by_role("button", name="Refresh saved result", exact=True).click()
    expect(page.locator("#retention-preview")).to_be_empty()
    page.locator("#evidence-retention summary").click()
    preview.click()
    expect(page.locator("#retention-preview")).to_contain_text("Review evidence removal")
    page.locator("#retention-confirm").check()
    page.get_by_role("button", name="Close execution", exact=True).click()
    expect(page.locator("#evidence-retention")).to_have_count(0)
    page.get_by_role("button", name="Sign out", exact=True).click()
    login(page, base, "b@example.com")
    expect(page.locator("#execution-result")).to_be_empty()


@pytest.mark.parametrize("action", ["close", "sign_out"])
@pytest.mark.parametrize("stage", ["preview", "removal"])
def test_late_retention_responses_cannot_restore_closed_or_signed_out_result(
    account_browser, action, stage
):
    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    own, attempt, artifact, raw = open_retention_result(page, base, state)
    held = []
    if stage == "removal":
        page.get_by_role("button", name="Preview evidence removal", exact=True).click()
        expect(page.locator("#retention-preview")).to_contain_text("Review evidence removal")
        page.locator("#retention-confirm").check()

    def hold(route):
        response = route.fetch()
        assert response.status == 200 and response.json()["status"] == (
            "eligible" if stage == "preview" else "purged"
        )
        held.append((route, response))
        page.locator("#evidence-retention").evaluate("node => node.dataset.responseHeld = 'true'")

    page.route("**/evidence-retention?**" if stage == "preview" else "**/evidence-retention", hold)
    page.get_by_role(
        "button",
        name="Preview evidence removal" if stage == "preview" else "Remove reviewed evidence",
        exact=True,
    ).click()
    expect(page.locator("#evidence-retention")).to_have_attribute("data-response-held", "true")
    page.get_by_role(
        "button", name="Close execution" if action == "close" else "Sign out", exact=True
    ).click()
    route, response = held.pop()
    route.fulfill(response=response)
    page.evaluate(
        "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
    )
    expect(page.locator("#evidence-retention")).to_have_count(0)
    expect(page.locator("#execution-result")).to_be_empty()
    assert (own.artifact_purge(attempt.attempt_id) is not None) is (stage == "removal")
    assert own.read_artifact(attempt.attempt_id, artifact.artifact_id) == (
        None if stage == "removal" else raw
    )


def test_personal_plan_inspection_counts_filters_definitions_and_mobile(account_browser):
    from pathlib import Path

    from pg_fixtures import dump_store
    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    own, plan = state["seed_inspection_fixture"]()
    before = dump_store(own)
    login(page, base)
    opener = page.get_by_role("button", name="Inspect plan", exact=True)
    opener.click()
    panel = page.locator("#plan-inspection")
    expect(page.locator("#inspection-status")).to_contain_text("Saved plan loaded")
    expect(page.locator("#inspection-heading")).to_be_focused()
    expect(panel).to_contain_text(plan.inventory.commit_sha)
    expect(panel).to_contain_text("Saved definitions only")
    assert [
        int(value) for value in panel.locator(".inspection-metrics dd").all_text_contents()
    ] == [
        len(plan.inventory.modules),
        len(plan.tests),
        len(plan.inventory.modules) - len(plan.tests),
    ]
    expect(page.locator("#inspection-modules>li")).to_have_count(25)
    page.get_by_role("button", name="Next modules", exact=True).click()
    expect(page.locator("#inspection-modules>li")).to_have_count(11)
    expect(page.locator("#inspection-module-status")).to_contain_text("26–36 of 36")
    page.get_by_role("button", name="Previous modules", exact=True).click()
    search = page.get_by_label("Search modules", exact=True)
    search.fill("Module29")
    expect(page.locator("#inspection-modules>li")).to_have_count(1)
    expect(search).to_be_focused()
    search.fill("no-such-module")
    expect(page.locator("#inspection-module-status")).to_have_text(
        "No modules match these filters."
    )
    search.fill("")
    page.get_by_label("Module group", exact=True).select_option("api")
    expect(page.locator("#inspection-modules>li")).to_have_count(1)
    page.locator("#inspection-modules .inspection-module>summary").click()
    expect(panel).to_contain_text("Expectation basis: assumption")
    page.get_by_role("link", name="Open pinned source", exact=True).first.wait_for()
    for href in panel.locator("a").evaluate_all("nodes => nodes.map(node => node.href)"):
        assert href.startswith(
            "https://github.com/example/fixture/blob/" + plan.inventory.commit_sha + "/"
        )
    page.get_by_text("Full saved definition", exact=True).click()
    expect(panel.locator(".inspection-check pre")).to_contain_text(
        plan.tests[0].test_id
        if plan.tests[0].kind == "api"
        else next(t.test_id for t in plan.tests if t.kind == "api")
    )
    page.get_by_label("Module group", exact=True).select_option("support")
    expect(page.locator("#inspection-modules>li")).to_have_count(2)
    page.locator("#inspection-modules .inspection-module>summary").first.click()
    expect(panel).to_contain_text("No saved check references this module")
    page.get_by_label("Module group", exact=True).select_option("all")
    search.fill("app/page.tsx")
    page.locator("#inspection-modules .inspection-module>summary").click()
    page.locator("#inspection-setup>summary").click()
    expect(panel).to_contain_text("Setup inference does not verify")
    page.set_viewport_size({"width": 1440, "height": 1000})
    output = os.environ.get("TESTATLAS_DESIGN_OUTPUT")
    if output:
        Path(output).mkdir(parents=True, exist_ok=True)
        panel.screenshot(path=str(Path(output) / "12-plan-inspection-desktop.png"))
    page.set_viewport_size({"width": 320, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    if output:
        panel.screenshot(path=str(Path(output) / "13-plan-inspection-mobile.png"))
    assert not state["github_reads"] and dump_store(own) == before
    page.get_by_role("button", name="Close plan inspection", exact=True).click()
    expect(panel).to_be_hidden()
    expect(opener).to_be_focused()
    expect(page.locator("#inspection-content")).to_be_empty()


def test_private_plan_inspection_escapes_text_and_rejects_unpinned_links(account_browser):
    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    own, plan = state["seed_inspection_fixture"](private=True, components=0)
    payload = plan.model_dump(mode="json")
    marker = '<img src=x onerror="window.inspectionInjected=true">'
    payload["tests"][0]["title"] = marker
    payload["inventory"]["modules"][0]["source_url"] = "https://evil.invalid/track"
    payload["setup"]["blockers"] = [marker]
    with own._connect() as db:
        db.execute(
            "UPDATE run_plans SET payload=%s WHERE id=%s", (json.dumps(payload), str(plan.run_id))
        )
    login(page, base)
    page.get_by_role("button", name="Inspect plan", exact=True).click()
    expect(page.locator("#inspection-status")).to_contain_text("Saved plan loaded")
    panel = page.locator("#plan-inspection")
    expect(panel).to_contain_text("Private repository")
    page.locator("#inspection-modules .inspection-module>summary").first.click()
    expect(panel).to_contain_text(marker)
    expect(panel).to_contain_text("No verified pinned GitHub source link")
    assert panel.locator("img").count() == 0
    assert panel.locator('a[href*="evil.invalid"]').count() == 0
    assert page.evaluate("typeof window.inspectionInjected") == "undefined"
    assert panel.locator("input[type=password]").count() == 0
    assert not state["github_reads"] and not state["private_calls"]


@pytest.mark.parametrize("failure", ["unmapped", "duplicate", "wrong_run"])
def test_plan_inspection_rejects_inconsistent_data_and_can_reload(account_browser, failure):
    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    _, plan = state["seed_inspection_fixture"](components=0)
    login(page, base)
    pattern = "**/api/v2/runs/" + str(plan.run_id)

    def inconsistent(route):
        response = route.fetch()
        assert response.status == 200
        data = response.json()
        if failure == "unmapped":
            data["tests"][0]["module_id"] = "not-a-discovered-module"
        elif failure == "duplicate":
            data["inventory"]["modules"].append(data["inventory"]["modules"][0])
        else:
            data["run_id"] = str(uuid4())
        route.fulfill(json=data)

    page.route(pattern, inconsistent)
    page.get_by_role("button", name="Inspect plan", exact=True).click()
    page.get_by_role("button", name="Reload plan", exact=True).click()
    expect(page.locator("#inspection-status")).to_contain_text("Plan inspection unavailable")
    expect(page.locator("#inspection-content")).to_be_empty()
    page.unroute(pattern, inconsistent)
    page.get_by_role("button", name="Reload plan", exact=True).click()
    expect(page.locator("#inspection-status")).to_contain_text("Saved plan loaded")
    expect(page.locator("#inspection-modules>li")).to_have_count(6)


def test_plan_inspection_empty_inventory_and_setup_blockers_are_explicit(account_browser):
    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    own, plan = state["seed_inspection_fixture"](components=0)
    empty = plan.model_copy(
        update={
            "inventory": plan.inventory.model_copy(update={"modules": ()}),
            "tests": (),
            "setup": plan.setup.model_copy(
                update={
                    "status": "needs_review",
                    "blockers": ("Missing controlled setup declaration.",),
                }
            ),
        }
    )
    with own._connect() as db:
        db.execute(
            "UPDATE run_plans SET payload=%s WHERE id=%s",
            (empty.model_dump_json(), str(plan.run_id)),
        )
    login(page, base)
    page.get_by_role("button", name="Inspect plan", exact=True).click()
    expect(page.locator("#inspection-module-status")).to_have_text(
        "No modules were discovered in this saved plan."
    )
    assert page.locator(".inspection-metrics dd").all_text_contents() == ["0", "0", "0"]
    expect(page.get_by_text("Execution setup required", exact=True)).to_be_visible()
    page.get_by_role("button", name="Review setup requirements", exact=True).click()
    expect(page.locator("#inspection-setup")).to_contain_text(
        "Missing controlled setup declaration."
    )
    expect(page.get_by_role("button", name="Next modules", exact=True)).to_be_disabled()


@pytest.mark.parametrize("action", ["close", "sign_out"])
def test_late_plan_inspection_cannot_restore_closed_or_other_account_view(account_browser, action):
    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    _, plan = state["seed_inspection_fixture"](private=True, components=0)
    login(page, base)
    held = []

    def hold(route):
        response = route.fetch()
        assert response.status == 200
        held.append((route, response))
        page.locator("#plan-inspection").evaluate("node => node.dataset.responseHeld = 'true'")

    page.route("**/api/v2/runs/" + str(plan.run_id), hold)
    opener = page.get_by_role("button", name="Inspect plan", exact=True)
    opener.click()
    page.get_by_role("button", name="Reload plan", exact=True).click()
    expect(page.locator("#plan-inspection")).to_have_attribute("data-response-held", "true")
    page.get_by_role(
        "button", name="Close plan inspection" if action == "close" else "Sign out", exact=True
    ).click()
    route, response = held.pop()
    route.fulfill(response=response)
    page.evaluate(
        "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
    )
    expect(page.locator("#inspection-content")).to_be_empty()
    expect(page.locator("#plan-inspection")).to_be_hidden()
    if action == "close":
        expect(opener).to_be_focused()
    else:
        login(page, base, "b@example.com")
        expect(page.locator("#inspection-content")).to_be_empty()
        response = page.request.get(
            base + "/api/v2/runs/" + str(plan.run_id),
            headers={"Authorization": "Bearer " + state["token1"]},
        )
        assert response.status == 404


def test_old_plan_response_cannot_replace_a_new_selection(account_browser):
    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    own, plan = state["seed_inspection_fixture"](components=0)
    other = plan.model_copy(
        update={
            "run_id": uuid4(),
            "created_at": datetime.now(UTC),
            "tests": (),
            "inventory": plan.inventory.model_copy(update={"modules": ()}),
        }
    )
    own.save(other)
    login(page, base)
    held = []

    def hold(route):
        response = route.fetch()
        held.append((route, response))
        page.locator("#plan-inspection").evaluate("node => node.dataset.responseHeld = 'true'")

    page.route("**/api/v2/runs/" + str(plan.run_id), hold)
    page.locator('#personal-plans li[data-run-id="' + str(plan.run_id) + '"]').get_by_role(
        "button", name="Inspect plan", exact=True
    ).click()
    page.get_by_role("button", name="Reload plan", exact=True).click()
    expect(page.locator("#plan-inspection")).to_have_attribute("data-response-held", "true")
    page.get_by_role("navigation", name="Repository workflow").get_by_role(
        "button", name="Repositories", exact=True
    ).click()
    page.locator('#personal-plans li[data-run-id="' + str(other.run_id) + '"]').get_by_role(
        "button", name="Inspect plan", exact=True
    ).click()
    expect(page.locator("#inspection-status")).to_contain_text("Saved plan loaded")
    expect(page.locator("#inspection-content")).to_contain_text(str(other.run_id))
    route, response = held.pop()
    route.fulfill(response=response)
    page.evaluate(
        "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
    )
    expect(page.locator("#inspection-content")).to_contain_text(str(other.run_id))
    expect(page.locator("#inspection-module-status")).to_have_text(
        "No modules were discovered in this saved plan."
    )


def immediate_fixture(page, saved, state, *, hold=False, running=False, invalid=None):
    state["app"].state.tenant_immediate_controls_enabled = True
    plan = saved[0]
    seen, held = [], []
    attempt = str(uuid4())

    def gateway(route):
        request = route.request
        assert request.headers["authorization"] == "Bearer " + state["token0"]
        path = urlsplit(request.url).path
        if path.endswith("/status"):
            route.fulfill(
                json={
                    "enabled": "false" if invalid == "status" else True,
                    "backend_configured": True,
                    "supports_credentials": True,
                }
            )
        elif path.endswith("/requirements"):
            route.fulfill(
                json={
                    "run_id": str(plan.run_id),
                    "commit_sha": plan.inventory.commit_sha,
                    "repository_access": plan.repository_access,
                    "suite_kind": plan.suite_kind,
                    "test_count": len(plan.tests),
                    "plan_sha256": "f" * 64,
                    "latest_attempt_id": attempt if running else None,
                    "latest_status": "running" if running else None,
                    "named_secrets": [],
                    "api_bearer_tests": [],
                }
            )
        elif path.endswith("/cancel"):
            route.fulfill(
                json={
                    "run_id": str(plan.run_id),
                    "attempt_id": attempt,
                    "status": "unverified" if invalid == "cancel" else "cancelled",
                    "cleanup_confirmed": True,
                }
            )
        else:
            seen.append(request.post_data_json)
            body = {
                "run_id": str(plan.run_id),
                "commit_sha": plan.inventory.commit_sha,
                "attempt_id": attempt,
                "status": "running",
            }
            if hold:
                held.append((route, body))
                page.locator("#immediate-controls").evaluate("node => node.dataset.held = 'true'")
            else:
                route.fulfill(status=202, json=body)

    page.route("**/workers/*/api/worker/v1/**", gateway)
    return seen, held


def test_immediate_review_consent_admission_and_exact_cancellation(account_browser):
    from playwright.sync_api import expect

    page, base, saved, _, state = account_browser
    seen, _ = immediate_fixture(page, saved, state)
    login(page, base)
    page.get_by_role("button", name="Execution", exact=True).click()
    page.get_by_role("button", name="Review worker requirements", exact=True).click()
    submit = page.get_by_role("button", name="Start immediate execution", exact=True)
    expect(submit).to_be_disabled()
    page.locator("#immediate-consent").check()
    submit.click()
    expect(page.locator("#immediate-status")).to_contain_text("Execution admitted")
    assert seen == [{"plan_sha256": "f" * 64, "latest_attempt_id": None, "allow_execution": True}]
    page.get_by_role("button", name="Cancel immediate execution", exact=True).click()
    expect(page.locator("#immediate-status")).to_contain_text("cancelled")
    page.set_viewport_size({"width": 320, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    page.get_by_role("button", name="Review worker requirements", exact=True).click()
    expect(submit).to_be_disabled()


@pytest.mark.parametrize("action", ["close", "sign_out"])
def test_late_immediate_admission_cannot_restore_closed_or_signed_out_view(account_browser, action):
    from playwright.sync_api import expect

    page, base, saved, _, state = account_browser
    seen, held = immediate_fixture(page, saved, state, hold=True)
    login(page, base)
    page.get_by_role("button", name="Execution", exact=True).click()
    page.get_by_role("button", name="Review worker requirements", exact=True).click()
    page.locator("#immediate-consent").check()
    page.get_by_role("button", name="Start immediate execution", exact=True).click()
    expect(page.locator("#immediate-controls")).to_have_attribute("data-held", "true")
    expect(page.locator("#immediate-consent")).not_to_be_checked()
    page.get_by_role(
        "button", name="Close execution" if action == "close" else "Sign out", exact=True
    ).click()
    route, body = held.pop()
    route.fulfill(status=202, json=body)
    page.evaluate(
        "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
    )
    expect(page.locator("#immediate-controls")).to_be_hidden()
    expect(page.locator("#immediate-controls")).to_be_empty()
    assert len(seen) == 1


def test_private_immediate_checkout_clears_token_before_sending(account_browser):
    from playwright.sync_api import expect

    page, base, saved, _, state = account_browser
    state["seed_inspection_fixture"](private=True, components=0)
    seen, held = immediate_fixture(page, saved, state, hold=True)
    login(page, base)
    page.get_by_role("button", name="Execution", exact=True).click()
    page.get_by_role("button", name="Review worker requirements", exact=True).click()
    token = "github_pat_" + "z" * 70
    page.locator("#immediate-github").fill(token)
    page.locator("#immediate-source-consent").check()
    page.locator("#immediate-consent").check()
    page.get_by_role("button", name="Start immediate execution", exact=True).click()
    expect(page.locator("#immediate-controls")).to_have_attribute("data-held", "true")
    expect(page.locator("#immediate-github")).to_have_value("")
    expect(page.locator("#immediate-source-consent")).not_to_be_checked()
    assert seen[0]["private_access"] == {"github_token": token, "allow_private_source": True}
    route, body = held.pop()
    route.fulfill(status=409, json={"detail": "review changed"})
    expect(page.locator("#immediate-status")).to_contain_text("Admission unconfirmed")
    assert page.locator("#immediate-controls input[type=password]").count() == 0
    assert len(seen) == 1


def test_reopened_immediate_worker_can_cancel_latest_running_attempt(account_browser):
    from playwright.sync_api import expect

    page, base, saved, _, state = account_browser
    seen, _ = immediate_fixture(page, saved, state, running=True)
    login(page, base)
    page.get_by_role("button", name="Execution", exact=True).click()
    page.get_by_role("button", name="Review worker requirements", exact=True).click()
    expect(page.get_by_role("button", name="Start immediate execution", exact=True)).to_have_count(
        0
    )
    page.get_by_role("button", name="Cancel immediate execution", exact=True).click()
    expect(page.locator("#immediate-status")).to_contain_text("cancelled")
    assert not seen


@pytest.mark.parametrize("invalid", ["status", "cancel"])
def test_immediate_worker_malformed_responses_fail_closed(account_browser, invalid):
    from playwright.sync_api import expect

    page, base, saved, _, state = account_browser
    seen, _ = immediate_fixture(page, saved, state, running=True, invalid=invalid)
    login(page, base)
    page.get_by_role("button", name="Execution", exact=True).click()
    page.get_by_role("button", name="Review worker requirements", exact=True).click()
    if invalid == "status":
        expect(page.locator("#immediate-status")).to_contain_text(
            "requirements unavailable or inconsistent"
        )
        expect(
            page.get_by_role("button", name="Cancel immediate execution", exact=True)
        ).to_have_count(0)
    else:
        page.get_by_role("button", name="Cancel immediate execution", exact=True).click()
        expect(page.locator("#immediate-status")).to_contain_text("response inconsistent")
    expect(page.get_by_role("button", name="Start immediate execution", exact=True)).to_have_count(
        0
    )
    assert not seen


@pytest.mark.parametrize("path", ["login", "register"])
def test_password_visibility_preserves_submission_and_clears_revealed_values(account_browser, path):
    from playwright.sync_api import expect

    page, base, _, calls, _ = account_browser
    page.set_viewport_size({"width": 320, "height": 780})
    page.goto(base + "/" + path)
    form = page.locator("#" + path + "-form")
    password = form.get_by_label("Password", exact=True)
    password.fill(PASSWORD)
    toggle = form.locator(".password-toggle").first
    toggle.focus()
    page.keyboard.press("Space")
    expect(password).to_have_attribute("type", "text")
    expect(password).to_have_value(PASSWORD)
    expect(toggle).to_have_attribute("aria-pressed", "true")
    expect(toggle).to_have_accessible_name("Hide password")
    assert not calls
    toggle.click()
    expect(password).to_have_attribute("type", "password")
    toggle.click()
    if path == "register":
        confirm = form.get_by_label("Confirm password", exact=True)
        confirm.fill(PASSWORD)
        form.get_by_role("button", name="Show confirm password", exact=True).click()
        expect(confirm).to_have_attribute("type", "text")
    form.get_by_label("Email", exact=True).fill("a@example.com")
    form.get_by_role(
        "button", name="Sign in" if path == "login" else "Create account", exact=True
    ).click()
    expect(password).to_have_value("")
    expect(password).to_have_attribute("type", "password")
    expect(toggle).to_have_attribute("aria-pressed", "false")
    if path == "register":
        expect(page.get_by_role("status")).to_contain_text("Check your email")
        expect(confirm).to_have_value("")
        expect(confirm).to_have_attribute("type", "password")
    else:
        expect(page.locator("#personal-workspace")).to_be_visible()
        page.get_by_role("button", name="Sign out", exact=True).click()
        expect(password).to_have_value("")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


@pytest.mark.parametrize("reduced", [True, False])
def test_workspace_motion_respects_preference_and_explains_analysis(account_browser, reduced):
    from playwright.sync_api import expect

    page, base, _, _, _ = account_browser
    page.emulate_media(reduced_motion="reduce" if reduced else "no-preference")
    login(page, base)
    expect(page.get_by_role("navigation", name="Repository workflow")).to_be_visible()
    expect(page.get_by_text("Rule-based intake", exact=True)).to_be_visible()
    expect(page.locator("#plans-empty")).to_be_hidden()
    expect(page.locator("#personal-plans")).not_to_have_attribute("aria-busy", "true")
    if reduced:
        assert page.locator("#personal-workspace").evaluate(
            "element => element.getAnimations({subtree:true}).every(a => a.playState !== 'running')"
        )
    page.get_by_role("button", name="Review source", exact=True).click()
    expect(page.get_by_text("Source review, then optional AI", exact=True)).to_be_visible()
    expect(page.locator("#ai-proposal-form legend")).to_have_text("Connect your model")
    page.set_viewport_size({"width": 320, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


def test_empty_repository_library_is_explicit_and_cleared_on_signout(account_browser):
    from playwright.sync_api import expect

    page, base, _, _, _ = account_browser
    page.route(
        "**/api/v2/runs", lambda route: route.fulfill(json={"items": [], "next_before": None})
    )
    login(page, base)
    expect(page.locator("#plans-empty")).to_be_visible()
    expect(page.locator("#personal-plans li")).to_have_count(0)
    expect(page.locator("#personal-plans")).not_to_have_attribute("aria-busy", "true")
    nav = page.get_by_role("navigation", name="Repository workflow")
    nav.get_by_role("button", name="Model & API key", exact=True).click()
    expect(page.locator("#model-start")).to_be_visible()
    expect(page.locator("#model-start-heading")).to_be_focused()
    expect(page.locator("#metric-plans")).to_have_text("0")
    expect(page.locator("#metric-checks")).to_have_text("—")
    page.locator("#model-connect-repository").click()
    expect(page.locator("#model-start")).to_be_hidden()
    expect(page.get_by_label("GitHub repository URL", exact=True)).to_be_focused()
    page.get_by_role("button", name="Sign out", exact=True).click()
    expect(page.locator("#plans-empty")).to_be_hidden()


def test_rejected_repository_url_has_actionable_error_and_can_be_corrected(account_browser):
    from playwright.sync_api import expect

    page, base, _, calls, _ = account_browser
    login(page, base)
    before = list(calls)
    form = page.locator("#plan-form")
    field = form.get_by_label("GitHub repository URL", exact=True)
    field.fill("https://github.com/example/fixture (https://github.com/example/fixture)")
    with page.expect_response(
        lambda response: response.url.endswith("/api/v2/runs") and response.request.method == "POST"
    ) as rejected:
        form.get_by_role("button", name="Create plan", exact=True).click()
    assert rejected.value.status == 422
    expect(page.locator("#repository-url-error")).to_contain_text("without labels, parentheses")
    expect(field).to_have_attribute("aria-invalid", "true")
    expect(page.get_by_role("status")).to_contain_text("Repository request rejected")
    assert calls == before
    field.fill("https://github.com/example/fixture")
    expect(page.locator("#repository-url-error")).to_be_hidden()
    expect(field).not_to_have_attribute("aria-invalid", "true")
    with page.expect_response(
        lambda response: response.url.endswith("/api/v2/runs") and response.request.method == "POST"
    ) as corrected:
        form.get_by_role("button", name="Create plan", exact=True).click()
    assert corrected.value.status == 201
    expect(page.get_by_role("status")).to_have_text("Plan saved. No tests were run.")
    expect(page.locator("#personal-plans li")).to_have_count(2)


def test_workflow_navigation_exposes_model_inputs_module_map_and_execution(account_browser):
    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    state["seed_inspection_fixture"](components=3)
    attempts = state["seed_history_fixture"](count=2)
    login(page, base)
    nav = page.get_by_role("navigation", name="Repository workflow")
    expect(page.locator("#metric-modules")).to_have_text("9")
    expect(page.locator("#metric-checks")).to_have_text("3")
    nav.get_by_role("button", name="Model & API key", exact=True).click()
    expect(page.locator("#model-settings-heading")).to_be_focused()
    expect(page.get_by_label("Provider API key", exact=True)).to_be_visible()
    expect(page.locator("#ai-key")).to_be_disabled()
    nav.get_by_role("button", name="Module map", exact=True).click()
    expect(page.locator("#plan-inspection")).to_be_visible()
    expect(page.locator(".module-map svg")).to_have_attribute("role", "img")
    expect(page.locator(".module-map svg")).to_have_attribute(
        "aria-label",
        "UI pages & components: 6 modules, 2 saved checks. "
        "API endpoints: 1 modules, 1 saved checks. "
        "Services & existing tests: 2 modules, 0 saved checks",
    )
    page.get_by_role("button", name="API endpoints (1)", exact=True).click()
    expect(page.locator("#inspection-group")).to_have_value("api")
    expect(page.locator("#inspection-modules>li")).to_have_count(1)
    nav.get_by_role("button", name="Generate tests", exact=True).click()
    expect(page.locator("#plan-inspection")).to_be_hidden()
    expect(page.get_by_label("Provider API key", exact=True)).to_be_visible()
    expect(page.locator("#ai-setup-note")).to_contain_text("Analyze pinned source first")
    expect(page.locator("#ai-key")).to_be_disabled()
    page.get_by_role("button", name="Analyze pinned source", exact=True).click()
    expect(page.locator("#ai-key")).to_be_enabled()
    page.get_by_label("Provider API key", exact=True).fill(MODEL_KEY)
    nav.get_by_role("button", name="Model & API key", exact=True).click()
    expect(page.get_by_label("Provider API key", exact=True)).to_have_value(MODEL_KEY)
    nav.get_by_role("button", name="Generate tests", exact=True).click()
    expect(page.locator("#review-proposals-heading")).to_be_focused()
    expect(page.get_by_label("Provider API key", exact=True)).to_have_value(MODEL_KEY)
    nav.get_by_role("button", name="Module map", exact=True).click()
    expect(page.locator("#ai-key")).to_have_value("")
    nav.get_by_role("button", name="Run & evidence", exact=True).click()
    expect(page.locator("#source-review")).to_be_hidden()
    expect(page.locator("#execution-workspace")).to_be_visible()
    expect(page.locator("#execution-status")).not_to_be_empty()
    page.get_by_role("button", name="Open attempt " + str(attempts[-1]), exact=True).click()
    expect(page.locator(".outcome-chart dd")).to_have_text(["0", "3", "0"])
    nav.get_by_role("button", name="Evidence storage", exact=True).click()
    expect(page.locator("#execution-workspace")).to_be_hidden()
    expect(page.locator("#personal-storage")).to_have_attribute("open", "")
    expect(page.locator("#personal-storage>summary")).to_be_focused()
    expect(page.locator("#ai-key")).to_have_value("")
    page.set_viewport_size({"width": 320, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    nav.get_by_role("button", name="Repositories", exact=True).click()
    expect(page.locator("#execution-workspace")).to_be_hidden()
    expect(page.locator("#plan-form")).to_be_visible()
    page.get_by_role("button", name="Sign out", exact=True).click()
    expect(page.locator("[data-workflow=design]")).to_be_disabled()


def test_sidebar_model_setup_stays_visible_when_providers_fail(account_browser):
    from pathlib import Path

    from playwright.sync_api import expect

    page, base, _, _, _ = account_browser
    page.route("**/api/v2/source-providers", lambda route: route.fulfill(status=503, json={}))
    login(page, base)
    nav = page.get_by_role("navigation", name="Repository workflow")
    nav.get_by_role("button", name="Model & API key", exact=True).click()
    expect(page.locator("#source-status")).to_contain_text("Source review unavailable")
    expect(page.get_by_label("Provider API key", exact=True)).to_be_visible()
    expect(page.locator("#ai-key")).to_be_disabled()
    expect(page.locator("#ai-setup-note")).to_contain_text("Model providers are unavailable")
    output = os.environ.get("TESTATLAS_DESIGN_OUTPUT")
    for width in (1440, 768, 320):
        page.set_viewport_size({"width": width, "height": 1000})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        if width == 1440:
            sidebar = page.locator(".workspace-sidebar").bounding_box()
            content = page.locator("#source-review").bounding_box()
            assert sidebar["x"] + sidebar["width"] <= content["x"]
            assert page.locator("#workspace-heading").bounding_box()["x"] >= content["x"]
        if output:
            Path(output).mkdir(parents=True, exist_ok=True)
            page.evaluate("window.scrollTo(0, 0)")
            page.screenshot(path=str(Path(output) / f"sidebar-model-{width}.png"), full_page=True)
    page.emulate_media(reduced_motion="reduce")
    assert (
        page.locator(".workspace-sidebar").evaluate(
            "element => getComputedStyle(element).animationName"
        )
        == "none"
    )
    nav.get_by_role("button", name="Repositories", exact=True).click()
    expect(page.locator("#plan-form")).to_be_visible()


def test_large_module_map_opens_without_another_database_request_and_refresh_times_out(
    account_browser,
):
    from pathlib import Path

    from playwright.sync_api import expect

    page, base, _, _, state = account_browser
    _, plan = state["seed_inspection_fixture"](components=293)
    login(page, base)
    held = []

    def hold(route):
        held.append(route)
        page.locator("#plan-inspection").evaluate("node => node.dataset.refreshHeld = 'true'")

    page.route("**/api/v2/runs/" + str(plan.run_id), hold)
    nav = page.get_by_role("navigation", name="Repository workflow")
    nav.get_by_role("button", name="Module map", exact=True).click()
    expect(page.locator("#inspection-status")).to_contain_text("loaded from this session")
    expect(page.locator("#metric-modules")).to_have_text("299")
    expect(page.locator("#inspection-modules>li")).to_have_count(25)
    assert not held
    if output := os.environ.get("TESTATLAS_DESIGN_OUTPUT"):
        Path(output).mkdir(parents=True, exist_ok=True)
        page.set_viewport_size({"width": 1440, "height": 1000})
        page.evaluate("window.scrollTo(0, 0)")
        page.screenshot(
            path=str(Path(output) / "portfolio-workspace-module-map.png"),
            full_page=True,
            animations="disabled",
        )
    page.clock.install()
    page.get_by_role("button", name="Reload plan", exact=True).click()
    expect(page.locator("#plan-inspection")).to_have_attribute("data-refresh-held", "true")
    page.clock.fast_forward(12001)
    expect(page.locator("#inspection-status")).to_contain_text("Plan inspection unavailable")
    expect(page.get_by_role("button", name="Reload plan", exact=True)).to_be_enabled()
    held.pop().fulfill(json=plan.model_dump(mode="json"))
    page.get_by_role("button", name="Next: connect your model →", exact=True).click()
    expect(page.locator("#model-settings-heading")).to_be_focused()
    expect(page.get_by_label("Provider API key", exact=True)).to_be_visible()
