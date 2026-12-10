# Durable execution queue

Saved runs can be submitted as durable, credential-free execution jobs. The API saves a request;
a separate dedicated worker performs checkout and calls the existing isolated execution backend.
The API process does not execute repository commands. This is a single-machine SQLite queue with
one shared execution slot, not a distributed scheduler or a production security approval.

## Dashboard and API

Open a saved run and choose **Queue saved tests without credentials**. The queue panel shows recent
jobs, their status, linked attempt ID, reason and cancellation request. It refreshes while a request
is queued or running. Execution results and private evidence remain in the existing results/history
views; a queued request is never counted as an executed test or a pass.

The authenticated, same-origin run endpoints are:

| Method | Path suffix under `/api/v1/runs/{run_id}` | Behavior |
| --- | --- | --- |
| POST | `/jobs` | Save a request; return 202 with a job ID |
| GET | `/jobs` | Latest 20 requests for this run |
| GET | `/jobs/{job_id}` | Status scoped to this saved run |
| POST | `/jobs/{job_id}/cancel` | Cancel pending work or request active cancellation |

POST `/jobs` takes no body (or an empty JSON object). Commands, provider keys, test credentials and
configuration overrides are not accepted. Runs requiring named secrets or bearer tokens must use
immediate execution; optional credentials cannot be added to a queued request. Existing immutable
plans, selected models and source review remain unchanged.

There can be at most 100 queued/running requests per database. Repeated submissions for a run with
an active request return that same job. Once it finishes or is cancelled, a new submission creates a
new job. Queue capacity exhaustion returns 429. Jobs are selected oldest first among queued requests;
immediate executions and preflights share the same worker slot and can delay dispatch.

## Dedicated worker

Use the same private database file and the same operator-reviewed security/image policies described
in [the execution worker guide](execution-worker.md). Run on the dedicated Docker worker:

```sh
uv run python -m testatlas.sandbox.execution_worker \
  --database /private/testatlas/runs.sqlite3 \
  --queue \
  --policy app-policy.json \
  --seccomp app-seccomp.json \
  --apparmor app.apparmor \
  --apparmor-name testatlas-app \
  --runner-policy runner-policy.json \
  --runner-seccomp runner-seccomp.json \
  --runner-apparmor runner.apparmor \
  --runner-apparmor-name testatlas-runner
```

`--queue` and `--run-id` are mutually exclusive. Queue mode rejects `--credentials-file`. The worker
polls once per second. API and worker processes may share this local database under the same private
OS account. The API receives no Docker socket. Do not put SQLite on a shared network filesystem.

## Claims, cancellation and restarts

A transaction creates the execution attempt, claims the existing worker lease and links the job.
If any step fails, all three roll back. Competing consumers cannot claim the same pending job or run
alongside another owner. Full saved-plan and commit hashes are checked at claim time. Phase/result
writes update the job state in the same transaction as the attempt and its evidence.

Pending requests survive API and worker restarts. A cleanly stopped worker cancels its active run,
waits for teardown and leaves other pending requests intact. Active cancellation is saved as a request
for the owning consumer; it is not a claim that cleanup has already completed. Completion can win a
race with cancellation, in which case the observed result remains authoritative.

A hard worker crash leaves the attempt and worker lease in place. Restarting **does not** replay that
attempt or release its lock based on elapsed time. Pending jobs wait until an operator reconciles the
existing containers, execution state and cleanup lease. The sandbox watchdog bounds container lifetime,
but elapsed time alone is not proof of cleanup. The job remains `running` if its owner died; it must
not be interpreted as proof of a live worker. Automatic orphan reconciliation remains future work. The offline
[operator reconciliation command](operator-reconciliation.md) now supports explicitly reviewed cleanup
for newly bound attempts after all workers are stopped.
[Worker contact diagnostics](queue-worker-health.md) now distinguish recent, stale, stopped and unknown
queue-consumer contact, without changing execution or cleanup state. Never delete a lease merely to
unblock the queue.

The queue deliberately has no automatic retries: UI/API workflows may mutate state, and a crash does
not establish whether an operation already happened. A changed or corrupt queued plan stops the
consumer rather than substituting a different plan or silently skipping the request.

## Validation and remaining scope

Tests cover database reopen and hard process exit, competing submissions/claims, transactional rollback,
plan binding, capacity, FIFO selection, cancellation, cleanup holds, graceful worker shutdown, authenticated
API access and dashboard controls. Real Docker fixtures queue Express UI/API suites with and without
Redis, persist evidence, and verify teardown and fresh Redis state on a second request.

Remaining: distributed PostgreSQL-backed dispatch, automatic orphan reconciliation,
browser recovery actions, tenant quotas, retained-job pruning, fair scheduling and retry policies. Credential
vaults are required before queued secret-bearing tests can be supported.
