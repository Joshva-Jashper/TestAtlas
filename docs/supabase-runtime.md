# Supabase runtime setup

The API, dashboard, workers, reports and evidence use Supabase PostgreSQL. The base runtime includes the locked psycopg driver. No file database setting or fallback remains.

Configure these values in a private ignored `.env` or secret manager:

- `TESTATLAS_TENANT_PROJECT_REF`: the existing Tokyo project reference.
- `TESTATLAS_TENANT_PUBLISHABLE_KEY`: that project's publishable key, never a privileged API key.
- `TESTATLAS_TENANT_DATABASE_HOST`: the exact direct project host or the shared session-pooler host shown in Supabase's Connect dialog.
- `TESTATLAS_TENANT_DATABASE_PASSWORD`: the project database password, entered privately.
- `TESTATLAS_TENANT_DATABASE_CA`: optional absolute path to a trusted certificate file.
- `TESTATLAS_WORKSPACE_OWNER_ID`: an existing Supabase Auth user UUID for the operator dashboard and dedicated workers.
- `TESTATLAS_RUN_ACCESS_TOKEN`: a separate random private token of at least 32 characters for the current operator dashboard.

Tenant bearer APIs derive ownership from the online-verified Supabase user. The operator dashboard uses its explicitly configured owner UUID. Never populate that UUID from an unverified request or user-editable metadata. Email/password entry and a personal saved-plan workspace are available at `/account`; see [account setup](account-workspace.md). Opt-in password recovery requires the email-template and SMTP setup in that guide; Opt-in GitHub/Google OAuth requires provider and redirect setup plus hosted acceptance in the same guide.

Apply both reviewed schema migrations before starting. Connections require hostname-verified TLS (`verify-full`), use direct or session-pooler port 5432, and impose connection, statement, lock and idle-transaction timeouts. No downgrade to unverified TLS is supported. Database errors returned to users omit raw connection details.

```sh
uv sync --locked
uv run --locked uvicorn testatlas.main:app --host 127.0.0.1 --port 8000
```

An enabled operator dashboard without database configuration fails startup. Public liveness can run with storage disabled. Constructing the application does not contact PostgreSQL; opening the operator workspace initializes only its missing storage-limit record, using an idempotent insert. Tables, indexes and policies are managed exclusively by migrations.

Tenant plan creation separately requires `TESTATLAS_TENANT_PLAN_CREATION_ENABLED=true`. Configuration remains limited to development/test while the remaining authentication and release gates are unfinished.

Before declaring the hosted connection ready, configure the password privately, verify TLS and the selected session pooler, and exercise owner-specific create/read/export with two real test users. The connected management plugin can apply and inspect schema, but cannot supply the runtime database password. Do not send that password in chat or command arguments.
