"""One-snapshot personal comparisons preserve ownership, identities and retention."""

from contextlib import contextmanager
from hashlib import sha256
from uuid import uuid4

import psycopg
import pytest
from pg_fixtures import dump_store, trace_queries
from test_tenant_execution_history import seed
from test_tenant_source_review import A, B
from test_tenant_source_review import personal as personal

from testatlas.domain.execution import StoredArtifact
from testatlas.services.personal_execution_comparison import execution_comparison
from testatlas.services.run_store import RunPlanStore


def compare(client, root, before, after, **params):
    return client.get(
        root + "/executions/" + str(after) + "/comparison",
        params={"baseline_attempt_id": str(before), **params},
        headers=A,
    )


def test_comparison_is_observational_read_only_and_needs_no_worker(personal, monkeypatch):
    client, root, own, _, calls, attempts = seed(personal, 2)
    failed = attempts[1].model_copy(
        update={
            "status": "failed",
            "reason_code": "test_failed",
            "outcomes": tuple(
                o.model_copy(update={"status": "failed", "actual_http_status": 500})
                for o in attempts[1].outcomes
            ),
        }
    )
    own.save_execution(failed)
    before, requests = dump_store(own), len(calls)
    response = compare(client, root, attempts[0].attempt_id, failed.attempt_id)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["comparison"]["counts"]["new_failure"] == len(failed.outcomes)
    assert data["comparison"]["same_commit"] is True
    assert "not confirmed code regressions" in " ".join(data["comparison"]["notes"])
    assert "/api/v1/" not in response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    reverse = compare(client, root, failed.attempt_id, attempts[0].attempt_id).json()
    assert reverse["comparison"]["counts"]["recovered"] == len(failed.outcomes)
    assert dump_store(own) == before and len(calls) == requests
    statements = trace_queries(own, monkeypatch)
    execution_comparison(own, failed.run_id, failed.attempt_id, attempts[0].attempt_id)
    assert (
        sum("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY" in q for q in statements)
        == 1
    )
    assert not any(
        "INSERT" in q or "UPDATE" in q or "content FROM evidence" in q or "artifact_links" in q
        for q in statements
    )


def test_owned_cross_plan_comparison_marks_definition_changes(personal):
    client, root, own, _, _, attempts = seed(personal, 2)
    parent = own.get(attempts[0].run_id)
    changed = parent.model_copy(
        update={
            "run_id": uuid4(),
            "tests": (
                parent.tests[0].model_copy(
                    update={"expectation": parent.tests[0].expectation + " reviewed revision"}
                ),
                *parent.tests[1:],
            ),
        }
    )
    own.save(changed)
    selected = attempts[1].model_copy(update={"run_id": changed.run_id, "attempt_id": uuid4()})
    own.save_execution(selected)
    response = compare(
        client,
        "/api/v2/runs/" + str(changed.run_id),
        attempts[0].attempt_id,
        selected.attempt_id,
        baseline_run_id=str(parent.run_id),
    )
    assert response.status_code == 200, response.text
    model = response.json()["comparison"]
    assert model["counts"]["definition_changed"] == 1 and model["counts"]["new_failure"] == 0
    assert model["baseline"]["explanation_url"].startswith(root + "/executions/")
    assert model["current"]["run_id"] == str(changed.run_id)


def test_foreign_runs_attempts_and_incorrect_pairs_are_not_found(personal):
    client, root, own, foreign, _, attempts = seed(personal, 2)
    plan = own.get(attempts[0].run_id).model_copy(update={"run_id": uuid4()})
    foreign.save(plan)
    foreign_attempt = attempts[0].model_copy(update={"run_id": plan.run_id, "attempt_id": uuid4()})
    foreign.initialize_executions()
    foreign.save_execution(foreign_attempt)
    path = root + "/executions/" + str(attempts[1].attempt_id) + "/comparison"
    assert (
        client.get(
            path, headers=B, params={"baseline_attempt_id": str(attempts[0].attempt_id)}
        ).status_code
        == 404
    )
    for before, extra in [
        (uuid4(), {}),
        (foreign_attempt.attempt_id, {}),
        (foreign_attempt.attempt_id, {"baseline_run_id": str(plan.run_id)}),
        (attempts[0].attempt_id, {"baseline_run_id": str(uuid4())}),
    ]:
        assert compare(client, root, before, attempts[1].attempt_id, **extra).status_code == 404
    assert compare(client, root, attempts[0].attempt_id, uuid4()).status_code == 404


@pytest.mark.parametrize(
    "headers", [{}, {"authorization": "Basic eDp5"}, {"authorization": "Bearer wrong"}]
)
def test_comparison_requires_online_verified_identity(personal, headers):
    client, root, _, _, _, attempts = seed(personal, 2)
    response = client.get(
        root + "/executions/" + str(attempts[1].attempt_id) + "/comparison",
        headers=headers,
        params={"baseline_attempt_id": str(attempts[0].attempt_id)},
    )
    assert response.status_code == 401


@pytest.mark.parametrize(
    "corruption",
    ["plan_time", "attempt_id", "attempt_time", "commit", "test", "partial"],
)
def test_corrupt_identity_never_returns_a_partial_comparison(personal, corruption):
    client, root, own, _, _, attempts = seed(personal, 2)
    target = attempts[0]
    with own._connect() as db:
        if corruption == "plan_time":
            db.execute(
                "UPDATE run_plans SET created_at='invalid-time' WHERE id=%s",
                (str(target.run_id),),
            )
        elif corruption == "attempt_time":
            db.execute(
                "UPDATE executions SET created_at='invalid-time' WHERE id=%s",
                (str(target.attempt_id),),
            )
        else:
            updates = (
                {"attempt_id": uuid4()}
                if corruption == "attempt_id"
                else {"commit_sha": "f" * 40}
                if corruption == "commit"
                else {
                    "outcomes": tuple(
                        o.model_copy(update={"test_id": "f" * 24}) for o in target.outcomes
                    )
                }
                if corruption == "test"
                else {"outcomes": ()}
            )
            db.execute(
                "UPDATE executions SET payload=%s WHERE id=%s",
                (target.model_copy(update=updates).model_dump_json(), str(target.attempt_id)),
            )
    response = compare(client, root, target.attempt_id, attempts[1].attempt_id)
    assert response.status_code == 409 and "comparison" not in response.json()


def test_identical_running_and_different_repository_attempts_are_rejected(personal):
    client, root, own, _, _, attempts = seed(personal, 2)
    assert compare(client, root, attempts[0].attempt_id, attempts[0].attempt_id).status_code == 409
    own.save_execution(
        attempts[1].model_copy(update={"status": "running", "cleanup_confirmed": False})
    )
    assert compare(client, root, attempts[0].attempt_id, attempts[1].attempt_id).status_code == 409
    parent = own.get(attempts[0].run_id)
    other = parent.model_copy(
        update={
            "run_id": uuid4(),
            "inventory": parent.inventory.model_copy(update={"repository": "other/repository"}),
        }
    )
    own.save(other)
    selected = attempts[0].model_copy(update={"run_id": other.run_id, "attempt_id": uuid4()})
    own.save_execution(selected)
    assert (
        compare(
            client,
            root,
            attempts[0].attempt_id,
            selected.attempt_id,
            baseline_run_id=str(other.run_id),
        ).status_code
        == 404
    )
    assert (
        compare(
            client,
            "/api/v2/runs/" + str(other.run_id),
            attempts[0].attempt_id,
            selected.attempt_id,
            baseline_run_id=str(parent.run_id),
        ).status_code
        == 409
    )


def test_retention_strips_expired_links_but_preserves_recorded_outcomes(personal):
    client, root, own, _, _, attempts = seed(personal, 2)
    content = b'{"fixture":true}'
    for index, attempt in enumerate(attempts):
        metadata = StoredArtifact(
            artifact_id=("a" if index == 0 else "b") * 32,
            relative_path=attempt.outcomes[0].test_id + "/observation.json",
            media_type="application/json",
            size_bytes=len(content),
            sha256=sha256(content).hexdigest(),
        )
        own.save_execution(
            attempt.model_copy(update={"artifacts": (metadata,)}), ((metadata, content),)
        )
    first = compare(client, root, attempts[0].attempt_id, attempts[1].attempt_id).json()
    assert any(
        check["artifacts"] for case in first["comparison"]["cases"] for check in case["baseline"]
    )
    assert "/api/v1/" not in str(first)
    with own._connect() as db:
        db.execute("DELETE FROM evidence WHERE attempt_id=%s", (str(attempts[0].attempt_id),))
        db.execute(
            "INSERT INTO evidence_purges VALUES (%s,%s)",
            (str(attempts[0].attempt_id), '{"status":"purged"}'),
        )
    data = compare(client, root, attempts[0].attempt_id, attempts[1].attempt_id).json()
    assert data["baseline_evidence_expired"] is True and data["current_evidence_expired"] is False
    assert all(
        not check["artifacts"] for case in data["comparison"]["cases"] for check in case["baseline"]
    )
    assert data["comparison"]["counts"] == first["comparison"]["counts"]
    assert any(
        check["artifacts"] for case in data["comparison"]["cases"] for check in case["current"]
    )


def test_retention_changes_between_reads_do_not_mix_snapshots(personal, monkeypatch):
    _, _, own, _, _, attempts = seed(personal, 2)
    original = own.connection_factory
    writer = RunPlanStore(original, own.owner_id)
    changed = False

    class Proxy:
        def __init__(self, db):
            self.db = db

        def __getattr__(self, name):
            return getattr(self.db, name)

        def execute(self, query, *args, **kwargs):
            nonlocal changed
            result = self.db.execute(query, *args, **kwargs)
            if "FROM executions e" in str(query) and not changed:
                changed = True
                with writer._connect() as db:
                    db.execute(
                        "INSERT INTO evidence_purges VALUES (%s,%s)",
                        (str(attempts[0].attempt_id), '{"status":"purged"}'),
                    )
            return result

    @contextmanager
    def observed():
        with original() as db:
            yield Proxy(db)

    monkeypatch.setattr(own, "connection_factory", observed)
    data = execution_comparison(
        own, attempts[1].run_id, attempts[1].attempt_id, attempts[0].attempt_id
    )
    assert changed and data["baseline_evidence_expired"] is False
    assert writer.artifact_purge(attempts[0].attempt_id) is not None


def test_storage_failures_are_fixed_and_query_ids_are_bounded(personal, monkeypatch):
    from testatlas.api import tenant_execution_history

    client, root, own, _, _, attempts = seed(personal, 2)
    assert (
        client.get(
            root + "/executions/invalid/comparison?baseline_attempt_id=invalid", headers=A
        ).status_code
        == 422
    )
    before = dump_store(own)

    def fail(*args, **kwargs):
        raise psycopg.OperationalError("private-storage-details")

    monkeypatch.setattr(tenant_execution_history, "execution_comparison", fail)
    response = compare(client, root, attempts[0].attempt_id, attempts[1].attempt_id)
    assert response.status_code == 503 and "private-storage-details" not in response.text
    assert dump_store(own) == before


def test_database_rejects_forged_plan_identity_without_changing_saved_data(personal):
    client, root, own, _, _, attempts = seed(personal, 2)
    parent = own.get(attempts[0].run_id)
    before = dump_store(own)
    with pytest.raises(psycopg.errors.CheckViolation):
        with own._connect() as db:
            db.execute(
                "UPDATE run_plans SET payload=%s WHERE id=%s",
                (
                    parent.model_copy(update={"run_id": uuid4()}).model_dump_json(),
                    str(parent.run_id),
                ),
            )
    assert dump_store(own) == before
    assert compare(client, root, attempts[0].attempt_id, attempts[1].attempt_id).status_code == 200
