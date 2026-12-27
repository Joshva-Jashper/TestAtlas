import base64
import hashlib
import json
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pg_fixtures import dump_store, store_for
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.models.test import TestModel
from test_runs import AUTH, BODY, SHA, handler, settings

from testatlas.ai.source_planning import build_source_test_agent
from testatlas.domain.source_analysis import SourceAnalysis
from testatlas.main import create_app
from testatlas.services.source_analysis import contract_proposals

CONTRACT = json.dumps(
    {
        "openapi": "3.1.0",
        "paths": {"/users": {"get": {"responses": {"200": {"description": "OK"}}}}},
    }
)
KEY = "request-only-do-not-save-this-key"
PAYLOAD = {
    "provider": "openai",
    "model": "custom-model-id",
    "api_key": KEY,
    "share_source_with_ai": True,
}


def source_handler(request):
    if "/git/trees/" in request.url.path:
        response = handler(request)
        data = response.json()
        data["tree"].append({"path": "openapi.json", "mode": "100644", "type": "blob"})
        return httpx.Response(200, json=data)
    if "/contents/" in request.url.path:
        assert request.url.params["ref"] == SHA
        path = request.url.path.split("/contents/", 1)[1]
        content = (CONTRACT if path == "openapi.json" else "// <script>alert(1)</script>").encode()
        return httpx.Response(
            200,
            json={
                "type": "file",
                "path": path,
                "encoding": "base64",
                "content": base64.b64encode(content).decode(),
                "sha": hashlib.sha1(
                    b"blob " + str(len(content)).encode() + b"\0" + content, usedforsecurity=False
                ).hexdigest(),
            },
        )
    return handler(request)


def app(tmp_path, **kwargs):
    return create_app(
        settings=settings(tmp_path), github_transport=httpx.MockTransport(source_handler), **kwargs
    )


def prepare(client):
    run = client.post("/api/v1/runs", json=BODY, auth=AUTH).json()
    root = f"/api/v1/runs/{run['run_id']}"
    response = client.post(root + "/analysis", auth=AUTH)
    assert response.status_code == 201, response.text
    return root, SourceAnalysis.model_validate(response.json())


def test_source_analysis_proposals_and_dashboard_persist_without_model_key(tmp_path):
    with TestClient(app(tmp_path)) as client:
        root, value = prepare(client)
        batch = client.get(root + "/candidates", auth=AUTH).json()
        assert batch["provider"] == "deterministic" and len(batch["proposals"]) == 1
        assert batch["commit_sha"] == SHA
        page = client.get(root.replace("/api/v1", "/dashboard"), auth=AUTH)
        assert page.status_code == 200
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page.text
        assert "<script>alert(1)</script>" not in page.text
        assert 'type="password"' in page.text and 'name="share_source_with_ai"' in page.text
        assert "not included in executed-test counts" in page.text
        assert "script-src 'self'" in page.headers["Content-Security-Policy"]
        script = client.get("/api/v1/runs/planning.js", auth=AUTH)
        assert script.status_code == 200 and "localStorage" not in script.text
        assert 'input.value = ""' in script.text
        assert script.headers["Cache-Control"] == "no-store"
        assert client.get("/api/v1/runs/planning.js").status_code == 401
        providers = client.get("/api/v1/runs/providers", auth=AUTH).json()
        assert providers["key_storage"] == "request_only"
        assert {p["id"] for p in providers["providers"]} >= {
            "openai",
            "anthropic",
            "google",
            "groq",
        }
    with TestClient(app(tmp_path)) as client:
        assert client.get(root + "/analysis", auth=AUTH).json() == value.model_dump(mode="json")
        assert client.get(root + "/candidates", auth=AUTH).json() == batch


def test_byok_agent_proposals_omit_key_and_refresh_invalidates_old_batch(tmp_path):
    agent = build_source_test_agent(TestModel())
    with TestClient(app(tmp_path, source_test_agent=agent)) as client:
        root, value = prepare(client)
        output = {
            "proposals": [p.model_dump(mode="json") for p in contract_proposals(value).proposals]
        }
        with agent.override(model=TestModel(custom_output_args=output)):
            response = client.post(root + "/candidates", json=PAYLOAD, auth=AUTH)
        assert response.status_code == 201, response.text
        assert response.json()["model"] == PAYLOAD["model"]
        assert KEY not in response.text
        assert KEY not in client.get(root.replace("/api/v1", "/dashboard"), auth=AUTH).text
        old = client.app.state.run_plan_store.get_source_proposals(value.run_id)
        new = client.post(root + "/analysis", auth=AUTH)
        assert new.json()["analysis_id"] != str(old.analysis_id)
        with pytest.raises(ValueError, match="changed"):
            client.app.state.run_plan_store.save_source_proposals(old)
        assert client.get(root + "/candidates", auth=AUTH).json()["provider"] == "deterministic"
    assert KEY.encode() not in dump_store(store_for(settings(tmp_path).workspace_owner_id))


@pytest.mark.parametrize(
    "changes",
    [
        {"share_source_with_ai": False},
        {"api_key": ""},
        {"model": "bad model"},
        {"base_url": "https://attacker.test"},
        {"provider": "unregistered"},
        {"provider": "anthropic", "api_format": "chat"},
    ],
)
def test_invalid_requests_are_private_and_do_not_replace_saved_proposals(tmp_path, changes):
    with TestClient(app(tmp_path)) as client:
        root, _ = prepare(client)
        response = client.post(root + "/candidates", json={**PAYLOAD, **changes}, auth=AUTH)
        assert response.status_code == 422
        assert KEY not in response.text and '"input"' not in response.text
        assert client.get(root + "/candidates", auth=AUTH).json()["provider"] == "deterministic"


@pytest.mark.parametrize(
    "failure,status",
    [
        (RuntimeError(KEY), 502),
        (TimeoutError(KEY), 504),
        (UsageLimitExceeded(KEY), 502),
    ],
)
def test_provider_errors_never_echo_keys_or_save_failed_proposals(tmp_path, failure, status):
    class FailingAgent:
        async def run(self, *args, **kwargs):
            raise failure

    with TestClient(app(tmp_path, source_test_agent=FailingAgent())) as client:
        root, _ = prepare(client)
        response = client.post(root + "/candidates", json=PAYLOAD, auth=AUTH)
        assert response.status_code == status and KEY not in response.text
        assert client.get(root + "/candidates", auth=AUTH).json()["provider"] == "deterministic"


def test_source_endpoints_require_auth_existing_run_and_analysis(tmp_path):
    with TestClient(app(tmp_path)) as client:
        root = f"/api/v1/runs/{uuid4()}"
        assert client.post(root + "/analysis").status_code == 401
        assert client.get(root + "/analysis", auth=AUTH).status_code == 404
        root = "/api/v1/runs/" + client.post("/api/v1/runs", json=BODY, auth=AUTH).json()["run_id"]
        assert client.get(root + "/analysis", auth=AUTH).status_code == 404
        assert client.get(root + "/candidates", auth=AUTH).status_code == 404
        assert client.post(root + "/candidates", json=PAYLOAD, auth=AUTH).status_code == 404
        assert (
            client.post(
                root + "/analysis", auth=AUTH, headers={"Origin": "https://attacker.test"}
            ).status_code
            == 403
        )
    store = store_for(settings(tmp_path).workspace_owner_id)
    store.initialize_analysis()
    assert store.get_source_proposals(uuid4()) is None


def test_bounded_analysis_and_provider_failure_paths(tmp_path, monkeypatch):
    from testatlas.services.github_metadata import (
        GitHubRateLimited,
        GitHubUpstreamUnavailable,
        RepositoryUnavailable,
    )
    from testatlas.services.source_analysis import AnalysisLimit

    with TestClient(app(tmp_path)) as client:
        root, value = prepare(client)
        metadata = client.app.state.github_metadata_client
        for error, status in [
            (TimeoutError(), 504),
            (GitHubRateLimited("rate"), 503),
            (RepositoryUnavailable("missing"), 404),
            (GitHubUpstreamUnavailable("bad"), 502),
            (AnalysisLimit("large"), 413),
            (ValueError("changed"), 409),
        ]:

            async def fail(*args, error=error):
                raise error

            monkeypatch.setattr(metadata, "list_commit_files", fail)
            assert client.post(root + "/analysis", auth=AUTH).status_code == status
            assert client.get(root + "/analysis", auth=AUTH).json()["analysis_id"] == str(
                value.analysis_id
            )
        oversized = value.model_copy(
            update={
                "evidence": tuple(
                    value.evidence[0].model_copy(
                        update={"evidence_id": f"{i:024x}", "excerpt": "x" * 4000}
                    )
                    for i in range(14)
                ),
                "facts": (),
            }
        )
        client.app.state.run_plan_store.save_analysis(oversized)
        assert client.post(root + "/candidates", auth=AUTH, json=PAYLOAD).status_code == 413


def test_request_scoped_provider_context_used_when_no_agent_injected(tmp_path, monkeypatch):
    from contextlib import asynccontextmanager

    from testatlas.api import source_plans

    @asynccontextmanager
    async def fake_provider(payload, registry):
        assert payload.api_key.get_secret_value() == KEY
        assert "openai" in registry
        yield build_source_test_agent(TestModel(custom_output_args={"proposals": []}))

    monkeypatch.setattr(source_plans, "source_agent_for", fake_provider)
    with TestClient(app(tmp_path)) as client:
        root, _ = prepare(client)
        assert client.post(root + "/candidates", auth=AUTH, json=PAYLOAD).status_code == 201


def test_analysis_refresh_while_ai_is_running_rejects_stale_save(tmp_path):
    application = app(tmp_path)

    class RefreshingAgent:
        async def run(self, *args, **kwargs):
            from types import SimpleNamespace

            current = kwargs["deps"]
            refreshed = current.model_copy(update={"analysis_id": uuid4()})
            application.state.run_plan_store.save_analysis(refreshed, contract_proposals(refreshed))
            return SimpleNamespace(output=SimpleNamespace(proposals=()))

    application.state.source_test_agent = RefreshingAgent()
    with TestClient(application) as client:
        root, value = prepare(client)
        response = client.post(root + "/candidates", auth=AUTH, json=PAYLOAD)
        assert response.status_code == 409
        assert client.get(root + "/candidates", auth=AUTH).json()["analysis_id"] != str(
            value.analysis_id
        )
        store = client.app.state.run_plan_store
        with pytest.raises(ValueError, match="must match"):
            store.save_analysis(value, store.get_source_proposals(value.run_id))
