# Dedicated personal immediate-execution worker

The dedicated execution worker has an opt-in, owner-verified HTTP control mode for
private checkout and credentialed tests. The worker executes the existing isolated
backend on its assigned Docker host. The shared TestAtlas API receives no Docker
socket and does not start repository commands. This development/test slice supplies
the control API and CLI; account-screen integration and proxy deployment acceptance
remain subsequent work.

## Assign and configure the worker

Use the existing private Supabase database/Auth settings and reviewed application and
runner profiles from [execution worker setup](execution-worker.md). Assign exactly one
verified account UUID with `--owner-id`. The worker does not create users, discover
accounts, choose an owner from a request or launch other workers.

```sh
uv run python -m testatlas.sandbox.execution_worker \
  --owner-id AUTH_USER_UUID --serve \
  --browser-origin https://account.example \
  --allow-immediate-execution \
  --policy app-policy.json \
  --seccomp app-seccomp.json --apparmor app.apparmor --apparmor-name testatlas-app \
  --runner-policy runner-policy.json \
  --runner-seccomp runner-seccomp.json \
  --runner-apparmor runner.apparmor --runner-apparmor-name testatlas-runner
```

The listener defaults to `127.0.0.1:8766`; only IPv4/IPv6 loopback binding is accepted.
Omit `--allow-immediate-execution` for read/cancel controls without new admissions.
`--serve`, `--queue` and `--run-id` are mutually exclusive. Gateway mode rejects
credential files. New admission is independent of the shared API's queue flag.

Configure one exact HTTPS browser origin. HTTP is accepted only for loopback origins
in local development. Paths, wildcards, URL credentials, queries and fragments are
rejected. Cross-origin and ambiguous Origin headers fail closed. Forwarded headers
cannot choose the allowed origin or owner; CORS and slash redirects are disabled.

A reviewed TLS proxy on the worker host can route a fixed account-specific path to
that worker and strip the routing prefix. Every worker still verifies the Supabase
bearer identity against its configured owner. Do not let a request choose arbitrary
upstream URLs or expose the listener directly. Review proxy body buffering, logs,
timeouts and access policy before sending credentials; request bodies must not be
written to proxy logs or temporary files. This repository change does not configure,
publish or approve that proxy. Hosted tenant settings remain development/test only.

## Review, then admit one execution

All routes require a Supabase bearer verified online for each request. Operator Basic
credentials are rejected. A different verified account receives a fixed not-found
response even when it owns a plan with the same UUID in its separate workspace.

| Method | Worker route | Purpose |
| --- | --- | --- |
| GET | `/api/worker/v1/status` | Admission flag and configured capabilities, not runtime readiness |
| GET | `/api/worker/v1/runs/{id}/requirements` | Saved plan digest, latest attempt and named/bearer requirements |
| POST | `/api/worker/v1/runs/{id}/executions` | Explicitly consented immediate admission |
| GET | `/api/worker/v1/runs/{id}/executions/{attempt}` | Owned, identity-validated saved attempt |
| POST | `/api/worker/v1/runs/{id}/executions/{attempt}/cancel` | Empty JSON; cancel the exact local active attempt |

Requirements are read from one owner-scoped, read-only, repeatable-read PostgreSQL
snapshot. The response contains names and test IDs, never secret values. Review the
saved suite through the account plan-inspection controls as well. Supported immediate
suites are ready smoke, contract or interaction plans with one to 25 tests. Discovery
and unsupported setup remain unavailable through this control API.

POST requires `plan_sha256`, `latest_attempt_id` (including an explicit `null` when
none exists) and literal boolean `allow_execution: true`. Public credential-free
execution needs no other fields. A private plan additionally requires `private_access`
with `github_token` and literal `allow_private_source: true`. Public plans reject that
field. Optional `test_credentials` uses the existing `allow_test_credentials: true`,
named `values` and/or `api_bearer` maps. Supply exactly the reviewed named references
and required bearer test IDs, and use a capable backend. Checkout access cannot be
reused as an application credential. Owner IDs, commands, replacement plans and worker
URLs are not accepted. Validation errors never reflect body values or map keys.

The reviewed plan digest, latest attempt, worker lease and initial execution record
are checked/claimed together under the owner's PostgreSQL write lock. The transaction
either commits the lease and attempt or commits neither. A changed plan or a competing
submission invalidates the old review. Repeating the same successful request cannot
silently run it again, including after its first attempt finishes. Refresh requirements
and execution history before deliberately authorizing another attempt.

Credentials stay in the request and active worker task. The GitHub token is used only
for bounded, pinned Git-data checkout and discarded on rejection/completion. Application
credentials go only to the capable isolated runner; existing restricted-evidence rules
apply. No queue request, credential file, credential vault or recovery snapshot receives
these values. Response metadata remains account-private and must be reviewed before
sharing. All control responses use `no-store`, `no-referrer` and `nosniff` headers.

Requests have a 256 KiB body limit and a ten-second body-read deadline. The listener
uses bounded connection concurrency, disables access logs and ignores proxy headers.
Request bodies, Authorization headers and upstream exception text must remain absent
from infrastructure logs as well.

## Cancellation, disconnects and restart

An admitted request is asynchronous. A lost HTTP response or browser close does not
prove that admission failed or that the execution stopped. Check owned history/result
records before retrying. A repeated stale review receives a conflict; it is never
automatically replayed. A cancellation can lose a race to terminal completion, whose
recorded outcome remains authoritative.

Cancellation stays available when admissions are disabled and is bound to the exact
attempt and local task while holding the service lock. Another attempt cannot be
cancelled through an older link. After a worker restart, an existing running record
without a local task requires the existing operator reconciliation flow; this gateway
does not steal a lease, resume execution or pretend that cleanup completed. Graceful
shutdown cancels local active work and waits for the existing cleanup protocol.

## Acceptance boundary

Tests use real disposable PostgreSQL, online-verifier responses through controlled Auth
transport, verified mocked private Git objects and deterministic execution backends.
They cover foreign-owner isolation, consent/error privacy, request limits, private and
named/bearer inputs, atomic rollback, competing claims, stale reviews, cancellation,
restart holds and real loopback HTTP handoff. These do not establish hosted Auth/TLS,
live private GitHub/Docker execution, proxy deployment or independent sandbox security
acceptance. Existing release gates remain open. No schema migration is required.

## Account-screen controls

Set `TESTATLAS_TENANT_IMMEDIATE_CONTROLS_ENABLED=true` on the account API only after
configuring a reviewed same-origin proxy route at `/workers/{verified-account-uuid}/`.
Strip that prefix when forwarding to the account's fixed loopback worker. The browser
gets its UUID from the online-verified `/api/v2/me` response; it cannot enter an upstream
URL. The worker independently verifies its assigned owner. This flag requires complete
Supabase database settings and defaults to false. It does not create proxy routes or
workers or enable admissions on a worker.

Open **Execution**, then **Review worker requirements**. Review the commit, selected
checks and latest attempt. Private checkout asks for a fresh GitHub token and separate
source consent. Required named and API-bearer fields ask for explicit credential consent.
Changes to inputs clear execution consent. Submission clears all values and checkboxes
before starting the request. Closing the screen, changing plans or signing out clears
the form and invalidates late responses. Inputs stay out of browser persistent storage.

Admission shows an acknowledgement with **Open immediate result** and exact-attempt
cancellation. Use saved history/result controls for outcomes and evidence. Failed or
ambiguous admission clears the form and requires a fresh requirements review; the
browser does not retry automatically. A closed browser cannot prove an admitted run
stopped. The UI and routing are development/test capabilities; live proxy, hosted Auth
and private Docker acceptance remain separate release gates.

Worker responses are validated before the account form appears. Capability flags must
be literal booleans; the latest attempt ID and status must agree, and requirement names
and bearer IDs must match the selected saved plan. Malformed responses leave credential
fields unavailable. Unsupported setup cannot submit through this form. Repeated submit
events are guarded locally as well as by the worker's atomic reviewed admission.
Cancellation displays a recorded status only for a matching attempt and a valid status
and cleanup flag; inconsistent responses require reviewing saved history.
