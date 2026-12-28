"""Personal source review uses real PostgreSQL and an online-verified owner fixture."""

import io
import json
import zipfile
from uuid import UUID, uuid4

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from pg_fixtures import owner_for, store_for
from test_runs import BODY
from test_source_plans import source_handler

from testatlas.config import Settings
from testatlas.main import create_app
from testatlas.services.run_store import RunPlanStore
from testatlas.services.source_analysis import contract_proposals

A = {"authorization": "Bearer owner-a"}
B = {"authorization": "Bearer owner-b"}


@pytest.fixture
def personal(tmp_path):
    owners = {token: owner_for(tmp_path / token) for token in ("owner-a", "owner-b")}
    calls = []

    def github(request):
        calls.append(request)
        return source_handler(request)

    def identity(request):
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        if token not in owners:
            return httpx.Response(401)
        return httpx.Response(
            200,
            json={
                "id": str(owners[token]),
                "role": "authenticated",
                "aud": "authenticated",
                "is_anonymous": False,
                "user_metadata": {"owner_id": str(owners["owner-b"])},
            },
        )

    app = create_app(
        settings=Settings(
            _env_file=None,
            tenant_project_ref="a" * 20,
            tenant_publishable_key="sb_publishable_fixture",
        ),
        github_transport=httpx.MockTransport(github),
    )
    app.state.tenant_postgres_connection_factory = store_for(owners["owner-a"]).connection_factory
    app.state.tenant_plan_creation_enabled = True
    app.state.tenant_identity_verifier._transport = httpx.MockTransport(identity)
    with TestClient(app) as client:
        parent = client.post("/api/v2/runs", json=BODY, headers=A)
        assert parent.status_code == 201
        root = "/api/v2/runs/" + parent.json()["run_id"]
        yield client, root, store_for(owners["owner-a"]), store_for(owners["owner-b"]), calls
    assert not hasattr(app.state, "run_plan_store")


def analyze(client, root):
    response = client.post(root + "/source-review", json={}, headers=A)
    assert response.status_code == 201, response.text
    review = response.json()
    cases = [case["case_id"] for case in review["preview"]["cases"] if case["supported"]]
    assert cases
    return review, {
        "analysis_id": review["analysis"]["analysis_id"],
        "proposal_digest": review["preview"]["proposal_digest"],
        "case_ids": cases[:1],
        "reviewed": True,
    }


def test_analyze_review_compile_export_stays_with_verified_owner(personal):
    client, root, own, foreign, calls = personal
    assert client.get(root + "/source-review", headers=A).status_code == 404
    review, payload = analyze(client, root)
    assert client.get(root + "/source-review", headers=A).json() == review
    assert review["analysis"]["commit_sha"] == "a" * 40
    assert review["proposals"]["provider"] == "deterministic"
    source_requests = [r for r in calls if "/contents/" in r.url.path]
    assert source_requests and all(r.url.params["ref"] == "a" * 40 for r in source_requests)
    before = len(calls)
    for path, method in (
        ("/source-review", "get"),
        ("/source-review", "post"),
        ("/compile", "post"),
    ):
        response = getattr(client, method)(
            root + path,
            headers=B,
            **({"json": payload if path == "/compile" else {}} if method == "post" else {}),
        )
        assert response.status_code == 404
        assert review["analysis"]["analysis_id"] not in response.text
    assert len(calls) == before
    result = client.post(root + "/compile", json=payload, headers=A)
    assert result.status_code == 201, result.text
    child = result.json()
    assert child["run_id"] != root.split("/")[-1]
    assert child["compilation"]["source_run_id"] == root.split("/")[-1]
    assert all(case["status"] != "passed" for case in child["tests"])
    assert len(own.list_recent()) == 2 and not foreign.list_recent()
    bundle = client.get("/api/v2/runs/" + child["run_id"] + "/bundle", headers=A)
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        assert json.loads(archive.read("plan.json")) == child
    assert client.get("/api/v2/runs/" + child["run_id"] + "/bundle", headers=B).status_code == 404


@pytest.mark.parametrize(
    "headers", [{}, {"authorization": "Bearer wrong"}, {"authorization": "Basic eDp5"}]
)
def test_source_actions_have_no_operator_auth_fallback(personal, headers):
    client, root, _, _, calls = personal
    before = len(calls)
    for suffix in ("/source-review", "/compile"):
        assert client.post(root + suffix, json={}, headers=headers).status_code == 401
    assert client.get(root + "/source-review", headers=headers).status_code == 401
    assert len(calls) == before


@pytest.mark.parametrize(
    "headers",
    [
        {"origin": "https://other.invalid"},
        {"sec-fetch-site": "cross-site"},
        [("origin", "http://testserver"), ("origin", "http://testserver")],
    ],
)
def test_source_changes_reject_cross_origin_before_github(personal, headers):
    client, root, _, _, calls = personal
    pairs = list(A.items()) + (list(headers.items()) if isinstance(headers, dict) else headers)
    before = len(calls)
    assert client.post(root + "/source-review", json={}, headers=pairs).status_code == 403
    assert len(calls) == before


def test_read_only_mode_allows_saved_review_but_not_changes(personal):
    client, root, _, _, calls = personal
    review, payload = analyze(client, root)
    client.app.state.tenant_plan_creation_enabled = False
    before = len(calls)
    assert client.get(root + "/source-review", headers=A).json() == review
    assert client.post(root + "/source-review", json={}, headers=A).status_code == 503
    assert client.post(root + "/compile", json=payload, headers=A).status_code == 503
    assert len(calls) == before


@pytest.mark.parametrize(
    "extra",
    [{"owner_id": "private-owner"}, {"source": "private-source"}, {"api_key": "private-key"}],
)
def test_analysis_accepts_no_client_source_or_owner_override(personal, extra):
    client, root, _, _, calls = personal
    before = len(calls)
    response = client.post(root + "/source-review", json=extra, headers=A)
    assert response.status_code == 422
    assert "private-" not in response.text and len(calls) == before


def test_stale_or_unreviewed_selection_creates_no_partial_plan(personal):
    client, root, own, _, _ = personal
    old, payload = analyze(client, root)
    fresh, selection = analyze(client, root)
    assert old["analysis"]["analysis_id"] != fresh["analysis"]["analysis_id"]
    assert client.post(root + "/compile", json=payload, headers=A).status_code == 409
    for changes in (
        {"reviewed": False},
        {"case_ids": ["unknown"]},
        {"case_ids": selection["case_ids"] * 2},
        {"owner_id": "private-owner"},
    ):
        response = client.post(root + "/compile", json={**selection, **changes}, headers=A)
        assert response.status_code == 422 and "private-owner" not in response.text
    assert len(own.list_recent()) == 1


def test_reanalysis_racing_with_final_save_is_rejected_atomically(personal, monkeypatch):
    client, root, own, _, _ = personal
    _, selection = analyze(client, root)
    original = RunPlanStore.save_compiled_plan

    def race(self, compiled):
        analysis = self.get_analysis(UUID(root.split("/")[-1])).model_copy(
            update={"analysis_id": uuid4()}
        )
        self.save_analysis(analysis, contract_proposals(analysis))
        original(self, compiled)

    monkeypatch.setattr(RunPlanStore, "save_compiled_plan", race)
    assert client.post(root + "/compile", json=selection, headers=A).status_code == 409
    assert len(own.list_recent()) == 1


def test_mixed_or_corrupt_saved_review_is_not_returned(personal):
    client, root, own, _, _ = personal
    _, selection = analyze(client, root)
    batch = own.get_source_proposals(UUID(root.split("/")[-1]))
    with own._connect() as db:
        db.execute(
            "UPDATE source_proposals SET payload=%s",
            (batch.model_copy(update={"analysis_id": uuid4()}).model_dump_json(),),
        )
    response = client.get(root + "/source-review", headers=A)
    assert response.status_code == 409 and "openapi.json" not in response.text
    assert client.post(root + "/compile", json=selection, headers=A).status_code == 409


def test_private_source_never_uses_the_public_collection_route(personal):
    client, root, own, _, calls = personal
    plan = own.get(UUID(root.split("/")[-1])).model_copy(update={"repository_access": "private"})
    with own._connect() as db:
        db.execute("UPDATE run_plans SET payload=%s", (plan.model_dump_json(),))
    before = len(calls)
    assert client.post(root + "/source-review", json={}, headers=A).status_code == 409
    assert len(calls) == before


def test_storage_errors_do_not_expose_details_or_save_a_child(personal, monkeypatch):
    client, root, own, _, _ = personal
    _, selection = analyze(client, root)

    def fail(*_):
        raise psycopg.OperationalError("private-db-password")

    monkeypatch.setattr(RunPlanStore, "save_compiled_plan", fail)
    response = client.post(root + "/compile", json=selection, headers=A)
    assert response.status_code == 503 and "private-db-password" not in response.text
    assert len(own.list_recent()) == 1


@pytest.mark.parametrize(
    "kind,status",
    [
        ("timeout", 504),
        ("missing", 404),
        ("rate", 503),
        ("upstream", 502),
        ("limit", 413),
        ("invalid", 409),
    ],
)
def test_failed_source_fetch_preserves_saved_review_and_hides_upstream_text(
    personal, monkeypatch, kind, status
):
    from testatlas.services.github_metadata import (
        GitHubRateLimited,
        GitHubUpstreamUnavailable,
        RepositoryUnavailable,
    )
    from testatlas.services.source_analysis import AnalysisLimit

    client, root, _, _, _ = personal
    review, _ = analyze(client, root)
    errors = {
        "timeout": TimeoutError,
        "missing": RepositoryUnavailable,
        "rate": GitHubRateLimited,
        "upstream": GitHubUpstreamUnavailable,
        "limit": AnalysisLimit,
        "invalid": ValueError,
    }

    async def fail(*_):
        raise errors[kind]("private-upstream-detail")

    monkeypatch.setattr(client.app.state.github_metadata_client, "list_commit_files", fail)
    response = client.post(root + "/source-review", json={}, headers=A)
    assert response.status_code == status and "private-upstream-detail" not in response.text
    assert client.get(root + "/source-review", headers=A).json() == review


def test_analysis_commit_failure_preserves_old_revision(personal, monkeypatch):
    client, root, _, _, _ = personal
    review, _ = analyze(client, root)

    def fail(*_):
        raise psycopg.OperationalError("private-db-password")

    monkeypatch.setattr(RunPlanStore, "save_analysis", fail)
    response = client.post(root + "/source-review", json={}, headers=A)
    assert response.status_code == 503 and "private-db-password" not in response.text
    assert client.get(root + "/source-review", headers=A).json() == review


def test_read_errors_and_preview_corruption_are_private(personal, monkeypatch):
    from testatlas.api import tenant_source_plans

    client, root, _, _, _ = personal
    _, _ = analyze(client, root)

    def fail(*_):
        raise psycopg.OperationalError("private-data")

    with monkeypatch.context() as fault:
        fault.setattr(RunPlanStore, "get_source_review", fail)
        response = client.get(root + "/source-review", headers=A)
        assert response.status_code == 503 and "private-data" not in response.text
    monkeypatch.setattr(tenant_source_plans, "compilation_preview", fail)
    response = client.get(root + "/source-review", headers=A)
    assert response.status_code == 409 and "private-data" not in response.text
