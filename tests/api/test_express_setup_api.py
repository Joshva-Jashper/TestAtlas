import json

import httpx
import pytest
from test_repository_inspect import (
    COMMIT_SHA,
    REPOSITORY,
    content_payload,
    github_repository_payload,
    make_client,
)


@pytest.mark.parametrize("oversized", [False, True])
def test_express_declaration_is_read_at_pinned_commit_and_bounded(oversized):
    declaration = json.dumps(
        {"version": 1, "profile": "node-npm-express", "port": 3000, "health_check_path": "/health"}
    )
    files = {
        "package.json": json.dumps(
            {"dependencies": {"express": "5.1.0"}, "scripts": {"start": "node server.cjs"}}
        ),
        ".nvmrc": "22.0.0",
        "testatlas.setup.json": declaration,
    }
    reads = []

    def handle(request):
        path = request.url.path
        if path == f"/repos/{REPOSITORY}":
            return httpx.Response(200, json=github_repository_payload())
        if path == f"/repos/{REPOSITORY}/commits":
            return httpx.Response(200, json=[{"sha": COMMIT_SHA}])
        if path == f"/repos/{REPOSITORY}/contents":
            return httpx.Response(
                200,
                json=[
                    {
                        "name": name,
                        "path": name,
                        "type": "file",
                        "size": 4097
                        if oversized and name == "testatlas.setup.json"
                        else len(value),
                    }
                    for name, value in {**files, "package-lock.json": "{}"}.items()
                ],
            )
        prefix = f"/repos/{REPOSITORY}/contents/"
        if path.startswith(prefix):
            name = path.removeprefix(prefix)
            assert request.url.params["ref"] == COMMIT_SHA
            reads.append(name)
            return httpx.Response(200, json=content_payload(name, files[name]))
        return httpx.Response(404)

    with make_client(handle) as client:
        response = client.post(
            "/api/v1/repositories/inspect",
            json={"repository_url": f"https://github.com/{REPOSITORY}"},
        )
        assert response.status_code == 200, response.text
        setup = response.json()["setup_plan"]
        assert setup["profile"] == "node-npm-express"
        if oversized:
            assert setup["status"] == "needs_review" and "testatlas.setup.json" not in reads
        else:
            assert setup["status"] == "ready" and setup["health_check_path"] == "/health"
            assert "testatlas.setup.json" in reads
            assert any(
                item["source_path"] == "testatlas.setup.json#port" for item in setup["evidence"]
            )
