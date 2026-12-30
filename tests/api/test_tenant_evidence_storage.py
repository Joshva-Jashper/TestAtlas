"""Personal capacity observations use PostgreSQL RLS without initializing policy."""

from datetime import datetime

import pytest
from pg_fixtures import dump_store, trace_queries, unavailable
from test_tenant_execution import saved_result
from test_tenant_source_review import A, B
from test_tenant_source_review import personal as personal

from testatlas.api.tenant_evidence_storage import read_personal_capacity
from testatlas.services.evidence_storage import EvidenceStorage

PATH = "/api/v2/evidence-storage"


def test_fresh_account_is_explicit_and_does_not_initialize_policy(personal):
    client, _, own, foreign, calls = personal
    before = dump_store(own), dump_store(foreign), len(calls)
    for headers in (A, B):
        response = client.get(PATH, headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["capacity"] is None
        assert datetime.fromisoformat(response.json()["observed_at"]).utcoffset() is not None
        assert response.headers["cache-control"] == "no-store"
    assert (dump_store(own), dump_store(foreign), len(calls)) == before


def test_actual_usage_policy_revision_and_accounts_are_isolated(personal):
    client, root, own, foreign, calls = personal
    _, _, content = saved_result(own, root)
    policy = EvidenceStorage(own).update(2 * 1024**2, 0)
    foreign.initialize_executions()
    before = dump_store(own), dump_store(foreign), len(calls)
    observed = client.get(PATH, headers=A).json()["capacity"]
    assert observed == policy
    assert observed["used_bytes"] == len(content) and observed["artifact_count"] == 1
    other = client.get(PATH, headers=B).json()["capacity"]
    assert other["used_bytes"] == 0 and other["artifact_count"] == 0
    assert other["revision"] == 0 and other["limit_bytes"] == 1024**3
    assert (dump_store(own), dump_store(foreign), len(calls)) == before
    client.app.state.tenant_execution_enabled = False
    client.app.state.tenant_plan_creation_enabled = False
    assert client.get(PATH, headers=A).json()["capacity"] == policy


@pytest.mark.parametrize("difference", [0, -1])
def test_full_and_over_limit_observations_preserve_saved_evidence(personal, difference):
    client, root, own, _, _ = personal
    _, _, content = saved_result(own, root)
    # The schema permits historical limits below the operator editor's 1 MiB minimum.
    with own._connect() as db:
        db.execute(
            "UPDATE evidence_storage_policy SET limit_bytes=%s", (len(content) + difference,)
        )
    before = dump_store(own)
    response = client.get(PATH, headers=A)
    capacity = response.json()["capacity"]
    assert response.status_code == 200 and capacity["available_bytes"] == 0
    assert capacity["over_limit"] is (difference < 0)
    assert dump_store(own) == before


@pytest.mark.parametrize(
    "headers", [{}, {"authorization": "Basic eDp5"}, {"authorization": "Bearer wrong"}]
)
def test_only_verified_personal_bearer_can_read_capacity(personal, headers):
    client, _, _, _, _ = personal
    assert client.get(PATH, headers=headers).status_code == 401


def test_no_personal_quota_mutations_and_owner_parameter_cannot_select_account(personal):
    client, root, own, foreign, _ = personal
    saved_result(own, root)
    before = dump_store(own), dump_store(foreign)
    response = client.get(PATH + "?owner_id=" + str(own.owner_id), headers=B)
    assert response.status_code == 200 and response.json()["capacity"] is None
    for method in (client.post, client.put, client.patch, client.delete):
        assert method(PATH, headers=A).status_code == 405
    assert (dump_store(own), dump_store(foreign)) == before


def test_capacity_reads_one_repeatable_read_snapshot_without_payloads_or_writes(
    personal, monkeypatch
):
    _, root, own, _, _ = personal
    saved_result(own, root)
    statements = trace_queries(own, monkeypatch)
    assert read_personal_capacity(own).capacity.artifact_count == 1
    assert sum("REPEATABLE READ, READ ONLY" in query for query in statements) == 1
    assert not any("pg_advisory_xact_lock" in query for query in statements)
    assert not any(query.startswith(("INSERT", "UPDATE", "DELETE")) for query in statements)
    assert not any("SELECT content" in query or "payload" in query for query in statements)


def test_storage_failures_use_fixed_error_and_do_not_initialize(personal):
    client, _, own, _, _ = personal
    before = dump_store(own)
    client.app.state.tenant_postgres_connection_factory = unavailable
    response = client.get(PATH, headers=A)
    assert response.status_code == 503
    assert response.json() == {"detail": "Evidence capacity unavailable. Refresh to try again."}
    assert "private" not in response.text and dump_store(own) == before
