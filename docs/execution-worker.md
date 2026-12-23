# Milestone 3: offline UI/API execution and evidence

## Behavior

The dedicated worker now performs setup and keeps the application alive while a separate container
runs platform-owned pytest/Playwright test templates. The runner shares only that application's
network namespace, which has no egress; it has separate filesystem, PID, and IPC namespaces. No
repository files, generated shell commands, provider keys, host paths, or Docker socket are mounted
into the runner. Inputs to the test template are serialized JSON. Chromium's sandbox stays enabled.

After execution, validate the run ID, execution attempt ID, full commit SHA, and all test IDs against the saved suite, exit-code consistency, observed
HTTP statuses, artifact paths/types/sizes, and checksums. Both containers must be removed before a
successful result is stored. Test outcomes and private evidence BLOBs commit in one SQLite
transaction. The database is owner-readable/writable only; newly created storage directories are
private. Existing parent directories must still be operator-controlled. Readiness alone never generates passes. Partial/unverifiable output is rejected and
leaves no verified per-test results; a failed worker does not mean every test failed.

The initial hosted suite limit is 25 tests. Larger/empty suites are blocked without truncation.
The existing 5 MiB individual, 20 MiB aggregate, and 100-artifact ceilings also apply; request policy
can lower the aggregate ceiling. UI screenshots and traces, sanitized HTTP status observations,
pytest results, and JUnit XML are supported. API response bodies and authorization headers are not
explicitly collected. Browser traces/screenshots/JUnit can still contain sensitive application data.
They are not automatically redacted and must be reviewed before sharing. No artifact is used for
training.

## Authenticated API

- `POST /api/v1/runs/{id}/executions`: request an execution attempt.
- `GET /api/v1/runs/{id}/executions/latest`: latest outcome and artifact metadata.
- `POST /api/v1/runs/{id}/executions/cancel`: cancel work owned by this worker.
- `GET /api/v1/runs/{id}/executions/{attempt}/artifacts/{artifact}`: download verified bytes.

The run dashboard reads actual test outcomes and shows the expectation basis, expected/actual HTTP status, JSON-shape failures,
duration, error category, and evidence links. Artifacts are scoped to the run/attempt, require the
same authentication, use attachment disposition/no-store/nosniff, and are integrity-checked on read.
The legacy `/dashboard` still uses its separate result-source interface; saved results are under
`/dashboard/runs`.

The default API has no execution backend and records `execution_not_configured`. Never give the
public API Docker privileges. Backend injection exists for controlled tests and a future remote
worker adapter. Provider configuration and AI behavioral-test generation remain separate features.

## Dedicated worker configuration

Use the read-only [worker configuration inspector](worker-doctor.md) to find missing
profile/image/daemon prerequisites before consuming jobs. It never starts workloads
or opens the run database, and does not replace controlled execution acceptance.

First meet the deployment/security review requirements from `preflight-worker.md` and
`runner-threat-model.md`. Use the same application policy/profiles as preflight, plus a separate
approved runner image, seccomp profile, and loaded AppArmor profile. The runner image must contain
Python, pytest, GNU tar, Playwright's Python package, matching Chromium binaries, and browser OS
dependencies. Preload it by a real manifest digest. Image-declared volumes are rejected.

Chromium sandboxing needs appropriate nested namespace permissions in the reviewed runner profiles;
the namespace sandbox also needs its chroot syscall permitted inside that nested namespace.
No host capability is added to enable it. Missing browser support causes failed tests, not a fallback to `--no-sandbox`. The fixture profiles
are only for controlled CI, not approval for arbitrary hosted repositories. Runner IPC is private
with a bounded 256 MiB shm; `--ipc=host` is never used. Container memory/CPU/PID limits apply to each
of the two containers; the worker's whole-run deadline covers both. Budget host capacity accordingly.

Create a runner-policy JSON with exactly `image_ref`, `seccomp_digest`, `apparmor_digest`, and
optionally `run_uid` (default 10001). Digests are real `sha256:...` values. Then run:

```bash
uv run python -m testatlas.sandbox.execution_worker \
  --database /private/testatlas/runs.sqlite3 --run-id SAVED_RUN_UUID \
  --policy /private/testatlas/app-policy.json \
  --seccomp /private/testatlas/app-seccomp.json \
  --apparmor /private/testatlas/app.apparmor --apparmor-name testatlas-app \
  --runner-policy /private/testatlas/runner-policy.json \
  --runner-seccomp /private/testatlas/runner-seccomp.json \
  --runner-apparmor /private/testatlas/runner.apparmor --runner-apparmor-name testatlas-runner
```

Use a deliberately private shared SQLite path to view worker results in the dashboard. This is
single-owner/single-worker operation, not distributed transport. A durable database lease excludes
setup and test execution from overlapping across processes. An interrupted lease or unconfirmed
cleanup blocks subsequent work until operator reconciliation. Stop old workers before upgrading;
there is no automatic orphan reaper. Container supervisors use distinct non-root UIDs and wall-clock
timers, but stopped orphan containers still need removal after a worker/host crash.

## Validation and boundaries

Unit/API tests cover outcome binding, malicious evidence, authenticated downloads, integrity failures,
persistence, worker exclusion, cancellation, and no false passes. The offline fixture workflow builds
a trusted, dependency-provisioned browser image, resolves it to a manifest digest in a loopback-only
CI registry, then checks real UI/API passes/failures, screenshots, traces, and cleanup. This validates
only the controlled fixture; arbitrary Vite repositories still need cached dependencies and broader
security validation.

Remaining: controlled package access, queue/lease recovery, retention/deletion and storage quotas,
source/API-contract-backed test expectations, private checkout, deployed URL intake, per-user AI
provider keys, and evidence-grounded AI failure explanations. The current error categories explain
observations and execution blockers; they do not assert application root causes.


Reviewed GET contract runs use the same isolated runner and evidence path. See the
[contract compiler guide](contract-tests.md) for the bounded schema subset and immutable review
provenance. A passed contract test must report the plan's expected status and, when required, a
positive JSON-shape observation. Existing smoke tests retain their HTTP 200/visible-body checks.

## Disposable test credentials

[Execution-only credentials](test-credentials.md) support named UI login fills and API bearer tokens.
Use the dashboard's execution fields, the optional execution POST body, or standalone worker
`--credentials-file /private/path.json`. Referenced values must be supplied again for each execution;
no reusable credentials are stored. These runs set `restricted_evidence: true`, omit raw captures
and detailed pytest/JUnit output, and store normalized structured results plus minimal host-generated
JUnit. Existing anonymous executions retain their prior evidence behavior.

## Durable background requests

Use [the durable execution queue](execution-queue.md) to save credential-free requests from the dashboard and consume them with this worker's `--queue` mode. In-flight crash recovery retains the cleanup lock; pending requests survive restarts.
