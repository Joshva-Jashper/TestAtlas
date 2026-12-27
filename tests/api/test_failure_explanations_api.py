from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pg_fixtures import dump_store, store_for
from test_runs import AUTH, BODY, handler, settings

from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
from testatlas.domain.execution import TestOutcome as Outcome
from testatlas.domain.failure_explanation import FailureSelection, HypothesisRanking
from testatlas.main import create_app

KEY = "request-only-prioritization-key"


class RankingAgent:
    async def run(self, *args, deps, **kwargs):
        case = next(case for case in deps.cases if case.hypotheses)
        observation = next(
            f.fact_id for f in deps.facts if f.test_id == case.test_id and f.kind == "observation"
        )
        return SimpleNamespace(
            output=FailureSelection(
                rankings=(
                    HypothesisRanking(
                        test_id=case.test_id,
                        hypothesis_ids=(case.hypotheses[0].hypothesis_id,),
                        evidence_ids=(observation,),
                    ),
                )
            )
        )


def app(tmp_path, agent=None):
    return create_app(
        settings=settings(tmp_path),
        github_transport=httpx.MockTransport(handler),
        failure_test_agent=agent,
    )


def prepare(client):
    plan = client.post("/api/v1/runs", json=BODY, auth=AUTH).json()
    run_id = plan["run_id"]
    attempt = ExecutionAttempt(
        attempt_id=uuid4(),
        run_id=run_id,
        commit_sha=plan["inventory"]["commit_sha"],
        status="failed",
        reason_code="tests_not_passed",
        cleanup_confirmed=True,
        events=(ExecutionEvent(phase="testing"),),
        outcomes=(
            Outcome(
                test_id=plan["tests"][0]["test_id"],
                status="failed",
                actual_http_status=500,
                error_code="assertion_failed",
                duration_ms=1,
            ),
        ),
    )
    client.app.state.run_plan_store.save_execution(attempt)
    root = f"/api/v1/runs/{run_id}/executions/{attempt.attempt_id}/explanation"
    return root, attempt


def payload(report):
    return {
        "provider": "openai",
        "model": "any-model-id",
        "api_key": KEY,
        "share_evidence_with_ai": True,
        "report_digest": report["digest"],
    }


def test_explanation_and_prioritization_persist_without_credentials(tmp_path):
    with TestClient(app(tmp_path, RankingAgent())) as client:
        root, attempt = prepare(client)
        response = client.get(root, auth=AUTH)
        assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
        report = response.json()["report"]
        assert report["cases"][0]["category"] == "unverified_expectation"
        assert all(h["certainty"] == "unconfirmed" for h in report["cases"][0]["hypotheses"])
        result = client.post(root + "/ai", auth=AUTH, json=payload(report))
        assert result.status_code == 201, result.text
        assert result.json()["report_digest"] == report["digest"] and KEY not in result.text
        assert client.get(root, auth=AUTH).json()["ai"] == result.json()
        page = client.get(f"/dashboard/runs/{attempt.run_id}", auth=AUTH)
        assert "Execution explanation" in page.text and "AI prioritization" in page.text
        assert "Confirm this assumption" in page.text and KEY not in page.text
    with TestClient(app(tmp_path)) as client:
        assert client.get(root, auth=AUTH).json()["ai"] == result.json()
    assert KEY.encode() not in dump_store(store_for(settings(tmp_path).workspace_owner_id))


@pytest.mark.parametrize(
    "changes,status",
    [
        ({"share_evidence_with_ai": False}, 422),
        ({"api_key": ""}, 422),
        ({"provider": "unknown"}, 422),
        ({"provider": "anthropic", "api_format": "chat"}, 422),
        ({"report_digest": "0" * 64}, 409),
        ({"base_url": "https://external.test"}, 422),
    ],
)
def test_consent_provider_and_revision_checks_preserve_private_inputs(tmp_path, changes, status):
    with TestClient(app(tmp_path, RankingAgent())) as client:
        root, _ = prepare(client)
        report = client.get(root, auth=AUTH).json()["report"]
        assert client.get(root).status_code == 401
        response = client.post(root + "/ai", auth=AUTH, json={**payload(report), **changes})
        assert response.status_code == status and KEY not in response.text
        assert client.post(root + "/ai", json=payload(report)).status_code == 401
        assert (
            client.post(
                root + "/ai",
                auth=AUTH,
                json=payload(report),
                headers={"Origin": "https://external.test"},
            ).status_code
            == 403
        )
        assert client.get(root, auth=AUTH).json()["ai"] is None


@pytest.mark.parametrize("failure,status", [(RuntimeError(KEY), 502), (TimeoutError(KEY), 504)])
def test_provider_errors_do_not_echo_keys_or_persist_output(tmp_path, failure, status):
    class Broken:
        async def run(self, *args, **kwargs):
            raise failure

    with TestClient(app(tmp_path, Broken())) as client:
        root, _ = prepare(client)
        report = client.get(root, auth=AUTH).json()["report"]
        response = client.post(root + "/ai", auth=AUTH, json=payload(report))
        assert response.status_code == status and KEY not in response.text
        assert client.get(root, auth=AUTH).json()["ai"] is None


def test_stale_ranking_is_rejected_atomically_and_not_rendered(tmp_path):
    application = app(tmp_path)

    class ChangingAgent(RankingAgent):
        async def run(self, *args, deps, **kwargs):
            result = await super().run(*args, deps=deps, **kwargs)
            store = application.state.run_plan_store
            attempt = store.get_execution(deps.run_id, deps.attempt_id)
            store.save_execution(attempt.model_copy(update={"reason_code": "changed"}))
            return result

    application.state.failure_test_agent = ChangingAgent()
    with TestClient(application) as client:
        root, attempt = prepare(client)
        report = client.get(root, auth=AUTH).json()["report"]
        assert client.post(root + "/ai", auth=AUTH, json=payload(report)).status_code == 409
        application.state.failure_test_agent = RankingAgent()
        report = client.get(root, auth=AUTH).json()["report"]
        assert client.post(root + "/ai", auth=AUTH, json=payload(report)).status_code == 201
        store = application.state.run_plan_store
        current = store.get_execution(attempt.run_id, attempt.attempt_id)
        store.save_execution(current.model_copy(update={"reason_code": "changed_again"}))
        assert client.get(root, auth=AUTH).json()["ai"] is None


def test_missing_execution_running_state_and_default_provider_context(tmp_path, monkeypatch):
    from contextlib import asynccontextmanager

    from testatlas.api import failure_explanations

    @asynccontextmanager
    async def fake_context(request, registry, *, agent_builder):
        assert request.api_key.get_secret_value() == KEY
        assert callable(agent_builder) and "openai" in registry
        yield RankingAgent()

    monkeypatch.setattr(failure_explanations, "source_agent_for", fake_context)
    with TestClient(app(tmp_path)) as client:
        root, attempt = prepare(client)
        report = client.get(root, auth=AUTH).json()["report"]
        assert client.post(root + "/ai", auth=AUTH, json=payload(report)).status_code == 201
        store = client.app.state.run_plan_store
        store.save_execution(attempt.model_copy(update={"status": "running"}))
        running = client.get(root, auth=AUTH).json()["report"]
        assert client.post(root + "/ai", auth=AUTH, json=payload(running)).status_code == 409
        missing = f"/api/v1/runs/{attempt.run_id}/executions/{uuid4()}/explanation"
        assert client.get(missing, auth=AUTH).status_code == 404


def test_context_privacy_and_size_rejection_precedes_any_model_request(tmp_path, monkeypatch):
    from testatlas.api import failure_explanations

    with TestClient(app(tmp_path, RankingAgent())) as client:
        root, _ = prepare(client)
        report = client.get(root, auth=AUTH).json()["report"]

        def oversized(*args):
            raise ValueError("private evidence")

        monkeypatch.setattr(failure_explanations, "failure_context", oversized)
        response = client.post(root + "/ai", auth=AUTH, json=payload(report))
        assert response.status_code == 413 and "private evidence" not in response.text
        assert client.get(root, auth=AUTH).json()["ai"] is None


def test_even_valid_ranking_cannot_persist_a_value_equal_to_request_credential(tmp_path):
    with TestClient(app(tmp_path, RankingAgent())) as client:
        root, _ = prepare(client)
        report = client.get(root, auth=AUTH).json()["report"]
        request = payload(report)
        request["api_key"] = report["cases"][0]["hypotheses"][0]["hypothesis_id"]
        assert client.post(root + "/ai", auth=AUTH, json=request).status_code == 502
        assert client.get(root, auth=AUTH).json()["ai"] is None
