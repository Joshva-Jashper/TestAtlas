# Packaged repository-to-results acceptance

The dedicated Docker workflow now runs a complete controlled workflow from a fresh
wheel installation. This bridges the earlier runtime-only package checks and the
editable-checkout Docker tests. It verifies planning, the queue consumer, real UI/API
execution, persistence, evidence access and dashboard observations together.

## Execution scope

The `Offline preflight fixture` workflow first provisions its existing disposable,
user-namespaced Linux Docker host, digest-pinned Express dependency-cache and browser
images, and controlled AppArmor/seccomp profiles. It then:

1. Builds the current wheel and installs it with locked runtime-only dependencies
   in a new environment. The probe uses Python 3.12 with `-I`, outside the checkout,
   verifies every package file against the wheel and rejects pytest/Playwright/Ruff
   on the host. Browser tests execute inside the approved runner image.
2. Starts the installed FastAPI application on loopback with owner authentication.
   That API has no execution backend; Docker access belongs to a separate queue
   service object used by the acceptance harness, not an HTTP execution handler.
3. Uses bounded, controlled GitHub metadata to pin a synthetic Express repository,
   analyze its explicit UI/OpenAPI definitions and compile two reviewed suites
   through real HTTP endpoints. A fixed archive transport serves the same pinned
   fixture to the worker; no live GitHub repository is contacted by this probe.
4. Enqueues each suite through HTTP and consumes it with the installed
   `ExecutionQueueWorker` and real `DockerExecutionBackend`. The worker performs
   offline dependency installation, app startup, Playwright/pytest execution,
   cleanup, output validation and atomic outcome/evidence persistence.
5. Verifies job/attempt/run/commit identities, complete outcomes, source digest,
   cleanup, released worker slot and absence of attempt-labelled containers.
6. Reads the dashboard and failure explanation through authenticated HTTP. Every
   evidence download must reject anonymous access and match its saved size/hash.
   Both scenarios must include a real UI screenshot and trace.
7. Restarts the API against the same owner-scoped PostgreSQL store and rechecks the exact saved
   executions, historical inventories, authenticated evidence and checksums.
8. Preserves an additional pending job and a working short-lived evidence link, then
   stops API/consumer contexts. The installed backup tooling creates/verifies a private
   JSON snapshot and restores it only into an empty test owner scope, requiring review.
9. Opens that restored owner scope for loopback inspection with a rotated fixture signing key and no
   worker backend. It verifies completed jobs, outcomes, explanation digests and all
   restored artifact checksums, without replaying pending work or fetching a repository.
   The original unexpired link must be rejected while owner/new-link downloads work.

The healthy suite selects a UI fill/value check and a correct JSON API operation;
both must pass. The known-defect suite adds an API response whose declared integer
is deliberately returned as a string. Its two unchanged checks must still pass,
the contract check must fail with a JSON-shape observation, and the dashboard
explanation must describe that failure. A blocked worker, missing evidence or
incorrect status never counts as successful acceptance.

This is an installed queue-service integration probe, not a standalone worker CLI
or separate-machine deployment test. The API and worker use distinct service/store
instances in one trusted harness process, sharing a private temporary database.
The fixture application code runs only in its offline application container.

## Archived provenance

The workflow archives `packaged-container-acceptance` for 14 days. It contains the
exact wheel, locked runtime requirements, `report.json`, the controlled
`fixture-source.zip` and downloaded synthetic
screenshots/traces/JSON/XML evidence, named by platform artifact IDs. Saved paths
from application metadata are never used as host output paths.

The report includes the source commit, Python version, wheel hash, verified package
file count, passed check names, digest-pinned images, security/limit configuration,
profile hashes, fixture archive hash and the complete saved plans/jobs/executions
and structured explanations for both scenarios. Recovery metadata records snapshot
hashes/counts, preservation of pending work and signing-key rotation observations.
Raw PostgreSQL snapshots, fixture signing keys and bearer capabilities are not archived.
A failure records the failed check
and exception type; partial evidence is retained by the workflow's `always()` upload.
Missing/failed execution reports are not passing acceptance. Reports contain only
controlled fixture data; do not repurpose this capture for real application secrets.

## Remaining release gates

This provides reproducible evidence for the controlled Express/npm profile on the
prepared CI host. It does not establish arbitrary repository/URL support, a complete
clean-host operator installation, standalone CLI/queue daemon startup, real private
GitHub access, BYOK behavior, Redis deployment, all browser/runtimes, or independent
security enforcement. The profiles and dependency cache are fixtures, not production
approval. Broader adversarial isolation review, deployment configuration, backup/
rollback activation/reconciliation and the release-candidate review remain separate
gates. See [the recovery drill's scope](database-backup.md#controlled-executed-evidence-acceptance).

Run manually with the workflow's **Run workflow** action on the intended commit.
Review that run's report, wheel and evidence together; do not combine artifacts
from different heads. This workflow builds acceptance evidence and publishes no
release or deployed service.

## Disposable PostgreSQL validation

The offline fixture starts a loopback-only PostgreSQL 16 container after configuring
and restarting Docker's existing user-namespace remapping. It waits for a real host
TCP connection, then applies the disposable Auth stand-in and all reviewed Supabase
migrations before pytest or installed-wheel acceptance. Starting the database after
the daemon restart avoids losing a pre-started service during that restart. The
packaged consumer receives the already owner-bound PostgreSQL store; it does not
construct a file-backed store or select a different owner. A real PostgreSQL queue
regression check also verifies that another owner's pending job remains untouched.

The database and registry are named disposable validation services, bound only to
loopback and removed at job end. Their fixture credentials are not hosted Supabase
credentials. PostgreSQL remains outside the application/runner network namespaces;
worker profiles, offline egress, evidence validation and cleanup requirements are
unchanged. Passing this fixture does not establish hosted Supabase TLS/Auth, clean-host
or independent security acceptance. Use the exact successful source/run identities
in the release-review command; an earlier main run blocked by missing database
configuration is not a passing proof.
