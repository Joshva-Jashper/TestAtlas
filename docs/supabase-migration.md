# Supabase and multi-user release work

The first release scope now includes PostgreSQL storage, registration/login,
Google/GitHub OAuth and isolated per-user workspaces. These are prerequisites for
release, not deferred post-release features. Existing SQLite operation remains active
until migration and isolation acceptance are complete.

## First schema slice

`supabase/migrations/202612260001_owner_foundation.sql` stages two new tables without
renaming or importing the SQLite tables. Profiles reference the Supabase Auth user
primary key and contain display data only. Runs have an explicit owner, a stable
UUID, timestamp, JSON payload identity constraint and owner-first pagination index.
Account deletion is restricted while records exist, pending an explicit data-deletion
and active-worker cleanup design.

RLS permits authenticated users to read only their own records. Users can create
their own display profile and edit its display name, but cannot change its identity
or timestamp. Anonymous roles receive no table privileges. Authenticated clients
cannot create, modify or delete saved runs; the API must validate and persist those
through a separate trusted path. No automatic signup trigger, account activation,
service-role credential or new public endpoint is introduced here.

The initial migration was applied to the connected Tokyo development project as
`20261226142037_testatlas_owner_foundation`. Both tables were empty afterward;
enabled/forced RLS, owner policies and restricted privileges were inspected, and
the security advisor reported no findings. No SQLite records were imported.
Hosted cross-user login and resource-isolation behavior remains unverified.
Do not enable multi-user access based on this schema alone. Table owners and
privileged service roles can bypass RLS;
the future API must explicitly enforce ownership on every privileged operation.

## Required next slices

The staged `PostgresRunStore` now implements immutable saved-plan insertion, exact
reads and stable cursor pagination with explicit owner predicates, even on privileged
connections. It requires a trusted UUID owner and a fresh psycopg-style connection
factory; callers must obtain that owner from verified identity, never a request body.
Reads verify stored plan IDs/timestamps and pagination uses a read-only repeatable-read
snapshot. The disposable PostgreSQL workflow exercises persistence, cross-owner reads
and cursors, equal-timestamp ordering, duplicate inserts and corrupt metadata.

This is not yet a replacement for `RunPlanStore`: legacy HTTP routes, worker state,
evidence and child records still use SQLite. The optional [tenant plan API](tenant-read-api.md)
can use explicitly supplied PostgreSQL connections for authenticated plan reads and
separately enabled public-repository intake.
The [development runtime](supabase-runtime.md) now supports opt-in private connection
settings and a locked optional PostgreSQL driver. This does not activate legacy
routes, migrate records or complete the remaining child-record/authentication work.
Production activation still requires those components and a reviewed import.

The `PostgreSQL owner policy tests` workflow now provides a disposable PostgreSQL
16 harness. It creates test-only `auth.users`, `auth.uid()`, `anon` and
`authenticated` stand-ins, applies the actual migration and runs transactional SQL
assertions under unprivileged roles. It checks two-user visibility, exact-ID access,
profile edits, forbidden ownership/timestamp changes, denied run writes, missing
subjects, anonymous reads, payload constraints and restricted account deletion.
Assertions fail the job on unexpected SQL errors or unexpected successful writes.

This harness does not implement or verify Supabase Auth/JWT validation. Its subject
setting is supplied directly by the test runner and must never be treated as a
browser-controlled identity source in the application. Bootstrap SQL is for an empty
disposable database only, not a migration for a real Supabase project. Hosted
Supabase policies and end-to-end authentication still need separate verification.

1. Exercise migrations in disposable PostgreSQL/Supabase environments. Prove user A,
   user B and signed-out behavior, including forbidden writes and owner reassignment.
2. Add the PostgreSQL storage adapter and transaction/locking equivalents for runs,
   source analysis, jobs, worker leases, results, retention and sharing metadata.
3. Extend owner binding to every child record and evidence download. Workers must
   receive trusted tenant scope; browser-submitted owner IDs are not authoritative.
4. Implement reviewed SQLite export/import with an explicit destination owner,
   preserved IDs/checksums/counts, dry-run verification and rollback. Never assign
   old single-owner records to whichever user signs in first.
5. Integrate Supabase Auth: email verification, sign-in/out, recovery, session expiry
   and verified bearer identity. Add Google/GitHub OAuth with reviewed redirect URLs.
   GitHub sign-in and private-repository authorization remain separate permissions.
6. Test cross-user access for pages, APIs, exports, jobs, captures, history, reports,
   temporary links and recovery before changing the deployment default.

Existing backup tools only understand SQLite. They are not PostgreSQL backup or
cross-version migration tools. Supabase storage for captures, production backups,
deployment configuration and operator recovery require their own acceptance.

References: [Supabase RLS](https://supabase.com/docs/guides/database/postgres/row-level-security)
and [Auth user data](https://supabase.com/docs/guides/auth/managing-user-data).
