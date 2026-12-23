"""Authenticated observations must never start workers, repair stores or expose config."""

import hashlib
import sqlite3
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from testatlas.config import Settings
from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
from testatlas.main import create_app
from testatlas.services.evidence_storage import EvidenceStorage
from testatlas.services.queue_health import QueueHealthStore

AUTH = ("testatlas", "x" * 32)
PATH = "/api/v1/runs/workspace/status"


def application(tmp_path, **kwargs):
    calls = []

    def reject(request):
        calls.append(request)
        raise AssertionError("Diagnostics must not contact GitHub")

    return create_app(
        settings=Settings(
            _env_file=None, run_access_token=AUTH[1], run_database_path=tmp_path / "private.sqlite3"
        ),
        github_transport=httpx.MockTransport(reject),
        **kwargs,
    ), calls


def test_owner_only_observations_and_dashboard_do_not_mutate_or_create_work(tmp_path):
    app, calls = application(tmp_path)
    with TestClient(app) as client:
        store = app.state.run_plan_store
        before = hashlib.sha256(store.path.read_bytes()).hexdigest()
        assert client.get(PATH).status_code == 401
        assert client.get(PATH, auth=("testatlas", "wrong")).status_code == 401
        response = client.get(PATH, auth=AUTH)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert response.headers["referrer-policy"] == "no-referrer"
        data = response.json()
        assert data["execution_assessment"] == "no_execution_route_observed"
        assert data["scope"] == "configuration_and_saved_observations"
        assert data["runtime_verified"] is data["admission_guaranteed"] is False
        assert not data["preflight_configured"] and not data["immediate_execution_configured"]
        assert data["queue"]["dispatch_state"] == "no_consumer"
        assert data["evidence"]["used_bytes"] == 0
        assert "evidence_links_optional" in data["reasons"]
        page = client.get("/dashboard/workers", auth=AUTH)
        assert page.status_code == 200 and "Workspace diagnostics" in page.text
        assert "Runtime readiness has not been verified" in page.text
        assert "No execution route observed" in page.text
        assert PATH in page.text and "/api/v1/evidence-storage" in page.text
        assert AUTH[1] not in page.text + response.text
        assert str(store.path) not in page.text + response.text
        assert (
            not calls
            and not app.state.preflight_service.tasks
            and not app.state.execution_service.tasks
        )
        assert hashlib.sha256(store.path.read_bytes()).hexdigest() == before
        with store._connect() as db:
            for table in ("preflights", "executions", "execution_jobs", "worker_lease"):
                assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


@pytest.mark.parametrize("policy", [None, object()])
def test_backend_presence_is_not_a_runtime_probe_or_policy_verification(tmp_path, policy):
    class Backend:
        def __repr__(self):
            raise AssertionError("Never serialize private backend details")

        def __bool__(self):
            raise AssertionError("Presence must not invoke backend code")

        async def prepare(self, *args):
            raise AssertionError("Never start setup during diagnostics")

        async def execute(self, *args):
            raise AssertionError("Never execute during diagnostics")

    app, calls = application(
        tmp_path, preflight_backend=Backend(), execution_backend=Backend(), preflight_policy=policy
    )
    with TestClient(app) as client:
        response = client.get(PATH, auth=AUTH)
        assert response.status_code == 200
        data = response.json()
        assert data["preflight_configured"] is (policy is not None)
        assert data["immediate_execution_configured"] is (policy is not None)
        assert data["execution_assessment"] == (
            "configuration_observed" if policy else "no_execution_route_observed"
        )
        assert not data["runtime_verified"] and not data["admission_guaranteed"] and not calls


def test_recent_queue_contact_is_observed_and_future_contact_requires_attention(tmp_path):
    app, _ = application(tmp_path)
    with TestClient(app) as client:
        contacts = QueueHealthStore(app.state.run_plan_store)
        worker = uuid4()
        contacts.record(worker)
        current = client.get(PATH, auth=AUTH).json()
        assert current["execution_assessment"] == "configuration_observed"
        assert current["queue"]["consumers_reporting"] == 1 and not current["runtime_verified"]
        contacts.clock = lambda: datetime.now(UTC) + timedelta(minutes=1)
        contacts.record(worker)
        future = client.get(PATH, auth=AUTH).json()
        assert future["execution_assessment"] == "attention_required"
        assert "clock_uncertain" in future["reasons"] and future["queue"]["clock_warning"]
        assert future["queue"]["consumers_reporting"] == 0


def test_slot_reservations_cleanup_holds_and_full_capacity_are_preserved(tmp_path):
    app, _ = application(tmp_path)
    with TestClient(app) as client:
        store = app.state.run_plan_store
        owner = uuid4()
        store.claim_worker(owner)
        busy = client.get(PATH, auth=AUTH).json()
        assert busy["execution_assessment"] == "busy"
        assert "worker_slot_reserved" in busy["reasons"]
        attempt = ExecutionAttempt(
            attempt_id=owner,
            run_id=uuid4(),
            commit_sha="a" * 40,
            status="failed",
            reason_code="worker_failed",
            cleanup_confirmed=False,
            events=(ExecutionEvent(phase="queued"),),
        )
        store.save_execution(attempt)
        held = client.get(PATH, auth=AUTH).json()
        assert held["execution_assessment"] == "attention_required"
        assert "cleanup_reconciliation" in held["reasons"]
        mib = 1024 * 1024
        EvidenceStorage(store).update(mib, 0)
        with store._connect() as db:
            db.execute("INSERT INTO evidence VALUES (?,?,?)", (str(owner), "a" * 32, b"x" * mib))
        full = client.get(PATH, auth=AUTH).json()
        assert full["evidence"]["used_bytes"] == mib and full["evidence"]["available_bytes"] == 0
        assert not full["evidence"]["over_limit"] and "storage_capacity" in full["reasons"]
        with store._connect() as db:
            db.execute("UPDATE evidence SET content=?", (b"x" * (mib + 1),))
        over = client.get(PATH, auth=AUTH).json()
        assert over["evidence"]["over_limit"] and "storage_capacity" in over["reasons"]
        with store._connect() as db:
            assert db.execute("SELECT owner FROM worker_lease").fetchone()[0] == str(owner)
        assert store.get_execution(attempt.run_id, owner) == attempt


@pytest.mark.parametrize(
    "damage", ["missing_policy", "missing_database", "broken_schema", "invalid_policy"]
)
def test_unavailable_diagnostics_fail_closed_without_repair_or_exception_echo(tmp_path, damage):
    app, _ = application(tmp_path)
    with TestClient(app) as client:
        store = app.state.run_plan_store
        if damage == "missing_database":
            store.path.unlink()
        else:
            with store._connect() as db:
                if damage == "missing_policy":
                    db.execute("DELETE FROM evidence_storage_policy")
                elif damage == "invalid_policy":
                    db.execute(
                        "UPDATE evidence_storage_policy SET limit_bytes='private-policy-value'"
                    )
                else:
                    db.execute("DROP TABLE executions")
        for path in (PATH, "/dashboard/workers"):
            response = client.get(path, auth=AUTH)
            assert (
                response.status_code == 503 and "Workspace diagnostics unavailable" in response.text
            )
            assert str(store.path) not in response.text and "sqlite" not in response.text.lower()
        if damage == "missing_database":
            assert not store.path.exists()
        else:
            with sqlite3.connect(store.path) as db:
                if damage == "missing_policy":
                    assert (
                        db.execute("SELECT count(*) FROM evidence_storage_policy").fetchone()[0]
                        == 0
                    )
                elif damage == "invalid_policy":
                    assert (
                        db.execute("SELECT limit_bytes FROM evidence_storage_policy").fetchone()[0]
                        == "private-policy-value"
                    )
                else:
                    assert not db.execute(
                        "SELECT name FROM sqlite_schema WHERE name='executions'"
                    ).fetchone()


def test_workspace_disabled_does_not_change_public_liveness(tmp_path):
    app = create_app(
        settings=Settings(
            _env_file=None, run_access_token=None, run_database_path=tmp_path / "unused.sqlite3"
        )
    )
    with TestClient(app) as client:
        assert client.get("/health/live").json() == {"status": "ok"}
        assert client.get(PATH, auth=AUTH).status_code == 503
        assert not (tmp_path / "unused.sqlite3").exists()


def test_optional_link_signing_is_reported_without_exposing_the_key(tmp_path):
    secret = "separate-signing-fixture-" + "z" * 40
    app = create_app(
        settings=Settings(
            _env_file=None,
            run_access_token=AUTH[1],
            artifact_link_secret=secret,
            run_database_path=tmp_path / "links.sqlite3",
        )
    )
    with TestClient(app) as client:
        response = client.get(PATH, auth=AUTH)
        assert response.json()["evidence_links_configured"]
        assert "evidence_links_optional" not in response.json()["reasons"]
        assert response.json()["execution_assessment"] == "no_execution_route_observed"
        assert secret not in response.text
        assert "Configured" in client.get("/dashboard/workers", auth=AUTH).text


@pytest.mark.parametrize("preflight,execution", [(True, False), (False, True)])
def test_setup_and_execution_backend_configuration_are_independent(tmp_path, preflight, execution):
    app, _ = application(
        tmp_path,
        preflight_backend=object() if preflight else None,
        execution_backend=object() if execution else None,
        preflight_policy=object(),
    )
    with TestClient(app) as client:
        data = client.get(PATH, auth=AUTH).json()
        assert data["preflight_configured"] is preflight
        assert data["immediate_execution_configured"] is execution
        assert data["execution_assessment"] == (
            "configuration_observed" if execution else "no_execution_route_observed"
        )


def test_worker_details_fail_without_recreating_missing_audit_tables(tmp_path):
    app, _ = application(tmp_path)
    with TestClient(app) as client:
        store = app.state.run_plan_store
        with store._connect() as db:
            db.execute("DROP TABLE reconciliations")
        # Capacity/queue observations do not claim a complete database integrity audit.
        assert client.get(PATH, auth=AUTH).status_code == 200
        response = client.get("/dashboard/workers", auth=AUTH)
        assert response.status_code == 503 and "Workspace diagnostics unavailable" in response.text
        with store._connect() as db:
            assert not db.execute(
                "SELECT name FROM sqlite_schema WHERE name='reconciliations'"
            ).fetchone()
