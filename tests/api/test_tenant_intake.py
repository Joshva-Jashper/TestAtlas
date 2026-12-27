import asyncio
from uuid import UUID

import httpx
import pytest
from fastapi.testclient import TestClient
from pg_fixtures import owner_for
from pydantic import SecretStr
from test_runs import handler

from testatlas.config import Settings
from testatlas.main import create_app
from testatlas.services.postgres_runs import PostgresRunStore
from testatlas.services.supabase_identity import SupabaseIdentityVerifier

USER = "11111111-1111-4111-8111-111111111111"
HEADERS = {"authorization": "Bearer fixture"}
BODY = {"repository_url": "https://github.com/example/shop"}


@pytest.fixture
def intake(tmp_path, monkeypatch):
    saved, requests, mode = [], [], {"status": 200}

    def github(request):
        requests.append(request)
        if mode["status"] != 200:
            return httpx.Response(
                mode["status"],
                json={"detail": "private-upstream-detail"},
                headers={"x-ratelimit-remaining": "0"},
            )
        response = handler(request)
        if mode.get("private") and request.url.path == "/repos/example/shop":
            return httpx.Response(200, json={**response.json(), "private": True})
        return response

    auth = SupabaseIdentityVerifier(
        "a" * 20,
        SecretStr("sb_publishable_fixture"),
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                json={
                    "id": USER,
                    "role": "authenticated",
                    "aud": "authenticated",
                    "is_anonymous": False,
                },
            )
        ),
    )
    app = create_app(
        settings=Settings(
            run_access_token=None, workspace_owner_id=owner_for(tmp_path / "unused-workspace")
        ),
        github_transport=httpx.MockTransport(github),
        tenant_identity_verifier=auth,
        tenant_postgres_connection_factory=lambda: None,
        tenant_plan_creation_enabled=True,
    )
    monkeypatch.setattr(
        PostgresRunStore, "save", lambda self, plan: saved.append((self.owner_id, plan))
    )
    with TestClient(app) as client:
        yield client, saved, requests, mode
    assert not (tmp_path / "unused-workspace").exists()


def test_public_plan_is_derived_server_side_and_owned_by_verified_identity(intake):
    client, saved, requests, _ = intake
    response = client.post("/api/v2/runs", json=BODY, headers=HEADERS)
    assert response.status_code == 201, response.text
    assert len(saved) == 1 and saved[0][0] == UUID(USER)
    assert response.json() == saved[0][1].model_dump(mode="json")
    assert requests and response.headers["cache-control"] == "no-store"
    assert all(test.status in {"not_run", "blocked"} for test in saved[0][1].tests)


@pytest.mark.parametrize(
    "body",
    [
        {**BODY, "owner_id": USER},
        {**BODY, "github_token": "private-input"},
        {**BODY, "private-secret-field": "value"},
        {"repository_url": "https://other.invalid/repo"},
        {"repository_url": "https://name:private-input@github.com/example/shop"},
        {},
    ],
)
def test_invalid_or_owner_overriding_inputs_never_reach_github_or_storage(intake, body):
    client, saved, requests, _ = intake
    response = client.post("/api/v2/runs", json=body, headers=HEADERS)
    assert response.status_code == 422
    assert not requests and not saved
    assert "private-input" not in response.text and "private-secret-field" not in response.text
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "headers",
    [
        {**HEADERS, "origin": "https://other.invalid"},
        {**HEADERS, "sec-fetch-site": "cross-site"},
        {},
        {"authorization": "Basic eDp5"},
    ],
)
def test_unauthenticated_or_cross_site_changes_do_not_plan_or_save(intake, headers):
    client, saved, requests, _ = intake
    response = client.post("/api/v2/runs", json=BODY, headers=headers)
    assert response.status_code in {401, 403}
    assert not requests and not saved


@pytest.mark.parametrize("upstream,expected", [(404, 404), (403, 503), (500, 502)])
def test_repository_failure_has_no_partial_plan(intake, upstream, expected):
    client, saved, _, mode = intake
    mode["status"] = upstream
    response = client.post("/api/v2/runs", json=BODY, headers=HEADERS)
    assert response.status_code == expected
    assert not saved and "private-upstream-detail" not in response.text


def test_storage_failure_is_bounded_and_does_not_return_success(intake, monkeypatch):
    client, _, _, _ = intake

    def fail(*_):
        raise RuntimeError("private-storage-password")

    monkeypatch.setattr(PostgresRunStore, "save", fail)
    response = client.post("/api/v2/runs", json=BODY, headers=HEADERS)
    assert response.status_code == 503
    assert "private-storage-password" not in response.text


def test_private_repository_is_not_silently_saved_as_public(intake):
    client, saved, requests, mode = intake
    mode["private"] = True
    response = client.post("/api/v2/runs", json=BODY, headers=HEADERS)
    assert response.status_code == 404 and not saved and len(requests) == 1


def test_total_planning_timeout_does_not_save(intake, monkeypatch):
    client, saved, _, _ = intake

    async def slow(_):
        await asyncio.sleep(1)

    client.app.state.github_total_timeout_seconds = 0.001
    monkeypatch.setattr(client.app.state.github_metadata_client, "inspect", slow)
    response = client.post("/api/v2/runs", json=BODY, headers=HEADERS)
    assert response.status_code == 504 and not saved


def test_read_configuration_does_not_implicitly_enable_creation(intake):
    client, saved, requests, _ = intake
    client.app.state.tenant_plan_creation_enabled = False
    response = client.post("/api/v2/runs", json=BODY, headers=HEADERS)
    assert response.status_code == 503 and not saved and not requests
