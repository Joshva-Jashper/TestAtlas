import base64
import hashlib
import io
import json
import zipfile
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from test_source_plans import AUTH, app, prepare, source_handler

from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
from testatlas.domain.execution import TestOutcome as Outcome


def test_api_workflow_intake_review_export_and_failure_dashboard(tmp_path, monkeypatch):
    import test_source_plans

    contract = (Path(__file__).parents[2] / "examples/testatlas.api.json").read_bytes()

    def handle(request):
        if "/git/trees/" in request.url.path:
            data = source_handler(request).json()
            data["tree"].append({"path": "testatlas.api.json", "mode": "100644", "type": "blob"})
            return httpx.Response(200, json=data)
        if request.url.path.endswith("/contents/testatlas.api.json"):
            return httpx.Response(
                200,
                json={
                    "type": "file",
                    "path": "testatlas.api.json",
                    "encoding": "base64",
                    "content": base64.b64encode(contract).decode(),
                    "sha": hashlib.sha1(
                        b"blob " + str(len(contract)).encode() + b"\0" + contract,
                        usedforsecurity=False,
                    ).hexdigest(),
                },
            )
        return source_handler(request)

    monkeypatch.setattr(test_source_plans, "source_handler", handle)
    with TestClient(app(tmp_path)) as client:
        root, analysis = prepare(client)
        preview = client.get(root + "/compilation", auth=AUTH).json()
        case = next(case for case in preview["cases"] if case["test"].get("api_workflow"))
        assert case["supported"]
        page = client.get(root.replace("/api/v1", "/dashboard"), auth=AUTH)
        assert (
            "Mutates disposable test data" in page.text
            and "mutation/cleanup side effects" in page.text
        )
        body = {
            "analysis_id": preview["analysis_id"],
            "proposal_digest": preview["proposal_digest"],
            "case_ids": [case["case_id"]],
            "reviewed": False,
        }
        assert client.post(root + "/compile", auth=AUTH, json=body).status_code == 422
        response = client.post(root + "/compile", auth=AUTH, json={**body, "reviewed": True})
        assert response.status_code == 201
        run = response.json()
        assert run["tests"][0]["api_workflow"]["steps"][0]["method"] == "POST"
        new_root = "/api/v1/runs/" + run["run_id"]
        with zipfile.ZipFile(
            io.BytesIO(client.get(new_root + "/bundle", auth=AUTH).content)
        ) as archive:
            assert json.loads(archive.read("plan.json"))["tests"][0]["api_workflow"]["cleanup"][
                "expected_statuses"
            ] == [204, 404]
        outcome = Outcome(
            test_id=run["tests"][0]["test_id"],
            status="failed",
            duration_ms=15,
            actual_http_status=201,
            expected_http_status=201,
            api_steps_completed=1,
            api_failed_step="step:2:GET:json",
            api_last_http_status=200,
            api_cleanup_status="passed",
            api_cleanup_http_status=204,
            error_code="assertion_failed",
        )
        attempt = ExecutionAttempt(
            attempt_id=analysis.analysis_id,
            run_id=run["run_id"],
            commit_sha=analysis.commit_sha,
            status="failed",
            reason_code="tests_not_passed",
            cleanup_confirmed=True,
            events=(ExecutionEvent(phase="collecting"),),
            outcomes=(outcome,),
        )
        client.app.state.run_plan_store.save_execution(attempt)
        page = client.get(new_root.replace("/api/v1", "/dashboard"), auth=AUTH)
        assert "API workflow failure: step:2:GET:json" in page.text
        assert "Resource cleanup response: passed (HTTP 204)" in page.text
        explanation = client.get(
            new_root + f"/executions/{attempt.attempt_id}/explanation", auth=AUTH
        ).json()["report"]
        assert "step:2:GET:json" in explanation["cases"][0]["summary"]
        assert not explanation["safety_hold"]
