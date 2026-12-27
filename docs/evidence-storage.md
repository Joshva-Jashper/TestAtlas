# Shared evidence storage quota

TestAtlas limits the total stored artifact payload bytes in its run database. The
initial limit is **1 GiB**, with an owner-configurable range of **1 MiB to 1 TiB**.
The policy is persisted in PostgreSQL and shared by API/worker processes using that
database. Restarting or constructing another store does not reset it. Upgrade all
processes that write execution evidence so each uses quota enforcement.

This quota covers the `evidence.content` BLOBs: screenshots, traces, observations
and report files across all attempts. It is independent of the runner's per-attempt
artifact budget. It does not bound PostgreSQL page/WAL overhead, plans, metadata,
source analysis, audit records, backups or the physical database file size.

## Owner API

Use the same owner authentication as saved runs:

```http
GET /api/v1/evidence-storage
Authorization: Basic ...
```

The response includes `limit_bytes`, `used_bytes`, `available_bytes`,
`artifact_count`, `over_limit` and `revision`. Usage counts actual stored payload
bytes, without reading their contents into the response. Available capacity is
clamped to zero when usage exceeds the policy. Responses are private/no-store.

To change the limit, supply the revision from the latest snapshot:

```http
POST /api/v1/evidence-storage
Authorization: Basic ...
Content-Type: application/json

{"limit_bytes":268435456,"expected_revision":0}
```

Both values must be integers; booleans/strings and unknown fields are rejected.
The response contains the updated snapshot and incremented revision. A stale
revision returns 409; refresh and review before submitting again. Authentication,
cross-origin mutation protection and masked validation errors apply. The API is
disabled when owner authentication is unconfigured. No dashboard quota form is
added in this backend increment.

Lowering the limit below current usage is allowed and deletes nothing. Existing
evidence remains downloadable and existing execution history remains available.
New artifact commits that exceed capacity are blocked until the owner raises the
limit or uses the reviewed [retention procedure](evidence-retention.md) for eligible
old evidence. A purge immediately frees logical capacity for subsequent commits;
PostgreSQL may retain the freed physical pages for reuse.

## Atomic enforcement and execution results

Each artifact bundle is checked under the same PostgreSQL write transaction that saves
its execution outcome, artifact files and queue status. The check uses actual
incoming byte lengths and current stored bytes, not supplied artifact size claims.
Concurrent writers cannot both spend the same remaining capacity. An exact-limit
commit is accepted. A rejected bundle rolls back entirely, including its execution
and retention-clock updates. No partial artifact set is retained.

Worker status, cancellation and terminal records with no new file bytes can still
be written while capacity is exhausted. Existing metadata-only saves do not count
the same stored bytes again. Usage is computed from committed rows, so purge and
failed transactions cannot leave a separate usage counter out of sync.

The execution coordinator commits evidence after sandbox cleanup. If its validated
bundle exceeds quota, it saves a terminal **blocked** attempt with
`reason_code: "evidence_storage_limit"`, confirmed cleanup, no outcomes and no
artifact inventory. The shared worker lease is released; a queued job also becomes
blocked. Module graphs cannot count discarded results as verified passes. Failure
explanations identify storage capacity and suggest reviewing usage, raising the
limit or purging eligible evidence. No automatic deletion or replay occurs.

After capacity is available, explicitly request a new execution. The prior blocked
attempt retains its reason and history. The policy does not reserve capacity when
a run starts; final persistence uses the current committed usage and policy.
Preflight setup checks do not write execution artifacts and remain independent.

On upgrade, existing databases receive the default quota without deleting data.
If stored payloads already exceed it, usage reports `over_limit: true`; new file
commits fail closed while owner/status operations remain available.

Validation includes exact-limit commits, actual-byte checks, complete rollback,
independent concurrent writers, stale policy revisions, shared/restarted stores,
retention capacity recovery, authenticated API validation, and immediate/queued
blocked attempts followed by fresh successful retries. The offline Express Docker
fixture repeats the quota-block/retry flow with and without Redis, using real
installation, Chromium UI/API checks and cleanup.

## Owner dashboard controls

Open **Evidence storage** in the sidebar or follow the storage link from workspace
diagnostics. The page reads capacity through a read-only connection, shows used/limit/
available bytes and file count, and preserves the exact current byte limit in its
editable field. Human-readable sizes supplement the exact values.

Presets fill 100 MiB, 1 GiB or 10 GiB without saving. Enter a whole-byte value from
1 MiB through 1 TiB, review current usage, check the authorization box, and select
**Apply storage limit**. Editing the field, choosing a preset, starting a request or
changing pages clears that confirmation. No update occurs during page load, polling
or preset selection. The storage page refreshes only on explicit refresh or a successful
update; it does not reload while an owner is editing.

The form sends the loaded `expected_revision` to the existing owner API. A concurrent
update returns 409 and disables further edits until **Refresh status** reloads the
current policy. Uncertain/network failures show a fixed message and recommend refreshing;
there is no automatic retry. Revisions too large for JavaScript's exact safe integers
are refused by the browser controls; the owner API retains its existing integer range.
No backend error bodies or configuration secrets are rendered into update messages.

Lowering the limit below current usage does **not** delete evidence or change recorded
outcomes. It displays the capacity warning and may block later evidence commits. Existing
verified files remain downloadable under the original access/retention rules. Raising a
limit does not prove that a worker is ready or that the next bundle will fit. Retention,
backup cleanup and operator reconciliation remain their separate explicit procedures.

An unavailable/corrupt capacity snapshot returns a bounded 503 page without creating or
repairing the database/policy. The page and updates require ordinary owner authentication
and use private `no-store` responses. Supabase PostgreSQL persists these owner-scoped records.
