from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from test_runs import AUTH, BODY, make_app


def test_queue_api_authentication_scope_duplicate_and_pending_cancel(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        first = client.post("/api/v1/runs", json=BODY, auth=AUTH).json()["run_id"]
        second = client.post("/api/v1/runs", json=BODY, auth=AUTH).json()["run_id"]
        root = f"/api/v1/runs/{first}/jobs"
        for method, path in (
            ("post", root),
            ("get", root),
            ("get", root + f"/{uuid4()}"),
            ("post", root + f"/{uuid4()}/cancel"),
        ):
            assert getattr(client, method)(path).status_code == 401
        assert (
            client.post(root, auth=AUTH, headers={"origin": "https://outside.test"}).status_code
            == 403
        )
        assert client.get(root, auth=AUTH).json() == []
        response = client.post(root, auth=AUTH)
        assert response.status_code == 202 and response.headers["cache-control"] == "no-store"
        job = response.json()
        assert job["status"] == "queued" and job["attempt_id"] is None
        assert client.post(root, json={}, auth=AUTH).json()["job_id"] == job["job_id"]
        assert client.get(root + "/" + job["job_id"], auth=AUTH).json() == job
        assert (
            client.get(f"/api/v1/runs/{second}/jobs/{job['job_id']}", auth=AUTH).status_code == 404
        )
        assert client.post(root + f"/{uuid4()}/cancel", auth=AUTH).status_code == 404
        page = client.get(f"/dashboard/runs/{first}", auth=AUTH).text
        assert "Background execution queue" in page and job["job_id"] in page
        assert "no verified results" not in page or "queued" in page
        cancelled = client.post(root + f"/{job['job_id']}/cancel", auth=AUTH).json()
        assert cancelled["status"] == "cancelled" and cancelled["cancel_requested"]
        assert client.get(root, auth=AUTH).json() == [cancelled]
        assert app.state.run_plan_store.latest_execution(UUID(first)) is None
        assert client.get(f"/api/v1/runs/{uuid4()}/jobs", auth=AUTH).status_code == 404


def test_queue_request_never_accepts_or_echoes_credentials(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        run_id = client.post("/api/v1/runs", json=BODY, auth=AUTH).json()["run_id"]
        root = f"/api/v1/runs/{run_id}/jobs"
        for payload in ({"secret-value": "api-key"}, {"credentials": {"api_bearer": "api-key"}}):
            response = client.post(root, json=payload, auth=AUTH)
            assert response.status_code == 422
            assert "secret-value" not in response.text and "api-key" not in response.text
        assert client.get(root, auth=AUTH).json() == []


def test_queue_rejects_runs_requiring_credentials_and_full_queue(tmp_path, monkeypatch):
    from test_execution import mixed_plan

    from testatlas.services.execution_jobs import ExecutionJobStore, QueueFull

    app = make_app(tmp_path)
    with TestClient(app) as client:
        plan = mixed_plan()
        credentialed = plan.model_copy(
            update={
                "tests": tuple(
                    case.model_copy(update={"requires_bearer": True})
                    if case.kind == "api"
                    else case
                    for case in plan.tests
                )
            }
        )
        app.state.run_plan_store.save(credentialed)
        assert client.post(f"/api/v1/runs/{plan.run_id}/jobs", auth=AUTH).status_code == 422
        assert (
            "This run needs credentials"
            in client.get(f"/dashboard/runs/{plan.run_id}", auth=AUTH).text
        )
        other = client.post("/api/v1/runs", json=BODY, auth=AUTH).json()["run_id"]

        def full(*args):
            raise QueueFull("full")

        monkeypatch.setattr(ExecutionJobStore, "enqueue", full)
        assert client.post(f"/api/v1/runs/{other}/jobs", auth=AUTH).status_code == 429
