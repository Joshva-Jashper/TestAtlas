import asyncio
import json
from uuid import UUID

from fastapi.testclient import TestClient
from pg_fixtures import dump_store
from test_runs import AUTH, BODY, make_app

from testatlas.services.source_analysis import analyze_sources, contract_proposals
from testatlas.services.test_compilation import CompilationRequest, compile_plan, proposal_digest

PASSWORD = "request-only-test-password-88513"


def prepare(client):
    run_id = client.post("/api/v1/runs", json=BODY, auth=AUTH).json()["run_id"]
    store = client.app.state.run_plan_store
    original = store.get(UUID(run_id))
    document = {
        "version": 1,
        "flows": [
            {
                "id": "login",
                "title": "Login",
                "path": "/login",
                "actions": [
                    {
                        "action": "fill",
                        "locator": {"by": "label", "name": "Password"},
                        "secret_ref": "login_password",
                    }
                ],
                "assertions": [
                    {
                        "assertion": "visible",
                        "locator": {"by": "role", "role": "button", "name": "Sign in"},
                    }
                ],
            }
        ],
    }
    analysis = analyze_sources(
        original, ("testatlas.ui.json",), 0, {"testatlas.ui.json": json.dumps(document)}
    )
    batch = contract_proposals(analysis)
    plan = compile_plan(
        original,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=(batch.proposals[0].case_id,),
            reviewed=True,
        ),
    )
    store.save(plan)
    return plan, f"/api/v1/runs/{plan.run_id}/executions"


def test_credentials_require_access_consent_exact_refs_and_never_persist(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        plan, root = prepare(client)
        body = {"allow_test_credentials": True, "values": {"login_password": PASSWORD}}
        assert client.post(root, json=body).status_code == 401
        assert (
            client.post(
                root, json=body, auth=AUTH, headers={"Origin": "https://outside.test"}
            ).status_code
            == 403
        )
        assert client.post(root, auth=AUTH).status_code == 422
        for invalid in (
            {**body, PASSWORD: "unknown field"},
            {**body, "values": {PASSWORD: "wrong map key"}},
            {**body, "api_bearer": {PASSWORD: "wrong map key"}},
            {"values": body["values"]},
            {**body, "allow_test_credentials": False},
            {**body, "values": {"wrong_name": PASSWORD}},
            {**body, "values": {"login_password": PASSWORD + "\n"}},
        ):
            response = client.post(root, json=invalid, auth=AUTH)
            assert response.status_code == 422 and PASSWORD not in response.text
        page = client.get(f"/dashboard/runs/{plan.run_id}", auth=AUTH).text
        assert 'data-secret-ref="login_password"' in page
        assert 'type="password"' in page and PASSWORD not in page
        assert client.get(root + "/latest", auth=AUTH).status_code == 404
        response = client.post(root, json=body, auth=AUTH)
        assert response.status_code == 202 and PASSWORD not in response.text
        client.portal.call(
            lambda: asyncio.gather(*client.app.state.execution_service.tasks.values())
        )
        latest = client.get(root + "/latest", auth=AUTH).json()
        assert latest["restricted_evidence"] is True and latest["status"] == "blocked"
        explanation = client.get(root + f"/{latest['attempt_id']}/explanation", auth=AUTH)
        assert PASSWORD not in explanation.text
        assert "raw captures are omitted" in explanation.json()["report"]["summary"]
        assert (
            PASSWORD.encode()
            not in client.get(f"/api/v1/runs/{plan.run_id}/bundle", auth=AUTH).content
        )
    assert PASSWORD.encode() not in dump_store(client.app.state.run_plan_store)


def test_unsupported_worker_does_not_take_credentials_or_claim_lease(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        _, root = prepare(client)
        client.app.state.execution_service.backend = object()
        response = client.post(
            root,
            auth=AUTH,
            json={"allow_test_credentials": True, "values": {"login_password": PASSWORD}},
        )
        assert response.status_code == 422 and PASSWORD not in response.text
        assert client.get(root + "/latest", auth=AUTH).status_code == 404
