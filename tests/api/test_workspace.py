import json
from uuid import uuid4

from fastapi.testclient import TestClient
from test_runs import AUTH, BODY, make_app


def test_home_has_intake_and_truthful_empty_state_and_opens_saved_run(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        redirect = client.get("/", follow_redirects=False)
        assert redirect.status_code == 307 and redirect.headers["location"] == "/dashboard/runs"
        page = client.get("/dashboard/runs", auth=AUTH)
        assert page.status_code == 200 and "Your first run starts here" in page.text
        assert "Analyze repository" in page.text and "data-repository-intake" in page.text
        assert "Repository visibility" in page.text and "data-private-access" in page.text
        plan = client.post("/api/v1/runs", json=BODY, auth=AUTH).json()
        page = client.get("/dashboard/runs", auth=AUTH)
        assert f"/dashboard/runs/{plan['run_id']}" in page.text
        assert "Your first run starts here" not in page.text
        assert "data-run-search" in page.text and "data-run-status" in page.text
        run = client.get(f"/dashboard/runs/{plan['run_id']}", auth=AUTH)
        for label in (
            "Repository modules",
            "Saved test definitions",
            "Source-backed test planning",
            "Application setup",
            "Execute saved tests",
            "Results &amp; evidence",
            "Execution history",
        ):
            assert label in run.text
        assert "uncovered" in run.text and 'data-preflight-action="start"' in run.text
        assert "Setup profile and source evidence" in run.text
        assert "app/page.tsx" in run.text and "src/components/Cart.tsx" in run.text
        assert client.get("/api/v1/runs/" + plan["run_id"], auth=AUTH).json() == plan


def test_workspace_pages_and_assets_keep_auth_cache_and_script_policy(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        for path in (
            "/dashboard/runs",
            "/dashboard/workers",
            "/dashboard/guide",
            "/api/v1/runs/workspace.js",
            "/api/v1/runs/planning.js",
        ):
            assert client.get(path).status_code == 401
            response = client.get(path, auth=AUTH)
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            if path.startswith("/dashboard/"):
                assert "script-src 'self'" in response.headers["content-security-policy"]
                assert 'name="viewport"' in response.text and "Skip to content" in response.text
                assert "<script>" not in response.text
        missing = client.get(f"/dashboard/runs/{uuid4()}", auth=AUTH)
        assert missing.status_code == 404 and "Workspace unavailable" in missing.text
        assert "Content-Security-Policy" in missing.headers
        unauthorized = client.get("/dashboard/runs")
        assert unauthorized.headers["www-authenticate"] == "Basic"
        assert 'type="password"' not in unauthorized.text


def test_worker_dashboard_shows_read_only_audit_and_guide_has_supported_scope(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        empty = client.get("/dashboard/workers", auth=AUTH)
        assert "No recoveries recorded" in empty.text and "no consumer" in empty.text
        audit = dict(
            attempt_id=str(uuid4()),
            reason="orphan_cleanup_verified",
            previous_status="failed",
            previous_reason="<script>alert(1)</script>",
            removed_container_ids=["a" * 64],
            occurred_at="2026-12-10T00:00:00+00:00",
            proof_digest="b" * 64,
        )
        with app.state.run_plan_store._connect() as db:
            db.execute(
                "INSERT INTO reconciliations VALUES (%s,%s)",
                (audit["attempt_id"], json.dumps(audit)),
            )
        page = client.get("/dashboard/workers", auth=AUTH)
        assert audit["attempt_id"] in page.text and "orphan_cleanup_verified" in page.text
        assert "<script>alert(1)</script>" not in page.text
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page.text
        assert "No recovery operation can be applied from this page" in page.text
        guide = client.get("/dashboard/guide", auth=AUTH)
        assert "Python/Playwright" in guide.text and "request-only key" in guide.text
        assert "deployed-URL intake" in guide.text and "--queue" in guide.text


def test_result_screenshot_is_scoped_and_rendered_with_authenticated_download(tmp_path):
    import base64
    from hashlib import sha256
    from uuid import UUID

    from test_execution_results import result_for

    from testatlas.domain.execution import StoredArtifact

    app = make_app(tmp_path)
    with TestClient(app) as client:
        run_id = client.post("/api/v1/runs", json=BODY, auth=AUTH).json()["run_id"]
        plan = app.state.run_plan_store.get(UUID(run_id))
        attempt, original, original_body = result_for(plan)
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="
        )
        image = StoredArtifact(
            artifact_id="b" * 32,
            relative_path=plan.tests[0].test_id + "/page.png",
            media_type="image/png",
            size_bytes=len(png),
            sha256=sha256(png).hexdigest(),
        )
        attempt = attempt.model_copy(update={"artifacts": (original, image)})
        app.state.run_plan_store.save_execution(attempt, ((original, original_body), (image, png)))
        response = client.get(f"/dashboard/runs/{run_id}", auth=AUTH)
        assert 'class="evidence-image"' in response.text
        assert "img-src 'self'" in response.headers["content-security-policy"]
        path = (
            f"/api/v1/runs/{run_id}/executions/{attempt.attempt_id}/artifacts/{image.artifact_id}"
        )
        assert f'src="{path}"' in response.text
        assert client.get(path).status_code == 401
        assert client.get(path, auth=AUTH).content == png


def test_worker_queue_lists_saved_requests_without_starting_execution(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        plan = client.post("/api/v1/runs", json=BODY, auth=AUTH).json()
        root = "/api/v1/runs/" + plan["run_id"]
        job = client.post(root + "/jobs", auth=AUTH).json()
        page = client.get("/dashboard/workers", auth=AUTH)
        assert "example/shop" in page.text and job["job_id"] in page.text
        assert f'data-worker-job="{job["job_id"]}"' in page.text
        assert client.get(root + "/jobs/" + job["job_id"], auth=AUTH).json()["status"] == "queued"
        client.post(root + "/jobs/" + job["job_id"] + "/cancel", auth=AUTH)
        assert "No active queue requests." in client.get("/dashboard/workers", auth=AUTH).text
