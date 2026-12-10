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


def test_queue_health_is_authenticated_private_and_read_only(tmp_path):
    from testatlas.services.queue_health import QueueHealthStore

    app = make_app(tmp_path)
    with TestClient(app) as client:
        endpoint = "/api/v1/runs/queue/status"
        assert client.get(endpoint).status_code == 401
        assert client.post(endpoint, auth=AUTH).status_code == 405
        initial = client.get(endpoint, auth=AUTH)
        assert initial.status_code == 200 and initial.headers["cache-control"] == "no-store"
        assert initial.json()["dispatch_state"] == "no_consumer"
        run_id = client.post("/api/v1/runs", json=BODY, auth=AUTH).json()["run_id"]
        client.post(f"/api/v1/runs/{run_id}/jobs", auth=AUTH)
        assert client.get(endpoint, auth=AUTH).json()["queued_jobs"] == 1
        page = client.get(f"/dashboard/runs/{run_id}", auth=AUTH).text
        assert "No queue consumer has reported recently" in page
        health = QueueHealthStore(app.state.run_plan_store)
        worker = uuid4()
        health.record(worker)
        assert client.get(endpoint, auth=AUTH).json()["dispatch_state"] == "available"
        owner = uuid4()
        app.state.run_plan_store.claim_worker(owner)
        # A live idle consumer must not hide an untracked preflight/direct-execution owner.
        snapshot = client.get(endpoint, auth=AUTH).json()
        assert snapshot["dispatch_state"] == "owner_unobserved"
        assert snapshot["owner_contact"] == "untracked"
        assert str(owner) not in str(snapshot) and str(worker) not in str(snapshot)
        assert snapshot["worker_slot"] == "reserved" and snapshot["consumers_reporting"] == 1
        assert "owner_unobserved" in client.get(f"/dashboard/runs/{run_id}", auth=AUTH).text
