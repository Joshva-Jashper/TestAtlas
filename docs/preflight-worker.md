# Milestone 2: offline application setup

## Implemented behavior

A setup preflight now downloads a public GitHub snapshot for the saved full commit, validates and
repacks its regular files without extracting on the host, and stages them into an ephemeral Docker
workspace. The experimental adapter verifies the preloaded image digest/platform and exact Node
version, performs `npm ci --offline`, optionally builds, starts the app, and checks HTTP 200 on `/`
inside its own network namespace. Every container is removed after the probe, including failure and
cancellation paths. A ready result means readiness was observed temporarily, not that an app is still
running or that generated UI/API tests passed.

Snapshots are bounded to 20 MiB compressed, 64 MiB expanded, and 5,000 entries. Links, devices,
traversal, duplicate paths, `.git`, and unexpected archive roots are rejected. The fixed HTTPS
codeload URL includes the full commit; trust is in GitHub's HTTPS snapshot service. This is not a
cryptographic reconstruction of Git commit/tree objects. Source archive contents are never evaluated
on the host. A SHA-256 of the canonical tar is recorded for reproducibility.

## API and dashboard

Use the single-owner authentication from milestone 1 for all these endpoints:

- `POST /api/v1/runs/{id}/preflight`: create an asynchronous attempt (202).
- `GET /api/v1/runs/{id}/preflight`: latest phase events and terminal outcome.
- `POST /api/v1/runs/{id}/preflight/cancel`: cancel an active attempt owned by this worker.
- `/dashboard/runs/{id}`: setup phase history, reason code, cleanup confirmation, and unchanged
  not-run smoke-test counts.

The default API has no backend configured. It records a truthful `sandbox_not_configured` blocker
rather than invoking Docker or running commands locally. `create_app` accepts a backend/policy for
controlled testing or a future remote-worker adapter. Do not give the internet-facing API Docker
privileges. The standalone worker below is the path for dedicated-worker experiments.

Attempts survive restarts. SQLite enforces at most one running preflight across processes sharing
the database. An interrupted running attempt is not silently retried: it requires operator
reconciliation, because another workload could still exist. Any terminal attempt with unconfirmed cleanup also blocks new
work until an operator verifies/removes the orphan and reconciles the saved record. This version is a single-worker local
workflow; distributed scheduling and leases are still future work.

## Dedicated worker requirements

For a worker configured for both setup and test execution, the read-only
[worker inspector](worker-doctor.md) checks policy files, reported daemon capabilities
and preloaded images before any run is selected. Successful inspection is not runtime
readiness or a security approval.

This adapter is experimental and is not approved for arbitrary hosted repositories. First satisfy
the independent security review and adversarial validation in `runner-threat-model.md`.

- Dedicated Linux Docker daemon with userns-remap or rootless isolation, cgroup v2, CPU/memory/PID
  limits, AppArmor, and seccomp. Unsupported capabilities fail before creating a workload.
- Preload an approved Node image by full registry/repository digest and exact platform. No implicit
  image pulls, repository Dockerfiles, image-declared volumes, host mounts, published ports, host
  namespaces, devices, or container socket mounts are supported.
- Supply a reviewed seccomp JSON file and a loaded AppArmor profile, plus the SHA-256 of each file
  in the policy. Profile files must be administrator-controlled. The backend checks file hashes;
  loading the exact reviewed AppArmor policy is an operator responsibility.
- Supply an image with `node`, `npm`, and GNU `tar`, and optionally an approved npm cache at
  `/opt/testatlas/npm-cache`. The cache is copied into a 64 MiB bounded scratch tmpfs. Projects that
  exceed the cache/scratch budget or require uncached packages, git dependencies, external build
  downloads, native toolchains, secrets, or external services will fail or be blocked.
- Workload networking is `none`, including during install/build. There is no enforcing package
  proxy yet. Do not weaken this to unrestricted networking to make a project work.

The root filesystem is read-only; writable workspace/tmp are bounded tmpfs mounts. Processes use a
non-root UID, no-new-privileges, dropped capabilities, CPU/memory/PID/file-descriptor limits, and no
Docker log driver. CLI stdout/stderr is bounded; raw repository logs are not persisted. The container supervisor uses a different non-root UID from repository processes, so they cannot
signal or suspend its wall-clock timer. The timer stops the container even if the worker disappears, but orphaned stopped containers
still require operator cleanup. Cleanup failures never become a ready result. Cancellation waits
for cleanup. Deadline and shutdown handling are tested; a durable external reaper is not implemented.

## Run one saved plan

On the dedicated worker, provision the image/security profiles first. Place a policy JSON in a
private administrator-owned file containing exactly two keys: `security` and `limits`. Their schemas
are `SandboxSecurityPolicy` and `SandboxLimits` in `src/testatlas/sandbox/contracts.py`.

The security object must include `image_ref` with a real digest, `platform`, `run_uid` (at least
10000), and `seccomp_profile_digest`/`mandatory_lsm_profile_digest` using `sha256:...` values. Keep
`network_egress` as `deny_all` and leave network budgets at zero. Other required security controls
have restrictive defaults; do not override them. No credentials belong in this file.

```bash
uv run python -m testatlas.sandbox.worker \
  --database /private/testatlas/runs.sqlite3 \
  --run-id SAVED_RUN_UUID \
  --policy /private/testatlas/worker-policy.json \
  --seccomp /private/testatlas/seccomp.json \
  --apparmor /private/testatlas/apparmor.profile \
  --apparmor-name testatlas-worker
```

Use a copy of the saved-plan database on a dedicated worker or a deliberately private shared path;
this prototype is not a distributed job transport. The worker emits the typed result and returns
zero only for ready. The dashboard reads the outcome when it accesses the same database. Do not
include platform credentials in the image or workload; the worker does not forward host variables.

## Validation and remaining gates

Unit/API tests exercise commit binding, archive attacks/limits, phase persistence, authentication,
worker exclusion, cancellation, timeout, failures, cleanup, and no successful test counts from
preflight. `.github/workflows/preflight-fixture.yml` provisions a disposable user-namespaced GitHub
runner and runs real offline setup/readiness/failure/cancellation checks using a controlled,
zero-dependency Node fixture. Its AppArmor profile is for that fixture only, not production.
The Node image tag is resolved to a digest before the adapter uses it; production images must come
from an approved pinned-image process.

The local development environment has no Docker daemon. Local mocked transport tests do not prove
kernel isolation. Even a green controlled-fixture workflow does not close the full threat-model
gates or validate arbitrary Vite applications. Private repository checkout, package-proxy enforcement,
external orphan reconciliation, and actual Playwright/API suite execution remain outstanding.

## Additional Express setup profile

The [Express/npm profile](express-setup.md) uses the same fixed npm steps and offline worker, with
explicit readiness data from `testatlas.setup.json`. It requires matching source evidence and an
approved preloaded image/cache, supplies a bounded `PORT` value, and probes only workload loopback.
It does not introduce caller commands, arbitrary environment inputs or online workload installation.
