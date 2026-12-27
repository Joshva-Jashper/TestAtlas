import base64
import hashlib
import json
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pg_fixtures import dump_store, owner_for

from testatlas.config import Settings
from testatlas.domain.dom_discovery import BrowserDiscoveryRequest
from testatlas.domain.source_analysis import SourceProposalBatch
from testatlas.main import create_app
from testatlas.services.browser_discovery import discovery_plan
from testatlas.services.execution_jobs import ExecutionJobStore
from testatlas.services.test_compilation import proposal_digest

AUTH = ("testatlas", "x" * 32)
TOKEN = "github_pat_" + "p" * 70
SHA = "a" * 40
ACCESS = {"github_token": TOKEN, "allow_private_source": True}
BODY = {**ACCESS, "repository_url": "https://github.com/example/vault"}
CONTRACT = json.dumps(
    {
        "openapi": "3.1.0",
        "paths": {"/users": {"get": {"responses": {"200": {"description": "OK"}}}}},
    }
)


def app_for(tmp_path):
    calls, state = [], {"status": 200, "private": True, "source": CONTRACT}

    def handle(request):
        calls.append(request)
        assert request.url.host == "api.github.com"
        assert request.method == "GET" and request.url.path.startswith("/repos/example/vault")
        if request.headers.get("authorization") != "Bearer " + TOKEN:
            return httpx.Response(404)
        if state["status"] != 200:
            return httpx.Response(
                state["status"],
                text=TOKEN,
                headers={"Location": "https://outside.example/" + TOKEN},
            )
        path = request.url.path
        if path == "/repos/example/vault":
            return httpx.Response(
                200,
                json={
                    "id": 1,
                    "name": "vault",
                    "full_name": "example/vault",
                    "html_url": BODY["repository_url"],
                    "default_branch": "main",
                    "private": state["private"],
                    "size": 1,
                },
            )
        if path.endswith("/commits"):
            assert request.url.params["sha"] == "main"
            return httpx.Response(200, json=[{"sha": SHA}])
        if "/git/trees/" in path:
            assert path.endswith(SHA)
            return httpx.Response(
                200,
                json={
                    "sha": SHA,
                    "tree": [{"path": "openapi.json", "mode": "100644", "type": "blob"}],
                    "truncated": False,
                },
            )
        assert request.url.params["ref"] == SHA
        if path.endswith("/contents"):
            return httpx.Response(200, json=[])
        assert path.endswith("/contents/openapi.json")
        if state.get("source_status", 200) != 200:
            return httpx.Response(state["source_status"], text=TOKEN)
        raw = state["source"].encode()
        return httpx.Response(
            200,
            json={
                "type": "file",
                "path": "openapi.json",
                "size": len(raw),
                "encoding": "base64",
                "content": base64.b64encode(raw).decode(),
                "sha": hashlib.sha1(
                    b"blob " + str(len(raw)).encode() + b"\0" + raw, usedforsecurity=False
                ).hexdigest(),
            },
        )

    app = create_app(
        settings=Settings(
            run_access_token=AUTH[1], workspace_owner_id=owner_for(tmp_path / "private-workspace")
        ),
        github_transport=httpx.MockTransport(handle),
    )
    return app, calls, state


def test_private_intake_analysis_compilation_and_exports_never_store_the_github_credential(
    tmp_path,
):
    app, calls, _ = app_for(tmp_path)
    with TestClient(app) as client:
        path = "/api/v1/private-repositories/runs"
        assert client.post(path, json=BODY).status_code == 401 and not calls
        assert (
            client.post(
                path, json=BODY, auth=AUTH, headers={"Origin": "https://outside.example"}
            ).status_code
            == 403
        )
        assert not calls
        response = client.post(path, json=BODY, auth=AUTH)
        assert response.status_code == 201, response.text
        assert response.headers["cache-control"] == "no-store"
        saved = response.json()
        assert saved["repository_access"] == "private" and TOKEN not in response.text
        run_id = saved["run_id"]
        base = f"/api/v1/runs/{run_id}"
        count = len(calls)
        assert client.post(base + "/analysis", auth=AUTH).status_code == 409
        assert len(calls) == count
        analysis = client.post(base + "/private-analysis", json=ACCESS, auth=AUTH)
        assert analysis.status_code == 201, analysis.text
        assert analysis.json()["commit_sha"] == SHA and TOKEN not in analysis.text
        assert all(TOKEN not in str(r.url) for r in calls)
        assert "Authorization" not in app.state.github_http_client.headers
        batch = SourceProposalBatch.model_validate(
            client.get(base + "/candidates", auth=AUTH).json()
        )
        compiled = client.post(
            base + "/compile",
            auth=AUTH,
            json={
                "analysis_id": analysis.json()["analysis_id"],
                "proposal_digest": proposal_digest(batch),
                "case_ids": [batch.proposals[0].case_id],
                "reviewed": True,
            },
        )
        assert compiled.status_code == 201, compiled.text
        assert compiled.json()["repository_access"] == "private"
        store = app.state.run_plan_store
        plan = store.get(UUID(run_id))
        child = store.get(UUID(compiled.json()["run_id"]))
        assert discovery_plan(plan, BrowserDiscoveryRequest()).repository_access == "private"
        forged = child.model_copy(update={"run_id": uuid4(), "repository_access": "public"})
        with pytest.raises(ValueError, match="access scope"):
            store.save_compiled_plan(forged)
        assert store.get(forged.run_id) is None
        bundle = client.get(f"/api/v1/runs/{child.run_id}/bundle", auth=AUTH)
        import io
        import zipfile

        with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
            manifest = archive.read("plan.json")
            assert b'"repository_access": "private"' in manifest
            assert TOKEN.encode() not in b"".join(archive.read(n) for n in archive.namelist())
        assert TOKEN.encode() not in dump_store(store)
        assert client.get(base).status_code == 401


@pytest.mark.parametrize(
    "status,expected", [(401, 404), (403, 404), (404, 404), (429, 503), (500, 502), (302, 502)]
)
def test_private_access_errors_do_not_follow_redirects_or_echo_credentials(
    tmp_path, status, expected
):
    app, calls, state = app_for(tmp_path)
    state["status"] = status
    with TestClient(app) as client:
        response = client.post("/api/v1/private-repositories/runs", json=BODY, auth=AUTH)
        assert response.status_code == expected and TOKEN not in response.text
        assert len(calls) == 1
        assert app.state.run_plan_store.list_recent() == []
        assert "Authorization" not in app.state.github_http_client.headers


@pytest.mark.parametrize(
    "changes",
    [
        {"github_token": "tiny"},
        {"github_token": "x" * 20 + "\r\n"},
        {"allow_private_source": False},
        {"allow_private_source": 1},
        {"allow_private_source": None},
        {TOKEN: "unexpected"},
    ],
)
def test_consent_and_validation_are_bounded_and_redacted(tmp_path, changes):
    app, calls, _ = app_for(tmp_path)
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/private-repositories/runs", json={**BODY, **changes}, auth=AUTH
        )
        assert response.status_code == 422 and not calls
        assert TOKEN not in response.text and "tiny" not in response.text


def test_private_plans_cannot_reach_public_checkout_or_durable_queue(tmp_path):
    app, calls, _ = app_for(tmp_path)
    with TestClient(app) as client:
        saved = client.post("/api/v1/private-repositories/runs", json=BODY, auth=AUTH).json()
        base = "/api/v1/runs/" + saved["run_id"]
        count = len(calls)
        for suffix in ("/preflight", "/executions", "/jobs"):
            response = client.post(base + suffix, auth=AUTH)
            assert response.status_code == 409 and "Private repository checkout" in response.text
        assert len(calls) == count
        assert not app.state.execution_service.tasks and not app.state.preflight_service.tasks
        store = app.state.run_plan_store
        with pytest.raises(ValueError, match="Private repository"):
            ExecutionJobStore(store).enqueue(store.get(UUID(saved["run_id"])))
        with store._connect() as db:
            assert db.execute("SELECT count(*) FROM worker_lease").fetchone()[0] == 0
            assert db.execute("SELECT count(*) FROM executions").fetchone()[0] == 0
            assert db.execute("SELECT count(*) FROM execution_jobs").fetchone()[0] == 0


def test_revoked_credentials_and_echoed_source_never_replace_saved_analysis(tmp_path):
    app, calls, state = app_for(tmp_path)
    with TestClient(app) as client:
        saved = client.post("/api/v1/private-repositories/runs", json=BODY, auth=AUTH).json()
        base = "/api/v1/runs/" + saved["run_id"]
        original = client.post(base + "/private-analysis", json=ACCESS, auth=AUTH)
        assert original.status_code == 201
        state["status"] = 401
        response = client.post(base + "/private-analysis", json=ACCESS, auth=AUTH)
        assert response.status_code == 404 and TOKEN not in response.text
        state["status"] = 200
        state["source_status"] = 404
        response = client.post(base + "/private-analysis", json=ACCESS, auth=AUTH)
        assert response.status_code == 404 and TOKEN not in response.text
        assert client.get(base + "/analysis", auth=AUTH).json() == original.json()
        state["source_status"] = 200
        state["source"] = CONTRACT + TOKEN
        response = client.post(base + "/private-analysis", json=ACCESS, auth=AUTH)
        assert response.status_code == 502 and TOKEN not in response.text
        assert client.get(base + "/analysis", auth=AUTH).json() == original.json()
        assert TOKEN.encode() not in dump_store(app.state.run_plan_store)


def test_private_entrypoint_rejects_public_metadata_and_anonymous_client_rejects_private(tmp_path):
    app, calls, state = app_for(tmp_path)
    state["private"] = False
    with TestClient(app) as client:
        assert (
            client.post("/api/v1/private-repositories/runs", json=BODY, auth=AUTH).status_code
            == 409
        )
    app2 = create_app(
        settings=Settings(
            run_access_token=AUTH[1], workspace_owner_id=owner_for(tmp_path / "other-workspace")
        ),
        github_transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json={
                    "id": 1,
                    "name": "vault",
                    "full_name": "example/vault",
                    "html_url": BODY["repository_url"],
                    "private": True,
                    "default_branch": "main",
                    "size": 1,
                },
            )
        ),
    )
    with TestClient(app2) as client:
        assert (
            client.post(
                "/api/v1/runs", json={"repository_url": BODY["repository_url"]}, auth=AUTH
            ).status_code
            == 404
        )
        assert (
            client.post(
                "/api/v1/repositories/inspect", json={"repository_url": BODY["repository_url"]}
            ).status_code
            == 404
        )
        assert not app2.state.run_plan_store.list_recent()


@pytest.mark.parametrize("suffix", ["private-preflight", "private-executions"])
def test_private_runtime_endpoints_authentication_consent_and_token_redaction(tmp_path, suffix):
    app, calls, _ = app_for(tmp_path)
    with TestClient(app) as client:
        saved = client.post("/api/v1/private-repositories/runs", json=BODY, auth=AUTH).json()
        path = "/api/v1/runs/" + saved["run_id"] + "/" + suffix
        before = len(calls)
        assert client.post(path, json=ACCESS).status_code == 401
        for payload in (
            {**ACCESS, "allow_private_source": False},
            {**ACCESS, TOKEN: TOKEN},
            {"github_token": TOKEN},
        ):
            response = client.post(path, json=payload, auth=AUTH)
            assert response.status_code == 422 and TOKEN not in response.text
        assert len(calls) == before
        response = client.post(path, json=ACCESS, auth=AUTH)
        assert response.status_code == 202 and TOKEN not in response.text
        assert response.headers["cache-control"] == "no-store"
        assert TOKEN.encode() not in dump_store(app.state.run_plan_store)


def test_checkout_token_cannot_be_forwarded_as_test_credentials(tmp_path):
    app, _, _ = app_for(tmp_path)
    with TestClient(app) as client:
        saved = client.post("/api/v1/private-repositories/runs", json=BODY, auth=AUTH).json()
        response = client.post(
            "/api/v1/runs/" + saved["run_id"] + "/private-executions",
            auth=AUTH,
            json={
                **ACCESS,
                "test_credentials": {"allow_test_credentials": True, "values": {"password": TOKEN}},
            },
        )
        assert response.status_code == 422 and TOKEN not in response.text


def test_private_dashboard_exposes_request_only_access_and_omits_queue_intake(tmp_path):
    app, _, _ = app_for(tmp_path)
    with TestClient(app) as client:
        saved = client.post("/api/v1/private-repositories/runs", json=BODY, auth=AUTH).json()
        page = client.get("/dashboard/runs/" + saved["run_id"], auth=AUTH)
        assert page.status_code == 200
        assert "data-private-run" in page.text
        assert "data-github-token" in page.text and "data-private-consent" in page.text
        assert 'type="password" autocomplete="off"' in page.text
        assert 'data-queue-action="enqueue"' not in page.text
        assert "data-analyze-source" in page.text and "data-browser-plan" in page.text
        assert TOKEN not in page.text
        for asset in ("workspace.js", "planning.js"):
            script = client.get("/api/v1/runs/" + asset, auth=AUTH)
            assert script.status_code == 200 and TOKEN not in script.text
            assert script.headers["cache-control"] == "no-store"
