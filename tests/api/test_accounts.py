"""Account entry exposes no private runtime configuration or owner override."""

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from testatlas.config import Settings
from testatlas.main import create_app

REF = "a" * 20
KEY = "sb_publishable_fixture"


def application(*, storage=True, creation=False, recovery=False):
    app = create_app(
        settings=Settings(
            _env_file=None,
            tenant_project_ref=REF,
            tenant_publishable_key=SecretStr(KEY),
            tenant_password_recovery_enabled=recovery,
        )
    )
    app.state.tenant_postgres_connection_factory = object() if storage else None
    app.state.tenant_plan_creation_enabled = creation
    return app


@pytest.mark.parametrize("path", ["/account", "/login", "/register"])
def test_public_account_pages_are_private_and_have_no_credentials(path):
    with TestClient(application()) as client:
        response = client.get(path)
        assert response.status_code == 200
        assert "script-src 'self'" in response.headers["content-security-policy"]
        assert (
            f"connect-src 'self' https://{REF}.supabase.co"
            in response.headers["content-security-policy"]
        )
        assert "'unsafe-eval'" not in response.headers["content-security-policy"]
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert KEY not in response.text
        assert 'method="post"' in response.text
        assert (
            f'data-account-mode="{"register" if path == "/register" else "login"}"' in response.text
        )


def test_config_contains_only_validated_public_settings():
    with TestClient(application(creation=True)) as client:
        response = client.get("/api/v2/auth/config")
        assert response.json() == {
            "url": f"https://{REF}.supabase.co",
            "publishable_key": KEY,
            "plan_creation_enabled": True,
            "password_recovery_enabled": False,
        }
        assert response.headers["cache-control"] == "no-store"
        assert client.get("/", follow_redirects=False).headers["location"] == "/account"
        script = client.get("/assets/account.js")
        assert script.status_code == 200 and script.headers["content-type"].startswith(
            "text/javascript"
        )
        assert "password" in script.text and KEY not in script.text


def test_account_config_fails_closed_when_auth_or_storage_is_missing():
    for app in (create_app(settings=Settings(_env_file=None)), application(storage=False)):
        with TestClient(app) as client:
            assert client.get("/api/v2/auth/config").status_code == 503
            assert client.get("/account").status_code == 200
            assert client.get("/", follow_redirects=False).headers["location"] == "/dashboard/runs"


def test_account_routes_do_not_accept_passwords_or_owner_ids_as_api_input():
    with TestClient(application()) as client:
        response = client.post("/account", data={"password": "private-fixture", "owner_id": "x"})
        assert response.status_code == 405 and "private-fixture" not in response.text


def test_recovery_must_be_explicitly_enabled_in_public_configuration():
    with TestClient(application(recovery=True)) as client:
        assert client.get("/api/v2/auth/config").json()["password_recovery_enabled"] is True
