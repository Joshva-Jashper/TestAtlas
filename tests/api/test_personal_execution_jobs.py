"""Real PostgreSQL queue pagination, cursor binding and saved observation integrity."""

from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID, uuid4

import pytest
from pg_fixtures import dump_store, trace_queries
from test_tenant_execution import saved_result
from test_tenant_source_review import A, B
from test_tenant_source_review import personal as personal

from testatlas.services.personal_execution_jobs import execution_jobs


def seed_jobs(store, plan, count=43):
    ids = [UUID(int=i + 1) for i in range(count)]
    with store._connect() as db:
        for index, job_id in enumerate(ids):
            db.execute(
                "INSERT INTO execution_jobs VALUES (%s,%s,%s,%s,%s,%s,NULL,%s)",
                (
                    str(job_id),
                    str(plan.run_id),
                    plan.inventory.commit_sha,
                    sha256(plan.model_dump_json().encode()).hexdigest(),
                    datetime(2026, 12, 29, tzinfo=UTC).isoformat(),
                    "cancelled" if index else "queued",
                    1 if index else 0,
                ),
            )
    return ids


def seeded(personal, count=43):
    client, root, own, foreign, calls = personal
    parent = own.get(UUID(root.rsplit("/", 1)[1]))
    return client, root, own, foreign, calls, parent, seed_jobs(own, parent, count)


def test_pages_reach_old_pending_job_with_ties_and_allow_cancellation_when_disabled(personal):
    client, root, own, _, calls, _, ids = seeded(personal)
    before, count = dump_store(own), len(calls)
    items, cursor, pages = [], None, []
    while True:
        response = client.get(
            root + "/jobs", params={"before": cursor} if cursor else {}, headers=A
        )
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        page = response.json()
        pages.append(page)
        items.extend(page["items"])
        cursor = page["next_before"]
        if cursor is None:
            break
    assert [len(p["items"]) for p in pages] == [20, 20, 3]
    assert [i["job_id"] for i in items] == list(map(str, reversed(ids)))
    assert items[-1]["status"] == "queued" and items[-1]["attempt_id"] is None
    assert dump_store(own) == before and len(calls) == count
    response = client.post(root + "/jobs/" + str(ids[0]) + "/cancel", json={}, headers=A)
    assert response.status_code == 200 and response.json()["status"] == "cancelled"
    assert own.latest_execution(UUID(items[-1]["run_id"])) is None


def test_inserting_new_job_between_pages_keeps_existing_cursor_stable(personal):
    client, root, own, _, _, parent, ids = seeded(personal, 4)
    first = client.get(root + "/jobs?limit=2", headers=A).json()
    with own._connect() as db:
        db.execute(
            "INSERT INTO execution_jobs VALUES (%s,%s,%s,%s,%s,'cancelled',NULL,1)",
            (
                str(uuid4()),
                str(parent.run_id),
                parent.inventory.commit_sha,
                sha256(parent.model_dump_json().encode()).hexdigest(),
                datetime(2026, 12, 30, tzinfo=UTC).isoformat(),
            ),
        )
    second = client.get(
        root + "/jobs", params={"limit": 2, "before": first["next_before"]}, headers=A
    ).json()
    assert [j["job_id"] for j in second["items"]] == list(map(str, reversed(ids[:2])))
    assert second["next_before"] is None


def test_foreign_and_other_plan_cursors_are_indistinguishable_from_missing(personal):
    client, root, own, foreign, _, parent, ids = seeded(personal, 3)
    other = parent.model_copy(update={"run_id": uuid4()})
    own.save(other)
    foreign.save(parent)
    seed_jobs(foreign, parent, 4)
    for path, bearer, cursor in (
        (root, A, uuid4()),
        (root, A, UUID(int=4)),  # Exists only under the other owner.
        ("/api/v2/runs/" + str(other.run_id), A, ids[0]),
        ("/api/v2/runs/" + str(uuid4()), B, ids[0]),
    ):
        response = client.get(path + "/jobs", params={"before": str(cursor)}, headers=bearer)
        assert response.status_code == 404 and response.json() == {
            "detail": "Run or job cursor not found."
        }
    assert client.get(root + "/jobs?limit=1", headers=B).json()["items"][0]["job_id"] == str(
        UUID(int=4)
    )


@pytest.mark.parametrize("query", ["limit=0", "limit=51", "limit=true", "before=bad"])
def test_request_bounds(personal, query):
    client, root, *_ = personal
    assert client.get(root + "/jobs?" + query, headers=A).status_code == 422


@pytest.mark.parametrize("limit", [0, 51, True, 1.5])
def test_service_bounds_before_any_storage(personal, limit):
    _, _, own, *_ = personal
    with pytest.raises(ValueError, match="page size"):
        execution_jobs(own, uuid4(), limit=limit)


@pytest.mark.parametrize(
    "column,value",
    [
        ("commit_sha", "f" * 40),
        ("plan_sha256", "0" * 64),
        ("created_at", "bad-time"),
        ("created_at", "2026-12-29T00:00:00"),
        ("created_at", "2026-12-29T00:00:00+01:00"),
        ("status", "running"),
        ("status", "unknown"),
        ("cancel_requested", 2),
        ("cancel_requested", 0),
        ("attempt_id", str(uuid4())),
    ],
)
def test_corrupt_rows_and_anchors_reject_the_whole_page(personal, column, value):
    from psycopg import sql

    client, root, own, _, _, _, ids = seeded(personal, 3)
    with own._connect() as db:
        db.execute(
            "UPDATE execution_jobs SET status='cancelled',cancel_requested=1 WHERE id=%s",
            (str(ids[0]),),
        )
        db.execute(
            sql.SQL("UPDATE execution_jobs SET {}=%s WHERE id=%s").format(sql.Identifier(column)),
            (value, str(ids[-1])),
        )
    for params in ({}, {"before": str(ids[-1])}):
        response = client.get(root + "/jobs", params=params, headers=A)
        assert response.status_code == 409 and response.json() == {
            "detail": "Saved execution jobs are inconsistent."
        }


def test_successful_attempt_is_bound_to_job_and_complete_outcomes(personal):
    client, root, own, _, _, parent, ids = seeded(personal, 1)
    attempt, _, _ = saved_result(own, root)
    with own._connect() as db:
        db.execute(
            "UPDATE execution_jobs SET status='succeeded',attempt_id=%s WHERE id=%s",
            (str(attempt.attempt_id), str(ids[0])),
        )
    page = client.get(root + "/jobs", headers=A)
    assert page.status_code == 200 and page.json()["items"][0]["cleanup_confirmed"] is True
    changed = attempt.model_copy(update={"outcomes": ()})
    with own._connect() as db:
        db.execute(
            "UPDATE executions SET payload=%s WHERE id=%s",
            (changed.model_dump_json(), str(attempt.attempt_id)),
        )
    assert client.get(root + "/jobs", headers=A).status_code == 409


def test_page_uses_one_readonly_snapshot_and_bounded_queries(personal, monkeypatch):
    _, _, own, _, _, parent, ids = seeded(personal)
    before = dump_store(own)
    statements = trace_queries(own, monkeypatch)
    result = execution_jobs(own, parent.run_id, limit=20, before=ids[-1])
    assert len(result["items"]) == 20
    assert statements.count("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY") == 1
    assert len([s for s in statements if s.startswith("SELECT ")]) == 4
    assert not any("artifact" in s or "advisory" in s for s in statements)
    assert dump_store(own) == before


def test_concurrent_job_change_cannot_mix_cursor_and_page_snapshots(personal, monkeypatch):
    from contextlib import contextmanager

    _, _, own, _, _, parent, ids = seeded(personal, 3)
    original = own.connection_factory
    changed = []

    class Proxy:
        def __init__(self, db):
            self.db = db

        def __getattr__(self, name):
            return getattr(self.db, name)

        def execute(self, query, *args):
            cursor = self.db.execute(query, *args)
            if "AND j.id=%s" in query and not changed:
                # The cursor snapshot is established. Commit a conflicting row in
                # another connection before the page SELECT, without changing this reader.
                with original() as writer:
                    writer.execute(
                        "UPDATE execution_jobs SET status='unknown' WHERE owner_id=%s AND id=%s",
                        (own.owner_id, str(ids[0])),
                    )
                changed.append(True)
            return cursor

    @contextmanager
    def concurrent():
        with original() as db:
            yield Proxy(db)

    monkeypatch.setattr(own, "connection_factory", concurrent)
    result = execution_jobs(own, parent.run_id, before=ids[-1])
    assert changed and result["items"][-1].status == "queued"
    with pytest.raises(ValueError):
        execution_jobs(own, parent.run_id, before=ids[-1])
