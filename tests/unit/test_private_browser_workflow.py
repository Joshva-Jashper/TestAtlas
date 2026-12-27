import asyncio
import json
import threading
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pg_fixtures import dump_store, owner_for
from test_browser_discovery import dom_artifacts
from test_execution import evidence_tar, pack
from test_preflight_backend import request_for
from test_private_source import TOKEN, git_fixture, private_plan

from testatlas.config import Settings
from testatlas.main import create_app
from testatlas.sandbox.evidence import validate_evidence
from testatlas.services.preflight import WorkerPolicy
from testatlas.services.test_compilation import proposal_digest

AUTH = ("testatlas", "x" * 32)
PAYLOAD = {
    "github_token": TOKEN,
    "allow_private_source": True,
    "selection": {"paths": ["/profile"]},
}


class BrowserBackend:
    calls = 0

    async def execute(self, request, source, plan, phase):
        self.calls += 1
        assert TOKEN.encode() not in source.tar_bytes
        assert request.security.checkout_credentials_available is False
        if plan.suite_kind == "discovery":
            return validate_evidence(
                pack(dom_artifacts(plan, request.run_id)),
                plan,
                0,
                request.limits.total_artifact_bytes,
                request.run_id,
            )
        entries = {}
        for case in plan.tests:
            entries[f"{case.test_id}/observation.json"] = json.dumps(
                {
                    "actual_http_status": 200,
                    "body_visible": True,
                    "duration_ms": 1,
                    "ui_actions_completed": case.ui_flow.action_count,
                    "ui_assertions_passed": case.ui_flow.assertion_count,
                }
            ).encode()
            entries[f"{case.test_id}/page.png"] = b"\x89PNG\r\n\x1a\nfixture"
            entries[f"{case.test_id}/trace.zip"] = b"PK\x03\x04fixture"
        return validate_evidence(
            evidence_tar(plan, attempt_id=request.run_id, extra=entries),
            plan,
            0,
            request.limits.total_artifact_bytes,
            request.run_id,
        )


def configured_app(tmp_path):
    parent = private_plan()
    data, calls, transport = git_fixture(parent)
    app = create_app(
        settings=Settings(
            run_access_token=AUTH[1], workspace_owner_id=owner_for(tmp_path / "runs.db")
        ),
        github_transport=transport,
    )
    return app, parent, data, calls


def configure(client, parent):
    request = request_for()
    service = client.app.state.execution_service
    service.backend = BrowserBackend()
    service.policy = WorkerPolicy(request.security, request.limits)
    client.app.state.run_plan_store.save(parent)
    return service


def finish(client, service):
    client.portal.call(lambda: asyncio.gather(*service.tasks.values()))


def test_private_browser_inspection_to_reviewed_tests_keeps_credentials_ephemeral(tmp_path):
    app, parent, _, calls = configured_app(tmp_path)
    with TestClient(app) as client:
        service = configure(client, parent)
        path = f"/api/v1/runs/{parent.run_id}/private-browser-discovery"
        assert client.post(path, json=PAYLOAD).status_code == 401
        response = client.post(path, json=PAYLOAD, auth=AUTH)
        assert response.status_code == 202, response.text
        assert response.headers["cache-control"] == "no-store"
        body = response.json()
        plan, accepted = body["plan"], body["attempt"]
        assert plan["repository_access"] == "private" and plan["suite_kind"] == "discovery"
        assert plan["discovery_origin"] == str(parent.run_id)
        assert accepted["run_id"] == plan["run_id"] and plan["tests"][0]["path"] == "/profile"
        root = "/api/v1/runs/" + plan["run_id"]
        finish(client, service)
        result = client.get(root + "/executions/latest", auth=AUTH).json()
        assert result["status"] == "succeeded" and result["cleanup_confirmed"]
        imported = client.post(
            root + "/browser-candidates", auth=AUTH, json={"attempt_id": accepted["attempt_id"]}
        )
        assert imported.status_code == 201, imported.text
        batch = app.state.run_plan_store.get_source_proposals(UUID(plan["run_id"]))
        compiled = client.post(
            root + "/compile",
            auth=AUTH,
            json={
                "analysis_id": imported.json()["analysis_id"],
                "proposal_digest": proposal_digest(batch),
                "case_ids": [p.case_id for p in batch.proposals],
                "reviewed": True,
            },
        )
        assert compiled.status_code == 201, compiled.text
        executable = compiled.json()
        assert executable["repository_access"] == "private"
        assert executable["suite_kind"] == "interaction"
        root = "/api/v1/runs/" + executable["run_id"]
        assert client.post(root + "/executions", auth=AUTH).status_code == 409
        credentials = {k: v for k, v in PAYLOAD.items() if k != "selection"}
        assert (
            client.post(root + "/private-executions", auth=AUTH, json=credentials).status_code
            == 202
        )
        finish(client, service)
        assert client.get(root + "/executions/latest", auth=AUTH).json()["status"] == "succeeded"
        assert len(calls) == 8  # two distinct authenticated, complete checkouts
        assert TOKEN not in response.text + imported.text + compiled.text
        assert TOKEN.encode() not in dump_store(app.state.run_plan_store)


@pytest.mark.parametrize(
    "bad",
    [
        {"selection": {"paths": ["https://outside.example"]}},
        {"selection": {"paths": ["/", "/", "/profile"]}},
        {"selection": {"paths": ["/a", "/b", "/c", "/d"]}},
        {"selection": {"paths": ["/" + TOKEN], TOKEN: TOKEN}},
        {"selection": {"paths": ["/" + TOKEN]}},
        {"allow_private_source": False},
        {TOKEN: TOKEN},
    ],
)
def test_private_discovery_validation_never_echoes_credentials_or_creates_drafts(tmp_path, bad):
    app, parent, _, calls = configured_app(tmp_path)
    with TestClient(app) as client:
        configure(client, parent)
        response = client.post(
            f"/api/v1/runs/{parent.run_id}/private-browser-discovery",
            auth=AUTH,
            json={**PAYLOAD, **bad},
        )
        assert response.status_code == 422 and TOKEN not in response.text
        assert len(app.state.run_plan_store.list_recent()) == 1 and not calls


def test_private_discovery_busy_response_returns_credential_free_retryable_draft(tmp_path):
    app, parent, _, calls = configured_app(tmp_path)
    with TestClient(app) as client:
        service = configure(client, parent)
        owner = uuid4()
        app.state.run_plan_store.claim_worker(owner)
        path = f"/api/v1/runs/{parent.run_id}/private-browser-discovery"
        response = client.post(path, auth=AUTH, json=PAYLOAD)
        assert response.status_code == 409 and not calls
        saved = app.state.run_plan_store.get(UUID(response.json()["detail"]["run_id"]))
        assert saved.repository_access == "private" and saved.discovery_origin == parent.run_id
        assert app.state.run_plan_store.latest_execution(saved.run_id) is None
        app.state.run_plan_store.release_worker(owner)
        response = client.post(
            f"/api/v1/runs/{saved.run_id}/private-executions",
            auth=AUTH,
            json={k: v for k, v in PAYLOAD.items() if k != "selection"},
        )
        assert response.status_code == 202
        finish(client, service)
        assert app.state.run_plan_store.latest_execution(saved.run_id).status == "succeeded"


@pytest.mark.parametrize("block", ["public", "setup", "worker", "inspection"])
def test_private_discovery_checks_prerequisites_before_saving_a_child(tmp_path, block):
    app, parent, _, calls = configured_app(tmp_path)
    with TestClient(app) as client:
        service = configure(client, parent)
        if block == "public":
            parent = parent.model_copy(update={"run_id": uuid4(), "repository_access": "public"})
        elif block == "setup":
            parent = parent.model_copy(
                update={
                    "run_id": uuid4(),
                    "setup": parent.setup.model_copy(update={"status": "unsupported"}),
                }
            )
        elif block == "worker":
            service.backend = None
        else:
            from testatlas.domain.dom_discovery import BrowserDiscoveryRequest
            from testatlas.services.browser_discovery import discovery_plan

            parent = discovery_plan(parent, BrowserDiscoveryRequest())
        if block != "worker":
            app.state.run_plan_store.save(parent)
        count = len(app.state.run_plan_store.list_recent())
        response = client.post(
            f"/api/v1/runs/{parent.run_id}/private-browser-discovery", auth=AUTH, json=PAYLOAD
        )
        assert response.status_code == (503 if block == "worker" else 409)
        assert len(app.state.run_plan_store.list_recent()) == count and not calls


@pytest.mark.parametrize(
    "http_status, reason, hypothesis",
    [
        (401, "private_source_unauthorized", "private_source_access"),
        (404, "private_source_unauthorized", "private_source_access"),
        (429, "private_source_rate_limited", "private_source_rate_limit"),
        (302, "private_source_unavailable", "source_checkout"),
    ],
)
def test_private_discovery_failed_checkout_cannot_be_imported(
    tmp_path, http_status, reason, hypothesis
):
    app, parent, data, _ = configured_app(tmp_path)
    data["status"] = http_status
    with TestClient(app) as client:
        service = configure(client, parent)
        response = client.post(
            f"/api/v1/runs/{parent.run_id}/private-browser-discovery", auth=AUTH, json=PAYLOAD
        )
        assert response.status_code == 202
        accepted = response.json()
        root = "/api/v1/runs/" + accepted["plan"]["run_id"]
        finish(client, service)
        result = client.get(root + "/executions/latest", auth=AUTH).json()
        assert result["status"] == "blocked" and result["reason_code"] == reason
        assert (
            result["cleanup_confirmed"] and not result["artifacts"] and service.backend.calls == 0
        )
        assert (
            client.post(
                root + "/browser-candidates", auth=AUTH, json={"attempt_id": result["attempt_id"]}
            ).status_code
            == 409
        )
        report = client.get(
            root + "/executions/" + result["attempt_id"] + "/explanation", auth=AUTH
        )
        assert report.status_code == 200
        assert report.json()["report"]["run_hypotheses"][0]["hypothesis_id"] == hypothesis
        assert TOKEN not in report.text and TOKEN.encode() not in dump_store(
            app.state.run_plan_store
        )


def test_save_failure_discards_checkout_access_before_any_request(tmp_path, monkeypatch):
    from testatlas.api import private_repositories

    app, parent, _, calls = configured_app(tmp_path)
    owned = []
    original = private_repositories.checkout_source

    def capture(*args):
        source = original(*args)
        owned.append(source)
        return source

    monkeypatch.setattr(private_repositories, "checkout_source", capture)
    with TestClient(app) as client:
        configure(client, parent)

        def fail_save(plan):
            raise RuntimeError("storage unavailable")

        monkeypatch.setattr(app.state.run_plan_store, "save", fail_save)
        with pytest.raises(RuntimeError, match="storage unavailable"):
            client.post(
                f"/api/v1/runs/{parent.run_id}/private-browser-discovery", auth=AUTH, json=PAYLOAD
            )
        assert len(owned) == 1 and owned[0]._access is None and not calls


def test_private_inspection_cancelled_during_checkout_cannot_import_evidence(tmp_path):
    import httpx

    app, parent, _, _ = configured_app(tmp_path)
    cancelled = []
    checkout_started = threading.Event()

    async def waiting(request):
        checkout_started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.append(True)

    app.state.github_transport = httpx.MockTransport(waiting)
    with TestClient(app) as client:
        service = configure(client, parent)
        response = client.post(
            f"/api/v1/runs/{parent.run_id}/private-browser-discovery", auth=AUTH, json=PAYLOAD
        )
        assert response.status_code == 202
        assert checkout_started.wait(10), "Checkout did not start before cancellation"
        root = "/api/v1/runs/" + response.json()["plan"]["run_id"]
        assert client.post(root + "/executions/cancel", auth=AUTH).status_code == 200
        result = client.get(root + "/executions/latest", auth=AUTH).json()
        assert result["status"] == "cancelled" and result["cleanup_confirmed"]
        assert cancelled and not service.backend.calls
        assert (
            client.post(
                root + "/browser-candidates", auth=AUTH, json={"attempt_id": result["attempt_id"]}
            ).status_code
            == 409
        )
