import io
import json
import zipfile
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from testatlas.config import Settings
from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.domain.setup import RepositorySetupPlan
from testatlas.main import create_app
from testatlas.services.run_store import RunPlanStore
from testatlas.services.smoke_suite import build_run_plan, export_smoke_bundle

SHA = "a" * 40
AUTH = ("testatlas", "x" * 32)
BODY = {"repository_url": "https://github.com/example/shop"}


def settings(tmp_path):
    return Settings(run_access_token=AUTH[1], run_database_path=tmp_path / "runs.sqlite3")


def handler(request):
    path = request.url.path
    if path == "/repos/example/shop":
        return httpx.Response(
            200,
            json={
                "id": 1,
                "name": "shop",
                "full_name": "example/shop",
                "html_url": BODY["repository_url"],
                "default_branch": "main",
                "private": False,
                "size": 1,
            },
        )
    if path.endswith("/commits"):
        return httpx.Response(200, json=[{"sha": SHA}])
    if path.endswith("/contents"):
        assert request.url.params["ref"] == SHA
        return httpx.Response(200, json=[])
    if "/git/trees/" in path:
        assert path.endswith(SHA)
        return httpx.Response(
            200,
            json={
                "sha": "b" * 40,
                "tree": [
                    {"path": p, "mode": "100644", "type": "blob"}
                    for p in (
                        "app/page.tsx",
                        "app/api/users/route.ts",
                        "app/[id]/page.tsx",
                        "src/components/Cart.tsx",
                    )
                ],
                "truncated": False,
            },
        )
    raise AssertionError(path)


def make_app(tmp_path):
    return create_app(settings=settings(tmp_path), github_transport=httpx.MockTransport(handler))


def test_create_persist_export_and_view_run(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        response = client.post("/api/v1/runs", json=BODY, auth=AUTH)
        assert response.status_code == 201
        plan = response.json()
        run_id = plan["run_id"]
        assert plan["inventory"]["commit_sha"] == plan["setup"]["commit_sha"] == SHA
        assert plan["execution_status"] == "not_run"
        assert {t["kind"] for t in plan["tests"]} == {"ui", "api"}
        assert all(t["status"] == "blocked" for t in plan["tests"])
        bundle = client.get(f"/api/v1/runs/{run_id}/bundle", auth=AUTH)
        with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
            assert json.loads(archive.read("plan.json")) == plan
            compile(archive.read("test_smoke.py"), "test_smoke.py", "exec")
            assert "--junitxml=evidence/junit.xml" in archive.read("pytest.ini").decode()
        page = client.get(f"/dashboard/runs/{run_id}", auth=AUTH)
        assert page.status_code == 200
        assert "UI" in page.text and "API" in page.text
        assert "Execution: not run" in page.text
        assert "Download executable" in page.text
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
        assert "example/shop" in client.get("/dashboard/runs", auth=AUTH).text
    # A new app instance reads the same durable record.
    with TestClient(make_app(tmp_path)) as client:
        assert client.get(f"/api/v1/runs/{run_id}", auth=AUTH).json() == plan
        assert client.get("/api/v1/runs", auth=AUTH).json() == [plan]


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/runs",
        "/dashboard/runs",
        f"/api/v1/runs/{uuid4()}",
        f"/api/v1/runs/{uuid4()}/bundle",
        f"/dashboard/runs/{uuid4()}",
    ],
)
def test_all_saved_data_requires_authentication(tmp_path, path):
    with TestClient(make_app(tmp_path)) as client:
        assert client.get(path).status_code == 401
        assert client.get(path, auth=("other", AUTH[1])).status_code == 401
        assert client.get(path, auth=("testatlas", "incorrect")).status_code == 401


def test_disabled_and_missing_runs(tmp_path):
    with TestClient(create_app(settings=Settings())) as client:
        assert client.get("/api/v1/runs").status_code == 503
    with TestClient(make_app(tmp_path)) as client:
        assert client.get(f"/api/v1/runs/{uuid4()}", auth=AUTH).status_code == 404
        assert client.get(f"/dashboard/runs/{uuid4()}", auth=AUTH).status_code == 404
        assert (
            client.post(
                "/api/v1/runs", auth=AUTH, json={"repository_url": "http://localhost/x"}
            ).status_code
            == 422
        )


@pytest.mark.parametrize(("upstream", "expected"), [(404, 404), (429, 503), (500, 502)])
def test_upstream_errors_do_not_save_partial_runs(tmp_path, upstream, expected):
    app = create_app(
        settings=settings(tmp_path),
        github_transport=httpx.MockTransport(lambda request: httpx.Response(upstream)),
    )
    with TestClient(app) as client:
        assert client.post("/api/v1/runs", json=BODY, auth=AUTH).status_code == expected
        assert client.get("/api/v1/runs", auth=AUTH).json() == []


def test_timeout_does_not_save(tmp_path):
    app = make_app(tmp_path)

    async def timeout(*args):
        raise TimeoutError

    with TestClient(app) as client:
        app.state.github_metadata_client.inspect = timeout
        assert client.post("/api/v1/runs", json=BODY, auth=AUTH).status_code == 504


def inventory(paths):
    return discover_repository_modules(GitHubRepositoryRef("example", "shop"), SHA, tuple(paths))


def test_generation_excludes_unsafe_dynamic_and_unrouted_modules():
    inv = inventory(
        [
            "app/page.tsx",
            "app/[id]/page.tsx",
            "app/[...all]/page.tsx",
            "src/api/helper.py",
            "app/a'quote/page.tsx",
            "app/a#b/page.tsx",
            "app/a?b/page.tsx",
            "src/components/Thing.tsx",
        ]
    )
    plan = build_run_plan(uuid4(), inv, RepositorySetupPlan(status="ready", commit_sha=SHA))
    assert [t.path for t in plan.tests] == ["/a'quote", "/"]
    assert all(t.status == "not_run" for t in plan.tests)
    with zipfile.ZipFile(io.BytesIO(export_smoke_bundle(plan))) as archive:
        source = archive.read("test_smoke.py")
        assert b"a'quote" not in source
        compile(source, "test_smoke.py", "exec")


def test_empty_suite_and_commit_mismatch():
    plan = build_run_plan(
        uuid4(), inventory([]), RepositorySetupPlan(status="unsupported", commit_sha=SHA)
    )
    assert not plan.tests
    with pytest.raises(ValidationError, match="same commit"):
        SavedRunPlan.model_validate(
            {**plan.model_dump(), "setup": {"status": "unsupported", "commit_sha": "b" * 40}}
        )


def test_oversized_suite_rejected_without_partial_save(tmp_path):
    inv = inventory([f"app/p{i}/page.tsx" for i in range(201)])
    with pytest.raises(ValueError, match="no partial"):
        build_run_plan(uuid4(), inv, RepositorySetupPlan(status="ready", commit_sha=SHA))
    assert RunPlanStore(tmp_path / "empty.sqlite3").list_recent() == []


def test_dashboard_escapes_repository_content(tmp_path):
    plan = build_run_plan(
        uuid4(),
        inventory(["app/<script>/page.tsx"]),
        RepositorySetupPlan(status="needs_review", commit_sha=SHA, blockers=("<img src=x>",)),
    )
    store = RunPlanStore(settings(tmp_path).run_database_path)
    store.save(plan)
    with TestClient(make_app(tmp_path)) as client:
        page = client.get(f"/dashboard/runs/{plan.run_id}", auth=AUTH)
        assert "<script>" not in page.text and "<img src=x>" not in page.text
        assert "&lt;img src=x&gt;" in page.text
