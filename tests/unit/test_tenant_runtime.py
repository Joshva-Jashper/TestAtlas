import sys
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from testatlas.config import Settings
from testatlas.main import create_app
from testatlas.services.tenant_runtime import build_tenant_runtime, build_workspace_store

REF = "a" * 20
AUTH = {"tenant_project_ref": REF, "tenant_publishable_key": "sb_publishable_fixture"}
DB = {
    **AUTH,
    "tenant_database_host": f"db.{REF}.supabase.co",
    "tenant_database_password": "private-fixture-password",
}


def settings(**kwargs):
    return Settings(_env_file=None, run_access_token=None, **kwargs)


def test_disabled_and_auth_only_configuration_have_no_database_connection():
    assert build_tenant_runtime(settings()) == (None, None)
    verifier, factory = build_tenant_runtime(settings(**AUTH))
    assert verifier is not None and factory is None
    app = create_app(settings=settings(**AUTH))
    assert app.state.tenant_identity_verifier is not None
    assert app.state.tenant_postgres_connection_factory is None
    assert app.state.tenant_plan_creation_enabled is False


@pytest.mark.parametrize(
    "values",
    [
        {"tenant_project_ref": REF},
        {"tenant_publishable_key": "sb_publishable_fixture"},
        {"tenant_database_host": f"db.{REF}.supabase.co"},
        {**AUTH, "tenant_database_password": "private-fixture-password"},
        {**DB, "tenant_database_host": "db.other.supabase.co"},
        {**DB, "tenant_database_host": "localhost"},
        {**DB, "tenant_database_host": "https://other.invalid"},
        {**DB, "tenant_database_password": ""},
        {**AUTH, "tenant_publishable_key": "sb_secret_private-fixture-password"},
        {"tenant_plan_creation_enabled": True},
        {"tenant_database_ca": "/missing-certificate.pem"},
    ],
)
def test_invalid_and_partial_configuration_fails_closed(values):
    with pytest.raises(ValueError) as error:
        settings(**values)
    assert "private-fixture-password" not in str(error.value)


def test_configured_auth_and_explicit_operator_workspace_can_coexist():
    config = Settings(_env_file=None, run_access_token="x" * 32, **AUTH)
    assert config.run_access_token is not None
    for environment in ("staging", "production"):
        with pytest.raises(ValueError):
            settings(**AUTH, environment=environment)


@pytest.mark.parametrize(
    "host,user",
    [
        (f"db.{REF}.supabase.co", "postgres"),
        ("aws-0-ap-northeast-1.pooler.supabase.com", "postgres." + REF),
    ],
)
def test_database_factory_is_lazy_verified_tls_and_bounded(monkeypatch, host, user):
    calls = []
    marker = object()

    def connect(**kwargs):
        calls.append(kwargs)
        return marker

    monkeypatch.setitem(sys.modules, "psycopg", SimpleNamespace(connect=connect))
    config = settings(**{**DB, "tenant_database_host": host})
    _, factory = build_tenant_runtime(config)
    assert not calls
    assert factory() is marker
    call = calls[0]
    assert call["host"] == host and call["user"] == user
    assert call["port"] == 5432 and call["dbname"] == "postgres"
    assert call["sslmode"] == "verify-full" and call["sslrootcert"] == "system"
    assert call["connect_timeout"] == 5 and call["prepare_threshold"] is None
    assert "statement_timeout=5000" in call["options"] and "lock_timeout=1000" in call["options"]
    assert "private-fixture-password" not in repr(config)
    assert "private-fixture-password" not in config.model_dump_json()


def test_custom_ca_and_connection_failure_are_handled_without_secret_details(tmp_path, monkeypatch):
    certificate = tmp_path / "ca.pem"
    certificate.write_text("fixture CA; no connection performed")

    def fail(**kwargs):
        assert kwargs["sslrootcert"] == str(certificate)
        raise RuntimeError("private-fixture-password")

    monkeypatch.setitem(sys.modules, "psycopg", SimpleNamespace(connect=fail))
    _, factory = build_tenant_runtime(settings(**DB, tenant_database_ca=certificate))
    with pytest.raises(RuntimeError) as error:
        factory()
    assert str(error.value) == "Tenant database connection unavailable."
    assert error.value.__suppress_context__


def test_missing_driver_and_mixed_injection_are_explicit(monkeypatch):
    monkeypatch.setitem(sys.modules, "psycopg", None)
    with pytest.raises(RuntimeError, match="postgres extra"):
        build_tenant_runtime(settings(**DB))
    with pytest.raises(ValueError, match="cannot mix"):
        create_app(settings=settings(**AUTH), tenant_identity_verifier=object())
    with pytest.raises(ValueError, match="cannot mix"):
        create_app(settings=settings(**AUTH), tenant_plan_creation_enabled=True)


def test_creation_requires_explicit_configuration_and_startup_does_not_connect(monkeypatch):
    def forbidden(**kwargs):
        pytest.fail("App construction must not open a database connection")

    monkeypatch.setitem(sys.modules, "psycopg", SimpleNamespace(connect=forbidden))
    app = create_app(settings=settings(**DB, tenant_plan_creation_enabled=True))
    assert app.state.tenant_postgres_connection_factory is not None
    assert app.state.tenant_plan_creation_enabled is True


def test_environment_auth_configuration_reaches_identity_endpoint(monkeypatch, tmp_path):
    monkeypatch.setenv("TESTATLAS_TENANT_PROJECT_REF", REF)
    monkeypatch.setenv("TESTATLAS_TENANT_PUBLISHABLE_KEY", "sb_publishable_fixture")
    config = Settings(
        _env_file=None,
        run_access_token=None,
    )
    app = create_app(settings=config)

    def user(request):
        assert str(request.url) == f"https://{REF}.supabase.co/auth/v1/user"
        assert request.headers["apikey"] == "sb_publishable_fixture"
        return httpx.Response(
            200,
            json={
                "id": "11111111-1111-4111-8111-111111111111",
                "role": "authenticated",
                "aud": "authenticated",
                "is_anonymous": False,
            },
        )

    app.state.tenant_identity_verifier._transport = httpx.MockTransport(user)
    with TestClient(app) as client:
        headers = {"authorization": "Bearer fixture"}
        response = client.get("/api/v2/me", headers=headers)
        assert response.status_code == 200
        assert response.json()["user_id"] == "11111111-1111-4111-8111-111111111111"
        assert client.get("/api/v2/runs", headers=headers).status_code == 503
        assert client.get("/api/v1/runs").status_code == 503
    assert not (tmp_path / "unused-workspace").exists()


def test_operator_storage_requires_explicit_database_and_trusted_owner():
    from uuid import uuid4

    with pytest.raises(ValueError, match="owner UUID"):
        build_workspace_store(settings())
    with pytest.raises(ValueError, match="no local storage fallback"):
        build_workspace_store(settings(workspace_owner_id=uuid4()))
    assert "run_database_path" not in Settings.model_fields


def test_runtime_modules_have_no_sqlite_backend():
    import ast
    from pathlib import Path

    import testatlas

    for source in Path(testatlas.__file__).parent.rglob("*.py"):
        for node in ast.walk(ast.parse(source.read_text())):
            if isinstance(node, ast.Import):
                assert all(alias.name != "sqlite3" for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                assert node.module != "sqlite3"
