from hashlib import sha256
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_runs import AUTH, BODY, make_app

from testatlas.domain.dom_discovery import DomControl, DomPageReport
from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent, StoredArtifact
from testatlas.domain.execution import TestOutcome as Outcome
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.domain.ui_flow import UiLocator


def create_discovery(client):
    original = client.post("/api/v1/runs", json=BODY, auth=AUTH).json()
    root = "/api/v1/runs/" + original["run_id"]
    response = client.post(root + "/browser-discovery", auth=AUTH, json={"paths": ["/"]})
    assert response.status_code == 201, response.text
    plan = SavedRunPlan.model_validate(response.json())
    return "/api/v1/runs/" + str(plan.run_id), plan


def save_browser_observation(client, plan, selecting=False, checking=False, grouped=False):
    attempt_id = uuid4()
    case = plan.tests[0]
    report = DomPageReport(
        profile="live-dom-control-v3"
        if checking
        else "live-dom-control-v2"
        if selecting
        else "live-dom-input-v1",
        run_id=plan.run_id,
        attempt_id=attempt_id,
        commit_sha=plan.inventory.commit_sha,
        test_id=case.test_id,
        path=case.path,
        total_controls=1,
        scanned_controls=1,
        excluded_controls=0,
        omitted_controls=0,
        controls=(
            DomControl(
                input_type="checkbox" if checking else "select" if selecting else "text",
                locator=UiLocator(by="label", name="Browser-only field"),
                **(
                    {"initial_checked": False}
                    if checking
                    else {"option_value": "in"}
                    if selecting
                    else {}
                ),
            ),
        ),
    )
    if grouped:
        from testatlas.domain.dom_discovery import DomForm

        report = report.model_copy(
            update={
                "profile": "live-dom-control-v4",
                "total_controls": 2,
                "scanned_controls": 2,
                "controls": (
                    DomControl(input_type="text", locator=UiLocator(by="label", name="Name")),
                    DomControl(input_type="email", locator=UiLocator(by="label", name="Email")),
                ),
                "forms": (DomForm(control_indices=(0, 1)),),
            }
        )
    body = report.model_dump_json().encode()
    path = f"{case.test_id}/dom.json"
    metadata = StoredArtifact(
        artifact_id=sha256(path.encode()).hexdigest()[:32],
        relative_path=path,
        media_type="application/json",
        size_bytes=len(body),
        sha256=sha256(body).hexdigest(),
    )
    attempt = ExecutionAttempt(
        attempt_id=attempt_id,
        run_id=plan.run_id,
        commit_sha=plan.inventory.commit_sha,
        status="succeeded",
        cleanup_confirmed=True,
        events=(ExecutionEvent(phase="collecting"),),
        outcomes=(
            Outcome(
                test_id=case.test_id,
                status="passed",
                actual_http_status=200,
                body_visible=True,
                dom_controls_found=len(report.controls),
                duration_ms=100,
            ),
        ),
        artifacts=(metadata,),
    )
    client.app.state.run_plan_store.save_execution(attempt, ((metadata, body),))
    return attempt


@pytest.mark.parametrize(
    "selecting,checking,grouped",
    [(False, False, False), (True, False, False), (False, True, False), (False, False, True)],
)
def test_inspection_creation_import_compilation_and_private_observations(
    tmp_path, selecting, checking, grouped
):
    with TestClient(make_app(tmp_path)) as client:
        root, plan = create_discovery(client)
        assert plan.suite_kind == "discovery" and plan.discovery_origin is not None
        assert (
            client.post(
                root + "/browser-candidates", auth=AUTH, json={"attempt_id": str(uuid4())}
            ).status_code
            == 404
        )
        page = client.get(root.replace("/api/v1", "/dashboard"), auth=AUTH)
        assert "Inspection pages are not functional tests" in page.text
        attempt = save_browser_observation(client, plan, selecting, checking, grouped)
        page = client.get(root.replace("/api/v1", "/dashboard"), auth=AUTH)
        assert (
            "Browser inspection: succeeded" in page.text
            and "Test execution: succeeded" not in page.text
        )
        assert "Draft tests from browser evidence" in page.text
        response = client.post(
            root + "/browser-candidates", auth=AUTH, json={"attempt_id": str(attempt.attempt_id)}
        )
        assert response.status_code == 201, response.text
        analysis = response.json()
        flow = analysis["facts"][0]["ui_flow"]
        if grouped:
            assert len(flow["steps"]) == 6 and flow["steps"][-1]["assertion"] == "value"
        elif checking:
            assert len(flow["steps"]) == 5 and flow["steps"][0]["checked"] is False
        else:
            assert flow["actions"][0]["value"] == ("in" if selecting else "TestAtlas sample")
        artifact = analysis["evidence"][0]["source_url"]
        assert client.get(artifact).status_code == 401
        assert client.get(artifact, auth=AUTH).status_code == 200
        batch = client.get(root + "/candidates", auth=AUTH).json()
        assert batch["proposals"][0]["expectation_basis"] == "assumption"
        preview = client.get(root + "/compilation", auth=AUTH).json()
        result = client.post(
            root + "/compile",
            auth=AUTH,
            json={
                "analysis_id": preview["analysis_id"],
                "proposal_digest": preview["proposal_digest"],
                "case_ids": [preview["cases"][0]["case_id"]],
                "reviewed": True,
            },
        )
        assert result.status_code == 201, result.text
        assert result.json()["suite_kind"] == "interaction"
        assert result.json()["tests"][0]["provenance"]["source_url"] == artifact
    with TestClient(make_app(tmp_path)) as client:
        assert client.get(root + "/analysis", auth=AUTH).json() == analysis


@pytest.mark.parametrize(
    "body",
    [
        {"paths": ["https://external.test"]},
        {"paths": ["/../private"]},
        {"paths": ["/a", "/b", "/c", "/d"]},
        {"javascript": "never"},
    ],
)
def test_discovery_requires_auth_and_bounded_paths(tmp_path, body):
    with TestClient(make_app(tmp_path)) as client:
        original = client.post("/api/v1/runs", json=BODY, auth=AUTH).json()
        route = "/api/v1/runs/" + original["run_id"] + "/browser-discovery"
        assert client.post(route, json=body).status_code == 401
        assert client.post(route, auth=AUTH, json=body).status_code == 422
        assert len(client.get("/api/v1/runs", auth=AUTH).json()) == 1
        assert (
            client.post(
                route, auth=AUTH, json={"paths": ["/"]}, headers={"Origin": "https://external.test"}
            ).status_code
            == 403
        )


def test_unconfirmed_or_corrupt_browser_evidence_never_saves_proposals(tmp_path, monkeypatch):
    with TestClient(make_app(tmp_path)) as client:
        root, plan = create_discovery(client)
        attempt = save_browser_observation(client, plan)
        store = client.app.state.run_plan_store
        store.save_execution(
            attempt.model_copy(
                update={
                    "cleanup_confirmed": False,
                    "status": "failed",
                    "reason_code": "cleanup_unconfirmed",
                    "outcomes": (),
                }
            )
        )
        payload = {"attempt_id": str(attempt.attempt_id)}
        assert client.post(root + "/browser-candidates", auth=AUTH, json=payload).status_code == 409
        store.save_execution(attempt)
        monkeypatch.setattr(store, "read_artifact", lambda *args: b"corrupt")
        assert client.post(root + "/browser-candidates", auth=AUTH, json=payload).status_code == 409
        assert client.get(root + "/candidates", auth=AUTH).status_code == 404
