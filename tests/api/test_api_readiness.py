"""Readiness observes PostgreSQL without repairing schema or starting workers."""

import pytest
from fastapi.testclient import TestClient
from pg_fixtures import dump_store, trace_queries, unavailable
from test_workspace_diagnostics import AUTH, application

from testatlas.config import Settings
from testatlas.main import create_app
from testatlas.services.api_readiness import storage_readable

PATH = "/health/ready"


def test_owner_readiness_is_read_only_and_independent_of_liveness(tmp_path, monkeypatch):
    app, calls = application(tmp_path)
    with TestClient(app) as client:
        store = app.state.run_plan_store
        before = dump_store(store)
        statements = trace_queries(store, monkeypatch)
        for auth in (None, ("testatlas", "wrong")):
            assert client.get(PATH, auth=auth).status_code == 401
        assert not statements
        response = client.get(PATH, auth=AUTH)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert not response.json()["execution_verified"]
        assert statements and not any(
            q.startswith(("INSERT", "UPDATE", "DELETE", "CREATE")) for q in statements
        )
        assert not any("content FROM evidence" in q and "LIMIT 0" not in q for q in statements)
        assert dump_store(store) == before and not calls
        assert client.get("/health/live").json() == {"status": "ok"}


def test_disabled_workspace_has_no_local_fallback():
    with TestClient(create_app(settings=Settings(_env_file=None))) as client:
        assert client.get(PATH, auth=AUTH).status_code == 503
        assert client.get("/health/live").status_code == 200


def test_connection_failure_is_private_and_never_repaired(tmp_path, monkeypatch):
    app, calls = application(tmp_path)
    with TestClient(app) as client:
        monkeypatch.setattr(app.state.run_plan_store, "connection_factory", unavailable)
        response = client.get(PATH, auth=AUTH)
        assert response.status_code == 503
        assert response.json()["reason_code"] == "storage_unavailable"
        assert "private-database-details" not in response.text and not calls
        assert client.get("/health/live").status_code == 200


def test_missing_policy_remains_missing(tmp_path):
    app, _ = application(tmp_path)
    with TestClient(app) as client:
        store = app.state.run_plan_store
        with store._connect() as db:
            db.execute("DELETE FROM evidence_storage_policy")
        assert not storage_readable(store)
        assert client.get(PATH, auth=AUTH).status_code == 503
        with store._connect(readonly=True) as db:
            assert db.execute("SELECT count(*) FROM evidence_storage_policy").fetchone()[0] == 0


@pytest.mark.parametrize("limit", [0, 1024**4 + 1])
def test_invalid_policy_fails_readiness(tmp_path, limit):
    app, _ = application(tmp_path)
    with TestClient(app) as client:
        store = app.state.run_plan_store
        with store._connect() as db:
            db.execute("UPDATE evidence_storage_policy SET limit_bytes=%s", (max(1, limit),))
        assert client.get(PATH, auth=AUTH).status_code == 503
