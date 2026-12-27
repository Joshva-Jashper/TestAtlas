import io
import json
import zipfile
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pg_fixtures import owner_for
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
    app = create_app(settings=Settings(workspace_owner_id=owner_for(tmp_path / "unused-workspace")))
    with TestClient(app) as client:
        for path in (
            "/api/v2/me",
            "/api/v2/runs",
            f"/api/v2/runs/{USER}",
            f"/api/v2/runs/{USER}/bundle",
        ):
            response = client.get(path)
            assert response.status_code == 503
            assert response.headers["cache-control"] == "no-store"
            assert response.headers["referrer-policy"] == "no-referrer"
            assert "Authorization" in response.headers["vary"]
    assert not (tmp_path / "unused-workspace").exists()


@pytest.mark.parametrize(
    "headers", [{}, {"authorization": "Basic eDp5"}, {"authorization": "Bearer bad-token"}]
)
def test_tenant_identity_never_falls_back_to_owner_basic(tmp_path, headers):
    auth = verifier(lambda _: httpx.Response(401, json={"detail": "private upstream text"}))
    app = create_app(
        settings=Settings(
            run_access_token="x" * 32, workspace_owner_id=owner_for(tmp_path / "legacy-workspace")
        ),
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
        settings=Settings(workspace_owner_id=owner_for(tmp_path / "unused-workspace")),
        tenant_identity_verifier=auth,
    )
    with TestClient(app) as client:
        headers = {"authorization": "Bearer fixture-token"}
        response = client.get("/api/v2/me", headers=headers)
        assert response.json() == {"user_id": USER}
        assert response.headers["cache-control"] == "no-store"
        assert client.get("/api/v2/runs", headers=headers).status_code == 503
        assert client.post("/api/v2/runs", headers=headers, json={}).status_code == 503
        response = client.get(
            "/api/v2/me",
            headers=[("authorization", "Bearer fixture-token"), ("authorization", "Bearer other")],
        )
        assert response.status_code == 401
        assert client.get("/api/v1/runs", headers=headers).status_code == 503


def test_upstream_and_storage_errors_do_not_expose_details(tmp_path):
    auth = verifier(lambda _: httpx.Response(503, text="private-service-details"))
    app = create_app(
        settings=Settings(workspace_owner_id=owner_for(tmp_path / "unused-workspace")),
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
        settings=Settings(workspace_owner_id=owner_for(tmp_path / "unused-workspace")),
        tenant_identity_verifier=auth,
        tenant_postgres_connection_factory=broken,
    )
    with TestClient(app) as client:
        for path in ("/api/v2/runs", f"/api/v2/runs/{UUID(USER)}"):
            response = client.get(path, headers={"authorization": "Bearer fixture"})
            assert response.status_code == 503 and "private-database-password" not in response.text


@pytest.fixture
def tenant_bundle(tmp_path, monkeypatch):
    from testatlas.domain.modules import discover_repository_modules
    from testatlas.domain.repository import GitHubRepositoryRef
    from testatlas.domain.setup import RepositorySetupPlan
    from testatlas.services.postgres_runs import PostgresRunStore
    from testatlas.services.smoke_suite import build_run_plan

    plan = build_run_plan(
        uuid4(),
        discover_repository_modules(
            GitHubRepositoryRef("example", "fixture"), "a" * 40, ("index.html",)
        ),
        RepositorySetupPlan(status="ready", commit_sha="a" * 40),
    )
    calls = []

    def get(store, run_id):
        calls.append((store.owner_id, run_id))
        return plan if run_id == plan.run_id else None

    monkeypatch.setattr(PostgresRunStore, "get", get)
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
    app = create_app(
        settings=Settings(
            run_access_token=None, workspace_owner_id=owner_for(tmp_path / "unused-workspace")
        ),
        tenant_identity_verifier=auth,
        tenant_postgres_connection_factory=lambda: None,
    )
    with TestClient(app) as client:
        yield client, plan, calls
    assert not (tmp_path / "unused-workspace").exists()


def test_tenant_bundle_is_exact_owned_plan_and_private_attachment(tenant_bundle):
    client, plan, calls = tenant_bundle
    response = client.get(
        f"/api/v2/runs/{plan.run_id}/bundle",
        headers={"authorization": "Bearer tenant-session-token-123"},
    )
    assert response.status_code == 200
    assert calls == [(UUID(USER), plan.run_id)]
    assert response.headers["content-type"] == "application/zip"
    assert (
        response.headers["content-disposition"]
        == f'attachment; filename="testatlas-{plan.run_id}.zip"'
    )
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "Authorization" in response.headers["vary"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert json.loads(archive.read("plan.json")) == plan.model_dump(mode="json")
        compile(archive.read("test_smoke.py"), "test_smoke.py", "exec")
        assert b"tenant-session-token-123" not in b"".join(
            archive.read(name) for name in archive.namelist()
        )


@pytest.mark.parametrize("headers", [{}, {"authorization": "Basic eDp5"}])
def test_unauthenticated_bundle_never_reads_storage(tenant_bundle, headers):
    client, plan, calls = tenant_bundle
    assert client.get(f"/api/v2/runs/{plan.run_id}/bundle", headers=headers).status_code == 401
    assert not calls


def test_missing_bundle_is_not_an_attachment(tenant_bundle):
    client, _, _ = tenant_bundle
    response = client.get(
        f"/api/v2/runs/{uuid4()}/bundle", headers={"authorization": "Bearer fixture"}
    )
    assert response.status_code == 404 and "content-disposition" not in response.headers


@pytest.mark.parametrize("mode", ["exception", "oversized"])
def test_failed_or_oversized_export_does_not_return_zip(tenant_bundle, monkeypatch, mode):
    from testatlas.api import tenant_reads

    client, plan, _ = tenant_bundle

    def export(_):
        if mode == "exception":
            raise ValueError("private-export-detail")
        return b"x" * (8 * 1024 * 1024 + 1)

    monkeypatch.setattr(tenant_reads, "export_smoke_bundle", export)
    response = client.get(
        f"/api/v2/runs/{plan.run_id}/bundle", headers={"authorization": "Bearer fixture"}
    )
    assert response.status_code == 503 and "private-export-detail" not in response.text
    assert "content-disposition" not in response.headers
