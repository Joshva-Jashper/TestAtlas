"""Full persistence uses real PostgreSQL role enforcement, including privileged factories."""

from uuid import uuid4

import psycopg
import pytest
from pg_fixtures import connection, store_for

from testatlas.services.database_backup import TABLES


def test_backend_role_enforces_owner_for_all_runtime_tables(tmp_path):
    own, other = store_for(tmp_path / "a"), store_for(tmp_path / "b")
    own.initialize_executions()
    other.initialize_executions()
    attempt = str(uuid4())
    for store, content in ((own, b"private-a"), (other, b"private-b")):
        with store._connect() as db:
            db.execute("INSERT INTO evidence VALUES (%s,%s,%s)", (attempt, "artifact", content))
    assert own.read_artifact(attempt, "artifact") == b"private-a"
    assert other.read_artifact(attempt, "artifact") == b"private-b"
    with own._connect(readonly=True) as db:
        assert db.execute("SELECT current_user").fetchone()[0] == "testatlas_app"
        for table in TABLES:
            rows = db.execute(f"SELECT DISTINCT owner_id FROM {table}").fetchall()
            assert all(row[0] == own.owner_id for row in rows)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with own._connect() as db:
            db.execute(
                "INSERT INTO evidence (attempt_id,artifact_id,content,owner_id) "
                "VALUES (%s,%s,%s,%s)",
                (attempt, "forged", b"x", other.owner_id),
            )
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with own._connect() as db:
            db.execute("DROP TABLE evidence")
    with connection() as db:
        assert not db.execute(
            "SELECT pg_has_role('authenticated','testatlas_app','MEMBER')"
        ).fetchone()[0]
        db.execute("SET LOCAL ROLE testatlas_app")
        assert not db.execute("SELECT content FROM evidence").fetchall()
    assert own.read_artifact(attempt, "forged") is None


def test_role_and_owner_binding_do_not_leak_after_rollback(tmp_path):
    store = store_for(tmp_path / "owner")
    with pytest.raises(RuntimeError):
        with store._connect() as db:
            db.execute("INSERT INTO worker_lease VALUES (1,%s)", (str(uuid4()),))
            raise RuntimeError("abort transaction")
    with store._connect(readonly=True) as db:
        assert not db.execute("SELECT * FROM worker_lease").fetchall()
    with connection() as db:
        assert db.execute("SELECT current_user").fetchone()[0] == "postgres"
        assert db.execute("SELECT current_setting('testatlas.owner_id',true)").fetchone()[0] in (
            None,
            "",
        )


def test_autocommit_factory_still_binds_role_and_owner_to_one_transaction(tmp_path):
    import os

    from testatlas.services.run_store import RunPlanStore

    owner = store_for(tmp_path / "autocommit").owner_id
    store = RunPlanStore(
        lambda: psycopg.connect(os.environ["TESTATLAS_TEST_DATABASE_URL"], autocommit=True), owner
    )
    attempt = str(uuid4())
    with store._connect() as db:
        db.execute("INSERT INTO evidence VALUES (%s,%s,%s)", (attempt, "artifact", b"bound-owner"))
    assert store.read_artifact(attempt, "artifact") == b"bound-owner"
    assert store_for(tmp_path / "other").read_artifact(attempt, "artifact") is None
