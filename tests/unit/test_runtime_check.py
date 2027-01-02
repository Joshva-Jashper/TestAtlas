from types import SimpleNamespace
from uuid import uuid4

import pytest
from pg_fixtures import dump_store, store_for
from test_preflight_service import make_plan

from testatlas.services.runtime_check import (
    RuntimeCheckFailed,
    check,
    inspect_database,
    require_tls,
)


def test_readonly_catalog_and_two_owner_inspection_does_not_change_data(tmp_path):
    stores = [store_for(tmp_path / name) for name in ("a", "b")]
    parent = make_plan()
    for store in stores:
        store.save(parent)
    before = [dump_store(s) for s in stores]
    with stores[0].connection_factory() as db:
        report = inspect_database(db, [s.owner_id for s in stores])
    assert report["public_tables_checked"] == 17 and report["owner_scopes_checked"] == 2
    assert not report["production_ready"] and not report["write_isolation_verified"]
    assert "verified_tls_observed" not in report
    assert [dump_store(s) for s in stores] == before


@pytest.mark.parametrize(
    "tls,mode", [(False, "verify-full"), (True, "require"), (True, "verify-ca"), (True, None)]
)
def test_tls_cannot_be_downgraded(tls, mode):
    db = SimpleNamespace(
        pgconn=SimpleNamespace(ssl_in_use=tls),
        info=SimpleNamespace(get_parameters=lambda: {"sslmode": mode}),
    )
    with pytest.raises(RuntimeCheckFailed, match="verified_tls_required"):
        require_tls(db)


def test_tls_requires_effective_hostname_verification():
    db = SimpleNamespace(
        pgconn=SimpleNamespace(ssl_in_use=True),
        info=SimpleNamespace(get_parameters=lambda: {"sslmode": "verify-full"}),
    )
    require_tls(db)


@pytest.mark.parametrize("owners", [[uuid4()], [uuid4(), uuid4(), uuid4()], ["not-owner", "other"]])
def test_bad_owner_inputs_fail_before_database_access(owners):
    with pytest.raises(RuntimeCheckFailed):
        inspect_database(None, owners)


def test_missing_test_user_and_duplicate_owner_are_rejected(tmp_path):
    store = store_for(tmp_path)
    with store.connection_factory() as db:
        with pytest.raises(RuntimeCheckFailed, match="existing_test_owners_required"):
            inspect_database(db, [store.owner_id, uuid4()])
    with pytest.raises(RuntimeCheckFailed, match="two_distinct"):
        inspect_database(None, [store.owner_id, store.owner_id])


def test_connection_errors_are_bounded_without_echoing_credentials():
    def fail():
        raise RuntimeError("synthetic-private-password")

    with pytest.raises(
        RuntimeCheckFailed, match="runtime_connection_or_schema_unavailable"
    ) as error:
        check(fail, [uuid4(), uuid4()])
    assert "synthetic-private-password" not in str(error.value)


@pytest.mark.parametrize(
    "fault,code",
    [
        ("tables", "forced_rls_required"),
        ("role", "restricted_backend_role_required"),
        ("membership", "backend_membership_exposed"),
        ("foreign", "foreign_rows_visible"),
    ],
)
def test_unsafe_catalog_or_scope_observations_fail_closed(tmp_path, fault, code):
    stores = [store_for(tmp_path / name) for name in ("a", "b")]
    before = [dump_store(s) for s in stores]
    with stores[0].connection_factory() as connection:

        class Cursor:
            def __init__(self, cursor, text):
                self.cursor, self.text = cursor, text

            def fetchall(self):
                rows = self.cursor.fetchall()
                if fault == "tables" and "pg_catalog.pg_class" in self.text:
                    return [(r[0], False, r[2]) for r in rows]
                return rows

            def fetchone(self):
                value = self.cursor.fetchone()
                if fault == "role" and "rolcanlogin" in self.text:
                    return (True, False, False, False, False)
                if fault == "membership" and "pg_has_role" in self.text:
                    return (True,)
                if fault == "foreign" and "SELECT EXISTS" in self.text:
                    return (True,)
                return value

        class Database:
            def __getattr__(self, name):
                return getattr(connection, name)

            def execute(self, query, *args):
                text = query.as_string(connection) if hasattr(query, "as_string") else str(query)
                return Cursor(connection.execute(query, *args), text)

        with pytest.raises(RuntimeCheckFailed, match=code):
            inspect_database(Database(), [s.owner_id for s in stores])
    assert [dump_store(s) for s in stores] == before


def test_connection_tls_failure_never_starts_catalog_queries(monkeypatch):
    from contextlib import contextmanager

    @contextmanager
    def factory():
        yield SimpleNamespace(
            pgconn=SimpleNamespace(ssl_in_use=False),
            info=SimpleNamespace(get_parameters=lambda: {}),
        )

    with pytest.raises(RuntimeCheckFailed, match="verified_tls_required"):
        check(factory, [uuid4(), uuid4()])


def test_complete_observation_report_is_explicitly_not_release_authorization(tmp_path):
    from contextlib import contextmanager

    stores = [store_for(tmp_path / name) for name in ("a", "b")]

    @contextmanager
    def factory():
        with stores[0].connection_factory() as db:

            class Database:
                pgconn = SimpleNamespace(ssl_in_use=True)
                info = SimpleNamespace(get_parameters=lambda: {"sslmode": "verify-full"})

                def __getattr__(self, name):
                    return getattr(db, name)

            yield Database()

    # TLS metadata is synthetic here. Catalog/scope queries still use real PostgreSQL.
    report = check(factory, [s.owner_id for s in stores])
    assert report["verified_tls_observed"] and not report["auth_flows_verified"]
    assert not report["production_ready"] and not report["writes_performed"]


def test_cli_configuration_errors_are_private(monkeypatch, capsys):
    import sys

    from testatlas.services import runtime_check

    monkeypatch.setattr(
        sys, "argv", ["runtime-check", "--owner-id", str(uuid4()), "--owner-id", str(uuid4())]
    )
    monkeypatch.setattr(runtime_check, "Settings", lambda: None)

    def unavailable(settings):
        raise RuntimeError("synthetic-private-password")

    monkeypatch.setattr(runtime_check, "build_tenant_runtime", unavailable)
    with pytest.raises(SystemExit) as exit:
        runtime_check.main()
    assert exit.value.code == 2
    captured = capsys.readouterr()
    assert "synthetic-private-password" not in captured.err and not captured.out


def test_cli_emits_only_the_bounded_observation_report(monkeypatch, capsys):
    import json
    import sys

    from testatlas.services import runtime_check

    owners = [uuid4(), uuid4()]
    monkeypatch.setattr(
        sys, "argv", ["runtime-check", "--owner-id", str(owners[0]), "--owner-id", str(owners[1])]
    )
    monkeypatch.setattr(runtime_check, "Settings", lambda: None)
    factory = object()
    monkeypatch.setattr(runtime_check, "build_tenant_runtime", lambda settings: (None, factory))

    def checked(f, ids):
        assert f is factory and ids == owners
        return {"production_ready": False, "writes_performed": False}

    monkeypatch.setattr(runtime_check, "check", checked)
    runtime_check.main()
    assert json.loads(capsys.readouterr().out) == {
        "production_ready": False,
        "writes_performed": False,
    }


def test_preflight_distinguishes_connection_and_schema_failures_without_secrets():
    from contextlib import contextmanager

    from testatlas.services.runtime_check import preflight

    def failed_connection():
        raise RuntimeError("synthetic-private-password")

    with pytest.raises(RuntimeCheckFailed, match="^runtime_connection_unavailable$"):
        preflight(failed_connection)

    @contextmanager
    def failed_schema():
        yield SimpleNamespace(
            pgconn=SimpleNamespace(ssl_in_use=True),
            info=SimpleNamespace(get_parameters=lambda: {"sslmode": "verify-full"}),
        )

    with pytest.raises(RuntimeCheckFailed, match="^runtime_schema_or_permissions_unavailable$"):
        preflight(failed_schema)


def test_preflight_reads_schema_without_users_or_writes(tmp_path):
    from contextlib import contextmanager

    from testatlas.services.runtime_check import preflight

    store = store_for(tmp_path)
    before = dump_store(store)

    @contextmanager
    def factory():
        with store.connection_factory() as db:

            class Database:
                pgconn = SimpleNamespace(ssl_in_use=True)
                info = SimpleNamespace(get_parameters=lambda: {"sslmode": "verify-full"})

                def __getattr__(self, name):
                    return getattr(db, name)

            yield Database()

    result = preflight(factory)
    assert result["status"] == "connection_and_schema_readable"
    assert result["public_tables_checked"] == 17
    assert not result["writes_performed"] and not result["production_ready"]
    assert dump_store(store) == before


def test_cli_preflight_requires_no_owner_ids(monkeypatch, capsys):
    import sys

    from testatlas.services import runtime_check

    monkeypatch.setattr(sys, "argv", ["runtime-check", "--preflight"])
    monkeypatch.setattr(runtime_check, "Settings", lambda: None)
    monkeypatch.setattr(runtime_check, "build_tenant_runtime", lambda _: (None, object()))
    monkeypatch.setattr(runtime_check, "preflight", lambda _: {"writes_performed": False})
    runtime_check.main()
    assert capsys.readouterr().out.strip() == '{"writes_performed": false}'
