from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from test_runs import AUTH, BODY, make_app

from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent, StoredArtifact
from testatlas.domain.execution import TestOutcome as Outcome


def prepare(client):
    run_id = client.post("/api/v1/runs", auth=AUTH, json=BODY).json()["run_id"]
    store = client.app.state.run_plan_store
    plan = store.get(UUID(run_id))
    ui = next(case for case in plan.tests if case.kind == "ui")
    attempts = []
    for index in range(3):
        body = b"\x89PNG\r\n\x1a\nfixture" + str(index).encode()
        artifact = StoredArtifact(
            artifact_id="a" * 32,
            relative_path=ui.test_id + "/page.png",
            media_type="image/png",
            size_bytes=len(body),
            sha256=sha256(body).hexdigest(),
        )
        outcomes = tuple(
            Outcome(
                test_id=case.test_id,
                status="failed" if index == 2 and case.kind == "ui" else "passed",
                actual_http_status=500 if index == 2 and case.kind == "ui" else 200,
                body_visible=case.kind == "ui",
                duration_ms=10 + index,
            )
            for case in plan.tests
        )
        attempt = ExecutionAttempt(
            attempt_id=uuid4(),
            run_id=plan.run_id,
            commit_sha=plan.inventory.commit_sha,
            status="failed" if index == 2 else "succeeded",
            reason_code="tests_not_passed" if index == 2 else None,
            cleanup_confirmed=True,
            events=(
                ExecutionEvent(
                    phase="collecting",
                    occurred_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=index),
                ),
            ),
            outcomes=outcomes,
            artifacts=(artifact,),
        )
        store.save_execution(attempt, ((artifact, body),))
        attempts.append(attempt)
    return plan, attempts


def test_authenticated_bounded_history_comparison_snapshots_and_private_artifacts(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        plan, attempts = prepare(client)
        root = f"/api/v1/runs/{plan.run_id}/executions"
        snapshot = f"/dashboard/runs/{plan.run_id}/executions/{attempts[-1].attempt_id}"
        query = {"baseline_attempt_id": str(attempts[0].attempt_id)}
        comparison = root + f"/{attempts[-1].attempt_id}/comparison"
        assert client.get(root).status_code == 401
        assert client.get(snapshot).status_code == 401
        assert client.get(comparison, params=query).status_code == 401
        page = client.get(root, params={"limit": 2}, auth=AUTH)
        assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
        data = page.json()
        assert len(data["items"]) == 2
        assert data["items"][0]["counts"] == {
            "passed": 1,
            "failed": 1,
            "skipped": 0,
            "not_recorded": 0,
        }
        assert data["next_before"] == str(attempts[1].attempt_id)
        older = client.get(
            root, params={"before": data["next_before"], "limit": 2}, auth=AUTH
        ).json()
        assert len(older["items"]) == 1 and older["next_before"] is None
        assert older["items"][0]["execution"]["attempt_id"] == str(attempts[0].attempt_id)
        response = client.get(comparison, params=query, auth=AUTH)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        report = response.json()
        assert report["counts"]["new_failure"] == 1 and report["counts"]["still_passing"] == 1
        assert report["same_commit"] and len(report["current"]["snapshot_digest"]) == 64
        changed = next(row for row in report["cases"] if row["change"] == "new_failure")
        left = changed["baseline"][0]["artifacts"][0]["url"]
        right = changed["current"][0]["artifacts"][0]["url"]
        assert client.get(left).status_code == 401
        assert client.get(left, auth=AUTH).content != client.get(right, auth=AUTH).content
        html = client.get(snapshot, params=query, auth=AUTH)
        assert "Observed changes" in html.text and "New failure: 1" in html.text
        assert "Saved check definition" in html.text and right in html.text
        assert "script-src 'self'" in html.headers["content-security-policy"]
        historical = client.get(
            f"/dashboard/runs/{plan.run_id}/executions/{attempts[0].attempt_id}", auth=AUTH
        )
        assert "Status succeeded" in historical.text and "Choose baseline" in historical.text
        run_page = client.get(f"/dashboard/runs/{plan.run_id}", auth=AUTH)
        assert (
            "Execution history" in run_page.text
            and "Compare with previous execution" in run_page.text
        )
        # The new GET collection route must not shadow the existing latest route.
        assert client.get(root + "/latest", auth=AUTH).json()["attempt_id"] == str(
            attempts[-1].attempt_id
        )


def test_cross_run_comparison_detects_changed_definitions_and_rejects_wrong_repository(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        plan, attempts = prepare(client)
        store = client.app.state.run_plan_store
        other = plan.model_copy(
            update={
                "run_id": uuid4(),
                "tests": (
                    plan.tests[0].model_copy(update={"expectation": "Changed expectation"}),
                    *plan.tests[1:],
                ),
            }
        )
        store.save(other)
        current = attempts[-1].model_copy(update={"attempt_id": uuid4(), "run_id": other.run_id})
        store.save_execution(current)
        url = f"/api/v1/runs/{other.run_id}/executions/{current.attempt_id}/comparison"
        query = {
            "baseline_run_id": str(plan.run_id),
            "baseline_attempt_id": str(attempts[0].attempt_id),
        }
        response = client.get(url, params=query, auth=AUTH)
        assert response.status_code == 200 and response.json()["counts"]["definition_changed"] == 1
        mismatched = other.model_copy(
            update={
                "run_id": uuid4(),
                "inventory": other.inventory.model_copy(update={"repository": "another/repo"}),
            }
        )
        store.save(mismatched)
        poisoned = current.model_copy(update={"attempt_id": uuid4(), "run_id": mismatched.run_id})
        store.save_execution(poisoned)
        assert (
            client.get(
                f"/api/v1/runs/{mismatched.run_id}/executions/{poisoned.attempt_id}/comparison",
                params=query,
                auth=AUTH,
            ).status_code
            == 409
        )


def test_history_and_selection_errors_are_scoped_and_read_only(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        plan, attempts = prepare(client)
        root = f"/api/v1/runs/{plan.run_id}/executions"
        snapshot = f"/dashboard/runs/{plan.run_id}/executions/{attempts[-1].attempt_id}"
        comparison = root + f"/{attempts[-1].attempt_id}/comparison"
        assert client.get(root, params={"before": str(uuid4())}, auth=AUTH).status_code == 404
        for limit in (0, 51, -1):
            assert client.get(root, params={"limit": limit}, auth=AUTH).status_code == 422
        assert (
            client.get(
                snapshot, params={"baseline_run_id": str(plan.run_id)}, auth=AUTH
            ).status_code
            == 422
        )
        assert (
            client.get(
                comparison, params={"baseline_attempt_id": str(uuid4())}, auth=AUTH
            ).status_code
            == 404
        )
        assert (
            client.get(
                comparison, params={"baseline_attempt_id": str(attempts[-1].attempt_id)}, auth=AUTH
            ).status_code
            == 409
        )
        assert (
            client.get(
                comparison,
                params={
                    "baseline_attempt_id": str(attempts[0].attempt_id),
                    "baseline_run_id": str(uuid4()),
                },
                auth=AUTH,
            ).status_code
            == 404
        )
        running = attempts[0].model_copy(update={"status": "running"})
        client.app.state.run_plan_store.save_execution(running)
        assert (
            client.get(
                comparison, params={"baseline_attempt_id": str(running.attempt_id)}, auth=AUTH
            ).status_code
            == 409
        )
        assert (
            "Comparisons require terminal"
            in client.get(
                f"/dashboard/runs/{plan.run_id}/executions/{running.attempt_id}", auth=AUTH
            ).text
        )
        # No comparison endpoint starts a job or creates another attempt.
        assert not client.app.state.execution_service.tasks
        assert len(client.app.state.run_plan_store.list_executions(plan.run_id)) == 3


def test_poisoned_saved_identity_is_rejected_without_breaking_current_dashboard(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        plan, attempts = prepare(client)
        store = client.app.state.run_plan_store
        poisoned = attempts[0].model_copy(update={"attempt_id": uuid4()})
        with store._connect() as db:
            db.execute(
                "UPDATE executions SET payload = %s WHERE id = %s",
                (poisoned.model_dump_json(), str(attempts[0].attempt_id)),
            )
        root = f"/api/v1/runs/{plan.run_id}/executions"
        assert client.get(root, auth=AUTH).status_code == 409
        assert (
            client.get(
                f"/dashboard/runs/{plan.run_id}/executions/{attempts[0].attempt_id}", auth=AUTH
            ).status_code
            == 409
        )
        page = client.get(f"/dashboard/runs/{plan.run_id}", auth=AUTH)
        assert page.status_code == 200 and "Execution history unavailable" in page.text
