"""Owned, explicitly consented failure rankings never become verified outcomes."""

from contextlib import asynccontextmanager
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from pg_fixtures import dump_store, trace_queries
from test_failure_explanations_api import RankingAgent
from test_tenant_execution_history import seed
from test_tenant_source_review import A, B
from test_tenant_source_review import personal as personal

from testatlas.api import tenant_failure_prioritization as api
from testatlas.domain.execution import StoredArtifact
from testatlas.domain.failure_explanation import FailureReport, FailureSelection, HypothesisRanking

KEY = "request-only-personal-ranking-key"


class ObservedAgent(RankingAgent):
    def __init__(self):
        self.calls = []

    async def run(self, *args, deps, **kwargs):
        assert KEY not in deps.model_dump_json()
        assert kwargs["usage_limits"].request_limit == 1
        self.calls.append(deps)
        return await super().run(*args, deps=deps, **kwargs)


def prepare(personal):
    client, root, own, foreign, calls, attempts = seed(personal, 1)
    attempt = attempts[0].model_copy(
        update={
            "status": "failed",
            "reason_code": "test_failed",
            "outcomes": tuple(
                o.model_copy(
                    update={
                        "status": "failed",
                        "actual_http_status": 500,
                        "error_code": "assertion_failed",
                    }
                )
                for o in attempts[0].outcomes
            ),
        }
    )
    own.save_execution(attempt)
    path = root + "/executions/" + str(attempt.attempt_id) + "/explanation"
    agent = ObservedAgent()
    client.app.state.failure_test_agent = agent
    report = client.get(path, headers=A).json()["report"]
    return client, path, own, foreign, calls, attempt, agent, report


def payload(report):
    return {
        "provider": "openai",
        "model": "user-selected-model",
        "api_key": KEY,
        "share_evidence_with_ai": True,
        "report_digest": report["digest"],
    }


def test_preview_is_read_only_and_rankings_are_owned_evidence_bound_and_key_free(
    personal, monkeypatch
):
    client, path, own, _, calls, attempt, agent, report = prepare(personal)
    raw = b'{"private_capture":"must-not-share-with-model"}'
    metadata = StoredArtifact(
        artifact_id="e" * 32,
        relative_path=attempt.outcomes[0].test_id + "/response.json",
        media_type="application/json",
        size_bytes=len(raw),
        sha256=sha256(raw).hexdigest(),
    )
    attempt = attempt.model_copy(update={"artifacts": (metadata,)})
    own.save_execution(attempt, ((metadata, raw),))
    report = client.get(path, headers=A).json()["report"]
    before, sources = dump_store(own), len(calls)
    preview = client.get(path + "/ai-context", headers=A)
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data["ai"] is None and data["report_digest"] == report["digest"]
    assert "UNTRUSTED OBSERVATION DATA" in data["context"]
    assert "must-not-share-with-model" not in data["context"]
    assert not agent.calls and dump_store(own) == before and len(calls) == sources
    statements = trace_queries(own, monkeypatch)
    assert api.saved_ranking(own, FailureReport.model_validate(report)) is None
    assert any("READ ONLY" in query for query in statements)
    result = client.post(path + "/ai", headers=A, json=payload(report))
    assert result.status_code == 201, result.text
    assert len(agent.calls) == 1 and result.json()["report_digest"] == report["digest"]
    assert client.get(path + "/ai-context", headers=A).json()["ai"] == result.json()
    assert own.get_execution(attempt.run_id, attempt.attempt_id) == attempt
    assert KEY.encode() not in dump_store(own) and KEY not in result.text
    assert len(calls) == sources
    client.app.state.tenant_plan_creation_enabled = False
    client.app.state.tenant_execution_enabled = False
    assert client.get(path + "/ai-context", headers=A).json()["ai"] == result.json()


@pytest.mark.parametrize(
    "changes,status",
    [
        ({"share_evidence_with_ai": False}, 422),
        ({"share_evidence_with_ai": 1}, 422),
        ({"share_evidence_with_ai": "true"}, 422),
        ({"provider": "unknown"}, 422),
        ({"provider": "anthropic", "api_format": "chat"}, 422),
        ({"report_digest": "0" * 64}, 409),
        ({"owner_id": str(uuid4())}, 422),
        ({"base_url": "https://not-registered.test"}, 422),
        ({"model": KEY}, 422),
        ({"api_key": "bad\n" + KEY}, 422),
    ],
)
def test_consent_revision_provider_and_private_input_guards_precede_model_calls(
    personal, changes, status
):
    client, path, own, _, _, _, agent, report = prepare(personal)
    before = dump_store(own)
    response = client.post(path + "/ai", headers=A, json={**payload(report), **changes})
    assert response.status_code == status and KEY not in response.text
    assert not agent.calls and dump_store(own) == before


@pytest.mark.parametrize(
    "headers,status",
    [
        (B, 404),
        ({}, 401),
        ({"authorization": "Basic eDp5"}, 401),
        ({"authorization": "Bearer wrong"}, 401),
    ],
)
def test_foreign_missing_and_unverified_identity_cannot_preview_or_rank(personal, headers, status):
    client, path, _, _, _, _, agent, report = prepare(personal)
    assert client.get(path + "/ai-context", headers=headers).status_code == status
    response = client.post(path + "/ai", headers=headers, json=payload(report))
    assert response.status_code == status and KEY not in response.text and not agent.calls
    missing = path.replace(report["attempt_id"], str(uuid4()))
    assert client.get(missing + "/ai-context", headers=A).status_code == 404
    assert (
        client.post(
            path + "/ai", headers={**A, "Origin": "https://foreign.test"}, json=payload(report)
        ).status_code
        == 403
    )


def test_no_failure_hypotheses_and_running_attempts_are_not_sent(personal):
    client, path, own, _, _, attempt, agent, report = prepare(personal)
    own.save_execution(attempt.model_copy(update={"status": "running"}))
    assert client.get(path + "/ai-context", headers=A).status_code == 409
    assert client.post(path + "/ai", headers=A, json=payload(report)).status_code == 409
    assert not agent.calls


@pytest.mark.parametrize("failure,status", [(RuntimeError(KEY), 502), (TimeoutError(KEY), 504)])
def test_provider_errors_do_not_disclose_keys_or_replace_saved_priorities(
    personal, failure, status
):
    client, path, own, _, _, _, _, report = prepare(personal)
    first = client.post(path + "/ai", headers=A, json=payload(report)).json()

    class Broken:
        async def run(self, *args, **kwargs):
            raise failure

    client.app.state.failure_test_agent = Broken()
    response = client.post(path + "/ai", headers=A, json=payload(report))
    assert response.status_code == status and KEY not in response.text
    assert client.get(path + "/ai-context", headers=A).json()["ai"] == first
    assert KEY.encode() not in dump_store(own)


def test_unknown_model_selected_ids_are_rejected_and_stale_results_cannot_save(personal):
    client, path, own, _, _, attempt, _, report = prepare(personal)

    class Invalid:
        async def run(self, *args, deps, **kwargs):
            fact = next(f for f in deps.facts if f.kind == "observation")
            return SimpleNamespace(
                output=FailureSelection(
                    rankings=(
                        HypothesisRanking(
                            test_id=fact.test_id,
                            hypothesis_ids=("invented_root_cause",),
                            evidence_ids=(fact.fact_id,),
                        ),
                    )
                )
            )

    client.app.state.failure_test_agent = Invalid()
    assert client.post(path + "/ai", headers=A, json=payload(report)).status_code == 502

    class Changing(RankingAgent):
        async def run(self, *args, deps, **kwargs):
            result = await super().run(*args, deps=deps, **kwargs)
            own.save_execution(attempt.model_copy(update={"reason_code": "changed"}))
            return result

    client.app.state.failure_test_agent = Changing()
    assert client.post(path + "/ai", headers=A, json=payload(report)).status_code == 409
    assert client.get(path + "/ai-context", headers=A).json()["ai"] is None


def test_stale_saved_ranking_is_ignored_and_privacy_limits_precede_provider(personal, monkeypatch):
    client, path, own, _, _, attempt, agent, report = prepare(personal)
    assert client.post(path + "/ai", headers=A, json=payload(report)).status_code == 201
    own.save_execution(attempt.model_copy(update={"reason_code": "changed"}))
    assert client.get(path + "/ai-context", headers=A).json()["ai"] is None

    def rejected(*args):
        raise ValueError(KEY)

    monkeypatch.setattr(api, "failure_context", rejected)
    updated = client.get(path, headers=A).json()["report"]
    before = len(agent.calls)
    assert client.get(path + "/ai-context", headers=A).status_code == 413
    response = client.post(path + "/ai", headers=A, json=payload(updated))
    assert response.status_code == 413 and KEY not in response.text and len(agent.calls) == before


def test_native_adapter_is_request_scoped_and_storage_errors_are_fixed(personal, monkeypatch):
    client, path, own, _, _, _, agent, report = prepare(personal)
    client.app.state.failure_test_agent = None

    @asynccontextmanager
    async def adapter(request, registry, *, agent_builder):
        assert request.api_key.get_secret_value() == KEY and callable(agent_builder)
        assert request.provider in registry
        yield agent

    monkeypatch.setattr(api, "source_agent_for", adapter)
    assert client.post(path + "/ai", headers=A, json=payload(report)).status_code == 201

    def fail(*args, **kwargs):
        raise psycopg.OperationalError(KEY)

    with monkeypatch.context() as patch:
        patch.setattr(api, "saved_ranking", fail)
        response = client.get(path + "/ai-context", headers=A)
        assert response.status_code == 503 and KEY not in response.text
    with monkeypatch.context() as patch:
        patch.setattr(type(own), "save_failure_ranking", fail)
        response = client.post(path + "/ai", headers=A, json=payload(report))
        assert response.status_code == 503 and KEY not in response.text


def test_corrupt_saved_ranking_identity_is_not_returned_as_personal_data(personal):
    client, path, own, _, _, attempt, _, report = prepare(personal)
    assert client.post(path + "/ai", headers=A, json=payload(report)).status_code == 201
    ranking = own.get_failure_ranking(attempt.run_id, attempt.attempt_id)
    corrupted = ranking.model_copy(update={"attempt_id": uuid4()})
    with own._connect() as db:
        db.execute(
            "UPDATE failure_rankings SET payload=%s WHERE attempt_id=%s",
            (corrupted.model_dump_json(), str(attempt.attempt_id)),
        )
    response = client.get(path + "/ai-context", headers=A)
    assert response.status_code == 409 and "ai" not in response.json() and KEY not in response.text
    assert client.get(path, headers=A).status_code == 200


def test_deadline_limits_pending_model_work_without_saving(personal):
    import asyncio

    client, path, _, _, _, _, _, report = prepare(personal)

    class Slow:
        async def run(self, *args, **kwargs):
            await asyncio.sleep(0.05)
            raise AssertionError("Deadline should cancel the model call")

    client.app.state.failure_test_agent = Slow()
    client.app.state.planning_total_timeout_seconds = 0.001
    response = client.post(path + "/ai", headers=A, json=payload(report))
    assert response.status_code == 504 and KEY not in response.text
    assert client.get(path + "/ai-context", headers=A).json()["ai"] is None


def test_passing_outcomes_have_no_model_prioritization_and_key_aliases_are_rejected(personal):
    client, path, own, _, _, attempt, agent, report = prepare(personal)
    alias = report["cases"][0]["hypotheses"][0]["hypothesis_id"]
    response = client.post(path + "/ai", headers=A, json={**payload(report), "api_key": alias})
    assert response.status_code == 422 and alias not in response.text and not agent.calls
    passed = attempt.model_copy(
        update={
            "status": "succeeded",
            "reason_code": None,
            "outcomes": tuple(
                o.model_copy(
                    update={
                        "status": "passed",
                        "actual_http_status": o.expected_http_status,
                        "error_code": None,
                    }
                )
                for o in attempt.outcomes
            ),
        }
    )
    own.save_execution(passed)
    current = client.get(path, headers=A).json()["report"]
    assert client.get(path + "/ai-context", headers=A).status_code == 409
    assert client.post(path + "/ai", headers=A, json=payload(current)).status_code == 409
    assert not agent.calls
