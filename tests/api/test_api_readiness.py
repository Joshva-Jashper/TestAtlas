"""API deployment probes never initialize, repair or execute workloads."""

import os
import sqlite3
from hashlib import sha256
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from test_workspace_diagnostics import AUTH, application

from testatlas.config import Settings
from testatlas.main import create_app
from testatlas.services.api_readiness import storage_readable

PATH = "/health/ready"


def test_owner_only_readiness_and_public_liveness_are_independent(tmp_path, monkeypatch):
    app, calls = application(tmp_path)
    with TestClient(app) as client:
        store = app.state.run_plan_store
        before = sha256(store.path.read_bytes()).hexdigest()
        statements = []
        connect = sqlite3.connect

        def observed(*args, **kwargs):
            assert kwargs["uri"] is True and args[0].endswith("?mode=ro")
            assert kwargs["timeout"] <= 0.25
            db = connect(*args, **kwargs)
            db.set_trace_callback(statements.append)
            return db

        monkeypatch.setattr(sqlite3, "connect", observed)
        for auth in (None, ("testatlas", "wrong")):
            response = client.get(PATH, auth=auth)
            assert response.status_code == 401
            assert response.headers["cache-control"] == "no-store"
        assert not statements
        response = client.get(PATH, auth=AUTH)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.json() == {
            "status": "ready",
            "scope": "api_storage_readability",
            "reason_code": None,
            "execution_verified": False,
            "admission_guaranteed": False,
        }
        assert statements and all(query.startswith(("BEGIN", "SELECT")) for query in statements)
        assert all(
            "content FROM evidence LIMIT 0" in query or "FROM evidence " not in query
            for query in statements
        )
        assert sha256(store.path.read_bytes()).hexdigest() == before
        assert not calls
        assert client.get("/health/live").json() == {"status": "ok"}


def test_disabled_owner_mode_does_not_create_storage(tmp_path):
    database = tmp_path / "missing" / "never.sqlite3"
    with TestClient(
        create_app(settings=Settings(_env_file=None, run_database_path=database))
    ) as client:
        response = client.get(PATH, auth=AUTH)
        assert response.status_code == 503
        assert response.headers["cache-control"] == "no-store"
        assert client.get("/health/live").status_code == 200
    assert not database.parent.exists()


@pytest.mark.parametrize("fault", ["missing", "corrupt", "schema", "policy", "public", "symlink"])
def test_storage_faults_fail_closed_without_repair_or_private_details(tmp_path, fault):
    app, calls = application(tmp_path)
    with TestClient(app) as client:
        path = app.state.run_plan_store.path
        if fault == "missing":
            path.unlink()
        elif fault == "corrupt":
            path.write_bytes(b"private-corruption-marker")
        elif fault in {"schema", "policy"}:
            with sqlite3.connect(path) as db:
                db.execute(
                    "DROP TABLE source_proposals"
                    if fault == "schema"
                    else "DELETE FROM evidence_storage_policy"
                )
        elif fault == "public":
            path.chmod(0o644)
        else:
            target = path.with_suffix(".private")
            path.rename(target)
            path.symlink_to(target)
        before = path.read_bytes() if path.exists() else None
        response = client.get(PATH, auth=AUTH)
        assert response.status_code == 503
        assert response.json()["reason_code"] == "storage_unavailable"
        assert response.headers["cache-control"] == "no-store"
        assert str(path) not in response.text and "private-corruption-marker" not in response.text
        assert (path.read_bytes() if path.exists() else None) == before
        assert client.get("/health/live").json() == {"status": "ok"}
        assert not calls


def test_exclusive_lock_is_unavailable_and_recovery_is_read_only(tmp_path):
    app, _ = application(tmp_path)
    with TestClient(app) as client:
        path = app.state.run_plan_store.path
        with sqlite3.connect(path) as db:
            db.execute("BEGIN EXCLUSIVE")
            assert client.get(PATH, auth=AUTH).status_code == 503
        assert client.get(PATH, auth=AUTH).status_code == 200


def test_deadline_and_private_file_owner_check(tmp_path):
    app, _ = application(tmp_path)
    with TestClient(app):
        path = app.state.run_plan_store.path
        with patch("testatlas.services.api_readiness.time.monotonic", side_effect=[0, 2, 2]):
            assert storage_readable(path) is False
        with patch("testatlas.services.api_readiness.os.getuid", return_value=os.getuid() + 1):
            assert storage_readable(path) is False
