from datetime import timedelta
from hashlib import sha256
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from test_runs import AUTH, BODY, make_app

from testatlas.domain.execution import ExecutionAttempt, ExecutionEvent

PATH = "/api/v1/runs/page"


def saved_plans(client, count=107):
    data = client.post("/api/v1/runs", auth=AUTH, json=BODY).json()
    store = client.app.state.run_plan_store
    template = store.get(UUID(data["run_id"]))
    # Keep the initial API-created plan newer than the tied archive entries.
    plans = [
        template.model_copy(
            update={
                "run_id": UUID(int=number),
                "created_at": template.created_at - timedelta(days=1),
                "repository_access": "private" if number == 1 else "public",
            }
        )
        for number in range(1, count)
    ]
    for plan in plans:
        store.save(plan)
    return store, template, plans


def test_owner_pages_browse_all_runs_and_dashboard_counts_are_page_scoped(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        store, newest, archived = saved_plans(client)
        oldest = archived[0]
        store.save_execution(
            ExecutionAttempt(
                attempt_id=uuid4(),
                run_id=oldest.run_id,
                commit_sha=oldest.inventory.commit_sha,
                status="blocked",
                reason_code="execution_not_configured",
                cleanup_confirmed=True,
                events=(ExecutionEvent(phase="queued"),),
            )
        )
        before = sha256(store.path.read_bytes()).hexdigest()
        assert client.get(PATH).status_code == 401
        assert client.get(PATH, auth=("testatlas", "wrong")).status_code == 401
        assert (
            client.get("/dashboard/runs", params={"before": str(oldest.run_id)}).status_code == 401
        )
        seen, cursor, sizes = [], None, []
        for _ in range(3):
            response = client.get(PATH, params={"before": cursor} if cursor else {}, auth=AUTH)
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            assert response.headers["referrer-policy"] == "no-referrer"
            data = response.json()
            sizes.append(len(data["items"]))
            seen.extend(item["run_id"] for item in data["items"])
            page = client.get(
                "/dashboard/runs", params={"before": cursor} if cursor else {}, auth=AUTH
            )
            assert page.status_code == 200 and "Up to 50 plans on this page" in page.text
            assert "filters apply to this page only" in page.text
            assert ("Back to latest runs" in page.text) == (cursor is not None)
            assert ("Older saved runs</a>" in page.text) == (data["next_before"] is not None)
            if data["next_before"]:
                assert f"/dashboard/runs?before={data['next_before']}" in page.text
            else:
                assert 'data-status="blocked"' in page.text
                assert f"/dashboard/runs/{oldest.run_id}" in page.text
            cursor = data["next_before"]
        assert sizes == [50, 50, 7] and cursor is None
        assert seen == [str(newest.run_id)] + [str(plan.run_id) for plan in reversed(archived)]
        assert len(set(seen)) == 107
        end = client.get("/dashboard/runs", params={"before": str(oldest.run_id)}, auth=AUTH)
        assert "No older saved runs" in end.text and "Your first run starts here" not in end.text
        assert "Back to latest runs" in end.text
        assert (
            client.get(f"/api/v1/runs/{oldest.run_id}", auth=AUTH).json()["repository_access"]
            == "private"
        )
        # Preserve the existing latest-list API and its response shape for baseline pickers.
        recent = client.get("/api/v1/runs", auth=AUTH).json()
        assert (
            isinstance(recent, list)
            and len(recent) == 50
            and recent[0]["run_id"] == str(newest.run_id)
        )
        assert sha256(store.path.read_bytes()).hexdigest() == before
        assert not client.app.state.execution_service.tasks


def test_page_limits_missing_cursors_and_read_only_index_behavior(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        assert client.get(PATH, auth=AUTH).json() == {"items": [], "next_before": None}
        store, _, _ = saved_plans(client, count=2)
        for limit in (0, 51, -1, "invalid"):
            assert client.get(PATH, params={"limit": limit}, auth=AUTH).status_code == 422
        assert len(client.get(PATH, params={"limit": 1}, auth=AUTH).json()["items"]) == 1
        for path in (PATH, "/dashboard/runs"):
            assert client.get(path, params={"before": str(uuid4())}, auth=AUTH).status_code == 404
            assert client.get(path, params={"before": "invalid"}, auth=AUTH).status_code == 422
        with store._connect() as db:
            db.execute("DROP INDEX run_plan_order")
        assert client.get(PATH, auth=AUTH).status_code == 200
        assert client.get("/dashboard/runs", auth=AUTH).status_code == 200
        with store._connect() as db:
            assert "run_plan_order" not in {
                row[1] for row in db.execute("PRAGMA index_list(run_plans)")
            }


@pytest.mark.parametrize(
    "damage", ["missing_database", "broken_schema", "payload", "identity", "timestamp"]
)
def test_unavailable_or_inconsistent_history_fails_without_repair_or_private_echo(tmp_path, damage):
    with TestClient(make_app(tmp_path)) as client:
        store, plan, _ = saved_plans(client, count=1)
        if damage == "missing_database":
            store.path.unlink()
        else:
            with store._connect() as db:
                if damage == "broken_schema":
                    db.execute("DROP TABLE run_plans")
                elif damage == "payload":
                    db.execute("UPDATE run_plans SET payload='private-row-value'")
                elif damage == "identity":
                    poisoned = plan.model_copy(update={"run_id": uuid4()})
                    db.execute("UPDATE run_plans SET payload=?", (poisoned.model_dump_json(),))
                else:
                    db.execute("UPDATE run_plans SET created_at='private-clock-value'")
        expected = 503 if damage in {"missing_database", "broken_schema"} else 409
        for path in (PATH, "/api/v1/runs", "/dashboard/runs"):
            response = client.get(path, auth=AUTH)
            assert (
                response.status_code == expected and response.headers["cache-control"] == "no-store"
            )
            assert str(store.path) not in response.text and "private-row-value" not in response.text
            assert "private-clock-value" not in response.text
        if damage == "missing_database":
            assert not store.path.exists()


def test_wrong_execution_identity_does_not_label_an_unrelated_run(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        store, plan, _ = saved_plans(client, count=1)
        attempt = ExecutionAttempt(
            attempt_id=uuid4(),
            run_id=plan.run_id,
            commit_sha=plan.inventory.commit_sha,
            status="blocked",
            reason_code="fixture",
            cleanup_confirmed=True,
            events=(ExecutionEvent(phase="queued"),),
        )
        store.save_execution(attempt)
        with store._connect() as db:
            poisoned = attempt.model_copy(update={"run_id": uuid4()})
            db.execute("UPDATE executions SET payload=?", (poisoned.model_dump_json(),))
        assert client.get(PATH, auth=AUTH).status_code == 200
        response = client.get("/dashboard/runs", auth=AUTH)
        assert response.status_code == 409 and "requires review" in response.text
