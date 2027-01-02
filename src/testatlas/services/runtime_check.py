"""Read-only runtime observations; no migrations, test writes or release approval."""

import argparse
import json
from uuid import UUID

from psycopg import sql

from testatlas.config import Settings
from testatlas.services.database_backup import TABLES
from testatlas.services.tenant_runtime import build_tenant_runtime


class RuntimeCheckFailed(ValueError):
    pass


def require_tls(db):
    if not db.pgconn.ssl_in_use or db.info.get_parameters().get("sslmode") != "verify-full":
        raise RuntimeCheckFailed("verified_tls_required")


def inspect_database(db, owners):
    if len(owners) != 2 or len(set(owners)) != 2 or any(not isinstance(o, UUID) for o in owners):
        raise RuntimeCheckFailed("two_distinct_owners_required")
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        db.execute("SET LOCAL statement_timeout='5s'")
        db.execute("SET LOCAL lock_timeout='1s'")
        db.execute("SET LOCAL search_path=public,pg_catalog")
        users = db.execute("SELECT id FROM auth.users WHERE id=ANY(%s)", (list(owners),)).fetchall()
        if {r[0] for r in users} != set(owners):
            raise RuntimeCheckFailed("existing_test_owners_required")
        tables = (*TABLES, "testatlas_profiles")
        rows = db.execute(
            "SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity "
            "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='public' AND c.relkind='r' AND c.relname=ANY(%s)",
            (list(tables),),
        ).fetchall()
        if {r[0] for r in rows} != set(tables) or not all(r[1] and r[2] for r in rows):
            raise RuntimeCheckFailed("forced_rls_required")
        role = db.execute(
            "SELECT rolcanlogin,rolsuper,rolbypassrls,rolcreatedb,rolcreaterole "
            "FROM pg_catalog.pg_roles "
            "WHERE rolname='testatlas_app'"
        ).fetchone()
        if role is None or any(role):
            raise RuntimeCheckFailed("restricted_backend_role_required")
        if db.execute(
            "SELECT pg_has_role('anon','testatlas_app','MEMBER') OR "
            "pg_has_role('authenticated','testatlas_app','MEMBER')"
        ).fetchone()[0]:
            raise RuntimeCheckFailed("backend_membership_exposed")
        db.execute("SET LOCAL ROLE testatlas_app")
        for owner in owners:
            db.execute("SELECT set_config('testatlas.owner_id',%s,true)", (str(owner),))
            for table in TABLES:
                # Only aggregate foreign-row visibility. Do not read payloads or evidence BLOBs.
                foreign = db.execute(
                    sql.SQL("SELECT EXISTS(SELECT 1 FROM {} WHERE owner_id<>%s)").format(
                        sql.Identifier(table)
                    ),
                    (owner,),
                ).fetchone()[0]
                if foreign:
                    raise RuntimeCheckFailed("foreign_rows_visible")
    return {
        "schema": 1,
        "status": "read_observations_verified",
        "public_tables_checked": len(tables),
        "owner_scopes_checked": 2,
        "writes_performed": False,
        "write_isolation_verified": False,
        "auth_flows_verified": False,
        "production_ready": False,
    }


def preflight(factory):
    """Check transport and readable schema without test users or application writes."""
    connected = False
    try:
        with factory() as db:
            connected = True
            require_tls(db)
            with db.transaction():
                db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                db.execute("SET LOCAL search_path=public,pg_catalog")
                tables = (*TABLES, "testatlas_profiles")
                rows = db.execute(
                    "SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity "
                    "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n "
                    "ON n.oid=c.relnamespace WHERE n.nspname='public' "
                    "AND c.relkind='r' AND c.relname=ANY(%s)",
                    (list(tables),),
                ).fetchall()
                if {r[0] for r in rows} != set(tables) or not all(r[1] and r[2] for r in rows):
                    raise RuntimeCheckFailed("forced_rls_required")
                db.execute("SET LOCAL ROLE testatlas_app")
                for table in TABLES:
                    # Resolve the table, owner column and SELECT privileges; return no rows.
                    db.execute(
                        sql.SQL("SELECT owner_id FROM {} LIMIT 0").format(sql.Identifier(table))
                    )
        return {
            "schema": 1,
            "status": "connection_and_schema_readable",
            "public_tables_checked": len(tables),
            "verified_tls_observed": True,
            "writes_performed": False,
            "auth_flows_verified": False,
            "write_isolation_verified": False,
            "production_ready": False,
        }
    except RuntimeCheckFailed:
        raise
    except Exception:
        code = (
            "runtime_schema_or_permissions_unavailable"
            if connected
            else "runtime_connection_unavailable"
        )
        raise RuntimeCheckFailed(code) from None


def check(factory, owners):
    try:
        with factory() as db:
            require_tls(db)
            result = inspect_database(db, owners)
            result["verified_tls_observed"] = True
            return result
    except RuntimeCheckFailed:
        raise
    except Exception:
        raise RuntimeCheckFailed("runtime_connection_or_schema_unavailable") from None


def main():
    parser = argparse.ArgumentParser(
        description="Read-only Supabase runtime check; no release approval"
    )
    parser.add_argument("--owner-id", type=UUID, action="append")
    parser.add_argument(
        "--preflight",
        action="store_true",
        help="Read-only connection/schema check without owner IDs",
    )
    args = parser.parse_args()
    if (args.preflight and args.owner_id) or (not args.preflight and not args.owner_id):
        parser.error("Choose --preflight or provide two distinct --owner-id values.")
    try:
        _, factory = build_tenant_runtime(Settings())
        if factory is None:
            raise RuntimeCheckFailed("complete_runtime_configuration_required")
        result = preflight(factory) if args.preflight else check(factory, args.owner_id)
    except RuntimeCheckFailed as error:
        parser.exit(2, f"Runtime check failed: {error}. No writes performed.\n")
    except (ValueError, RuntimeError):
        parser.exit(
            2,
            "Runtime check failed. Check settings locally. No writes performed.\n",
        )
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
