import base64
import hashlib
import io
import json
import zipfile
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from test_source_plans import AUTH, app, prepare, source_handler

from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent
from testatlas.domain.execution import TestOutcome as Outcome


@pytest.mark.parametrize("ordered,checked_state", [(False, False), (True, False), (False, True)])
def test_ui_contract_intake_review_compile_export_and_observed_failure_dashboard(
    tmp_path, monkeypatch, ordered, checked_state
):
    import test_source_plans

    filename = "testatlas.journey.ui.json" if ordered else "testatlas.ui.json"
    contract = (Path(__file__).parents[2] / "examples" / filename).read_bytes()
    if checked_state:
        document = json.loads(contract)
        document["flows"][0]["assertions"].append(
            {
                "assertion": "checked",
                "checked": False,
                "locator": {"by": "role", "role": "checkbox", "name": "Agree"},
            }
        )
        contract = json.dumps(document).encode()

    def handler(request):
        if "/git/trees/" in request.url.path:
            data = source_handler(request).json()
            data["tree"].append({"path": "testatlas.ui.json", "mode": "100644", "type": "blob"})
            return httpx.Response(200, json=data)
        if request.url.path.endswith("/contents/testatlas.ui.json"):
            return httpx.Response(
                200,
                json={
                    "type": "file",
                    "path": "testatlas.ui.json",
                    "encoding": "base64",
                    "content": base64.b64encode(contract).decode(),
                    "sha": hashlib.sha1(
                        b"blob " + str(len(contract)).encode() + b"\0" + contract,
                        usedforsecurity=False,
                    ).hexdigest(),
                },
            )
        return source_handler(request)

    monkeypatch.setattr(test_source_plans, "source_handler", handler)
    with TestClient(app(tmp_path)) as client:
        root, analysis = prepare(client)
        preview = client.get(root + "/compilation", auth=AUTH).json()
        case = next(c for c in preview["cases"] if c["test"]["kind"] == "ui")
        body = {
            "analysis_id": preview["analysis_id"],
            "proposal_digest": preview["proposal_digest"],
            "case_ids": [case["case_id"]],
            "reviewed": True,
        }
        page = client.get(root.replace("/api/v1", "/dashboard"), auth=AUTH)
        assert '"action": "fill"' in page.text.replace("&quot;", '"')
        assert "Synthetic public test data only" in page.text
        response = client.post(root + "/compile", json=body, auth=AUTH)
        assert response.status_code == 201, response.text
        run = response.json()
        assert run["tests"][0]["ui_flow"]["id"] == ("profile" if ordered else "greeting")
        new_root = "/api/v1/runs/" + run["run_id"]
        with zipfile.ZipFile(
            io.BytesIO(client.get(new_root + "/bundle", auth=AUTH).content)
        ) as archive:
            flow = json.loads(archive.read("plan.json"))["tests"][0]["ui_flow"]
            assert (flow["steps"][1] if ordered else flow["actions"][0])["value"] == "Tester"
            if checked_state:
                assert flow["assertions"][-1]["checked"] is False
        failed_step = "step:5:text" if ordered else "assertion:2:text"
        outcome = Outcome(
            test_id=run["tests"][0]["test_id"],
            status="failed",
            actual_http_status=200,
            body_visible=True,
            duration_ms=1,
            error_code="assertion_failed",
            ui_actions_completed=2 if ordered else 4,
            ui_assertions_passed=2 if ordered else 1,
            ui_steps_completed=4 if ordered else 0,
            ui_failed_step=failed_step,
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
        assert f"UI failure: {failed_step}" in page.text
        if ordered:
            assert "Journey steps completed: 4" in page.text
            explanation = client.get(
                new_root + f"/executions/{attempt.attempt_id}/explanation", auth=AUTH
            ).json()["report"]
            assert "step:5:text" in explanation["cases"][0]["summary"]
            assert explanation["cases"][0]["category"] != "runner_metadata_mismatch"
        else:
            assert "UI actions completed: 4" in page.text and "UI assertions passed: 1" in page.text
        assert "Expected (documented)" in page.text
