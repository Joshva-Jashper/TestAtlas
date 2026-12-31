"""Reviewed personal retention with real PostgreSQL transactions and RLS."""

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pg_fixtures import dump_store, rejecting_factory, trace_queries, unavailable
from test_tenant_execution import saved_result
from test_tenant_source_review import A, B
from test_tenant_source_review import personal as personal

from testatlas.api.tenant_evidence_retention import RemoveEvidenceRequest
from testatlas.services.evidence_retention import EvidenceRetention
from testatlas.services.workspace_status import ObservationStore


def prepare(personal):
    client, root, own, foreign, calls = personal
    attempt, artifact, content = saved_result(own, root)
    old = datetime.now(UTC) - timedelta(days=40)
    attempt = attempt.model_copy(
        update={"events": tuple(e.model_copy(update={"occurred_at": old}) for e in attempt.events)}
    )
    own.save_execution(attempt)
    with own._connect() as db:
        db.execute(
            "UPDATE evidence_retention_clocks SET saved_at=%s WHERE attempt_id=%s",
            (old.isoformat(), str(attempt.attempt_id)),
        )
    path = root + "/executions/" + str(attempt.attempt_id)
    return client, path, own, foreign, calls, attempt, artifact, content


def request_for(preview):
    return {
        "expected_digest": preview["proof_digest"],
        "minimum_age_days": 30,
        "confirm_removal": True,
    }


def test_preview_is_read_only_and_reviewed_removal_preserves_outcomes_and_other_attempts(
    personal, monkeypatch
):
    client, path, own, foreign, calls, attempt, artifact, content = prepare(personal)
    other = attempt.model_copy(update={"attempt_id": uuid4()})
    own.save_execution(other, ((artifact, content),))
    before, sources = dump_store(own), len(calls)
    response = client.get(path + "/evidence-retention", headers=A)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    preview = response.json()
    assert preview["status"] == "eligible" and preview["artifact_count"] == 1
    assert preview["bytes_to_remove"] == len(content) and content.decode() not in response.text
    assert dump_store(own) == before
    statements = trace_queries(own, monkeypatch)
    EvidenceRetention(ObservationStore(own)).preview(
        attempt.attempt_id, expected_run_id=attempt.run_id
    )
    assert sum("REPEATABLE READ, READ ONLY" in q for q in statements) == 1
    assert not any(
        "pg_advisory_xact_lock" in q or q.startswith(("INSERT", "UPDATE", "DELETE"))
        for q in statements
    )
    client.app.state.tenant_execution_enabled = False
    client.app.state.tenant_plan_creation_enabled = False
    result = client.post(path + "/evidence-retention", json=request_for(preview), headers=A)
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "purged"
    assert own.artifact_purge(attempt.attempt_id) == result.json()
    assert own.get_execution(attempt.run_id, attempt.attempt_id) == attempt
    assert own.read_artifact(attempt.attempt_id, artifact.artifact_id) is None
    assert own.read_artifact(other.attempt_id, artifact.artifact_id) == content
    assert not foreign.list_recent() and len(calls) == sources
    assert client.get(path, headers=A).json()["evidence_expired"] is True
    assert client.get(path + "/artifacts/" + artifact.artifact_id, headers=A).status_code == 410
    assert (
        client.post(path + "/evidence-retention", json=request_for(preview), headers=A).status_code
        == 409
    )
    assert client.get(path + "/evidence-retention", headers=A).json()["status"] == "blocked"


@pytest.mark.parametrize(
    "headers", [B, {}, {"authorization": "Basic eDp5"}, {"authorization": "Bearer wrong"}]
)
def test_retention_never_accepts_foreign_or_unverified_identity(personal, headers):
    client, path, own, _, _, _, _, _ = prepare(personal)
    preview = client.get(path + "/evidence-retention", headers=A).json()
    before = dump_store(own)
    expected = 404 if headers == B else 401
    assert client.get(path + "/evidence-retention", headers=headers).status_code == expected
    assert (
        client.post(
            path + "/evidence-retention", headers=headers, json=request_for(preview)
        ).status_code
        == expected
    )
    assert dump_store(own) == before


def test_wrong_run_is_not_found_before_and_after_purge(personal):
    client, path, own, _, _, attempt, _, _ = prepare(personal)
    preview = client.get(path + "/evidence-retention", headers=A).json()
    wrong = path.replace(str(attempt.run_id), str(uuid4())) + "/evidence-retention"
    for purged in (False, True):
        if purged:
            assert (
                client.post(
                    path + "/evidence-retention", headers=A, json=request_for(preview)
                ).status_code
                == 200
            )
        before = dump_store(own)
        assert client.get(wrong, headers=A).status_code == 404
        assert client.post(wrong, headers=A, json=request_for(preview)).status_code == 404
        assert dump_store(own) == before


@pytest.mark.parametrize("confirmation", [False, 1, "true", None])
def test_confirmation_must_be_literal_true(personal, confirmation):
    client, path, own, _, _, _, _, _ = prepare(personal)
    preview = client.get(path + "/evidence-retention", headers=A).json()
    before = dump_store(own)
    body = {**request_for(preview), "confirm_removal": confirmation}
    assert client.post(path + "/evidence-retention", headers=A, json=body).status_code == 422
    assert dump_store(own) == before


@pytest.mark.parametrize(
    "extra",
    [
        {"owner_id": str(uuid4())},
        {"force": True},
        {"api_key": "private-key"},
        {"attempt_id": str(uuid4())},
    ],
)
def test_removal_accepts_no_owner_force_credentials_or_replacement_identity(personal, extra):
    client, path, own, _, _, _, _, _ = prepare(personal)
    preview = client.get(path + "/evidence-retention", headers=A).json()
    before = dump_store(own)
    response = client.post(
        path + "/evidence-retention", headers=A, json={**request_for(preview), **extra}
    )
    assert response.status_code == 422 and "private-key" not in response.text
    assert dump_store(own) == before


@pytest.mark.parametrize(
    "headers", [{"origin": "https://other.invalid"}, {"sec-fetch-site": "cross-site"}]
)
def test_cross_origin_removal_is_rejected(personal, headers):
    client, path, own, _, _, _, _, _ = prepare(personal)
    preview = client.get(path + "/evidence-retention", headers=A).json()
    before = dump_store(own)
    assert (
        client.post(
            path + "/evidence-retention", headers={**A, **headers}, json=request_for(preview)
        ).status_code
        == 403
    )
    assert dump_store(own) == before


@pytest.mark.parametrize(
    "change", ["recent", "active", "cleanup", "corrupt", "outcome", "clock", "missing"]
)
def test_ineligible_previews_and_changed_conditions_never_remove_files(personal, change):
    client, path, own, _, _, attempt, artifact, content = prepare(personal)
    preview = client.get(path + "/evidence-retention", headers=A).json()
    with own._connect() as db:
        if change == "recent":
            db.execute(
                "UPDATE evidence_retention_clocks SET saved_at=%s", (datetime.now(UTC).isoformat(),)
            )
        elif change == "clock":
            db.execute("UPDATE evidence_retention_clocks SET saved_at='private-invalid-clock'")
        elif change == "active":
            db.execute("INSERT INTO worker_lease VALUES (1,%s)", (str(attempt.attempt_id),))
        elif change == "corrupt":
            db.execute("UPDATE evidence SET content=%s", (b"x" * len(content),))
        elif change == "missing":
            db.execute("DELETE FROM evidence")
        else:
            payload = attempt.model_dump(mode="json")
            if change == "cleanup":
                payload.update(
                    status="failed", reason_code="cleanup_unconfirmed", cleanup_confirmed=False
                )
            else:
                payload["outcomes"][0]["test_id"] = "f" * 24
            db.execute("UPDATE executions SET payload=%s", (json.dumps(payload),))
    before = dump_store(own)
    response = client.get(path + "/evidence-retention", headers=A)
    assert response.status_code == (409 if change == "clock" else 200)
    if response.status_code == 200:
        assert response.json()["status"] == "blocked" and "proof_digest" not in response.json()
    assert "private-invalid-clock" not in response.text
    assert (
        client.post(path + "/evidence-retention", headers=A, json=request_for(preview)).status_code
        == 409
    )
    assert own.artifact_purge(attempt.attempt_id) is None
    assert dump_store(own) == before


def test_digest_binds_age_and_terminal_save_and_audit_failure_rolls_back(personal, monkeypatch):
    client, path, own, _, _, attempt, artifact, content = prepare(personal)
    preview = client.get(path + "/evidence-retention", headers=A).json()
    for body in (
        {**request_for(preview), "expected_digest": "0" * 64},
        {**request_for(preview), "minimum_age_days": 31},
    ):
        assert client.post(path + "/evidence-retention", headers=A, json=body).status_code == 409
    client.app.state.tenant_postgres_connection_factory = rejecting_factory(
        own, "INSERT INTO evidence_purges"
    )
    before = dump_store(own)
    response = client.post(path + "/evidence-retention", headers=A, json=request_for(preview))
    assert response.status_code == 503
    assert own.read_artifact(attempt.attempt_id, artifact.artifact_id) == content
    assert dump_store(own) == before
    client.app.state.tenant_postgres_connection_factory = unavailable
    assert client.get(path + "/evidence-retention", headers=A).status_code == 503
    assert (
        client.post(path + "/evidence-retention", headers=A, json=request_for(preview)).status_code
        == 503
    )


@pytest.mark.parametrize("days", [0, 3651, True, "30"])
def test_removal_age_is_bounded_and_strict(days):
    with pytest.raises(ValueError):
        RemoveEvidenceRequest(expected_digest="a" * 64, minimum_age_days=days, confirm_removal=True)
