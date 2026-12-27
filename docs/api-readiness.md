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

The probe opens an owner-scoped, read-only PostgreSQL snapshot, checks required table/column projections with `LIMIT 0`, and validates that owner's storage-policy row. Statements are bounded by a 250 ms PostgreSQL statement timeout; connection establishment has its separate five-second timeout. It reads no capture bytes and performs no schema repair, probe insert, lease acquisition or worker action. A database round trip is required; GitHub, AI providers and Docker are not contacted.

The scope is deliberately limited. A successful observation does **not** prove write
availability, full database/row integrity, free disk or evidence quota, application
readiness, a recently reporting worker, container isolation, cleanup, or admission
of the next execution. An API without an execution backend can be storage-ready.
Likewise a full evidence quota or busy worker does not make saved results unreadable.
Use `/api/v1/runs/workspace/status`, the worker inspector and the execution-specific
admission checks for those separate questions. State can change after any observation.

For `503`, inspect private Supabase connection settings, TLS trust, migrations, grants, locks and the owner's policy row. Do not substitute an empty database or bypass cleanup holds. See [backup and recovery](database-backup.md).

Disposable PostgreSQL tests cover authorization, disabled mode, policy faults, private connection failures and read-only observations. Installed-package acceptance exercises the same PostgreSQL backend. These checks do not establish a hosted connection, production readiness or successful real-user authentication.
