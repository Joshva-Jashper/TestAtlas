from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from test_execution_results import result_for
from test_runs import AUTH, BODY, make_app

from testatlas.domain.execution import ExecutionEvent
from testatlas.services.evidence_retention import EvidenceRetention


def test_expired_downloads_are_scoped_and_history_remains_intact(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        run_id = client.post("/api/v1/runs", json=BODY, auth=AUTH).json()["run_id"]
        store = app.state.run_plan_store
        plan = store.get(UUID(run_id))
        result, artifact, content = result_for(plan)
        old = datetime.now(UTC) - timedelta(days=40)
        result = result.model_copy(
            update={
                "events": (
                    ExecutionEvent(phase="collecting", occurred_at=old - timedelta(minutes=1)),
                )
            }
        )
        store.save_execution(result, ((artifact, content),))
        with store._connect() as db:
            db.execute("UPDATE evidence_retention_clocks SET saved_at=%s", (old.isoformat(),))
        base = f"/api/v1/runs/{run_id}/executions/{result.attempt_id}"
        status = base + "/evidence-status"
        download = base + "/artifacts/" + artifact.artifact_id
        assert client.get(status).status_code == 401
        before = client.get(status, auth=AUTH)
        assert before.json()["status"] == "not_purged"
        assert before.headers["cache-control"] == "no-store"
        assert client.get(download, auth=AUTH).content == content
        snapshot = client.get(f"/api/v1/runs/{run_id}/executions/latest", auth=AUTH).json()
        retention = EvidenceRetention(store)
        preview = retention.preview(result.attempt_id)
        retention.apply(result.attempt_id, preview["proof_digest"])
        expired = client.get(download, auth=AUTH)
        assert expired.status_code == 410 and "expired under retention" in expired.text
        assert expired.headers["cache-control"] == "no-store"
        after = client.get(status, auth=AUTH).json()
        assert after["status"] == "purged" and after["purge"]["artifact_count"] == 1
        assert client.get(status.replace(run_id, str(uuid4())), auth=AUTH).status_code == 404
        assert (
            client.get(download.replace(artifact.artifact_id, "b" * 32), auth=AUTH).status_code
            == 404
        )
        assert client.get(download).status_code == 401
        assert client.get(f"/api/v1/runs/{run_id}/executions/latest", auth=AUTH).json() == snapshot
        page = client.get(f"/dashboard/runs/{run_id}", auth=AUTH).text
        assert "Evidence files expired under retention" in page
        assert "Actual HTTP status: 500" in page
        assert artifact.relative_path in page
        assert (
            client.get(base + "/evidence-status", auth=AUTH).json()["purge"]["proof_digest"]
            == preview["proof_digest"]
        )
