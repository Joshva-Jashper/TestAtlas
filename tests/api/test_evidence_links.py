from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from test_execution_results import result_for
from test_runs import AUTH, BODY, handler

from testatlas.config import Settings
from testatlas.domain.execution import ExecutionEvent
from testatlas.main import create_app
from testatlas.services.evidence_retention import EvidenceRetention

KEY = "signing-only-fixture-" + "s" * 32


def configured(tmp_path, enabled=True):
    return create_app(
        settings=Settings(
            run_access_token=AUTH[1],
            artifact_link_secret=KEY if enabled else None,
            run_database_path=tmp_path / "runs.sqlite3",
        ),
        github_transport=httpx.MockTransport(handler),
    )


def saved(client, app):
    run_id = client.post("/api/v1/runs", json=BODY, auth=AUTH).json()["run_id"]
    store = app.state.run_plan_store
    plan = store.get(UUID(run_id))
    result, artifact, content = result_for(plan)
    old = datetime.now(UTC) - timedelta(days=40)
    result = result.model_copy(
        update={
            "events": (ExecutionEvent(phase="collecting", occurred_at=old - timedelta(minutes=1)),)
        }
    )
    store.save_execution(result, ((artifact, content),))
    with store._connect() as db:
        db.execute("UPDATE evidence_retention_clocks SET saved_at=?", (old.isoformat(),))
    base = f"/api/v1/runs/{run_id}/executions/{result.attempt_id}/artifacts/{artifact.artifact_id}"
    return store, result, artifact, content, base


def token_from(response):
    assert response.status_code == 200, response.text
    link = response.json()["download_url"]
    parsed = urlsplit(link)
    assert parsed.path == "/evidence-download" and not parsed.query and not parsed.netloc
    return parsed.fragment.removeprefix("grant=")


def test_issuance_is_owner_only_and_redemption_requires_a_scoped_capability(tmp_path):
    app = configured(tmp_path)
    with TestClient(app) as client:
        store, result, artifact, content, path = saved(client, app)
        assert client.post(path + "/link", json={}).status_code == 401
        assert (
            client.post(
                path + "/link", json={}, auth=AUTH, headers={"Origin": "https://outside.example"}
            ).status_code
            == 403
        )
        response = client.post(path + "/link", json={}, auth=AUTH)
        token = token_from(response)
        assert response.json()["lifetime_seconds"] == 120
        assert response.headers["cache-control"] == "no-store"
        assert KEY not in response.text and AUTH[1] not in response.text
        assert client.post("/api/v1/evidence-downloads").status_code == 401
        assert client.post("/api/v1/evidence-downloads", auth=AUTH).status_code == 401
        download = client.post(
            "/api/v1/evidence-downloads", headers={"Authorization": "Bearer " + token}
        )
        assert download.status_code == 200 and download.content == content
        assert download.headers["cache-control"] == "no-store"
        assert download.headers["referrer-policy"] == "no-referrer"
        assert "sandbox" in download.headers["content-security-policy"]
        assert (
            client.get(path).status_code == 401
        )  # Grant does not unlock the ordinary private API.
        assert client.get(path, auth=AUTH).content == content
        for wrong in (
            path.replace(str(result.run_id), str(uuid4())),
            path.replace(artifact.artifact_id, "b" * 32),
        ):
            assert client.post(wrong + "/link", json={}, auth=AUTH).status_code == 404
        assert (
            client.post(
                "/api/v1/evidence-downloads",
                headers={"Authorization": "Bearer " + token, "Origin": "https://outside.example"},
            ).status_code
            == 403
        )
        assert store.get_execution(result.run_id, result.attempt_id) == result


@pytest.mark.parametrize("ttl", [29, 301, True, "120", None])
def test_lifetime_validation_does_not_echo_input(tmp_path, ttl):
    app = configured(tmp_path)
    with TestClient(app) as client:
        *_, path = saved(client, app)
        response = client.post(
            path + "/link", json={"lifetime_seconds": ttl, "private-key-input": "secret"}, auth=AUTH
        )
        assert response.status_code == 422 and "private-key-input" not in response.text


def test_expiry_metadata_changes_purge_and_corruption_are_enforced(tmp_path):
    app = configured(tmp_path)
    with TestClient(app) as client:
        store, result, artifact, content, path = saved(client, app)
        clock = [1000]
        app.state.artifact_grants.clock = lambda: clock[0]
        token = token_from(client.post(path + "/link", json={"lifetime_seconds": 30}, auth=AUTH))

        def redeem(value=token):
            return client.post(
                "/api/v1/evidence-downloads", headers={"Authorization": "Bearer " + value}
            )

        clock[0] = 1030
        assert redeem().status_code == 401
        clock[0] = 1000
        assert redeem().status_code == 200
        data = result.model_dump(mode="json")
        data["artifacts"][0]["relative_path"] = "changed.json"
        with store._connect() as db:
            import json

            db.execute(
                "UPDATE executions SET payload=? WHERE id=?",
                (json.dumps(data), str(result.attempt_id)),
            )
        assert redeem().status_code == 401
        with store._connect() as db:
            db.execute(
                "UPDATE executions SET payload=? WHERE id=?",
                (result.model_dump_json(), str(result.attempt_id)),
            )
            db.execute("UPDATE evidence SET content=?", (b"x" * len(content),))
        assert redeem().status_code == 502
        assert client.post(path + "/link", json={}, auth=AUTH).status_code == 502
        with store._connect() as db:
            db.execute("UPDATE evidence SET content=?", (content,))
        retention = EvidenceRetention(store)
        preview = retention.preview(result.attempt_id)
        retention.apply(result.attempt_id, preview["proof_digest"])
        assert redeem().status_code == 410
        assert client.post(path + "/link", json={}, auth=AUTH).status_code == 410
        assert token not in redeem().text


def test_disabled_links_and_static_bridge_fail_closed(tmp_path):
    app = configured(tmp_path, enabled=False)
    with TestClient(app) as client:
        *_, path = saved(client, app)
        assert client.post(path + "/link", json={}, auth=AUTH).status_code == 503
        assert (
            client.post(
                "/api/v1/evidence-downloads", headers={"Authorization": "Bearer fake"}
            ).status_code
            == 503
        )
        page = client.get("/evidence-download")
        assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
        assert "script-src 'sha256-" in page.headers["content-security-policy"]
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
        assert "localStorage" not in page.text and "sessionStorage" not in page.text
