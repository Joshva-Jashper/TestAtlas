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

Apply all reviewed migrations in `supabase/migrations/` before starting. Connections require hostname-verified TLS (`verify-full`), use direct or session-pooler port 5432, and impose connection, statement, lock and idle-transaction timeouts. No downgrade to unverified TLS is supported. Database errors returned to users omit raw connection details.

```sh
uv sync --locked
uv run --locked uvicorn testatlas.main:app --host 127.0.0.1 --port 8000
```

An enabled operator dashboard without database configuration fails startup. Public liveness can run with storage disabled. Constructing the application does not contact PostgreSQL; opening the operator workspace initializes only its missing storage-limit record, using an idempotent insert. Tables, indexes and policies are managed exclusively by migrations.

Tenant plan creation separately requires `TESTATLAS_TENANT_PLAN_CREATION_ENABLED=true`. Configuration remains limited to development/test while the remaining authentication and release gates are unfinished.

Before declaring the hosted connection ready, configure the password privately, verify TLS and the selected session pooler, and exercise owner-specific create/read/export with two real test users. The connected management plugin can apply and inspect schema, but cannot supply the runtime database password. Do not send that password in chat or command arguments.

## Read-only runtime check

After configuring the real database credentials privately and creating two real test
users, run:

```sh
uv run --locked python -m testatlas.services.runtime_check \
  --owner-id FIRST_EXISTING_AUTH_UUID --owner-id SECOND_EXISTING_AUTH_UUID
```

The command uses the same configured connection factory as the application. It requires
an encrypted connection whose effective SSL mode is `verify-full`, then inspects
schema/role protection and foreign-row visibility under both supplied owner scopes in
one read-only transaction. It does not create users, migrate tables, initialize quotas,
insert rows, start workers, read payloads/evidence or change Auth/provider settings.
Errors do not print database exception text, connection parameters or secrets. The JSON
summary omits owner IDs and user data; save it only in a private validation record.

These are operator-supplied UUID scopes, not identities proven through live login. An
empty table can return no foreign rows without proving all policy behavior. Successful
read observations do not certify Auth/OAuth, write isolation, backups, TLS proxy routing,
worker execution or production readiness. The report keeps those claims false. Complete
the existing two-user create/read/export and hosted Auth acceptance separately.

The automated catalog tests use disposable PostgreSQL; TLS downgrade checks use
controlled connection metadata. They do not claim a live hosted connection. The real
command must still be run in the intended environment with its private runtime settings.


## Local storage troubleshooting

Successful `/api/v2/me` proves online Auth verification, not PostgreSQL access.
If saved plans or evidence capacity return 503, run this from the repository root
with the same private `.env` used by the server:

```sh
uv run --locked python -m testatlas.services.runtime_check --preflight
```

This checks hostname-verified TLS, the expected forced-RLS tables and readable
owner columns under `testatlas_app`, without owner IDs or application writes.
`runtime_connection_unavailable` means a connection could not be opened: check the
exact session-pooler host, database password, network access and trusted CA locally.
`runtime_schema_or_permissions_unavailable` means a connection opened but schema or
role access failed. `forced_rls_required` means expected tables or their protection
are missing. Fixed codes omit raw connection errors and secrets. A successful
preflight does not verify writes, live Auth or two-user isolation.

After storage works, enable repository intake and reviewed compilation explicitly:

```dotenv
TESTATLAS_TENANT_PLAN_CREATION_ENABLED=true
```

Restart, sign in at `/account`, create a plan, then use **Inspect plan**,
**Review source** and **Execution** beside it. Provider/model/key inputs are in
source review after analysis. Queue execution requires a separately configured
owner-assigned Docker worker before enabling `TESTATLAS_TENANT_EXECUTION_ENABLED`.
Private/credentialed immediate execution additionally requires the dedicated worker
and fixed-owner proxy; see [worker setup](personal-immediate-worker.md).
These controls support defined suite/setup profiles, not every arbitrary repository.
The `/dashboard/*` pages are the separate operator workspace and require operator
configuration; personal account sign-in does not configure that workspace.
