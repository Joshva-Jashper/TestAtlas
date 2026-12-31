# Explicit evidence retention

Operators can preview and purge the stored file data for one exact execution
attempt. This covers execution screenshots, traces, observations and report files
in the PostgreSQL evidence table. No scheduled deletion is enabled by default.

Preview with the same private run database used by the service:

```sh
python -m testatlas.sandbox.retention \
  --owner-id AUTH_USER_UUID \
  --attempt-id ATTEMPT_UUID --minimum-age-days 30
```

Review the attempt/run IDs, artifact count, bytes and proof digest. To apply that
exact reviewed preview:

```sh
python -m testatlas.sandbox.retention \
  --owner-id AUTH_USER_UUID \
  --attempt-id ATTEMPT_UUID --minimum-age-days 30 \
  --apply --expected-digest REVIEWED_SHA256
```

There is no force option, public deletion endpoint or automatic replay. The CLI
uses private database credentials and an explicit owner UUID for operator authorization. It returns a fixed blocked
reason on refusal; output contains IDs, counts, timestamps and digests, never file
contents. A missing database is rejected rather than created by this command.

## Eligibility and transaction

The configurable minimum age is 1..3650 whole days, default 30. Age starts at the
most recent terminal save recorded by this version, not application-provided
creation times. Verified operator reconciliation records a fresh terminal age too.
Existing attempts without this timestamp are ineligible; schema
migration does not invent their age. A fresh save invalidates an older preview.

The attempt must be terminal, have confirmed cleanup, match its saved run/commit
and have no active worker lease or queued/running job ownership. Missing, naive,
future or otherwise uncertain clocks block deletion. Artifact metadata must match
the exact stored file set, sizes and hashes; missing, extra or corrupted files block
the operation. Empty inventories are not purged.

Apply rechecks these conditions under a PostgreSQL write transaction and verifies the
reviewed digest against the current attempt, retention timestamp, policy and
artifact metadata. It deletes only that attempt's file rows and inserts an audit
record in the same transaction. An audit failure rolls back the deletion. Competing
requests serialize; later requests report that the attempt was already purged.
Deletion removes the owner's current evidence rows in PostgreSQL. MVCC page versions, replicas, backups, prior downloads and requests already reading evidence can retain older bytes. This is a logical retention operation, not a guarantee of forensic erasure.

## History and expired downloads

Plans, execution outcomes, module counts, failure observations and artifact metadata
(including original hashes) remain unchanged. History, comparisons and explanation
snapshots continue to describe the recorded execution. Expired files cannot be
restored by resaving that execution; request a new execution for fresh evidence.

Authenticated download requests for known purged artifacts return **410 Gone** with
`Cache-Control: no-store`. Unknown artifacts and wrong run/attempt scopes retain
404 behavior; authentication is still required. The read-only endpoint
`GET /api/v1/runs/{run_id}/executions/{attempt_id}/evidence-status` exposes the purge
audit. `not_purged` means no retention tombstone exists, not that every file has
passed a fresh integrity check. The latest-run dashboard labels expired evidence
and retains outcomes. Historical snapshots and HTML comparisons also label purged
files without download links, independently for current and baseline attempts.
Saved metadata and link-history/revocation controls remain accessible. Existing
JSON report URLs, stale pages and prior bookmarks may lead to the explicit 410 page.

Source analysis, generated plans, private source snapshots outside the evidence
table, preflight metadata and backups are outside this retention slice. Tenant
policies, scheduled/batch expiry and object-storage lifecycle integration remain
future work.

Purging evidence also restores logical capacity under the
[shared evidence storage quota](evidence-storage.md). Retention eligibility and the
reviewed proof remain required; quota pressure does not enable automatic deletion.

## Personal account controls

Verified personal accounts can now [review exact-attempt evidence retention](personal-execution.md#reviewed-personal-evidence-retention)
from their saved result. The same eligibility, digest, integrity and atomic-audit
checks apply. This adds a same-origin, explicitly confirmed owner-bound removal API;
it does not add a public unauthenticated endpoint, force mode or scheduled deletion.
The request's run/attempt pair is verified inside the retention transaction. The
shared service also validates the complete saved execution identity before eligibility
is accepted. Quota editing and backup administration remain operator workflows.
