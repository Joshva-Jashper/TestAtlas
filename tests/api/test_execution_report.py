"""Owner-only offline reports preserve scoped results without evidence or input export."""

import sqlite3
from hashlib import sha256
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_evidence_links import configured, saved
from test_execution_comparisons_api import prepare
from test_runs import AUTH, make_app

from testatlas.services.evidence_retention import EvidenceRetention
from testatlas.services.execution_report import execution_report
from testatlas.services.failure_explanations import explanation_digest


def url(plan, attempt):
    return f"/api/v1/runs/{plan.run_id}/executions/{attempt.attempt_id}/report"


def test_authenticated_exact_attempt_attachment_and_dashboard_links(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        plan, attempts = prepare(client)
        path = url(plan, attempts[0])
        assert client.get(path).status_code == 401
        before = sha256(client.app.state.run_plan_store.path.read_bytes()).hexdigest()
        response = client.get(path, auth=AUTH)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["content-disposition"] == (
            f'attachment; filename="testatlas-{plan.run_id}-{attempts[0].attempt_id}.html"'
        )
        assert "default-src 'none'" in response.headers["content-security-policy"]
        assert 'http-equiv="Content-Security-Policy"' in response.text
        assert "<script" not in response.text and "<link" not in response.text
        assert str(attempts[0].attempt_id) in response.text
        assert str(attempts[-1].attempt_id) not in response.text
        assert explanation_digest(plan, attempts[0]) in response.text
        assert "succeeded" in response.text and "image/png" in response.text
        assert attempts[0].artifacts[0].sha256 in response.text
        assert "PNG" not in response.text
        assert "test input values" in response.text or "input values" in response.text
        for page, selected in (
            (f"/dashboard/runs/{plan.run_id}", attempts[-1]),
            (f"/dashboard/runs/{plan.run_id}/executions/{attempts[0].attempt_id}", attempts[0]),
        ):
            html = client.get(page, auth=AUTH).text
            assert "Download execution report" in html
            assert f'download="testatlas-{plan.run_id}-{selected.attempt_id}.html"' in html
        assert sha256(client.app.state.run_plan_store.path.read_bytes()).hexdigest() == before
        missing = path.replace(str(attempts[0].attempt_id), str(uuid4()))
        assert client.get(missing, auth=AUTH).status_code == 404
        missing = path.replace(str(plan.run_id), str(uuid4()))
        assert client.get(missing, auth=AUTH).status_code == 404


@pytest.mark.parametrize("status", ["running", "blocked", "cancelled", "timed_out", "failed"])
def test_unrecorded_outcomes_never_pass_and_cleanup_hold_survives(tmp_path, status):
    with TestClient(make_app(tmp_path)) as client:
        plan, attempts = prepare(client)
        attempt = attempts[0].model_copy(
            update={
                "attempt_id": uuid4(),
                "status": status,
                "reason_code": None if status == "running" else "interrupted",
                "outcomes": (),
                "artifacts": (),
                "cleanup_confirmed": False,
            }
        )
        store = client.app.state.run_plan_store
        store.save_execution(attempt)
        data = execution_report(store.path, plan.run_id, attempt.attempt_id)
        assert data["counts"] == {"passed": 0, "failed": 0, "skipped": 0, "not recorded": 2}
        assert data["identity"]["Container cleanup confirmed"] is False
        assert data["identity"]["Safety hold"] is (status != "running")
        assert all(case["Recorded outcome"] == "not recorded" for case in data["cases"])
        assert client.get(url(plan, attempt), auth=AUTH).status_code == 200


def test_metadata_escaped_inputs_and_grants_omitted_without_blob_reads(tmp_path, monkeypatch):
    app = configured(tmp_path)
    with TestClient(app) as client:
        store, attempt, artifact, content, path = saved(client, app)
        plan = store.get(attempt.run_id)
        marker = '<script src="https://example.invalid/pwn.js">alert(1)</script>'
        private = plan.model_copy(
            update={
                "run_id": uuid4(),
                "repository_access": "private",
                "tests": tuple(
                    test.model_copy(
                        update={
                            "title": marker,
                            "expectation": "literal-expectation-secret",
                            **(
                                {
                                    "header_params": {"x-api-version": "header-secret"},
                                }
                                if test.kind == "api"
                                else {}
                            ),
                        }
                    )
                    for test in plan.tests
                ),
            }
        )
        store.save(private)
        restricted = attempt.model_copy(
            update={"run_id": private.run_id, "attempt_id": uuid4(), "restricted_evidence": True}
        )
        store.save_execution(restricted)
        grant = client.post(path + "/link", auth=AUTH, json={}).json()["download_url"]
        statements = []
        connect = sqlite3.connect

        def observed(*args, **kwargs):
            db = connect(*args, **kwargs)
            db.set_trace_callback(statements.append)
            return db

        monkeypatch.setattr(sqlite3, "connect", observed)
        response = client.get(url(private, restricted), auth=AUTH)
        assert response.status_code == 200
        assert "&lt;script" in response.text and marker not in response.text
        assert "private" in response.text and "Restricted evidence</dt><dd>true" in response.text
        for omitted in (
            "literal-expectation-secret",
            "header-secret",
            grant,
            content.decode(),
            "grant=",
            AUTH[1],
        ):
            assert omitted not in response.text
        assert all(
            "FROM evidence " not in query and "artifact_links" not in query for query in statements
        )
        assert not any(
            query.startswith(("INSERT", "UPDATE", "DELETE", "CREATE")) for query in statements
        )


def test_purged_inventory_remains_metadata_only(tmp_path):
    app = configured(tmp_path)
    with TestClient(app) as client:
        store, attempt, artifact, content, _ = saved(client, app)
        plan = store.get(attempt.run_id)
        retention = EvidenceRetention(store)
        preview = retention.preview(attempt.attempt_id, minimum_age_days=30)
        retention.apply(
            attempt.attempt_id, minimum_age_days=30, expected_digest=preview["proof_digest"]
        )
        response = client.get(url(plan, attempt), auth=AUTH)
        assert response.status_code == 200
        assert "purged" in response.text and artifact.sha256 in response.text
        assert content.decode() not in response.text


def test_mismatch_and_unavailable_database_fail_closed_without_recreation(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        plan, attempts = prepare(client)
        store = client.app.state.run_plan_store
        path = url(plan, attempts[0])
        wrong = attempts[0].model_copy(update={"attempt_id": uuid4()})
        with store._connect() as db:
            db.execute(
                "UPDATE executions SET payload=? WHERE id=?",
                (wrong.model_dump_json(), str(attempts[0].attempt_id)),
            )
        assert client.get(path, auth=AUTH).status_code == 409
        store.path.unlink()
        response = client.get(path, auth=AUTH)
        assert response.status_code == 503
        assert not store.path.exists()
        assert str(store.path) not in response.text


def test_failed_and_skipped_observations_and_stored_expectation_mismatch(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        plan, attempts = prepare(client)
        store = client.app.state.run_plan_store
        failed = attempts[-1]
        data = execution_report(store.path, plan.run_id, failed.attempt_id)
        assert data["counts"]["failed"] == 1
        assert any("Observed HTTP 500" in case["Observation"] for case in data["cases"])
        skipped = failed.model_copy(
            update={
                "attempt_id": uuid4(),
                "outcomes": tuple(
                    outcome.model_copy(update={"status": "skipped"}) for outcome in failed.outcomes
                ),
            }
        )
        store.save_execution(skipped)
        assert execution_report(store.path, plan.run_id, skipped.attempt_id)["counts"] == {
            "passed": 0,
            "failed": 0,
            "skipped": 2,
            "not recorded": 0,
        }
        wrong = failed.model_copy(
            update={
                "attempt_id": uuid4(),
                "outcomes": (
                    failed.outcomes[0].model_copy(update={"expected_http_status": 201}),
                    *failed.outcomes[1:],
                ),
            }
        )
        store.save_execution(wrong)
        assert client.get(url(plan, wrong), auth=AUTH).status_code == 409
