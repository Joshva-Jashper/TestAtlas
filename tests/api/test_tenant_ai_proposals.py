"""Owner isolation, explicit AI sharing, request-only keys and atomic revision changes."""

import asyncio
import io
import zipfile
from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import UUID, uuid4

import psycopg
import pytest
from pg_fixtures import dump_store
from pydantic_ai.exceptions import UsageLimitExceeded
from test_tenant_private_repositories import personal_private as personal_private
from test_tenant_source_review import A, B, analyze
from test_tenant_source_review import personal as personal

from testatlas.ai.source_planning import SourceProposalSet
from testatlas.domain.source_analysis import SourceAnalysis
from testatlas.services.run_store import RunPlanStore
from testatlas.services.source_analysis import contract_proposals

KEY = 'request-only-ai-key-"private\\value'


class DraftAgent:
    def __init__(self, action=None):
        self.calls = []
        self.action = action

    async def run(self, *args, **kwargs):
        analysis = kwargs["deps"]
        self.calls.append(analysis)
        if self.action:
            await self.action(analysis)
        proposals = tuple(
            p.model_copy(update={"goal": "AI draft: " + p.goal})
            for p in contract_proposals(analysis).proposals
        )
        return SimpleNamespace(output=SourceProposalSet(proposals=proposals))


def prepare(personal):
    client, root, own, foreign, calls = personal
    data, selection = analyze(client, root)
    agent = DraftAgent()
    client.app.state.source_test_agent = agent
    payload = {
        "provider": "openai",
        "model": "exact-model-id",
        "api_key": KEY,
        "share_source_with_ai": True,
        "analysis_id": selection["analysis_id"],
        "proposal_digest": selection["proposal_digest"],
    }
    return client, root, own, foreign, calls, data, payload, agent


def test_personal_ai_drafts_compile_and_export_without_credentials(personal):
    client, root, own, foreign, calls, previous, payload, agent = prepare(personal)
    before = len(calls)
    response = client.post(root + "/source-proposals", json=payload, headers=A)
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["analysis"] == previous["analysis"]
    assert data["proposals"]["provider"] == "openai"
    assert data["proposals"]["model"] == payload["model"]
    assert data["preview"]["proposal_digest"] != payload["proposal_digest"]
    assert len(agent.calls) == 1 and len(calls) == before
    selection = {
        "analysis_id": payload["analysis_id"],
        "proposal_digest": data["preview"]["proposal_digest"],
        "case_ids": [next(c["case_id"] for c in data["preview"]["cases"] if c["supported"])],
        "reviewed": True,
    }
    child = client.post(root + "/compile", json=selection, headers=A)
    assert child.status_code == 201, child.text
    bundle = client.get("/api/v2/runs/" + child.json()["run_id"] + "/bundle", headers=A)
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        assert KEY.encode() not in b"".join(archive.read(n) for n in archive.namelist())
    assert KEY.encode() not in dump_store(own)
    assert "request-only-ai-key" not in response.text
    assert len(own.list_recent()) == 2 and not foreign.list_recent()
    assert client.post(root + "/source-proposals", json=payload, headers=A).status_code == 409
    assert len(agent.calls) == 1


def test_provider_list_is_verified_and_contains_no_endpoint_or_credentials(personal):
    client, _, _, _, _ = personal
    for headers in ({}, {"authorization": "Basic eDp5"}, {"authorization": "Bearer wrong"}):
        assert client.get("/api/v2/source-providers", headers=headers).status_code == 401
    response = client.get("/api/v2/source-providers", headers=A)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert response.json()["key_storage"] == "request_only"
    assert {p["id"] for p in response.json()["providers"]} >= {"openai", "anthropic", "google"}
    assert "https://" not in response.text


def test_foreign_missing_and_unverified_requests_never_reach_the_model(personal):
    client, root, _, _, _, previous, payload, agent = prepare(personal)
    for headers, path, expected in (
        (B, root, 404),
        (A, "/api/v2/runs/" + str(uuid4()), 404),
        ({}, root, 401),
        ({"authorization": "Basic eDp5"}, root, 401),
    ):
        result = client.post(path + "/source-proposals", json=payload, headers=headers)
        assert result.status_code == expected and "openapi.json" not in result.text
    assert not agent.calls
    assert client.get(root + "/source-review", headers=A).json() == previous


@pytest.mark.parametrize(
    "changes",
    [
        {"share_source_with_ai": False},
        {"share_source_with_ai": 1},
        {"share_source_with_ai": "true"},
        {"owner_id": str(uuid4())},
        {"api_key": ""},
        {"provider": "unknown"},
        {"provider": "google", "api_format": "chat"},
        {"model": "bad model"},
        {"base_url": "https://outside.invalid"},
        {"analysis_id": str(uuid4())},
        {"proposal_digest": "f" * 64},
        {"model": KEY},
    ],
)
def test_invalid_or_stale_request_preserves_review_without_model_call(personal, changes):
    client, root, _, _, _, previous, payload, agent = prepare(personal)
    response = client.post(root + "/source-proposals", json={**payload, **changes}, headers=A)
    assert response.status_code in (422, 409)
    assert "request-only-ai-key" not in response.text and not agent.calls
    assert client.get(root + "/source-review", headers=A).json() == previous


@pytest.mark.parametrize("condition", ["origin", "fetch-site", "read-only"])
def test_writes_are_gated_before_model_access(personal, condition):
    client, root, _, _, _, _, payload, agent = prepare(personal)
    headers = dict(A)
    if condition == "read-only":
        client.app.state.tenant_plan_creation_enabled = False
    elif condition == "origin":
        headers["origin"] = "https://outside.invalid"
    else:
        headers["sec-fetch-site"] = "cross-site"
    result = client.post(root + "/source-proposals", json=payload, headers=headers)
    assert result.status_code == (503 if condition == "read-only" else 403)
    assert not agent.calls


@pytest.mark.parametrize(
    "kind,status",
    [("provider", 502), ("timeout", 504), ("budget", 502), ("echo", 502), ("invalid", 502)],
)
def test_provider_failures_never_replace_review_or_echo_key(personal, kind, status):
    client, root, own, _, _, previous, payload, _ = prepare(personal)

    class FailingAgent:
        async def run(self, *args, **kwargs):
            if kind == "echo":
                p = contract_proposals(kwargs["deps"]).proposals[0].model_copy(update={"goal": KEY})
                return SimpleNamespace(output=SourceProposalSet(proposals=(p,)))
            if kind == "invalid":
                p = (
                    contract_proposals(kwargs["deps"])
                    .proposals[0]
                    .model_copy(update={"evidence_ids": ("0" * 24,)})
                )
                return SimpleNamespace(output=SourceProposalSet(proposals=(p,)))
            raise {"provider": RuntimeError, "timeout": TimeoutError, "budget": UsageLimitExceeded}[
                kind
            ](KEY)

    client.app.state.source_test_agent = FailingAgent()
    response = client.post(root + "/source-proposals", json=payload, headers=A)
    assert response.status_code == status and "request-only-ai-key" not in response.text
    assert client.get(root + "/source-review", headers=A).json() == previous
    assert KEY.encode() not in dump_store(own)


def test_native_adapter_receives_only_explicit_credentials_and_closes(personal, monkeypatch):
    from testatlas.api import tenant_ai_proposals

    client, root, _, _, _, _, payload, agent = prepare(personal)
    client.app.state.source_test_agent = None
    closed = []

    @asynccontextmanager
    async def adapter(value, registry):
        assert value.api_key.get_secret_value() == KEY and value.model == payload["model"]
        assert value.provider in registry
        try:
            yield agent
        finally:
            closed.append(True)

    monkeypatch.setattr(tenant_ai_proposals, "source_agent_for", adapter)
    assert client.post(root + "/source-proposals", json=payload, headers=A).status_code == 201
    assert closed == [True]


@pytest.mark.parametrize("race", ["analysis", "proposals"])
def test_refresh_during_provider_call_cannot_overwrite_new_revision(personal, race):
    client, root, own, _, _, _, payload, _ = prepare(personal)
    latest = []

    async def refresh(analysis):
        if race == "analysis":
            value = analysis.model_copy(update={"analysis_id": uuid4()})
            own.save_analysis(value, contract_proposals(value))
        else:
            value = contract_proposals(analysis).model_copy(update={"model": "newer-review"})
            own.save_source_proposals(value)
        latest.append(own.get_source_review(analysis.run_id))

    client.app.state.source_test_agent = DraftAgent(refresh)
    response = client.post(root + "/source-proposals", json=payload, headers=A)
    assert response.status_code == 409
    current = client.get(root + "/source-review", headers=A).json()
    assert current["analysis"]["analysis_id"] == str(latest[0][1].analysis_id)
    assert current["proposals"] == latest[0][2].model_dump(mode="json")
    assert len(own.list_recent()) == 1


def test_storage_failure_preserves_review_and_hides_details(personal, monkeypatch):
    client, root, _, _, _, previous, payload, _ = prepare(personal)

    def fail(*args, **kwargs):
        raise psycopg.OperationalError(KEY)

    monkeypatch.setattr(RunPlanStore, "save_source_proposals", fail)
    response = client.post(root + "/source-proposals", json=payload, headers=A)
    assert response.status_code == 503 and "request-only-ai-key" not in response.text
    assert client.get(root + "/source-review", headers=A).json() == previous


def test_oversized_source_context_stops_before_provider(personal):
    client, root, own, _, _, _, payload, agent = prepare(personal)
    analysis = own.get_analysis(UUID(root.rsplit("/", 1)[1]))
    evidence = tuple(
        analysis.evidence[0].model_copy(update={"evidence_id": f"{i:024x}", "excerpt": "x" * 4000})
        for i in range(14)
    )
    oversized = SourceAnalysis.model_validate(
        {**analysis.model_dump(), "evidence": evidence, "facts": (), "modules": analysis.modules}
    )
    own.save_analysis(oversized, contract_proposals(oversized))
    data = client.get(root + "/source-review", headers=A).json()
    payload["proposal_digest"] = data["preview"]["proposal_digest"]
    result = client.post(root + "/source-proposals", json=payload, headers=A)
    assert result.status_code == 413 and not agent.calls


def test_total_deadline_cancels_provider_without_saving(personal):
    client, root, _, _, _, previous, payload, _ = prepare(personal)
    cancelled = []

    async def stall(_):
        try:
            await asyncio.sleep(1)
        finally:
            cancelled.append(True)

    client.app.state.planning_total_timeout_seconds = 0.01
    client.app.state.source_test_agent = DraftAgent(stall)
    assert client.post(root + "/source-proposals", json=payload, headers=A).status_code == 504
    assert cancelled == [True]
    assert client.get(root + "/source-review", headers=A).json() == previous


def test_private_analysis_sharing_is_explicit_and_uses_no_github_credential(personal_private):
    from test_tenant_private_repositories import create, review

    client, own, _, calls, _ = personal_private
    root = create(client)
    data, selection = review(client, root)
    client.app.state.source_test_agent = DraftAgent()
    payload = {
        "provider": "openai",
        "model": "private-model",
        "api_key": KEY,
        "share_source_with_ai": True,
        "analysis_id": selection["analysis_id"],
        "proposal_digest": selection["proposal_digest"],
    }
    before = len(calls)
    result = client.post(root + "/source-proposals", json=payload, headers=A)
    assert result.status_code == 201, result.text
    assert result.json()["analysis"] == data["analysis"]
    assert len(calls) == before
    assert client.app.state.source_test_agent.calls[0].repository == "example/vault"
    selection["proposal_digest"] = result.json()["preview"]["proposal_digest"]
    compiled = client.post(root + "/compile", json=selection, headers=A)
    assert compiled.status_code == 201 and compiled.json()["repository_access"] == "private"
    assert KEY.encode() not in dump_store(own)
