import pytest
from fastapi.testclient import TestClient
from pg_fixtures import owner_for
from test_runs import AUTH, make_app

from testatlas.config import Settings
from testatlas.main import create_app

MIB = 1024**2
PATH = "/api/v1/evidence-storage"


def test_storage_policy_requires_owner_access_and_revision_checked_updates(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        assert client.get(PATH).status_code == 401
        body = {"limit_bytes": MIB, "expected_revision": 0}
        assert client.post(PATH, json=body).status_code == 401
        assert (
            client.post(
                PATH, auth=AUTH, json=body, headers={"Origin": "https://outside.example"}
            ).status_code
            == 403
        )
        original = client.get(PATH, auth=AUTH)
        assert original.status_code == 200 and original.headers["cache-control"] == "no-store"
        assert original.json() == {
            "limit_bytes": 1024**3,
            "revision": 0,
            "used_bytes": 0,
            "available_bytes": 1024**3,
            "artifact_count": 0,
            "over_limit": False,
        }
        changed = client.post(PATH, auth=AUTH, json=body)
        assert changed.status_code == 200 and changed.json()["revision"] == 1
        assert changed.json()["limit_bytes"] == MIB
        assert changed.headers["cache-control"] == "no-store"
        assert client.post(PATH, auth=AUTH, json=body).status_code == 409
        assert client.get(PATH, auth=AUTH).json() == changed.json()
    with TestClient(make_app(tmp_path)) as restarted:
        assert restarted.get(PATH, auth=AUTH).json() == changed.json()


@pytest.mark.parametrize(
    "payload",
    [
        {"limit_bytes": True, "expected_revision": 0},
        {"limit_bytes": "1048576", "expected_revision": 0},
        {"limit_bytes": MIB - 1, "expected_revision": 0},
        {"limit_bytes": 1024**4 + 1, "expected_revision": 0},
        {"limit_bytes": MIB, "expected_revision": -1},
        {"limit_bytes": MIB, "expected_revision": True},
        {"limit_bytes": MIB, "expected_revision": 2**64},
        {"limit_bytes": MIB, "expected_revision": 0, "request-only-private-input": "do-not-echo"},
    ],
)
def test_invalid_quota_requests_have_fixed_errors_and_leave_state_unchanged(tmp_path, payload):
    with TestClient(make_app(tmp_path)) as client:
        before = client.get(PATH, auth=AUTH).json()
        response = client.post(PATH, auth=AUTH, json=payload)
        assert response.status_code == 422
        assert response.json() == {"detail": "Invalid evidence storage policy request."}
        assert client.get(PATH, auth=AUTH).json() == before


def test_quota_api_stays_disabled_without_run_authentication(tmp_path):
    app = create_app(
        settings=Settings(
            _env_file=None,
            run_access_token=None,
            workspace_owner_id=owner_for(tmp_path / "unused-workspace"),
        )
    )
    with TestClient(app) as client:
        assert client.get(PATH).status_code == 503
        assert (
            client.post(PATH, json={"limit_bytes": MIB, "expected_revision": 0}).status_code == 503
        )
