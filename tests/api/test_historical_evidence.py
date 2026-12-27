"""Historical controls and retention observations stay bound to exact attempts."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from pg_fixtures import dump_store
from test_evidence_links import configured
from test_execution_comparisons_api import prepare
from test_runs import AUTH

from testatlas.services.evidence_retention import EvidenceRetention


@pytest.mark.parametrize(
    "current_purged,baseline_purged", [(False, False), (True, False), (False, True), (True, True)]
)
def test_comparisons_label_expiry_per_attempt_and_keep_observations(
    tmp_path, current_purged, baseline_purged
):
    app = configured(tmp_path)
    with TestClient(app) as client:
        plan, attempts = prepare(client)
        store = app.state.run_plan_store
        current, baseline = attempts[-1], attempts[0]
        comparison = f"/api/v1/runs/{plan.run_id}/executions/{current.attempt_id}/comparison"
        query = {"baseline_attempt_id": str(baseline.attempt_id)}
        original = client.get(comparison, params=query, auth=AUTH).json()
        old = datetime.now(UTC) - timedelta(days=40)
        with store._connect() as db:
            db.execute("UPDATE evidence_retention_clocks SET saved_at=%s", (old.isoformat(),))
        retention = EvidenceRetention(store)
        for attempt, purged in ((current, current_purged), (baseline, baseline_purged)):
            if purged:
                retention.apply(
                    attempt.attempt_id, retention.preview(attempt.attempt_id)["proof_digest"]
                )
        before = sha256(dump_store(store)).hexdigest()
        path = f"/dashboard/runs/{plan.run_id}/executions/{current.attempt_id}"
        assert client.get(path).status_code == 401
        response = client.get(path, params=query, auth=AUTH)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert response.headers["referrer-policy"] == "no-referrer"
        html = response.text
        assert "New failure: 1" in html
        assert ("Baseline evidence files expired" in html) == baseline_purged
        assert ("data-evidence-issue" in html) != current_purged
        assert current.artifacts[0].sha256 in html
        for attempt, purged in ((current, current_purged), (baseline, baseline_purged)):
            download = (
                f"/api/v1/runs/{plan.run_id}/executions/{attempt.attempt_id}/artifacts/"
                f"{attempt.artifacts[0].artifact_id}"
            )
            # Both attempts deliberately reuse the same artifact ID.
            assert (f'href="{download}"' in html) != purged
            assert client.get(download, auth=AUTH).status_code == (410 if purged else 200)
            assert store.get_execution(plan.run_id, attempt.attempt_id) == attempt
        assert client.get(comparison, params=query, auth=AUTH).json() == original
        assert sha256(dump_store(store)).hexdigest() == before


def test_older_snapshot_controls_never_target_latest_attempt_or_unrelated_run(tmp_path):
    app = configured(tmp_path)
    with TestClient(app) as client:
        plan, attempts = prepare(client)
        previous, latest = attempts[0], attempts[-1]
        path = f"/dashboard/runs/{plan.run_id}/executions/{previous.attempt_id}"
        root = (
            f"/api/v1/runs/{plan.run_id}/executions/{previous.attempt_id}/artifacts/"
            f"{previous.artifacts[0].artifact_id}"
        )
        html = client.get(path, auth=AUTH).text
        assert f'data-artifact-root="{root}"' in html
        assert str(latest.attempt_id) not in html
        assert "data-evidence-issue" in html
        app.state.artifact_grants = None
        disabled = client.get(path, auth=AUTH).text
        assert "data-evidence-issue" not in disabled
        assert "signing is not configured" in disabled and "data-link-history" in disabled
        assert (
            client.get(path.replace(str(plan.run_id), str(uuid4())), auth=AUTH).status_code == 404
        )
        assert not app.state.execution_service.tasks


def test_retention_read_failure_does_not_claim_evidence_is_available(tmp_path, monkeypatch):
    app = configured(tmp_path)
    with TestClient(app) as client:
        plan, attempts = prepare(client)
        marker = "private-retention-path-and-value"

        def reject(*args):
            raise psycopg.OperationalError(marker)

        monkeypatch.setattr(app.state.run_plan_store, "artifact_purge", reject)
        response = client.get(
            f"/dashboard/runs/{plan.run_id}/executions/{attempts[0].attempt_id}", auth=AUTH
        )
        assert response.status_code == 503 and marker not in response.text
        assert "Evidence retention status unavailable" in response.text
        assert response.headers["cache-control"] == "no-store"
