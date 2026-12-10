# Queue worker contact and dispatch diagnostics

The queue dashboard and authenticated `GET /api/v1/runs/queue/status` endpoint report whether a
queue consumer has contacted the database recently and whether the shared execution slot is reserved.
These observations explain why a request may be waiting; they do not prove a worker is healthy,
that application tests are progressing, or that cleanup has completed.

## Observations

The dedicated `execution_worker --queue` consumer records contact before and after each dispatch poll
(normally once per second). Contact includes a random process identifier, the time, its current attempt
when it owns the worker lease, and a stopped marker on graceful shutdown. No hostname, process ID,
credential, repository output or provider key is stored in contact records. The public response omits
worker and lease identifiers; access still requires the existing private run credentials.

The contact registry is bounded to 32 entries. Stopped entries and entries older than five minutes
are pruned on later writes, except the entry associated with the current lease owner. Existing workers
can continue reporting at capacity; a new consumer fails closed if no entry can be reclaimed. Pruning
contact metadata never alters attempts, jobs, evidence or the execution lease.

A report within the last 15 seconds counts as recent. Stopped and future-dated reports do not count.
Future timestamps produce an explicit clock warning; wall-clock adjustments can affect contact ages.
A stale report does not prove process death. Cancellation, cleanup or storage delays may also delay
reporting. Time passage alone never releases the slot or authorizes replay.

## Dispatch states

| State | Observation | Next step |
| --- | --- | --- |
| `no_consumer` | Free slot, no recent queue consumer contact | Start or inspect the dedicated queue worker |
| `available` | Free slot and a recent queue consumer | Wait for dispatch; runtime prerequisites may still block execution |
| `occupied` | Reserved slot and recent contact from its owner | Monitor the recorded execution phases and results |
| `owner_unobserved` | Reserved slot, owner contact stale/stopped/unknown | Inspect the worker and reconcile execution/cleanup before touching a lock |
| `cleanup_hold` | Unconfirmed cleanup or inconsistent active-job state | Operator reconciliation is required |

Owner contact is tracked separately from idle consumers. A fresh idle worker cannot make an old
owner appear responsive. Direct executions and preflights currently do not publish queue-consumer
heartbeats; their reserved slot appears as an untracked owner, with that limitation stated explicitly.
There is no automatic classification of these owners as crashed.

The endpoint returns the observation time, queue/running counts, number of recently reporting
consumers, free/reserved slot, owner-contact classification and last owner heartbeat, clock warning,
and a fixed explanation. It is a read-only consistent database snapshot with `Cache-Control: no-store`.
An `available` snapshot is not a reservation; another request may claim the slot immediately afterward.

## Shutdown, storage failure and recovery

On graceful worker shutdown the consumer waits for the existing execution cancellation/teardown and
then records that it stopped. Cleanup failures retain the lease and execution reason. If contact
persistence fails, the consumer stops dispatching and its existing shutdown path cancels/tears down
active work; it does not keep executing without reliable contact persistence.

After a hard process exit, the last contact ages out while the durable attempt and lease remain.
The dashboard reports missing/stale owner contact without changing the execution status to a fabricated
failure or pass. Test results, cleanup confirmation and contact observations remain separate.

See [the queue guide](execution-queue.md) for launch and cancellation instructions. The [offline operator command](operator-reconciliation.md) supports reviewed cleanup of newly bound
attempts after all workers are stopped. Automatic orphan reconciliation, browser recovery actions, heartbeat coverage for direct/preflight workers, alerting,
distributed scheduling and independent production sandbox review remain outstanding.
