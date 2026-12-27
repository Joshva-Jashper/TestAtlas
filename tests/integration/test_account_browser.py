"""Real account UI + PostgreSQL owner isolation; only Supabase Auth traffic is mocked."""

import base64
import io
import json
import os
import socket
import threading
import time
import zipfile

import httpx
import pytest
import uvicorn
from pg_fixtures import owner_for, store_for
from test_postgres_runs import plan

from testatlas.config import Settings
from testatlas.main import create_app

pytestmark = pytest.mark.skipif(
    os.environ.get("TESTATLAS_DASHBOARD_BROWSER") != "1",
    reason="Account browser acceptance required",
)
REF = "a" * 20
PASSWORD = "private-fixture-password-9371"


@pytest.fixture
def account_browser(tmp_path, launch_dashboard_browser):
    playwright = pytest.importorskip("playwright.sync_api")
    owners = [owner_for(tmp_path / name) for name in ("a", "b")]
    saved = [plan(i + 1) for i in range(2)]
    for owner, item in zip(owners, saved, strict=True):
        store_for(owner).save(item)
    tokens, calls, state = {}, [], {"short": False, "logout_error": False}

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
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        return (
            httpx.Response(200, json=user(tokens[token]))
            if token in tokens
            else httpx.Response(401)
        )

    app = create_app(
        settings=Settings(
            _env_file=None, tenant_project_ref=REF, tenant_publishable_key="sb_publishable_fixture"
        )
    )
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
                    "Access-Control-Allow-Methods": "POST,GET,OPTIONS",
                    "content-type": "application/json",
                }
                if request.method == "OPTIONS":
                    route.fulfill(status=204, headers=headers)
                    return
                assert request.headers["apikey"] == "sb_publishable_fixture"
                calls.append(request.url)
                if "/signup" in request.url:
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
                    if body["password"] != PASSWORD:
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
