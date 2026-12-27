from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pg_fixtures import dump_store, owner_for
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
            workspace_owner_id=owner_for(tmp_path / "workspace"),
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
        db.execute("UPDATE evidence_retention_clocks SET saved_at=%s", (old.isoformat(),))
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
                "UPDATE executions SET payload=%s WHERE id=%s",
                (json.dumps(data), str(result.attempt_id)),
            )
        assert redeem().status_code == 401
        with store._connect() as db:
            db.execute(
                "UPDATE executions SET payload=%s WHERE id=%s",
                (result.model_dump_json(), str(result.attempt_id)),
            )
            db.execute("UPDATE evidence SET content=%s", (b"x" * len(content),))
        assert redeem().status_code == 502
        assert client.post(path + "/link", json={}, auth=AUTH).status_code == 502
        with store._connect() as db:
            db.execute("UPDATE evidence SET content=%s", (content,))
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


def redeem(client, token):
    return client.post("/api/v1/evidence-downloads", headers={"Authorization": "Bearer " + token})


def test_owner_can_list_and_revoke_one_link_without_affecting_other_links_or_evidence(tmp_path):
    app = configured(tmp_path)
    with TestClient(app) as client:
        store, attempt, artifact, content, path = saved(client, app)
        app.state.artifact_grants.clock = lambda: 1000
        first = client.post(path + "/link", json={}, auth=AUTH)
        second = client.post(path + "/link", json={}, auth=AUTH)
        token, other = token_from(first), token_from(second)
        link_id = first.json()["link_id"]
        endpoint = path + "/links/" + link_id + "/revoke"
        *_, other_path = saved(client, app)
        assert (
            client.post(other_path + "/links/" + link_id + "/revoke", auth=AUTH).status_code == 404
        )
        assert (
            client.get(other_path + "/links", params={"before": link_id}, auth=AUTH).status_code
            == 404
        )
        assert client.get(path + "/links").status_code == 401
        assert client.post(endpoint).status_code == 401
        assert (
            client.post(endpoint, headers={"Authorization": "Bearer " + token}).status_code == 401
        )
        assert (
            client.post(
                endpoint, auth=AUTH, headers={"Origin": "https://outside.example"}
            ).status_code
            == 403
        )
        listing = client.get(path + "/links", auth=AUTH)
        assert listing.status_code == 200 and listing.headers["cache-control"] == "no-store"
        assert {x["link_id"] for x in listing.json()["links"]} == {
            link_id,
            second.json()["link_id"],
        }
        assert all(x["status"] == "active" for x in listing.json()["links"])
        assert token not in listing.text and other not in listing.text and KEY not in listing.text
        assert redeem(client, token).content == content
        revoked = client.post(endpoint, auth=AUTH)
        assert revoked.status_code == 200 and revoked.json()["revoked_at"] == 1000
        assert client.post(endpoint, auth=AUTH).json() == revoked.json()
        assert redeem(client, token).status_code == 401
        assert redeem(client, other).content == content
        assert client.get(path, auth=AUTH).content == content
        assert store.get_execution(attempt.run_id, attempt.attempt_id) == attempt
        assert token.encode() not in dump_store(store) and other.encode() not in dump_store(store)
        assert KEY.encode() not in dump_store(store)
        wrong = endpoint.replace(str(attempt.run_id), str(uuid4()))
        assert client.post(wrong, auth=AUTH).status_code == 404
        wrong = endpoint.replace(artifact.artifact_id, "b" * 32)
        assert client.post(wrong, auth=AUTH).status_code == 404
        assert client.post(path + "/links/" + "b" * 32 + "/revoke", auth=AUTH).status_code == 404


def test_revocation_survives_restart_and_another_service_instance(tmp_path):
    first_app = configured(tmp_path)
    with TestClient(first_app) as first:
        *_, path = saved(first, first_app)
        response = first.post(path + "/link", json={}, auth=AUTH)
        token = token_from(response)
        endpoint = path + "/links/" + response.json()["link_id"] + "/revoke"
        with TestClient(configured(tmp_path)) as second:
            assert redeem(second, token).status_code == 200
            assert second.post(endpoint, auth=AUTH).status_code == 200
            assert redeem(first, token).status_code == 401
    with TestClient(configured(tmp_path)) as restarted:
        assert redeem(restarted, token).status_code == 401
        assert restarted.get(path + "/links", auth=AUTH).json()["links"][0]["status"] == "revoked"


def test_link_history_is_bounded_paginated_and_retained_after_expiry_and_purge(tmp_path):
    app = configured(tmp_path)
    with TestClient(app) as client:
        store, attempt, _, _, path = saved(client, app)
        now = [1000]
        app.state.artifact_grants.clock = lambda: now[0]
        issued = [
            client.post(path + "/link", json={"lifetime_seconds": 30}, auth=AUTH).json()
            for _ in range(52)
        ]
        page = client.get(path + "/links", auth=AUTH).json()
        assert len(page["links"]) == 50 and page["next_before"] is not None
        rest = client.get(path + "/links", params={"before": page["next_before"]}, auth=AUTH).json()
        assert len(rest["links"]) == 2 and rest["next_before"] is None
        ids = [x["link_id"] for x in page["links"] + rest["links"]]
        assert len(set(ids)) == 52 and set(ids) == {x["link_id"] for x in issued}
        assert (
            client.get(path + "/links", params={"before": "f" * 32}, auth=AUTH).status_code == 404
        )
        now[0] = 1030
        assert all(
            x["status"] == "expired" for x in client.get(path + "/links", auth=AUTH).json()["links"]
        )
        retention = EvidenceRetention(store)
        retention.apply(attempt.attempt_id, retention.preview(attempt.attempt_id)["proof_digest"])
        assert client.get(path + "/links", auth=AUTH).status_code == 200
        response = client.post(path + "/links/" + ids[0] + "/revoke", auth=AUTH)
        assert response.status_code == 200
        assert client.get(path, auth=AUTH).status_code == 410


def test_missing_or_altered_registration_fails_closed(tmp_path):
    app = configured(tmp_path)
    with TestClient(app) as client:
        store, _, _, _, path = saved(client, app)
        response = client.post(path + "/link", json={}, auth=AUTH)
        token = token_from(response)
        with store._connect() as db:
            db.execute("UPDATE artifact_links SET claims_sha256=%s", ("0" * 64,))
        assert redeem(client, token).status_code == 401
        with store._connect() as db:
            db.execute("DELETE FROM artifact_links")
        assert redeem(client, token).status_code == 401
        assert client.get(path, auth=AUTH).status_code == 200


def test_disabled_issuance_keeps_owner_history_and_revocation_available(tmp_path):
    app = configured(tmp_path)
    with TestClient(app) as client:
        *_, path = saved(client, app)
        issued = client.post(path + "/link", json={}, auth=AUTH)
        token = token_from(issued)
    with TestClient(configured(tmp_path, enabled=False)) as disabled:
        assert disabled.get(path + "/links", auth=AUTH).status_code == 200
        assert (
            disabled.post(
                path + "/links/" + issued.json()["link_id"] + "/revoke", auth=AUTH
            ).status_code
            == 200
        )
        assert redeem(disabled, token).status_code == 503
    with TestClient(configured(tmp_path)) as restarted:
        assert redeem(restarted, token).status_code == 401


def test_legacy_links_are_expiry_bounded_but_new_unregistered_links_fail_closed(tmp_path):
    import hmac
    import json

    from testatlas.services.artifact_grants import encode

    app = configured(tmp_path)
    with TestClient(app) as client:
        _, attempt, artifact, content, path = saved(client, app)
        app.state.artifact_grants.clock = lambda: 1000
        current, claims = app.state.artifact_grants.issue(
            attempt.run_id, attempt.attempt_id, artifact
        )
        assert redeem(client, current).status_code == 401
        raw = {**claims.model_dump(mode="json"), "version": 1}
        payload = encode(json.dumps(raw).encode())
        signature = encode(
            hmac.digest(
                KEY.encode(), b"testatlas:artifact-download:v1:" + payload.encode(), "sha256"
            )
        )
        legacy = payload + "." + signature
        assert redeem(client, legacy).content == content
        assert client.get(path + "/links", auth=AUTH).json()["links"] == []
        assert (
            client.post(path + "/links/" + claims.nonce + "/revoke", auth=AUTH).status_code == 404
        )
        app.state.artifact_grants.clock = lambda: 1120
        assert redeem(client, legacy).status_code == 401


def test_failed_issuance_does_not_return_an_untracked_capability(tmp_path, monkeypatch):
    app = configured(tmp_path)
    with TestClient(app) as client:
        *_, path = saved(client, app)

        def fail(claims):
            raise RuntimeError("audit storage unavailable")

        monkeypatch.setattr(app.state.artifact_links, "register", fail)
        with pytest.raises(RuntimeError, match="audit storage unavailable"):
            client.post(path + "/link", json={}, auth=AUTH)
        assert client.get(path + "/links", auth=AUTH).json()["links"] == []


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("purged", [True, False])
def test_dashboard_link_controls_respect_signing_and_retention_without_issuing_links(
    tmp_path, enabled, purged
):
    app = configured(tmp_path, enabled=enabled)
    with TestClient(app) as client:
        store, attempt, artifact, _, root = saved(client, app)
        if purged:
            retention = EvidenceRetention(store)
            retention.apply(
                attempt.attempt_id, retention.preview(attempt.attempt_id)["proof_digest"]
            )
        page = client.get(f"/dashboard/runs/{attempt.run_id}", auth=AUTH)
        assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
        assert f'data-artifact-root="{root}"' in page.text
        assert "Manage short-lived evidence links" in page.text
        assert ("data-evidence-issue" in page.text) is (enabled and not purged)
        assert "Anyone holding a link" in page.text and "data-link-history" in page.text
        assert "#grant=" not in page.text
        assert client.get(root + "/links", auth=AUTH).json() == {"links": [], "next_before": None}
        with store._connect() as db:
            assert db.execute("SELECT count(*) FROM artifact_links").fetchone()[0] == 0
        if purged:
            assert "New links unavailable: evidence expired" in page.text
        elif not enabled:
            assert "evidence link signing is not configured" in page.text
