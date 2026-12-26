import asyncio
import io
import json
import zipfile
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_source_plans import AUTH, app, prepare


def review(client, root):
    response = client.get(root + "/compilation", auth=AUTH)
    assert response.status_code == 200
    preview = response.json()
    return {
        "analysis_id": preview["analysis_id"],
        "proposal_digest": preview["proposal_digest"],
        "case_ids": [case["case_id"] for case in preview["cases"] if case["supported"]],
        "reviewed": True,
    }


def test_compilation_download_execution_blocker_and_persistence(tmp_path):
    with TestClient(app(tmp_path)) as client:
        root, _ = prepare(client)
        before = client.get(root, auth=AUTH).json()
        response = client.post(root + "/compile", auth=AUTH, json=review(client, root))
        assert response.status_code == 201, response.text
        run = response.json()
        assert run["suite_kind"] == "contract" and run["compilation"]["reviewed"]
        new_root = "/api/v1/runs/" + run["run_id"]
        assert client.get(root, auth=AUTH).json() == before
        with zipfile.ZipFile(
            io.BytesIO(client.get(new_root + "/bundle", auth=AUTH).content)
        ) as archive:
            assert json.loads(archive.read("plan.json")) == run
        page = client.get(new_root.replace("/api/v1", "/dashboard"), auth=AUTH)
        assert "Reviewed contract run derived from" in page.text
        assert "Start isolated execution" in page.text and "Content SHA-256" in page.text
        assert "1 contract tests" in client.get("/dashboard/runs", auth=AUTH).text
        assert client.post(new_root + "/executions", auth=AUTH).status_code == 202
        client.portal.call(
            lambda: asyncio.gather(*client.app.state.execution_service.tasks.values())
        )
        assert (
            client.get(new_root + "/executions/latest", auth=AUTH).json()["reason_code"]
            == "execution_not_configured"
        )
    with TestClient(app(tmp_path)) as client:
        assert client.get(new_root, auth=AUTH).json() == run


@pytest.mark.parametrize(
    "change,status",
    [
        ({"reviewed": False}, 422),
        ({"case_ids": []}, 422),
        ({"case_ids": ["unknown"]}, 422),
        ({"proposal_digest": "0" * 64}, 409),
        ({"analysis_id": str(uuid4())}, 409),
        ({"shell": "never execute"}, 422),
    ],
)
def test_review_selection_and_revision_checks(tmp_path, change, status):
    with TestClient(app(tmp_path)) as client:
        root, _ = prepare(client)
        before = client.get("/api/v1/runs", auth=AUTH).json()
        response = client.post(
            root + "/compile", auth=AUTH, json={**review(client, root), **change}
        )
        assert response.status_code == status
        assert client.get("/api/v1/runs", auth=AUTH).json() == before
        assert client.post(root + "/compile", json=review(client, root)).status_code == 401
        assert (
            client.post(
                root + "/compile",
                auth=AUTH,
                json=review(client, root),
                headers={"Origin": "https://attacker.test"},
            ).status_code
            == 403
        )


def test_revision_changes_during_save_fail_without_partial_run(tmp_path, monkeypatch):
    with TestClient(app(tmp_path)) as client:
        root, value = prepare(client)
        selection = review(client, root)
        store = client.app.state.run_plan_store
        save = store.save_compiled_plan

        def refresh_then_save(plan):
            store.save_analysis(value.model_copy(update={"analysis_id": uuid4()}))
            save(plan)

        monkeypatch.setattr(store, "save_compiled_plan", refresh_then_save)
        assert client.post(root + "/compile", auth=AUTH, json=selection).status_code == 409
        assert len(client.get("/api/v1/runs", auth=AUTH).json()) == 1


@pytest.mark.parametrize("unsupported", [False, True])
def test_schema_review_and_unsupported_blocker_render_safely(tmp_path, monkeypatch, unsupported):
    import test_source_plans

    schema = {
        "type": "object",
        "properties": {"<script>": {"type": "string"}},
        "additionalProperties": False,
        "minProperties": 0,
        "maxProperties": 1,
    }
    if unsupported:
        schema["patternProperties"] = {"^x": {"type": "string"}}
    monkeypatch.setattr(
        test_source_plans,
        "CONTRACT",
        json.dumps(
            {
                "openapi": "3.1.0",
                "paths": {
                    "/users": {
                        "get": {
                            "responses": {
                                "201": {"content": {"application/json": {"schema": schema}}}
                            }
                        }
                    }
                },
            }
        ),
    )
    with TestClient(app(tmp_path)) as client:
        root, _ = prepare(client)
        preview = client.get(root + "/compilation", auth=AUTH).json()
        assert preview["cases"][0]["supported"] is not unsupported
        page = client.get(root.replace("/api/v1", "/dashboard"), auth=AUTH)
        assert page.status_code == 200 and "<script>" not in page.text
        if unsupported:
            assert "unsupported constraints" in page.text
        else:
            assert "&lt;script&gt;" in page.text
            assert (
                client.post(root + "/compile", auth=AUTH, json=review(client, root)).status_code
                == 201
            )


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "string", "nullable": True},
        {"type": ["string", "null"]},
        {"type": ["string", "null"], "const": None},
        {"type": "string", "nullable": True, "const": "<script>"},
    ],
)
def test_nullable_field_is_shown_in_review_and_preserved_in_compiled_plan(
    tmp_path, monkeypatch, schema
):
    import test_source_plans

    document = {
        "openapi": "3.1.0",
        "paths": {
            "/users": {
                "get": {
                    "responses": {
                        "200": {
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "required": ["note"],
                                        "properties": {"note": schema},
                                    }
                                }
                            }
                        }
                    }
                }
            }
        },
    }
    monkeypatch.setattr(test_source_plans, "CONTRACT", json.dumps(document))
    with TestClient(app(tmp_path)) as client:
        root, _ = prepare(client)
        preview = client.get(root + "/compilation", auth=AUTH).json()
        assert (
            preview["cases"][0]["test"]["response_shape"]["properties"]["note"]["nullable"] is True
        )
        response = client.post(root + "/compile", auth=AUTH, json=review(client, root))
        assert response.status_code == 201, response.text
        saved = response.json()
        assert saved["tests"][0]["response_shape"]["required"] == ["note"]
        assert saved["tests"][0]["response_shape"]["properties"]["note"]["nullable"] is True
        if "const" in schema:
            assert preview["cases"][0]["test"]["response_shape"]["properties"]["note"]["enum"] == [
                schema["const"]
            ]
            assert saved["tests"][0]["response_shape"]["properties"]["note"]["enum"] == [
                schema["const"]
            ]
            page = client.get(root.replace("/api/v1", "/dashboard"), auth=AUTH)
            assert "<script>" not in page.text
