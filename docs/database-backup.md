# Private database backup and recovery

The Linux operator CLI creates a standalone SQLite snapshot containing **all database tables**:
saved plans and source analysis, results and evidence BLOBs, quotas/retention clocks and
purge records, link/revocation metadata, queue jobs, leases, daemon bindings and recovery
audits. It does not read `.env`, credentials or application source checkouts, contact
providers/Docker, activate a restored database, start workers, release locks or replay jobs.
Use the same TestAtlas code version when verifying/restoring; this is not a cross-version
migration or a backup of container images, daemon resources, configuration or external services.

## Create and verify

1. Stop the API and **all** preflight/execution/queue workers that use this database.
   `--workers-stopped` is your explicit assertion, not proof of process shutdown. All
   database and output-path ancestors must remain under operator control throughout.
2. Keep backups outside the repository in a private directory. Source files must be
   regular, owned by the current user and inaccessible to group/others; final-component
   symlinks are refused. An existing output directory must also be owner-only. New
   output directories use mode 0700; snapshot files use 0600. Permissions on existing
   directories and the source database are never changed by the CLI.
3. Create a new snapshot, using the initialized application's database:

   ```sh
   uv run python -m testatlas.backup create \
     --database /private/testatlas/runs.sqlite3 \
     --output /private/testatlas-backups/snapshot.sqlite3 \
     --workers-stopped
   ```

4. Save the returned `sha256` and the exact application commit/configuration identity in
   your private operational records. Verify the snapshot independently:

   ```sh
   uv run python -m testatlas.backup verify \
     --database /private/testatlas-backups/snapshot.sqlite3
   ```

The JSON report contains fixed status/reason codes, row counts and recovery indicators,
never row contents or supplied file paths. Success exits 0, blocked operations exit 2,
and handled interruption exits 130. `--timeout-seconds` sets a 1..3600 second progress
budget (default 60), checked during SQLite work and checksum reads.

SQLite's backup API captures committed WAL contents; copying only the active `.sqlite3`
file with a generic file-copy command can omit them. The snapshot uses DELETE journal
mode and needs no live WAL/SHM sidecars. A structural check and required-schema checks
run before publication; unknown additional tables are included too. Uninitialized or
unrelated databases are refused. Creation uses a private temporary file, file/directory
sync and atomic no-replace publication. Existing destinations, including symlinks and
racing creators, are never overwritten. Normal failures discard the temporary copy.
If filesystem failure leaves an uncertain output, inspect and verify it before retrying
with another new name. Abrupt termination can leave private `.testatlas-backup-*`
partials; inspect/remove abandoned copies only with operators stopped and include them
in backup retention. This does not encrypt the backup: protect its storage and transfer
as private evidence. A checksum detects changes; obtain it through a trusted channel.

## Restore to a new, inactive database

Stop every API/worker process first. Restore only into a **new** path, binding the
operation to the checksum you reviewed:

```sh
uv run python -m testatlas.backup restore \
  --database /private/testatlas-backups/snapshot.sqlite3 \
  --output /private/testatlas-recovery/runs.sqlite3 \
  --expected-sha256 REVIEWED_SNAPSHOT_SHA256 \
  --workers-stopped
```

The checksum is checked before copying and again before publishing; the original and
snapshot remain unchanged. The report always marks restored copies
`requires_operator_review: true`. It does not change the configured database path.
Before pointing an API or worker at the restored copy:

- Verify the returned copy, application version, intended run/evidence identity and
  backup age. Review pending jobs: restoring an older queue can replay work already
  performed after the snapshot. Do not start queue consumers until that is resolved.
- Review retention/purge and revocation decisions made **after** the backup. An older
  snapshot predates those decisions; reapply required removals before exposing data.
  Backups themselves need an operator-managed retention policy.
- Configure a **new evidence-link signing secret** before serving restored evidence.
  Old registry state can predate revocation; rotating the external signing secret
  invalidates earlier download capabilities. The CLI never reads or changes that secret.
- Inspect the actual original daemon and perform the existing
  [operator reconciliation procedure](operator-reconciliation.md) for held/interrupted
  attempts. Leases, cleanup holds, bindings and audit records are preserved, not reset.
  Missing daemons or ambiguous container state remain blockers. A successful snapshot
  or restore is not proof of container cleanup or permission to release a reservation.
- Point the reviewed deployment at the new path, check owner-only evidence access and
  results, then deliberately resume appropriate workers. Keep the original database
  unchanged until the recovery has been accepted.

A database-only restore cannot roll back target-application state or reconstruct missing
Docker resources. Practice recovery against a private inactive copy before relying on it
for the supported-profile release. Clean-host deployment/recovery acceptance remains a
separate release gate.

## Controlled executed-evidence acceptance

The [packaged container probe](packaged-container-acceptance.md) now rehearses recovery
after real offline UI/API executions. It saves one additional pending job and a working
temporary evidence link, shuts down the API/consumers, then runs the installed backup
CLI to create, verify and restore a new private copy bound to the reviewed checksum.

The restored copy is opened only for a loopback acceptance inspection with no execution
backend/consumer. Both executions, completed jobs, explanation digests and all evidence
downloads must match the originals. The pending job must remain queued without an
attempt; no repository request or workload replay is permitted. Backup reports must
flag that pending work and the need for operator review.

The inspection configures a different fixture-only signing secret. The old link must
still be unexpired and have active, unrevoked registry metadata, yet fail redemption.
Owner downloads and a newly issued link must work. This tests external key rotation,
not automatic registry revocation or automatic restoration approval.

The CI report records snapshot/publication hashes, snapshot row counts, restored-artifact
counts and recovery observations. Raw SQLite copies, signing keys and bearer capabilities
are excluded from the uploaded artifact. The original database and snapshot must remain
unchanged. The restored publication hash describes the new copy before inspection;
issuing a fresh link deliberately changes only that acceptance copy's registry.

This prepared-host fixture does not replace a deployment-specific recovery drill,
external-resource reconciliation, backup-age/retention review or deliberate operator
activation. Its pending job is never resumed by the probe.
