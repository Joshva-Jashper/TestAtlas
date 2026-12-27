import asyncio
from hashlib import sha256
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from test_runs import AUTH, BODY, make_app

from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent, StoredArtifact
from testatlas.domain.execution import TestOutcome as Outcome


def test_execution_endpoints_are_authenticated_and_fail_closed(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        run_id = client.post("/api/v1/runs", json=BODY, auth=AUTH).json()["run_id"]
        base = f"/api/v1/runs/{run_id}/executions"
        assert client.post(base).status_code == 401
        assert client.get(base + "/latest").status_code == 401
        assert client.post(base + "/cancel").status_code == 401
        assert client.get(base + f"/{uuid4()}/artifacts/abc").status_code == 401
        assert client.get(base + "/latest", auth=AUTH).status_code == 404
        assert client.post(base, auth=AUTH).status_code == 202
        client.portal.call(lambda: asyncio.gather(*app.state.execution_service.tasks.values()))
        response = client.get(base + "/latest", auth=AUTH)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert response.json()["status"] == "blocked"
        assert response.json()["reason_code"] == "execution_not_configured"
        assert not response.json()["outcomes"]
        assert client.post(base + "/cancel", auth=AUTH).status_code == 409
        assert client.get(base + f"/{uuid4()}/artifacts/abc", auth=AUTH).status_code == 404
        assert "execution_not_configured" in client.get(f"/dashboard/runs/{run_id}", auth=AUTH).text


def result_for(plan):
    body = b'{"actual_http_status":500}'
    artifact = StoredArtifact(
        artifact_id="a" * 32,
        relative_path=f"{plan.tests[0].test_id}/observation.json",
        media_type="application/json",
        size_bytes=len(body),
        sha256=sha256(body).hexdigest(),
    )
    result = ExecutionAttempt(
        attempt_id=uuid4(),
        run_id=plan.run_id,
        commit_sha=plan.inventory.commit_sha,
        status="failed",
        reason_code="tests_not_passed",
        cleanup_confirmed=True,
        events=(ExecutionEvent(phase="queued"), ExecutionEvent(phase="collecting")),
        outcomes=(
            Outcome(
                test_id=plan.tests[0].test_id,
                status="failed",
                actual_http_status=500,
                error_code="assertion_failed",
                duration_ms=42,
            ),
        ),
        artifacts=(artifact,),
    )
    return result, artifact, body


def test_dashboard_uses_actual_outcomes_and_downloads_scoped_integrity_checked_evidence(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        run_id = client.post("/api/v1/runs", json=BODY, auth=AUTH).json()["run_id"]
        plan = app.state.run_plan_store.get(UUID(run_id))
        attempt, artifact, body = result_for(plan)
        app.state.run_plan_store.save_execution(attempt, ((artifact, body),))
        page = client.get(f"/dashboard/runs/{run_id}", auth=AUTH)
        assert "Test execution: failed" in page.text
        assert "Actual HTTP status: 500" in page.text and "42 ms" in page.text
        assert "assertion_failed" in page.text
        assert "Failed: 1" in page.text
        assert artifact.relative_path in page.text
        listing = client.get("/dashboard/runs", auth=AUTH).text
        assert "smoke tests — failed" in listing
        assert "No test executions have occurred" not in listing
        path = (
            f"/api/v1/runs/{run_id}/executions/{attempt.attempt_id}/artifacts/"
            f"{artifact.artifact_id}"
        )
        response = client.get(path, auth=AUTH)
        assert response.content == body
        assert response.headers["content-disposition"].startswith("attachment;")
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert client.get(path.replace(run_id, str(uuid4())), auth=AUTH).status_code == 404
        with app.state.run_plan_store._connect() as db:
            db.execute(
                "UPDATE evidence SET content = %s WHERE attempt_id = %s",
                (b"tampered", str(attempt.attempt_id)),
            )
        assert client.get(path, auth=AUTH).status_code == 502
        with app.state.run_plan_store._connect() as db:
            db.execute("DELETE FROM evidence WHERE attempt_id = %s", (str(attempt.attempt_id),))
        assert client.get(path, auth=AUTH).status_code == 404
    with TestClient(make_app(tmp_path)) as client:
        assert client.get(f"/api/v1/runs/{run_id}/executions/latest", auth=AUTH).json()[
            "attempt_id"
        ] == str(attempt.attempt_id)


def test_stale_execution_cannot_be_retried(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        run_id = client.post("/api/v1/runs", json=BODY, auth=AUTH).json()["run_id"]
        attempt = ExecutionAttempt(
            attempt_id=uuid4(),
            run_id=UUID(run_id),
            commit_sha="a" * 40,
            events=(ExecutionEvent(phase="queued"),),
        )
        app.state.run_plan_store.save_execution(attempt)
        assert client.post(f"/api/v1/runs/{run_id}/executions", auth=AUTH).status_code == 409


def test_browser_cross_origin_execution_requests_are_rejected(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        run_id = client.post("/api/v1/runs", json=BODY, auth=AUTH).json()["run_id"]
        path = f"/api/v1/runs/{run_id}/executions"
        assert (
            client.post(
                path, auth=AUTH, headers={"Origin": "https://untrusted.example"}
            ).status_code
            == 403
        )
        assert (
            client.post(path, auth=AUTH, headers={"Sec-Fetch-Site": "cross-site"}).status_code
            == 403
        )
        assert client.get(path + "/latest", auth=AUTH).status_code == 404
        assert (
            client.post(path, auth=AUTH, headers={"Origin": "http://testserver"}).status_code == 202
        )
