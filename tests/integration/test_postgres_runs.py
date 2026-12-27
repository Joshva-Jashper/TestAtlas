"""Real PostgreSQL tests; privileged connections also exercise explicit owner filters."""

import io
import json
import os
import zipfile
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from pg_fixtures import owner_for

from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.domain.setup import RepositorySetupPlan
from testatlas.services.postgres_runs import PostgresRunStore
from testatlas.services.smoke_suite import build_run_plan

pytestmark = pytest.mark.skipif(
    os.environ.get("TESTATLAS_POSTGRES_TESTS") != "1", reason="Disposable PostgreSQL required"
)


@pytest.fixture
def owners():
    import psycopg

    a, b = uuid4(), uuid4()
    with psycopg.connect() as db:
        db.execute("INSERT INTO auth.users VALUES (%s),(%s)", (a, b))
    yield psycopg, a, b
    with psycopg.connect() as db:
        db.execute("DELETE FROM public.run_plans WHERE owner_id IN (%s,%s)", (a, b))
        db.execute("DELETE FROM auth.users WHERE id IN (%s,%s)", (a, b))


def plan(identity):
    result = build_run_plan(
        UUID(int=identity),
        discover_repository_modules(
            GitHubRepositoryRef("example", "fixture"), "a" * 40, ("index.html",)
        ),
        RepositorySetupPlan(status="ready", commit_sha="a" * 40),
    )
    return result.model_copy(update={"created_at": datetime(2026, 1, 1, tzinfo=UTC)})


def test_owner_scoped_persistence_and_stable_cursor_pages(owners):
    driver, a, b = owners
    own, other = PostgresRunStore(driver.connect, a), PostgresRunStore(driver.connect, b)
    plans = [plan(i) for i in (1, 2, 3)]
    for item in plans:
        own.save(item)
    other.save(plan(4))
    assert own.get(plans[0].run_id) == plans[0]
    assert other.get(plans[0].run_id) is None
    assert own.get(UUID(int=4)) is None
    page, cursor = own.list_page(limit=2)
    assert page == [plans[2], plans[1]] and cursor == plans[1].run_id
    assert own.list_page(limit=2, before=cursor) == ([plans[0]], None)
    assert own.list_page(before=plans[0].run_id) == ([], None)
    assert own.list_recent() == list(reversed(plans))
    with pytest.raises(LookupError):
        own.list_page(before=UUID(int=4))
    other.save(plans[0])
    assert other.get(plans[0].run_id) == plans[0]
    assert own.get(plans[0].run_id) == plans[0]
    for limit in (True, 0, 51, "2"):
        with pytest.raises(ValueError):
            own.list_page(limit=limit)
    for value in (None, str(a), "' OR true --"):
        with pytest.raises(ValueError):
            PostgresRunStore(driver.connect, value)
    assert own.get(str(plans[0].run_id)) == plans[0]


def test_inconsistent_persisted_metadata_is_rejected(owners):
    driver, a, _ = owners
    store = PostgresRunStore(driver.connect, a)
    item = plan(8)
    with pytest.raises(ValueError):
        store.save(item.model_copy(update={"created_at": datetime(2026, 1, 1)}))
    store.save(item)
    with driver.connect() as db:
        db.execute(
            "UPDATE public.run_plans SET created_at = 'invalid-time' WHERE id=%s",
            (str(item.run_id),),
        )
    with pytest.raises(ValueError):
        store.get(item.run_id)
    with pytest.raises(ValueError):
        store.list_page()


def test_tenant_http_reads_bind_verified_owner_and_hide_foreign_ids(owners, tmp_path):
    import httpx
    from fastapi.testclient import TestClient
    from pydantic import SecretStr

    from testatlas.config import Settings
    from testatlas.main import create_app
    from testatlas.services.supabase_identity import SupabaseIdentityVerifier

    driver, a, b = owners
    first, second = plan(11), plan(12)
    PostgresRunStore(driver.connect, a).save(first)
    PostgresRunStore(driver.connect, b).save(second)

    def user(request):
        selected = {"Bearer user-a": a, "Bearer user-b": b}.get(request.headers["authorization"])
        if selected is None:
            return httpx.Response(401, json={"error": "invalid fixture token"})
        return httpx.Response(
            200,
            json={
                "id": str(selected),
                "role": "authenticated",
                "aud": "authenticated",
                "is_anonymous": False,
            },
        )

    auth = SupabaseIdentityVerifier(
        "a" * 20, SecretStr("sb_publishable_fixture"), transport=httpx.MockTransport(user)
    )
    app = create_app(
        settings=Settings(workspace_owner_id=owner_for(tmp_path / "unused-workspace")),
        tenant_identity_verifier=auth,
        tenant_postgres_connection_factory=driver.connect,
    )
    with TestClient(app) as client:
        for token, own, other in (("user-a", first, second), ("user-b", second, first)):
            headers = {"authorization": "Bearer " + token}
            assert client.get("/api/v2/runs", headers=headers).json()["items"] == [
                own.model_dump(mode="json")
            ]
            assert client.get(f"/api/v2/runs/{own.run_id}", headers=headers).status_code == 200
            assert client.get(f"/api/v2/runs/{other.run_id}", headers=headers).status_code == 404
            exported = client.get(f"/api/v2/runs/{own.run_id}/bundle", headers=headers)
            assert exported.status_code == 200
            assert exported.headers["cache-control"] == "no-store"
            with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
                assert json.loads(archive.read("plan.json")) == own.model_dump(mode="json")
            denied = client.get(f"/api/v2/runs/{other.run_id}/bundle", headers=headers)
            unknown = client.get(f"/api/v2/runs/{uuid4()}/bundle", headers=headers)
            assert denied.status_code == unknown.status_code == 404
            assert denied.json() == unknown.json()
            assert "content-disposition" not in denied.headers
            assert (
                client.get(
                    "/api/v2/runs", params={"before": str(other.run_id)}, headers=headers
                ).status_code
                == 404
            )
            response = client.get("/api/v2/runs", params={"owner_id": str(b)}, headers=headers)
            assert response.json()["items"] == [own.model_dump(mode="json")]
            assert response.headers["cache-control"] == "no-store"
            assert client.get("/api/v2/runs?limit=51", headers=headers).status_code == 422
    assert not (tmp_path / "unused-workspace").exists()


def test_tenant_public_intake_persists_only_for_verified_owner(owners, tmp_path):
    import httpx
    from fastapi.testclient import TestClient
    from pydantic import SecretStr

    from testatlas.config import Settings
    from testatlas.main import create_app
    from testatlas.services.supabase_identity import SupabaseIdentityVerifier

    driver, a, b = owners
    mode = {"failed": False}

    def github(request):
        if mode["failed"]:
            return httpx.Response(500)
        path = request.url.path
        if path == "/repos/example/fixture":
            return httpx.Response(
                200,
                json=dict(
                    id=1,
                    name="fixture",
                    full_name="example/fixture",
                    html_url="https://github.com/example/fixture",
                    default_branch="main",
                    private=False,
                    size=1,
                ),
            )
        if path.endswith("/commits"):
            return httpx.Response(200, json=[{"sha": "a" * 40}])
        if path.endswith("/contents"):
            return httpx.Response(200, json=[])
        if "/git/trees/" in path:
            return httpx.Response(
                200,
                json={
                    "sha": "a" * 40,
                    "truncated": False,
                    "tree": [{"path": "index.html", "mode": "100644", "type": "blob"}],
                },
            )
        return httpx.Response(404)

    def user(request):
        selected = {"Bearer user-a": a, "Bearer user-b": b}.get(request.headers["authorization"])
        if selected is None:
            return httpx.Response(401)
        return httpx.Response(
            200,
            json={
                "id": str(selected),
                "role": "authenticated",
                "aud": "authenticated",
                "is_anonymous": False,
            },
        )

    auth = SupabaseIdentityVerifier(
        "a" * 20, SecretStr("sb_publishable_fixture"), transport=httpx.MockTransport(user)
    )
    app = create_app(
        settings=Settings(
            run_access_token=None, workspace_owner_id=owner_for(tmp_path / "unused-workspace")
        ),
        github_transport=httpx.MockTransport(github),
        tenant_identity_verifier=auth,
        tenant_postgres_connection_factory=driver.connect,
        tenant_plan_creation_enabled=True,
    )
    body = {"repository_url": "https://github.com/example/fixture"}
    with TestClient(app) as client:
        created = []
        for token, owner in (("user-a", a), ("user-b", b)):
            headers = {"authorization": "Bearer " + token}
            response = client.post("/api/v2/runs", json=body, headers=headers)
            assert response.status_code == 201, response.text
            run_id = UUID(response.json()["run_id"])
            created.append(run_id)
            exported = client.get(f"/api/v2/runs/{run_id}/bundle", headers=headers)
            assert exported.status_code == 200
            with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
                assert json.loads(archive.read("plan.json")) == response.json()
            assert (
                PostgresRunStore(driver.connect, owner).get(run_id).model_dump(mode="json")
                == response.json()
            )
            denied = client.post("/api/v2/runs", json={**body, "owner_id": str(b)}, headers=headers)
            assert denied.status_code == 422
        assert created[0] != created[1]
        assert PostgresRunStore(driver.connect, b).get(created[0]) is None
        assert PostgresRunStore(driver.connect, a).get(created[1]) is None
        mode["failed"] = True
        failed = client.post("/api/v2/runs", json=body, headers={"authorization": "Bearer user-a"})
        assert failed.status_code == 502
        assert len(PostgresRunStore(driver.connect, a).list_recent()) == 1
        assert len(PostgresRunStore(driver.connect, b).list_recent()) == 1
    assert not (tmp_path / "unused-workspace").exists()
