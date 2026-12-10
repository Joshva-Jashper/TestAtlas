# Operator reconciliation of interrupted attempts

The offline recovery command previews and explicitly applies cleanup for one held execution or
preflight. It removes only stopped, expired containers owned by that exact attempt on its original
local Docker daemon. It never kills a running container, automatically retries tests or treats an
old heartbeat as authority to release a lock.

This is a controlled recovery tool for the experimental dedicated worker. It does not replace the
independent production sandbox review or provide automatic orphan reconciliation.

## Which attempts are supported

New configured Docker executions and preflights bind their attempt to the daemon ID and a recovery
not-before time **before checkout**. That time includes the requested wall-clock limit plus 30 seconds.
Application and runner containers carry exact attempt, kind and expiry labels. Redis remains inside
the application container and is covered by its removal.

Recovery requires a held lease for that attempt, exactly one saved execution/preflight, a matching
immutable daemon binding, an expired recovery deadline, no recent non-stopped queue-worker contact,
and stopped/expired correctly named and labelled containers. A missing container is acceptable only
after successful inventory queries against the original bound daemon. Daemon errors, clock/metadata
ambiguity and unlabelled matching names do not establish absence.

Older attempts without daemon bindings, direct backend callers outside the coordinating services,
and containers without the new labels are unsupported. There is deliberately no override to adopt
an arbitrary daemon or strip these ownership checks.

## Operator procedure

1. Stop **all** execution, preflight and queue workers using this database/daemon, including any API
   process configured to execute work. Disable new execution starts during recovery. Inspect the
   processes yourself: `--workers-stopped` is your explicit assertion, not automatic proof of shutdown.
2. Wait for the attempt deadline and container watchdogs to expire. Do not force-stop containers
   through this command. Recent queue contact also prevents recovery for at least 15 seconds after
   the last report; future contact timestamps block until the clock issue is resolved.
3. Preview the exact held attempt, using its ID from the dashboard/history:

   ```sh
   uv run python -m testatlas.sandbox.reconcile \
     --database /private/testatlas/runs.sqlite3 \
     --attempt-id ATTEMPT_UUID
   ```

4. Review the output. A successful preview contains `status: eligible`, a `proof_digest`, the
   execution/preflight kind, daemon identity hash, and exact stopped container IDs/names/expiries.
   The preview does not remove resources or change the saved attempt. Eligibility describes the
   technical checks; it does not prove that you stopped worker processes.
5. Apply only that reviewed preview after completing step 1:

   ```sh
   uv run python -m testatlas.sandbox.reconcile \
     --database /private/testatlas/runs.sqlite3 \
     --attempt-id ATTEMPT_UUID \
     --apply --workers-stopped --expected-digest PROOF_SHA256
   ```

6. Inspect the returned audit and refreshed attempt, then restart the dedicated queue worker.
   Pending jobs can proceed. The interrupted attempt itself is never replayed automatically.

Commands use the existing `DockerCLI` local Unix-socket restriction. Use the original daemon and
private local database; the tool refuses a different daemon even if it has no matching containers.
There is no recovery endpoint on the HTTP API and no force flag.

## Apply guarantees and limits

Apply rechecks the complete preview and exact digest before removing anything. It removes by immutable
container ID with `docker container rm`, without `--force`. If a container starts between inspection
and removal, Docker must reject that removal; the lease remains held. Names alone are never removal
authority. Inventory includes matching names and all containers carrying the attempt label, so an
unexpected or unlabelled collision prevents recovery.

After removal, the command verifies absence again and checks the daemon identity again. It then
atomically checks unchanged attempt/binding/lease state and no new recent queue contact, saves the
reconciled attempt and associated queue status, inserts an audit entry, and releases that exact lease.
A database error rolls back all of these changes. The audit includes the previous status/reason,
removed IDs, proof digest, timestamp and fixed `orphan_cleanup_verified` reason; it contains no raw
Docker output or repository logs.

A formerly running attempt becomes `failed` with reason `worker_interrupted`, cleanup confirmed and
a `reconciled` event. No pass/fail test observations are invented. Existing terminal failures retain
their reason, outcomes and private evidence; only confirmed cleanup and the event are added. The
dashboard's worker-interruption explanation separates missing test outcomes from application defects.

Docker removals and SQLite commits are not one transaction. If removal succeeds but the final commit
fails, the lock remains held. Stop workers, inspect again, review the new digest and retry; already
absent resources can then be verified. Do not manually delete the lease. A changed payload, ownership,
clock condition or newly reporting worker can prevent completion even after resources were removed.

The stopped-worker procedure is essential: no heartbeat or Docker snapshot can fence an arbitrary
still-running old process. This tool is not safe automatic recovery against a live owner. Distributed
fencing, automatic orphan cleanup, browser recovery actions, broader legacy recovery and production
security validation remain future work.

## Validation

Unit tests cover execution/preflight recovery, preview-only behavior, exact digest checks, wrong
names/labels/daemon, live/unexpired resources, recent worker contact, partial removal and failed absence,
changed database state, transactional rollback, preserved outcomes/artifacts and safe CLI errors.
Dedicated Docker tests verify real stopped-container removal and refusal of running or unlabelled
containers. Existing queued Express UI/API tests also exercise new daemon binding and container labels.
