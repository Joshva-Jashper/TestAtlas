"""Opt-in hosted Supabase runtime construction; no connections or writes at startup."""

import importlib
import re

from testatlas.services.supabase_identity import SupabaseIdentityVerifier


def validate_tenant_settings(settings):
    auth = (settings.tenant_project_ref, settings.tenant_publishable_key)
    if any(v is not None for v in auth):
        if settings.environment not in {"development", "test"}:
            raise ValueError("Configured tenant runtime currently supports development/test only.")
        if any(v is None for v in auth):
            raise ValueError("Tenant Auth requires project reference and publishable key together.")
        SupabaseIdentityVerifier(*auth)
    database = (settings.tenant_database_host, settings.tenant_database_password)
    if any(v is not None for v in database):
        if any(v is None for v in database) or settings.tenant_project_ref is None:
            raise ValueError("Tenant database requires Auth, host and password configuration.")
        host = settings.tenant_database_host
        direct = f"db.{settings.tenant_project_ref}.supabase.co"
        if host != direct and not re.fullmatch(
            r"aws-[0-9]+-[a-z0-9-]+\.pooler\.supabase\.com", host
        ):
            raise ValueError(
                "Tenant database host must match the project or shared session pooler."
            )
        password = settings.tenant_database_password.get_secret_value()
        if not password or len(password) > 1024 or "\x00" in password:
            raise ValueError("Tenant database password is invalid.")
    if settings.tenant_database_ca is not None:
        ca = settings.tenant_database_ca
        if settings.tenant_database_host is None or not ca.is_absolute() or not ca.is_file():
            raise ValueError(
                "Tenant CA requires a configured database and an absolute certificate file."
            )
    if (
        settings.tenant_plan_creation_enabled
        or settings.tenant_execution_enabled
        or settings.tenant_immediate_controls_enabled
    ) and settings.tenant_database_host is None:
        raise ValueError("Tenant creation requires complete database configuration.")


def build_tenant_runtime(settings):
    validate_tenant_settings(settings)
    if settings.tenant_project_ref is None:
        return None, None
    verifier = SupabaseIdentityVerifier(
        settings.tenant_project_ref, settings.tenant_publishable_key
    )
    if settings.tenant_database_host is None:
        return verifier, None
    try:
        driver = importlib.import_module("psycopg")
    except ImportError:
        raise RuntimeError("Install the postgres extra to enable tenant database access.") from None
    host = settings.tenant_database_host
    user = "postgres" if host.startswith("db.") else f"postgres.{settings.tenant_project_ref}"

    def connect():
        try:
            return driver.connect(
                host=host,
                port=5432,
                dbname="postgres",
                user=user,
                password=settings.tenant_database_password.get_secret_value(),
                sslmode="verify-full",
                sslrootcert=str(settings.tenant_database_ca or "system"),
                connect_timeout=5,
                prepare_threshold=None,
                application_name="testatlas-tenant",
                options="-c statement_timeout=5000 -c lock_timeout=1000 "
                "-c idle_in_transaction_session_timeout=10000",
            )
        except Exception:
            raise RuntimeError("Tenant database connection unavailable.") from None

    return verifier, connect


def build_workspace_store(settings, connection_factory=None, *, owner_id=None):
    from testatlas.services.run_store import RunPlanStore

    owner = owner_id or settings.workspace_owner_id
    if owner is None:
        raise ValueError("A trusted workspace owner UUID is required for PostgreSQL storage.")
    if connection_factory is None:
        _, connection_factory = build_tenant_runtime(settings)
    if connection_factory is None:
        raise ValueError(
            "Supabase database configuration is required; no local storage fallback exists."
        )
    return RunPlanStore(connection_factory, owner)
