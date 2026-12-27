# Development Supabase runtime configuration

Tenant Auth and saved-plan PostgreSQL storage can now be constructed from private
settings without a custom Python entry point. This configuration is limited to
`development` or `test`; staging/production activation remains blocked until the
remaining ownership, authentication and migration work is accepted.

## Configure privately

Use the connected Tokyo development project. Get its project reference and modern
publishable key from its dashboard; do not use a secret/service-role key here.
Keep settings in an ignored private `.env` file or secret manager, never in Git,
chat, shell command arguments or public logs. `.env.example` lists the field names
without real credentials. The database password is the separate project database
credential, not the Supabase account password or publishable key.

Auth requires both `TESTATLAS_TENANT_PROJECT_REF` and
`TESTATLAS_TENANT_PUBLISHABLE_KEY`. With only that pair, `/api/v2/me` can verify
bearer identity; plan endpoints remain unavailable until storage is configured.
Remove `TESTATLAS_RUN_ACCESS_TOKEN` and any legacy artifact-link secret. Mixing
configured tenant runtime with the legacy owner token is rejected. Existing SQLite
files are neither initialized nor migrated by this configuration.

Storage additionally requires `TESTATLAS_TENANT_DATABASE_HOST` and
`TESTATLAS_TENANT_DATABASE_PASSWORD`. Copy the intended host from that project's
Connect dialog. Supported choices are the exact direct `db.<project-ref>.supabase.co`
host or a shared session-pooler host under `pooler.supabase.com`, port 5432. The
factory selects `postgres` for direct access and `postgres.<project-ref>` for shared
pooler access. Custom roles, custom domains and transaction-pooler port 6543 are not
supported in this first configuration profile. Privileged connections require all
API owner predicates; RLS alone does not constrain privileged roles.

TLS always uses `verify-full`. `TESTATLAS_TENANT_DATABASE_CA` may point to an absolute
trusted project certificate file; otherwise libpq system roots are used. Obtain the
correct CA through Supabase's trusted dashboard/docs when required. Certificate or
hostname errors must be fixed at the trust/configuration layer, never by disabling
verification. The database password is not available through the connected plugin;
an operator must set it privately before a real database acceptance run.

## Install and start on loopback

From a reviewed checkout:

```sh
uv sync --locked --extra postgres
uv run --locked --extra postgres uvicorn testatlas.main:app --host 127.0.0.1 --port 8000
```

The optional driver is pinned in `uv.lock`. The ordinary base API release bundle
does not include this extra; its successful installation is not proof that the
tenant driver is installed. Incomplete settings or a missing driver block startup
with fixed errors. Constructing the app opens no database connections and performs
no schema creation, data migration, test-user creation or network verification.
Actual requests revalidate Auth through the configured project and open fresh
PostgreSQL connections. Connections use five-second connect/statement timeouts,
one-second lock timeout and ten-second idle-in-transaction timeout. Driver automatic
prepared statements are disabled. Returned connection failures omit raw credentials.

Saved-plan creation additionally needs
`TESTATLAS_TENANT_PLAN_CREATION_ENABLED=true`. Leave it false for read-only testing.
Without a valid bearer token, requests must not return tenant data. The old dashboard
still uses legacy Basic/SQLite; tenant configuration does not convert it into a
multi-user UI. See [tenant plan APIs](tenant-read-api.md).

## Acceptance scope

Configuration tests cover disabled/partial/mixed settings, redaction, host and TLS
arguments, timeouts, lazy connections, missing driver and environment-to-identity
routing with a mocked Auth response. The existing disposable PostgreSQL tests cover
actual owner-scoped database operations through injected local connections; they do
not exercise hosted network routing, certificates or the project password.

A real hosted acceptance run is still required: confirm TLS and project identity,
sign in through an approved user flow, check `/api/v2/me`, then owner-specific
create/read/export with two real test users and negative cross-user checks. Verify
the selected pooler accepts the startup timeout settings. No such live connection
or account login is claimed by these configuration tests. Registration/OAuth UI,
remaining PostgreSQL state and reviewed legacy-data import remain release gates.

References: [database connections](https://supabase.com/docs/guides/database/connecting-to-postgres)
and [SSL enforcement](https://supabase.com/docs/guides/platform/ssl-enforcement).
