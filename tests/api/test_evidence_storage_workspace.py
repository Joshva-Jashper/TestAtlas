import hashlib
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from test_execution_results import result_for
from test_runs import AUTH, BODY, make_app

from testatlas.services.evidence_storage import EvidenceStorage

PAGE = "/dashboard/storage"
API = "/api/v1/evidence-storage"
MIB = 1024**2


def test_owner_page_has_exact_policy_values_and_never_mutates_on_get(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        assert client.get(PAGE).status_code == 401
        assert client.get(PAGE, auth=("testatlas", "wrong")).status_code == 401
        store = app.state.run_plan_store
        EvidenceStorage(store).update(MIB + 1, 0)
        before = hashlib.sha256(store.path.read_bytes()).hexdigest()
        page = client.get(PAGE, auth=AUTH)
        assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
        assert page.headers["referrer-policy"] == "no-referrer"
        assert 'data-storage-policy data-revision="1"' in page.text
        assert f'value="{MIB + 1}"' in page.text
        assert 'name="reviewed" required' in page.text and "Apply storage limit" in page.text
        assert "Changing a limit never deletes saved files" in page.text
        assert f'href="{PAGE}" aria-current="page"' in page.text
        assert str(store.path) not in page.text and AUTH[1] not in page.text
        assert hashlib.sha256(store.path.read_bytes()).hexdigest() == before
        assert client.get(API, auth=AUTH).json()["limit_bytes"] == MIB + 1


def test_limit_below_usage_keeps_outcomes_and_verified_evidence_downloadable(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        saved = client.post("/api/v1/runs", auth=AUTH, json=BODY).json()
        store = app.state.run_plan_store
        plan = store.get(UUID(saved["run_id"]))
        result, artifact, body = result_for(plan)
        body += b" " * (2 * MIB - len(body))
        artifact = artifact.model_copy(
            update={"size_bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}
        )
        result = result.model_copy(update={"artifacts": (artifact,)})
        store.save_execution(result, ((artifact, body),))
        response = client.post(API, auth=AUTH, json={"limit_bytes": MIB, "expected_revision": 0})
        assert response.status_code == 200 and response.json()["over_limit"]
        page = client.get(PAGE, auth=AUTH)
        assert page.status_code == 200 and "Evidence capacity needs attention" in page.text
        assert "2.00 MiB" in page.text and "1.00 MiB" in page.text
        assert store.latest_execution(plan.run_id) == result
        download = (
            f"/api/v1/runs/{plan.run_id}/executions/{result.attempt_id}/artifacts/"
            f"{artifact.artifact_id}"
        )
        assert client.get(download, auth=AUTH).content == body
        assert (
            client.post(
                API, auth=AUTH, json={"limit_bytes": 3 * MIB, "expected_revision": 0}
            ).status_code
            == 409
        )
        assert client.get(API, auth=AUTH).json()["revision"] == 1
        with store._connect() as db:
            assert db.execute("SELECT length(content) FROM evidence").fetchone()[0] == 2 * MIB


@pytest.mark.parametrize("damage", ["missing", "invalid"])
def test_unavailable_storage_page_does_not_create_or_repair_policy(tmp_path, damage):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        store = app.state.run_plan_store
        if damage == "missing":
            store.path.unlink()
        else:
            with store._connect() as db:
                db.execute("UPDATE evidence_storage_policy SET limit_bytes='private-invalid-value'")
        response = client.get(PAGE, auth=AUTH)
        assert (
            response.status_code == 503 and "Evidence storage status unavailable" in response.text
        )
        assert str(store.path) not in response.text and "private-invalid-value" not in response.text
        if damage == "missing":
            assert not store.path.exists()
        else:
            with store._connect() as db:
                assert (
                    db.execute("SELECT limit_bytes FROM evidence_storage_policy").fetchone()[0]
                    == "private-invalid-value"
                )
