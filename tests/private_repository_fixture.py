"""Repository-scoped mocked private GitHub API shared by API and browser acceptance."""

import base64
import hashlib
import json

import httpx
from pg_fixtures import owner_for

from testatlas.config import Settings
from testatlas.main import create_app

AUTH = ("testatlas", "x" * 32)
TOKEN = "github_pat_" + "p" * 70
SHA = "a" * 40
ACCESS = {"github_token": TOKEN, "allow_private_source": True}
BODY = {**ACCESS, "repository_url": "https://github.com/example/vault"}
CONTRACT = json.dumps(
    {
        "openapi": "3.1.0",
        "paths": {"/users": {"get": {"responses": {"200": {"description": "OK"}}}}},
    }
)


def app_for(tmp_path):
    calls, state = [], {"status": 200, "private": True, "source": CONTRACT}

    def handle(request):
        calls.append(request)
        assert request.url.host == "api.github.com"
        assert request.method == "GET" and request.url.path.startswith("/repos/example/vault")
        if request.headers.get("authorization") != "Bearer " + TOKEN:
            return httpx.Response(404)
        if state["status"] != 200:
            return httpx.Response(
                state["status"],
                text=TOKEN,
                headers={"Location": "https://outside.example/" + TOKEN},
            )
        path = request.url.path
        if path == "/repos/example/vault":
            return httpx.Response(
                200,
                json={
                    "id": 1,
                    "name": "vault",
                    "full_name": "example/vault",
                    "html_url": BODY["repository_url"],
                    "default_branch": "main",
                    "private": state["private"],
                    "size": 1,
                },
            )
        if path.endswith("/commits"):
            assert request.url.params["sha"] == "main"
            return httpx.Response(200, json=[{"sha": SHA}])
        if "/git/trees/" in path:
            assert path.endswith(SHA)
            return httpx.Response(
                200,
                json={
                    "sha": SHA,
                    "tree": [{"path": "openapi.json", "mode": "100644", "type": "blob"}],
                    "truncated": False,
                },
            )
        assert request.url.params["ref"] == SHA
        if path.endswith("/contents"):
            return httpx.Response(200, json=[])
        assert path.endswith("/contents/openapi.json")
        if state.get("source_status", 200) != 200:
            return httpx.Response(state["source_status"], text=TOKEN)
        raw = state["source"].encode()
        return httpx.Response(
            200,
            json={
                "type": "file",
                "path": "openapi.json",
                "size": len(raw),
                "encoding": "base64",
                "content": base64.b64encode(raw).decode(),
                "sha": hashlib.sha1(
                    b"blob " + str(len(raw)).encode() + b"\0" + raw, usedforsecurity=False
                ).hexdigest(),
            },
        )

    app = create_app(
        settings=Settings(
            run_access_token=AUTH[1], workspace_owner_id=owner_for(tmp_path / "private-workspace")
        ),
        github_transport=httpx.MockTransport(handle),
    )
    return app, calls, state
