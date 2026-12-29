"""Owned paginated history, deterministic explanations and script-free private reports."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import psycopg
import pytest
from pg_fixtures import dump_store, trace_queries
from test_tenant_execution import saved_result
from test_tenant_source_review import A, B
from test_tenant_source_review import personal as personal

from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
from testatlas.domain.execution import TestOutcome as Outcome
from testatlas.services.personal_execution_history import execution_history


def seed(personal, count=3):
    client, root, own, foreign, calls = personal
    parent = own.get(UUID(root.rsplit("/", 1)[1]))
    own.initialize_executions()
    attempts = []
    for i in range(1, count + 1):
        attempt = ExecutionAttempt(
            attempt_id=UUID(int=i),
            run_id=parent.run_id,
            commit_sha=parent.inventory.commit_sha,
            status="succeeded",
            cleanup_confirmed=True,
            events=(
                ExecutionEvent(phase="testing", occurred_at=datetime(2026, 12, 29, tzinfo=UTC)),
            ),
            outcomes=tuple(
                Outcome(
                    test_id=t.test_id,
                    status="passed",
                    actual_http_status=t.expected_http_status,
                    expected_http_status=t.expected_http_status,
                    duration_ms=1,
                )
                for t in parent.tests
            ),
        )
        own.save_execution(attempt)
        attempts.append(attempt)
    return client, root, own, foreign, calls, attempts


def test_history_pagination_reaches_direct_attempts_without_queue_rows(personal):
    client, root, own, _, _, attempts = seed(personal, 43)
    before = dump_store(own)
    page1 = client.get(root + "/executions", headers=A)
    assert page1.status_code == 200 and page1.headers["cache-control"] == "no-store"
    first = page1.json()
    assert len(first["items"]) == 20
    assert [i["attempt_id"] for i in first["items"]] == [
        str(a.attempt_id) for a in reversed(attempts[23:])
    ]
    assert first["next_before"] == str(attempts[23].attempt_id)
    second = client.get(
        root + "/executions", params={"before": first["next_before"]}, headers=A
    ).json()
    last = client.get(
        root + "/executions", params={"before": second["next_before"]}, headers=A
    ).json()
    all_ids = [row["attempt_id"] for page in (first, second, last) for row in page["items"]]
    assert len(all_ids) == len(set(all_ids)) == 43 and last["next_before"] is None
    assert client.get(root + "/jobs", headers=A).json()["items"] == []
    assert all(
        row["counts"]
        == {"passed": len(attempts[0].outcomes), "failed": 0, "skipped": 0, "not_recorded": 0}
        for row in first["items"]
    )
    assert dump_store(own) == before


def test_new_attempt_does_not_duplicate_or_skip_old_cursor_page(personal):
    client, root, own, _, _, attempts = seed(personal, 4)
    first = client.get(root + "/executions?limit=2", headers=A).json()
    fresh = attempts[0].model_copy(
        update={
            "attempt_id": uuid4(),
            "events": (
                ExecutionEvent(phase="testing", occurred_at=datetime(2026, 12, 30, tzinfo=UTC)),
            ),
        }
    )
    own.save_execution(fresh)
    later = client.get(
        root + "/executions", params={"limit": 2, "before": first["next_before"]}, headers=A
    ).json()
    assert [row["attempt_id"] for row in later["items"]] == [
        str(a.attempt_id) for a in reversed(attempts[:2])
    ]
    assert client.get(root + "/executions?limit=1", headers=A).json()["items"][0][
        "attempt_id"
    ] == str(fresh.attempt_id)


def test_foreign_and_missing_history_cursors_are_unavailable(personal):
    client, root, own, foreign, _, attempts = seed(personal)
    foreign_plan = own.get(attempts[0].run_id).model_copy(update={"run_id": uuid4()})
    foreign.save(foreign_plan)
    foreign.save_execution(
        attempts[0].model_copy(update={"run_id": foreign_plan.run_id, "attempt_id": uuid4()})
    )
    assert client.get(root + "/executions", headers=B).status_code == 404
    for cursor in (uuid4(), foreign.latest_execution(foreign_plan.run_id).attempt_id):
        assert (
            client.get(root + "/executions", params={"before": str(cursor)}, headers=A).status_code
            == 404
        )
    for suffix in ("/explanation", "/report"):
        assert (
            client.get(
                root + "/executions/" + str(attempts[0].attempt_id) + suffix, headers=B
            ).status_code
            == 404
        )
        assert (
            client.get(root + "/executions/" + str(uuid4()) + suffix, headers=A).status_code == 404
        )


@pytest.mark.parametrize(
    "headers", [{}, {"authorization": "Basic eDp5"}, {"authorization": "Bearer wrong"}]
)
def test_history_explanations_reports_need_verified_bearer(personal, headers):
    client, root, _, _, _, attempts = seed(personal)
    for suffix in (
        "",
        "/" + str(attempts[0].attempt_id) + "/explanation",
        "/" + str(attempts[0].attempt_id) + "/report",
    ):
        assert client.get(root + "/executions" + suffix, headers=headers).status_code == 401


@pytest.mark.parametrize("query", ["limit=0", "limit=51", "before=invalid", "limit=true"])
def test_page_bounds_and_cursor_types_are_enforced(personal, query):
    client, root, _, _, _ = personal
    assert client.get(root + "/executions?" + query, headers=A).status_code == 422


@pytest.mark.parametrize("corruption", ["commit", "timestamp", "test", "partial"])
def test_corrupt_page_or_anchor_is_rejected_without_partial_results(personal, corruption):
    client, root, own, _, _, attempts = seed(personal, 3)
    target = attempts[0]
    if corruption == "timestamp":
        with own._connect() as db:
            db.execute(
                "UPDATE executions SET created_at='bad-timestamp' WHERE id=%s",
                (str(target.attempt_id),),
            )
    else:
        changed = target.model_copy(
            update={"commit_sha": "f" * 40}
            if corruption == "commit"
            else {"outcomes": target.outcomes[:1]}
            if corruption == "partial"
            else {
                "outcomes": tuple(
                    item.model_copy(update={"test_id": "0" * 24}) for item in target.outcomes
                )
            }
        )
        with own._connect() as db:
            db.execute(
                "UPDATE executions SET payload=%s WHERE id=%s",
                (changed.model_dump_json(), str(target.attempt_id)),
            )
    assert client.get(root + "/executions", headers=A).status_code == 409
    assert (
        client.get(
            root + "/executions", params={"before": str(target.attempt_id)}, headers=A
        ).status_code
        == 409
    )


def test_explanation_has_observations_and_unconfirmed_hypotheses_without_model_calls(personal):
    client, root, own, _, calls, attempts = seed(personal, 1)
    attempt = attempts[0].model_copy(
        update={
            "status": "failed",
            "reason_code": "test_failed",
            "outcomes": tuple(
                o.model_copy(
                    update={
                        "status": "failed",
                        "actual_http_status": 500,
                        "error_code": "assertion_failed",
                    }
                )
                for o in attempts[0].outcomes
            ),
        }
    )
    own.save_execution(attempt)
    before, count = dump_store(own), len(calls)
    response = client.get(
        root + "/executions/" + str(attempt.attempt_id) + "/explanation", headers=A
    )
    assert response.status_code == 200, response.text
    report = response.json()["report"]
    assert report["cases"] and report["facts"]
    assert all(
        h["certainty"] == "unconfirmed" for case in report["cases"] for h in case["hypotheses"]
    )
    assert "not confirmed application defects" in " ".join(report["limitations"])
    assert "/api/v1" not in response.text and dump_store(own) == before and len(calls) == count


def test_offline_report_is_scoped_escaped_and_does_not_read_capture_bytes(personal, monkeypatch):
    client, root, own, _, _ = personal
    attempt, metadata, _ = saved_result(own, root)
    parent = own.get(attempt.run_id)
    changed = parent.model_copy(
        update={
            "tests": tuple(
                t.model_copy(update={"title": "<img src=x onerror=alert(1)>"}) for t in parent.tests
            )
        }
    )
    with own._connect() as db:
        db.execute(
            "UPDATE run_plans SET payload=%s WHERE id=%s",
            (changed.model_dump_json(), str(parent.run_id)),
        )
    statements = trace_queries(own, monkeypatch)
    from testatlas.services.execution_identity import validate_execution_identity
    from testatlas.services.execution_report import execution_report

    snapshot = execution_report(
        own, attempt.run_id, attempt.attempt_id, validate=validate_execution_identity
    )
    assert snapshot["identity"]["Attempt"] == attempt.attempt_id
    assert not any("content FROM evidence" in q or "artifact_links" in q for q in statements)
    response = client.get(root + "/executions/" + str(attempt.attempt_id) + "/report", headers=A)
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/html")
    assert "attachment;" in response.headers["content-disposition"]
    assert "default-src 'none'" in response.headers["content-security-policy"]
    assert "&lt;img" in response.text and "<img src=x" not in response.text
    assert "<script" not in response.text and "controlled_fixture" not in response.text
    assert metadata.sha256 in response.text and "/api/v1" not in response.text


def test_expiry_is_visible_and_explanation_uses_only_personal_links(personal):
    client, root, own, _, _ = personal
    attempt, metadata, _ = saved_result(own, root)
    scoped = metadata.model_copy(
        update={"relative_path": attempt.outcomes[0].test_id + "/observation.json"}
    )
    own.save_execution(attempt.model_copy(update={"artifacts": (scoped,)}))
    base = root + "/executions/" + str(attempt.attempt_id)
    report = client.get(base + "/explanation", headers=A).json()["report"]
    links = [a["url"] for c in report["cases"] for a in c["artifacts"]]
    assert links and all(link.startswith("/api/v2/") for link in links)
    with own._connect() as db:
        db.execute("DELETE FROM evidence WHERE attempt_id=%s", (str(attempt.attempt_id),))
        db.execute(
            "INSERT INTO evidence_purges VALUES (%s,%s)",
            (str(attempt.attempt_id), '{"status":"purged"}'),
        )
    history = client.get(root + "/executions", headers=A).json()
    assert history["items"][0]["evidence_expired"] is True
    explanation = client.get(base + "/explanation", headers=A).json()
    assert explanation["evidence_expired"] is True and all(
        not c["artifacts"] for c in explanation["report"]["cases"]
    )
    assert "purged" in client.get(base + "/report", headers=A).text


def test_read_failures_are_fixed_and_no_storage_repair_runs(personal, monkeypatch):
    from testatlas.api import tenant_execution_history

    client, root, own, _, _, attempts = seed(personal)
    before = dump_store(own)

    def fail(*args, **kwargs):
        raise psycopg.OperationalError("private-db-password")

    for method in ("execution_history", "execution_report", "build_failure_report"):
        with monkeypatch.context() as patch:
            patch.setattr(tenant_execution_history, method, fail)
            path = (
                root
                + "/executions"
                + (
                    ""
                    if method == "execution_history"
                    else "/"
                    + str(attempts[0].attempt_id)
                    + ("/report" if method == "execution_report" else "/explanation")
                )
            )
            response = client.get(path, headers=A)
            assert response.status_code == 503 and "private-db-password" not in response.text
    assert dump_store(own) == before


def test_invalid_internal_limit_is_not_coerced(personal):
    _, root, own, _, _ = personal
    with pytest.raises(ValueError):
        execution_history(own, UUID(root.rsplit("/", 1)[1]), limit=True)
