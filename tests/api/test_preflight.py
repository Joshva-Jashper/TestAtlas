import asyncio
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from test_runs import AUTH, BODY, make_app

from testatlas.domain.preflight import PreflightAttempt, PreflightEvent


def test_preflight_requires_auth_and_existing_run(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        path = f"/api/v1/runs/{uuid4()}/preflight"
        assert client.post(path).status_code == 401
        assert client.get(path).status_code == 401
        assert client.post(path + "/cancel").status_code == 401
        assert client.post(path, auth=AUTH).status_code == 404
        assert client.get(path, auth=AUTH).status_code == 404


def test_disabled_preflight_persists_blocker_and_renders_dashboard(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        run_id = client.post("/api/v1/runs", json=BODY, auth=AUTH).json()["run_id"]
        path = f"/api/v1/runs/{run_id}/preflight"
        assert client.get(path, auth=AUTH).status_code == 404
        assert client.post(path, auth=AUTH).status_code == 202
        # Synchronize with worker completion without time-based polling.
        client.portal.call(lambda: asyncio.gather(*app.state.preflight_service.tasks.values()))
        result = client.get(path, auth=AUTH)
        assert result.status_code == 200
        assert result.json()["status"] == "blocked"
        assert result.json()["reason_code"] == "sandbox_not_configured"
        assert result.headers["cache-control"] == "no-store"
        page = client.get(f"/dashboard/runs/{run_id}", auth=AUTH)
        assert "Application preflight: blocked" in page.text
        assert "sandbox_not_configured" in page.text
        assert "Execution: not run" in page.text
        assert client.post(path + "/cancel", auth=AUTH).status_code == 409
    with TestClient(make_app(tmp_path)) as client:
        assert client.get(path, auth=AUTH).json() == result.json()


def test_stale_preflight_is_not_silently_retried(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        run_id = client.post("/api/v1/runs", json=BODY, auth=AUTH).json()["run_id"]
        attempt = PreflightAttempt(
            attempt_id=uuid4(),
            run_id=UUID(run_id),
            commit_sha="a" * 40,
            events=(PreflightEvent(phase="queued"),),
        )
        app.state.run_plan_store.save_preflight(attempt)
        assert client.post(f"/api/v1/runs/{run_id}/preflight", auth=AUTH).status_code == 409
