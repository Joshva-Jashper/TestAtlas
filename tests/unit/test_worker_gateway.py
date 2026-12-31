"""Dedicated owner control: real PostgreSQL, verified mocked Auth and controlled execution."""

import json
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from pg_fixtures import dump_store, rejecting_factory, store_for, trace_queries
from pydantic import SecretStr
from test_execution import FixtureExecution, mixed_plan
from test_preflight_backend import request_for
from test_preflight_service import FixtureSource
from test_private_source import TOKEN, git_fixture
from test_test_credentials import PASSWORD, bearer_plan, restricted_archive, secret_plan

from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
from testatlas.sandbox.evidence import validate_evidence
from testatlas.sandbox.worker_gateway import (
    MAX_GATEWAY_BODY,
    GatewayBoundary,
    ReviewedExecutionRequest,
    browser_origin,
    create_worker_gateway,
)
from testatlas.services.execution import ExecutionService
from testatlas.services.preflight import WorkerPolicy
from testatlas.services.reviewed_execution import (
    ExecutionReviewChanged,
    claim_reviewed_execution,
    read_execution_review,
)
from testatlas.services.supabase_identity import SupabaseIdentityVerifier

AUTH = {"Authorization": "Bearer gateway-owner"}
ORIGIN = {"Origin": "https://account.example"}


@pytest.fixture
def gateway(tmp_path):
    store, other = store_for(tmp_path / "own"), store_for(tmp_path / "other")
    plan = mixed_plan()
    store.save(plan)
    other.save(plan)
    backend, auth_calls = FixtureExecution(), []
    request = request_for()
    service = ExecutionService(
        store,
        backend=backend,
        policy=WorkerPolicy(request.security, request.limits),
        source=FixtureSource(),
    )

    def verify(request):
        token = request.headers["authorization"]
        auth_calls.append(token)
        if token not in ("Bearer gateway-owner", "Bearer gateway-other"):
            return httpx.Response(401)
        return httpx.Response(
            200,
            json={
                "id": str(store.owner_id if token.endswith("owner") else other.owner_id),
                "role": "authenticated",
                "aud": "authenticated",
                "is_anonymous": False,
                "user_metadata": {"owner_id": str(store.owner_id)},
            },
        )

    verifier = SupabaseIdentityVerifier(
        "a" * 20, SecretStr("sb_publishable_fixture"), transport=httpx.MockTransport(verify)
    )
    app = create_worker_gateway(service, verifier, origin=ORIGIN["Origin"], enabled=True)
    with TestClient(app) as client:
        yield client, app, store, other, plan, service, backend, auth_calls


def root(plan):
    return "/api/worker/v1/runs/" + str(plan.run_id)


def submission(client, plan):
    r = client.get(root(plan) + "/requirements", headers=AUTH)
    assert r.status_code == 200, r.text
    d = r.json()
    return {
        "plan_sha256": d["plan_sha256"],
        "latest_attempt_id": d["latest_attempt_id"],
        "allow_execution": True,
    }


def settle(client, service, plan):
    async def wait():
        await service.tasks[plan.run_id]

    client.portal.call(wait)
    return service.store.latest_execution(plan.run_id)


def test_verified_owner_reviews_starts_reads_and_cannot_replay_completed_request(gateway):
    client, app, store, other, plan, service, _, calls = gateway
    before = dump_store(store)
    payload = submission(client, plan)
    assert dump_store(store) == before
    response = client.post(root(plan) + "/executions", json=payload, headers={**AUTH, **ORIGIN})
    assert response.status_code == 202, response.text
    attempt = settle(client, service, plan)
    assert attempt.status == "succeeded" and attempt.cleanup_confirmed and attempt.outcomes
    result = client.get(root(plan) + "/executions/" + str(attempt.attempt_id), headers=AUTH)
    assert result.status_code == 200 and result.json()["status"] == "succeeded"
    assert (
        result.headers["cache-control"] == "no-store" and result.headers["vary"] == "Authorization"
    )
    assert client.post(root(plan) + "/executions", json=payload, headers=AUTH).status_code == 409
    with store._connect(readonly=True) as db:
        assert db.execute("SELECT count(*) FROM execution_jobs").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM executions").fetchone()[0] == 1
    fresh = submission(client, plan)
    assert fresh["latest_attempt_id"] == str(attempt.attempt_id)
    assert client.post(root(plan) + "/executions", json=fresh, headers=AUTH).status_code == 202
    settle(client, service, plan)
    assert other.latest_execution(plan.run_id) is None and len(calls) >= 6


@pytest.mark.parametrize(
    "headers,status",
    [
        ({}, 401),
        ({"Authorization": "Basic dGVzdDpwYXNz"}, 401),
        ({"Authorization": "Bearer bad"}, 401),
        ({"Authorization": "Bearer gateway-other"}, 404),
    ],
)
def test_identity_is_online_verified_and_worker_owner_cannot_be_overridden(
    gateway, headers, status
):
    client, _, store, _, plan, _, _, _ = gateway
    before = dump_store(store)
    assert client.get("/api/worker/v1/status", headers=headers).status_code == status
    assert client.get(root(plan) + "/requirements", headers=headers).status_code == status
    response = client.post(
        root(plan) + "/executions",
        json={"plan_sha256": "a" * 64, "latest_attempt_id": None, "allow_execution": True},
        headers=headers,
    )
    assert response.status_code == status
    assert dump_store(store) == before


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://elsewhere.example"},
        {"Origin": "null"},
        {"Sec-Fetch-Site": "cross-site"},
        [("Origin", "https://account.example"), ("Origin", "https://account.example")],
    ],
)
def test_origin_boundary_rejects_cross_site_or_ambiguous_requests(gateway, headers):
    client, _, store, _, plan, _, _, calls = gateway
    before = dump_store(store)
    assert client.get(root(plan) + "/requirements", headers=headers).status_code == 403
    assert dump_store(store) == before and not calls


@pytest.mark.parametrize(
    "change",
    [
        {"allow_execution": False},
        {"allow_execution": 1},
        {"allow_execution": "true"},
        {"owner_id": "injected-secret"},
        {"plan_sha256": "injected-secret"},
        {"latest_attempt_id": "injected-secret"},
        {"private_access": {"github_token": "injected-secret", "allow_private_source": False}},
        {
            "test_credentials": {
                "allow_test_credentials": True,
                "values": {"injected-secret": "hidden-secret"},
            }
        },
    ],
)
def test_invalid_inputs_and_dynamic_keys_are_never_echoed(gateway, change):
    client, _, store, _, plan, _, _, _ = gateway
    payload = {**submission(client, plan), **change}
    before = dump_store(store)
    r = client.post(root(plan) + "/executions", json=payload, headers=AUTH)
    assert r.status_code == 422 and r.json() == {"detail": "Invalid worker request."}
    assert "secret" not in r.text and dump_store(store) == before


def test_disabled_or_unconfigured_gateway_does_not_admit_but_keeps_reads(gateway):
    client, app, store, _, plan, service, _, _ = gateway
    payload = submission(client, plan)
    app.state.immediate_execution_enabled = False
    assert client.post(root(plan) + "/executions", json=payload, headers=AUTH).status_code == 503
    assert client.get("/api/worker/v1/status", headers=AUTH).json()["enabled"] is False
    app.state.immediate_execution_enabled = True
    service.backend = None
    assert client.post(root(plan) + "/executions", json=payload, headers=AUTH).status_code == 503
    assert store.latest_execution(plan.run_id) is None


def test_cancel_is_attempt_specific_and_survives_admission_disable(gateway):
    client, app, store, _, plan, service, backend, _ = gateway
    backend.wait = True
    r = client.post(root(plan) + "/executions", json=submission(client, plan), headers=AUTH)
    client.portal.call(backend.started.wait)
    app.state.immediate_execution_enabled = False
    response = client.post(
        root(plan) + "/executions/" + r.json()["attempt_id"] + "/cancel", json={}, headers=AUTH
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "cancelled" and response.json()["cleanup_confirmed"]
    assert backend.cleaned
    with store._connect(readonly=True) as db:
        assert db.execute("SELECT count(*) FROM worker_lease").fetchone()[0] == 0
    assert (
        client.post(
            root(plan) + "/executions/" + str(uuid4()) + "/cancel", json={}, headers=AUTH
        ).status_code
        == 404
    )
    assert not service.tasks[plan.run_id].cancelled()


def test_restart_or_foreign_attempt_cannot_cancel_unrelated_task(gateway):
    client, _, store, _, plan, _, _, _ = gateway
    attempt = ExecutionAttempt(
        attempt_id=uuid4(),
        run_id=plan.run_id,
        commit_sha=plan.inventory.commit_sha,
        events=(ExecutionEvent(phase="queued"),),
    )
    store.save_execution(attempt)
    path = root(plan) + "/executions/" + str(attempt.attempt_id)
    assert client.post(path + "/cancel", json={}, headers=AUTH).status_code == 409
    assert client.get(path, headers={"Authorization": "Bearer gateway-other"}).status_code == 404
    assert (
        client.get(
            "/api/worker/v1/runs/" + str(uuid4()) + "/executions/" + str(attempt.attempt_id),
            headers=AUTH,
        ).status_code
        == 404
    )


def test_private_checkout_is_pinned_and_never_persists_github_access(gateway):
    client, _, store, _, parent, service, _, _ = gateway
    plan = parent.model_copy(update={"run_id": uuid4(), "repository_access": "private"})
    store.save(plan)
    data, calls, transport = git_fixture(plan)
    # Transport injection affects only request-scoped private GitHub source objects.
    app = create_worker_gateway(
        service,
        client.app.state.tenant_identity_verifier,
        origin=ORIGIN["Origin"],
        enabled=True,
        github_transport=transport,
    )
    with TestClient(app) as private_client:
        payload = submission(private_client, plan)
        assert (
            private_client.post(root(plan) + "/executions", json=payload, headers=AUTH).status_code
            == 422
        )
        payload["private_access"] = {"github_token": TOKEN, "allow_private_source": True}
        response = private_client.post(root(plan) + "/executions", json=payload, headers=AUTH)
        assert response.status_code == 202, response.text
        attempt = settle(private_client, service, plan)
        assert attempt.status == "succeeded" and calls
        assert TOKEN.encode() not in dump_store(store) and TOKEN not in response.text
        assert all(TOKEN not in str(c.url) for c in calls)


@pytest.mark.parametrize("kind", ["named", "bearer"])
def test_credentials_reach_capable_backend_only_and_evidence_is_restricted(gateway, kind):
    client, _, store, _, _, service, _, _ = gateway
    plan = (secret_plan() if kind == "named" else bearer_plan()).model_copy(
        update={"setup": mixed_plan().setup}
    )
    store.save(plan)
    seen = []

    class Backend:
        supports_credentials = True

        async def execute(self, request, source, plan, phase, *, credentials):
            seen.append(json.loads(credentials.runner_bytes()))
            observations = {
                f"{case.test_id}/observation.json": json.dumps(
                    {
                        "actual_http_status": 200,
                        "body_visible": True,
                        "duration_ms": 1,
                        "ui_actions_completed": case.ui_flow.action_count,
                        "ui_assertions_passed": case.ui_flow.assertion_count,
                        "ui_steps_completed": len(case.ui_flow.steps),
                    }
                ).encode()
                for case in plan.tests
                if case.ui_flow is not None
            }
            return validate_evidence(
                restricted_archive(plan, attempt_id=request.run_id, extra=observations),
                plan,
                0,
                1024**2,
                request.run_id,
                restricted=True,
            )

    payload = submission(client, plan)
    payload["test_credentials"] = {
        "allow_test_credentials": True,
        "values" if kind == "named" else "api_bearer": {
            "login_name" if kind == "named" else plan.tests[0].test_id: PASSWORD
        },
    }
    assert client.post(root(plan) + "/executions", json=payload, headers=AUTH).status_code == 422
    service.backend = Backend()
    r = client.post(root(plan) + "/executions", json=payload, headers=AUTH)
    assert r.status_code == 202, r.text
    attempt = settle(client, service, plan)
    assert attempt.status == "succeeded" and attempt.restricted_evidence, attempt.model_dump_json()
    assert seen == [
        {
            "values": {"login_name": PASSWORD} if kind == "named" else {},
            "api_bearer": {} if kind == "named" else {plan.tests[0].test_id: PASSWORD},
        }
    ]
    assert PASSWORD.encode() not in dump_store(store) and PASSWORD not in r.text
    assert "test_credentials" not in ReviewedExecutionRequest.model_validate(payload).model_dump()


def test_read_snapshot_and_atomic_claim_roll_back_on_save_failure(gateway, monkeypatch):
    _, _, store, _, plan, _, _, _ = gateway
    before = dump_store(store)
    queries = trace_queries(store, monkeypatch)
    _, digest, latest = read_execution_review(store, plan.run_id)
    assert (
        latest is None and "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY" in queries
    )
    assert dump_store(store) == before
    attempt = ExecutionAttempt(
        attempt_id=uuid4(),
        run_id=plan.run_id,
        commit_sha=plan.inventory.commit_sha,
        events=(ExecutionEvent(phase="queued"),),
    )
    monkeypatch.setattr(
        store, "connection_factory", rejecting_factory(store, "INSERT INTO executions")
    )
    with pytest.raises(psycopg.IntegrityError):
        claim_reviewed_execution(store, plan, attempt, digest, None)
    assert dump_store(store) == before


def test_stale_plan_or_baseline_cannot_claim_a_worker_slot(gateway):
    _, _, store, _, plan, _, _, _ = gateway
    _, digest, _ = read_execution_review(store, plan.run_id)
    attempt = ExecutionAttempt(
        attempt_id=uuid4(),
        run_id=plan.run_id,
        commit_sha=plan.inventory.commit_sha,
        events=(ExecutionEvent(phase="queued"),),
    )
    before = dump_store(store)
    for sha, latest in (("f" * 64, None), (digest, uuid4())):
        with pytest.raises(ExecutionReviewChanged):
            claim_reviewed_execution(store, plan, attempt, sha, latest)
    assert dump_store(store) == before


def test_competing_process_claims_admit_only_one_reviewed_attempt(gateway):
    from concurrent.futures import ThreadPoolExecutor

    _, _, store, _, plan, _, _, _ = gateway
    _, digest, _ = read_execution_review(store, plan.run_id)
    attempts = [
        ExecutionAttempt(
            attempt_id=uuid4(),
            run_id=plan.run_id,
            commit_sha=plan.inventory.commit_sha,
            events=(ExecutionEvent(phase="queued"),),
        )
        for _ in range(2)
    ]

    def claim(attempt):
        try:
            claim_reviewed_execution(store, plan, attempt, digest, None)
            return "accepted"
        except ExecutionReviewChanged:
            return "stale"

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sorted(executor.map(claim, attempts)) == ["accepted", "stale"]
    with store._connect(readonly=True) as db:
        assert db.execute("SELECT count(*) FROM executions").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM worker_lease").fetchone()[0] == 1


def test_plan_change_after_review_cannot_claim_or_save_an_attempt(gateway):
    _, _, store, _, plan, _, _, _ = gateway
    _, digest, _ = read_execution_review(store, plan.run_id)
    changed = plan.model_copy(
        update={"limitations": (*plan.limitations, "New reviewed limitation")}
    )
    with store._connect() as db:
        db.execute(
            "UPDATE run_plans SET payload=%s WHERE id=%s",
            (changed.model_dump_json(), str(plan.run_id)),
        )
    before = dump_store(store)
    attempt = ExecutionAttempt(
        attempt_id=uuid4(),
        run_id=plan.run_id,
        commit_sha=plan.inventory.commit_sha,
        events=(ExecutionEvent(phase="queued"),),
    )
    with pytest.raises(ExecutionReviewChanged):
        claim_reviewed_execution(store, plan, attempt, digest, None)
    assert dump_store(store) == before


def test_missing_or_corrupt_review_and_storage_failures_are_bounded(gateway, monkeypatch):
    client, _, store, _, plan, _, _, _ = gateway
    assert (
        client.get(
            "/api/worker/v1/runs/" + str(uuid4()) + "/requirements", headers=AUTH
        ).status_code
        == 404
    )
    with store._connect() as db:
        db.execute("UPDATE run_plans SET created_at='bad' WHERE id=%s", (str(plan.run_id),))
    assert client.get(root(plan) + "/requirements", headers=AUTH).status_code == 409

    def fail(*args):
        raise psycopg.OperationalError(PASSWORD)

    monkeypatch.setattr("testatlas.sandbox.worker_gateway.read_execution_review", fail)
    response = client.get(root(plan) + "/requirements", headers=AUTH)
    assert response.status_code == 503 and PASSWORD not in response.text


def test_github_token_cannot_be_reused_as_an_application_secret(gateway):
    client, _, store, _, parent, _, _, _ = gateway
    plan = parent.model_copy(update={"run_id": uuid4(), "repository_access": "private"})
    store.save(plan)
    payload = submission(client, plan)
    payload["private_access"] = {"github_token": TOKEN, "allow_private_source": True}
    payload["test_credentials"] = {
        "allow_test_credentials": True,
        "api_bearer": {next(c.test_id for c in plan.tests if c.kind == "api"): TOKEN},
    }
    response = client.post(root(plan) + "/executions", json=payload, headers=AUTH)
    assert response.status_code == 422 and TOKEN not in response.text
    assert store.latest_execution(plan.run_id) is None


@pytest.mark.parametrize(
    "origin",
    [
        "https://user:password@example.com",
        "http://outside.example",
        "https://account.example/path",
        "https://account.example?token=secret",
        "https://account.example#secret",
        "https://account.example:99999",
        "https://*.example",
        None,
    ],
)
def test_origins_are_explicit_and_bounded(origin):
    with pytest.raises(ValueError):
        browser_origin(origin)


def test_request_boundary_limits_bodies_and_keeps_errors_private(gateway):
    client, _, store, _, plan, _, _, _ = gateway
    before = dump_store(store)
    for content, headers, status in (
        (b"x" * (MAX_GATEWAY_BODY + 1), {"Content-Type": "application/json"}, 413),
        (b"secret", {"Content-Type": "text/plain"}, 415),
        (b"{secret", {"Content-Type": "application/json"}, 422),
    ):
        r = client.post(root(plan) + "/executions", content=content, headers={**AUTH, **headers})
        assert r.status_code == status and "secret" not in r.text
        assert r.headers["cache-control"] == "no-store"
    assert dump_store(store) == before


def test_loopback_http_handoff_executes_once_and_persists_owner_results(gateway):
    import socket
    import threading
    import time

    import uvicorn

    _, app, store, other, plan, _, _, _ = gateway
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    server = uvicorn.Server(
        uvicorn.Config(app, log_level="critical", access_log=False, proxy_headers=False)
    )
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.01)
        assert server.started
        with httpx.Client(
            base_url="http://127.0.0.1:" + str(listener.getsockname()[1]),
            trust_env=False,
            headers={**AUTH, **ORIGIN},
            timeout=10,
        ) as client:
            reviewed = client.get(root(plan) + "/requirements")
            assert reviewed.status_code == 200
            data = reviewed.json()
            payload = {
                "plan_sha256": data["plan_sha256"],
                "latest_attempt_id": None,
                "allow_execution": True,
            }
            response = client.post(root(plan) + "/executions", json=payload)
            assert response.status_code == 202
            path = root(plan) + "/executions/" + response.json()["attempt_id"]
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                observed = client.get(path)
                if observed.json()["status"] != "running":
                    break
                time.sleep(0.01)
            assert observed.json()["status"] == "succeeded"
            assert (
                observed.json()["cleanup_confirmed"]
                and observed.headers["cache-control"] == "no-store"
            )
            assert client.post(root(plan) + "/executions", json=payload).status_code == 409
        assert other.latest_execution(plan.run_id) is None
        with store._connect(readonly=True) as db:
            assert db.execute("SELECT count(*) FROM executions").fetchone()[0] == 1
            assert db.execute("SELECT count(*) FROM execution_jobs").fetchone()[0] == 0
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()
    assert not thread.is_alive()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["disconnect", "timeout", "upstream"])
async def test_gateway_boundary_stops_incomplete_bodies_and_hides_exceptions(failure):
    sent, called = [], []

    async def app(scope, receive, send):
        called.append(True)
        await receive()
        raise RuntimeError(PASSWORD)

    async def receive():
        if failure == "timeout":
            raise TimeoutError()
        return (
            {"type": "http.disconnect"}
            if failure == "disconnect"
            else {"type": "http.request", "body": b"{}", "more_body": False}
        )

    async def send(message):
        sent.append(message)

    boundary = GatewayBoundary(app, origin=ORIGIN["Origin"])
    await boundary({"type": "http", "method": "GET", "headers": []}, receive, send)
    if failure == "disconnect":
        assert not sent and not called
    else:
        assert sent[0]["status"] == (408 if failure == "timeout" else 503)
        assert PASSWORD.encode() not in b"".join(m.get("body", b"") for m in sent)
        assert called == ([True] if failure == "upstream" else [])


def test_gateway_does_not_redirect_body_bearing_requests(gateway):
    client, _, _, _, plan, _, _, _ = gateway
    response = client.post(
        root(plan) + "/executions/",
        json=submission(client, plan),
        headers={**AUTH, "Host": "outside.example"},
        follow_redirects=False,
    )
    assert response.status_code == 404 and "location" not in response.headers


def test_gateway_shutdown_cancels_active_work_and_waits_for_cleanup(gateway):
    _, app, store, _, plan, _, backend, _ = gateway
    backend.wait = True
    with TestClient(app) as client:
        response = client.post(
            root(plan) + "/executions", json=submission(client, plan), headers=AUTH
        )
        assert response.status_code == 202
        client.portal.call(backend.started.wait)
    result = store.latest_execution(plan.run_id)
    assert backend.cleaned and result.status == "cancelled" and result.cleanup_confirmed
