# API deployment probes

Use public `GET /health/live` to check that the API process responds. Its existing
`200 {"status":"ok"}` response is independent of storage, workers and providers.
A storage failure should not trigger an automatic restart/recovery loop based on
liveness alone.

Use **owner-authenticated** `GET /health/ready` to observe existing API storage.
Use the same Basic authentication as the dashboard: username `testatlas`, password
from the private `TESTATLAS_RUN_ACCESS_TOKEN`. Configure a monitor with its own
private credential injection; never put the password in a URL, committed probe
manifest, shell command arguments or public health page. This MVP uses a shared
single-owner credential; do not distribute it to an untrusted monitoring service.

The endpoint returns `200` for a successful storage observation, or `503` with
fixed `reason_code: "storage_unavailable"` for an unavailable observation. Missing or
invalid authentication returns `401`; disabled owner mode returns `503` before any
storage inspection. Responses, including auth failures, have `Cache-Control: no-store`
and `Referrer-Policy: no-referrer`.

```json
{
  "status": "ready",
  "scope": "api_storage_readability",
  "reason_code": null,
  "execution_verified": false,
  "admission_guaranteed": false
}
```

The probe checks that the existing database is a private regular file owned by the
API's OS user, opens SQLite in read-only mode, verifies required tables/columns and
reads one run identifier and the storage-policy row in one transaction. It does not
load run payloads or capture bytes, scan/count all results, initialize/migrate a
schema, repair storage, create grants, write probe rows, lease work or contact
GitHub, an AI provider or Docker. SQLite lock waits are capped at 250 ms; SQL uses a
one-second progress deadline. Slow filesystem operations are outside that SQL deadline.

The scope is deliberately limited. A successful observation does **not** prove write
availability, full database/row integrity, free disk or evidence quota, application
readiness, a recently reporting worker, container isolation, cleanup, or admission
of the next execution. An API without an execution backend can be storage-ready.
Likewise a full evidence quota or busy worker does not make saved results unreadable.
Use `/api/v1/runs/workspace/status`, the worker inspector and the execution-specific
admission checks for those separate questions. State can change after any observation.

For `503`, inspect the intended database mount/path, private ownership/permissions,
lock contention and package/schema compatibility on the host. Do not replace an
existing database with an empty one or bypass cleanup holds. Use the reviewed
[backup/recovery procedure](database-backup.md) if recovery is needed. A later
successful check observes recovery; it does not repair the previous fault.

API checks cover owner access, disabled mode, unchanged bytes, missing/corrupt or
non-private files, missing schema/policy, lock contention and query deadlines.
Fresh-wheel HTTP acceptance verifies readiness, then deliberately makes its own
synthetic database unavailable and checks `503`, unchanged liveness and no file
recreation. Packaged Docker acceptance checks storage after real healthy/defect
executions and API restart. This does not close production deployment/security gates.
