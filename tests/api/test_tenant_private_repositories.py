"""Private personal planning with real PostgreSQL and mocked GitHub/Auth."""

import io
import zipfile
from uuid import UUID, uuid4

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from pg_fixtures import dump_store, owner_for, store_for
from private_repository_fixture import ACCESS, BODY, TOKEN, app_for

from testatlas.config import Settings
from testatlas.main import create_app
from testatlas.services.run_store import RunPlanStore

A = {"authorization": "Bearer owner-a"}
B = {"authorization": "Bearer owner-b"}
PATH = "/api/v2/private-repositories/runs"


@pytest.fixture
def personal_private(tmp_path):
    operator, calls, state = app_for(tmp_path)
    owners = {name: owner_for(tmp_path / name) for name in ("owner-a", "owner-b")}

    def identity(request):
        owner = owners.get(request.headers.get("authorization", "").removeprefix("Bearer "))
        return (
            httpx.Response(
                200,
                json={
                    "id": str(owner),
                    "role": "authenticated",
                    "aud": "authenticated",
                    "is_anonymous": False,
                },
            )
            if owner
            else httpx.Response(401)
        )

    app = create_app(
        settings=Settings(
            _env_file=None,
            tenant_project_ref="a" * 20,
            tenant_publishable_key="sb_publishable_fixture",
        ),
        github_transport=operator.state.github_transport,
    )
    own, foreign = (store_for(owners[name]) for name in ("owner-a", "owner-b"))
    app.state.tenant_postgres_connection_factory = own.connection_factory
    app.state.tenant_plan_creation_enabled = True
    app.state.tenant_identity_verifier._transport = httpx.MockTransport(identity)
    with TestClient(app) as client:
        yield client, own, foreign, calls, state
    assert not hasattr(app.state, "run_plan_store")


def create(client):
    result = client.post(PATH, json=BODY, headers=A)
    assert result.status_code == 201, result.text
    assert result.json()["repository_access"] == "private"
    return "/api/v2/runs/" + result.json()["run_id"]


def review(client, root):
    result = client.post(root + "/private-source-review", json=ACCESS, headers=A)
    assert result.status_code == 201, result.text
    data = result.json()
    return data, {
        "analysis_id": data["analysis"]["analysis_id"],
        "proposal_digest": data["preview"]["proposal_digest"],
        "case_ids": [next(c["case_id"] for c in data["preview"]["cases"] if c["supported"])],
        "reviewed": True,
    }


def test_private_plan_review_compile_and_export_are_owned_and_credential_free(personal_private):
    client, own, foreign, calls, _ = personal_private
    root = create(client)
    before = len(calls)
    assert client.post(root + "/source-review", json={}, headers=A).status_code == 409
    assert len(calls) == before
    data, selection = review(client, root)
    before = len(calls)
    assert client.get(root + "/source-review", headers=A).json() == data
    result = client.post(root + "/compile", json=selection, headers=A)
    assert result.status_code == 201, result.text
    child = result.json()
    assert child["repository_access"] == "private"
    assert len(calls) == before  # Saved review and compilation require no GitHub token.
    bundle = client.get("/api/v2/runs/" + child["run_id"] + "/bundle", headers=A)
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        assert TOKEN.encode() not in b"".join(archive.read(n) for n in archive.namelist())
    assert TOKEN.encode() not in dump_store(own)
    assert len(own.list_recent()) == 2 and not foreign.list_recent()
    assert all(TOKEN not in str(r.url) for r in calls)
    assert "Authorization" not in client.app.state.github_http_client.headers
    for suffix, method, body in (
        ("/private-source-review", "post", ACCESS),
        ("/source-review", "get", None),
        ("/compile", "post", selection),
        ("/bundle", "get", None),
    ):
        response = getattr(client, method)(
            root + suffix, headers=B, **({"json": body} if body else {})
        )
        assert response.status_code == 404
        assert data["analysis"]["analysis_id"] not in response.text
    assert len(calls) == before


@pytest.mark.parametrize(
    "headers", [{}, {"authorization": "Basic eDp5"}, {"authorization": "Bearer wrong"}]
)
def test_private_personal_routes_have_no_operator_auth_fallback(personal_private, headers):
    client, _, _, calls, _ = personal_private
    assert client.post(PATH, json=BODY, headers=headers).status_code == 401
    assert (
        client.post(
            f"/api/v2/runs/{uuid4()}/private-source-review", json=ACCESS, headers=headers
        ).status_code
        == 401
    )
    assert not calls


@pytest.mark.parametrize(
    "changes",
    [
        {"github_token": "tiny"},
        {"allow_private_source": False},
        {"allow_private_source": 1},
        {"owner_id": "private-owner"},
        {TOKEN: "unexpected"},
    ],
)
def test_private_access_validation_is_redacted_before_fetch(personal_private, changes):
    client, _, _, calls, _ = personal_private
    result = client.post(PATH, json={**BODY, **changes}, headers=A)
    assert result.status_code == 422 and not calls
    assert (
        TOKEN not in result.text
        and "tiny" not in result.text
        and "private-owner" not in result.text
    )


@pytest.mark.parametrize(
    "status,expected", [(401, 404), (403, 404), (404, 404), (302, 502), (429, 503), (500, 502)]
)
def test_failed_private_intake_is_safe_and_saves_nothing(personal_private, status, expected):
    client, own, _, calls, state = personal_private
    state["status"] = status
    result = client.post(PATH, json=BODY, headers=A)
    assert result.status_code == expected and TOKEN not in result.text
    assert len(calls) == 1 and not own.list_recent()


def test_private_intake_rejects_public_repository(personal_private):
    client, own, _, _, state = personal_private
    state["private"] = False
    assert client.post(PATH, json=BODY, headers=A).status_code == 409
    assert not own.list_recent()


@pytest.mark.parametrize(
    "headers", [{"origin": "https://outside.invalid"}, {"sec-fetch-site": "cross-site"}]
)
def test_private_changes_check_origin_before_github(personal_private, headers):
    client, _, _, calls, _ = personal_private
    root = create(client)
    before = len(calls)
    for path, body in ((PATH, BODY), (root + "/private-source-review", ACCESS)):
        assert client.post(path, json=body, headers={**A, **headers}).status_code == 403
    assert len(calls) == before


def test_private_saved_review_survives_missing_or_revoked_credentials_and_read_only_mode(
    personal_private,
):
    client, own, _, calls, state = personal_private
    root = create(client)
    data, _ = review(client, root)
    before = len(calls)
    for access in ({}, {"github_token": TOKEN}, {**ACCESS, "allow_private_source": False}):
        assert (
            client.post(root + "/private-source-review", json=access, headers=A).status_code == 422
        )
    assert len(calls) == before
    state["source_status"] = 401
    failed = client.post(root + "/private-source-review", json=ACCESS, headers=A)
    assert failed.status_code == 404 and TOKEN not in failed.text
    assert client.get(root + "/source-review", headers=A).json() == data
    client.app.state.tenant_plan_creation_enabled = False
    before = len(calls)
    for path, body in ((PATH, BODY), (root + "/private-source-review", ACCESS)):
        assert client.post(path, json=body, headers=A).status_code == 503
    assert client.get(root + "/source-review", headers=A).json() == data
    assert len(calls) == before and len(own.list_recent()) == 1


def test_credential_echo_in_private_source_preserves_old_review(personal_private):
    client, own, _, _, state = personal_private
    root = create(client)
    data, _ = review(client, root)
    state["source"] += TOKEN
    response = client.post(root + "/private-source-review", json=ACCESS, headers=A)
    assert response.status_code == 502 and TOKEN not in response.text
    assert client.get(root + "/source-review", headers=A).json() == data
    assert TOKEN.encode() not in dump_store(own)


def test_private_storage_errors_are_redacted_and_atomic(personal_private, monkeypatch):
    client, own, _, _, _ = personal_private

    def fail(*_):
        raise psycopg.OperationalError(TOKEN)

    with monkeypatch.context() as patch:
        patch.setattr(RunPlanStore, "save", fail)
        result = client.post(PATH, json=BODY, headers=A)
        assert result.status_code == 503 and TOKEN not in result.text
    assert not own.list_recent()
    root = create(client)
    data, _ = review(client, root)
    monkeypatch.setattr(RunPlanStore, "save_analysis", fail)
    result = client.post(root + "/private-source-review", json=ACCESS, headers=A)
    assert result.status_code == 503 and TOKEN not in result.text
    assert client.get(root + "/source-review", headers=A).json() == data
    assert own.get(UUID(root.rsplit("/", 1)[1])) is not None


def test_private_source_route_rejects_public_plan_without_fetch(personal_private):
    client, own, _, calls, _ = personal_private
    root = create(client)
    run_id = UUID(root.rsplit("/", 1)[1])
    parent = own.get(run_id).model_copy(update={"repository_access": "public"})
    with own._connect() as db:
        db.execute(
            "UPDATE run_plans SET payload=%s WHERE id=%s", (parent.model_dump_json(), str(run_id))
        )
    before = len(calls)
    response = client.post(root + "/private-source-review", json=ACCESS, headers=A)
    assert response.status_code == 409 and TOKEN not in response.text
    assert len(calls) == before
