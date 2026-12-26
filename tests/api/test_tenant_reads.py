from uuid import UUID

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from testatlas.config import Settings
from testatlas.main import create_app
from testatlas.services.supabase_identity import SupabaseIdentityVerifier

USER = "11111111-1111-4111-8111-111111111111"


def verifier(handler):
    return SupabaseIdentityVerifier(
        "a" * 20, SecretStr("sb_publishable_fixture"), transport=httpx.MockTransport(handler)
    )


def test_tenant_endpoints_disabled_without_activation(tmp_path):
    app = create_app(settings=Settings(run_database_path=tmp_path / "unused.sqlite3"))
    with TestClient(app) as client:
        for path in ("/api/v2/me", "/api/v2/runs", f"/api/v2/runs/{USER}"):
            response = client.get(path)
            assert response.status_code == 503
            assert response.headers["cache-control"] == "no-store"
            assert response.headers["referrer-policy"] == "no-referrer"
            assert "Authorization" in response.headers["vary"]
    assert not (tmp_path / "unused.sqlite3").exists()


@pytest.mark.parametrize(
    "headers", [{}, {"authorization": "Basic eDp5"}, {"authorization": "Bearer bad-token"}]
)
def test_tenant_identity_never_falls_back_to_owner_basic(tmp_path, headers):
    auth = verifier(lambda _: httpx.Response(401, json={"detail": "private upstream text"}))
    app = create_app(
        settings=Settings(run_access_token="x" * 32, run_database_path=tmp_path / "legacy.sqlite3"),
        tenant_identity_verifier=auth,
    )
    with TestClient(app) as client:
        response = client.get("/api/v2/me", headers=headers)
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
        assert "private upstream text" not in response.text
        assert response.headers["cache-control"] == "no-store"
        assert client.get("/api/v2/me", auth=("testatlas", "x" * 32)).status_code == 401
        assert client.get("/api/v1/runs", auth=("testatlas", "x" * 32)).status_code == 200


def test_verified_identity_does_not_enable_unconfigured_storage(tmp_path):
    auth = verifier(
        lambda _: httpx.Response(
            200,
            json={
                "id": USER,
                "role": "authenticated",
                "aud": "authenticated",
                "is_anonymous": False,
                "user_metadata": {"id": "other"},
            },
        )
    )
    app = create_app(
        settings=Settings(run_database_path=tmp_path / "unused.sqlite3"),
        tenant_identity_verifier=auth,
    )
    with TestClient(app) as client:
        headers = {"authorization": "Bearer fixture-token"}
        response = client.get("/api/v2/me", headers=headers)
        assert response.json() == {"user_id": USER}
        assert response.headers["cache-control"] == "no-store"
        assert client.get("/api/v2/runs", headers=headers).status_code == 503
        assert client.post("/api/v2/runs", headers=headers, json={}).status_code == 405
        response = client.get(
            "/api/v2/me",
            headers=[("authorization", "Bearer fixture-token"), ("authorization", "Bearer other")],
        )
        assert response.status_code == 401
        assert client.get("/api/v1/runs", headers=headers).status_code == 503


def test_upstream_and_storage_errors_do_not_expose_details(tmp_path):
    auth = verifier(lambda _: httpx.Response(503, text="private-service-details"))
    app = create_app(
        settings=Settings(run_database_path=tmp_path / "unused.sqlite3"),
        tenant_identity_verifier=auth,
    )
    with TestClient(app) as client:
        response = client.get("/api/v2/me", headers={"authorization": "Bearer fixture"})
        assert response.status_code == 503 and "private-service-details" not in response.text

    auth = verifier(
        lambda _: httpx.Response(
            200,
            json={
                "id": USER,
                "role": "authenticated",
                "aud": "authenticated",
                "is_anonymous": False,
            },
        )
    )

    def broken():
        raise RuntimeError("private-database-password")

    app = create_app(
        settings=Settings(run_database_path=tmp_path / "unused.sqlite3"),
        tenant_identity_verifier=auth,
        tenant_postgres_connection_factory=broken,
    )
    with TestClient(app) as client:
        for path in ("/api/v2/runs", f"/api/v2/runs/{UUID(USER)}"):
            response = client.get(path, headers={"authorization": "Bearer fixture"})
            assert response.status_code == 503 and "private-database-password" not in response.text
