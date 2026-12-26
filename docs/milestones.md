# Four implementation milestones

These are acceptance milestones, not equal percentages of engineering effort.

## Exact API response values

Explicit scalar OpenAPI `const` declarations now compile into bounded singleton
enum checks in reviewed plans. Nullable constants, nested fields, source binding,
portable execution and definition comparisons share existing contracts. Conflicts
block compilation. See [constant-contracts.md](constant-contracts.md).

## 1. Saved plans and executable smoke exports — implemented

- Create a public-repository run plan from one exact commit.
- Save setup evidence, path-derived modules, and deterministic UI/API smoke definitions in SQLite.
- Require single-owner authentication for saved plans, graphs, and exports.
- Display separate UI/API module rows, blockers, coverage limitations, and truthful not-run states.
- Export executable pytest/Playwright smoke tests with a manifest, JUnit configuration,
  UI screenshot/trace capture, and local execution instructions.
- Verify persistence across application restarts and prevent partial saves on upstream failure.

This milestone does not execute tests or store execution evidence. Generated HTTP 200 expectations
are assumptions requiring review, not verified behavioral specifications. Routes requiring data,
unknown routes, components, and services remain uncovered. No AI provider is needed for these
smoke templates; the existing AI candidate planner remains separate.

## 2. Isolated application setup — experimental implementation

Implemented bounded public commit snapshots, an offline Docker adapter with runtime/image checks,
install/build/start/readiness, resource controls, deadlines and cleanup, persisted setup attempts,
and authenticated status/cancellation endpoints. See [the dedicated-worker guide](preflight-worker.md).
The default API stays disabled for execution. Live fixture validation and the independent security
gates must pass before enabling untrusted workloads. Uncached npm dependencies remain unsupported;
a controlled package proxy and external orphan reconciliation are not yet implemented.

## 3. Execution and evidence — experimental implementation

Implemented a separate offline pytest/Playwright runner, per-test outcomes, bounded private SQLite
evidence, authenticated downloads, real-result dashboard graphs, cancellation, and shared worker
exclusion. See [the execution worker guide](execution-worker.md). Hosted smoke suites are limited
to 25 tests. Distributed queueing, automatic orphan reconciliation, retention/quotas, and full production
security validation remain outstanding. No process fallback runs tests on the API host.

## 4. Behavior analysis and product completion — in progress

Implemented [bounded source-backed planning](source-planning.md): pinned excerpts, an initial OpenAPI
JSON contract profile, literal Python route observations, evidence-bound proposals and request-only
BYOK. Users choose a provider and exact model ID; native OpenAI/Anthropic/Google and approved
OpenAI-compatible endpoints have separate adapters. The dashboard reviews source before consent.
Proposals remain separate from executed counts. A [reviewed contract compiler](contract-tests.md)
creates new immutable Playwright runs for a bounded GET status/JSON-shape subset, with exports,
execution controls and observed failure paths. It never executes model-authored code.

Declared [UI contracts](ui-interaction-tests.md) now compile bounded interactions and assertions,
with exact failed-step observations, screenshots and traces. [Automatic static HTML discovery](automatic-ui-discovery.md) also drafts bounded field-edit
assumptions without a UI manifest; these compile into reviewed interaction runs. [Isolated browser discovery](live-browser-discovery.md) observes JavaScript-rendered input metadata
and drafts reviewed assumptions from verified private evidence. Inspection pages do not count as
functional test passes. Arbitrary workflow inference and complete discovery remain absent.

Structured [failure explanations](failure-explanations.md) now cite stored observations, distinguish
assumptions/setup/runner issues and provide optional evidence-bound BYOK prioritization. Artifact
contents are not interpreted and causes remain unconfirmed.

Reviewed ordered UI journeys now support intermediate checks, same-origin navigation and exact URL
assertions within one fresh browser context per test. All steps must complete for a pass; failures
retain the step index and completed counts. Execution-only credentials now support named UI fills
and explicit/per-test API bearer tokens. These executions omit raw captures and retain only validated
structured evidence; reusable secret storage and broader authentication remain unsupported.

Explicit reviewed API resource workflows now compile create/read/update/delete chains and declared
cleanup, with strict ID/path scope and separate primary-step/resource-cleanup evidence.

Authenticated execution history and snapshots now support explicit same-repository comparisons across
attempts/runs/commits. Only unchanged reviewed checks with passed/failed outcomes receive direct status
comparisons; changed, ambiguous, added/removed and unobserved checks remain distinct. This does not
establish root causes, flakiness or performance trends.

A root Express/npm setup profile now uses `testatlas.setup.json` for an explicit port/readiness
path, fixed npm steps and the existing offline dependency-cache boundary. Vite remains supported;
additional runtimes, mixed roots, databases and dependent services require future profiles.

Express setups can additionally declare one exact-version ephemeral Redis instance within their
existing application container. Dependency readiness precedes repository scripts; container limits,
watchdog and teardown cover both app and Redis. Persistent or arbitrary multi-service setups remain absent.

A [durable SQLite execution queue](execution-queue.md) now saves credential-free requests, atomically links
claims to execution attempts and the shared worker slot, and supports persisted cancellation through a
dedicated polling consumer. Pending work survives restarts; interrupted attempts retain their cleanup
hold and are never automatically replayed. Bounded [queue-consumer contact diagnostics](queue-worker-health.md) now distinguish recent/stale owner
contact, unavailable consumers and cleanup holds without releasing locks or replaying jobs.
An [offline operator reconciliation command](operator-reconciliation.md) now verifies exact daemon
bindings, reviewed container state and absence before atomically auditing cleanup and releasing a held
lease. It requires all workers stopped and never removes live containers or replays interrupted work.
Distributed scheduling and automatic recovery remain absent.

Remaining: inferred UI workflows, general OpenAPI mutation and richer API compilation, deeper browser coverage, grounded root-cause
diagnosis, private GitHub App access, deployed-URL intake, tenant authentication, credential vaults,
quotas and production orchestration. These milestones are not equal percentages of completion.

## Use milestone 1 locally

1. Run `uv sync --locked --extra dev`.
2. Set `TESTATLAS_RUN_ACCESS_TOKEN` to a private random value of at least 32 characters.
3. Run `uv run uvicorn testatlas.main:app --host 127.0.0.1 --port 8000`.
4. Open `/docs`; authenticate the run endpoints with username `testatlas` and that token as password.
5. POST `/api/v1/runs` with `{"repository_url":"https://github.com/owner/repo"}`.
6. Open `/dashboard/runs`, authenticate with the same credentials, and select the saved run.
7. Download and review the test bundle. Follow its README to run it in your authorized test environment.

The database defaults to `.testatlas/runs.sqlite3`; set `TESTATLAS_RUN_DATABASE_PATH` to change it.
Keep the directory private and back it up as needed. The first version is a single-owner local
workflow, not multi-tenant authentication. Use HTTPS if deployed behind a private reverse proxy;
HTTP Basic credentials must never travel over public plaintext HTTP. Existing public inspect,
discover, and AI plan endpoints keep their previous behavior; do not expose a configured shared AI
key publicly without separate access, request, and cost controls.

The local environment has no Docker daemon; local unit/API checks are separate from the real
Docker/browser fixture workflow. See the execution guide for validation scope and deployment gates.

## Frontend for implemented features

The [responsive frontend workspace](frontend-workspace.md) now connects the existing public-repository intake, saved plans, full module inventory, UI/API graphs, source/AI review, setup and execution controls, private evidence, history/comparisons and worker/queue/recovery diagnostics. Browser users can create a plan without using the API reference. Accounts, remembered GitHub connections, saved key vaults and unsupported runtime profiles remain future backend work.

Reviewed OpenAPI GET contracts now compile [bounded scalar query inputs](query-contracts.md) from pinned schemas, with explicit synthetic-input review, inherited overrides and the same portable/isolated runner. General query serialization, path inputs and broader mutation inference remain outstanding.

## Reviewed GET path identifiers

Compile whole-segment OpenAPI string/integer path parameters into concrete API
requests while retaining their source template and reviewed synthetic values.
Unsupported URL forms block proposals; changed identifiers are definition changes
and failures flag potentially missing synthetic resources. See [path-contracts.md](path-contracts.md).

## Reviewed API list response contracts

Compile explicit homogeneous item schemas and optional array length bounds into
portable and hosted Playwright checks. Indexed failure paths preserve missing/type
observations without response values. Legacy type-only array checks retain their
meaning. See [array-contracts.md](array-contracts.md).

## Reviewed API scalar response constraints

Compile bounded enum/length/range rules into the shared portable and hosted
Playwright checker. Rules apply within object/array shapes, unsupported combinations
block compilation, and failures retain exact rule paths without response values.
See [scalar-contracts.md](scalar-contracts.md).

## Exact-attempt evidence retention

Add an operator CLI to preview and explicitly purge old verified execution evidence
under a minimum-age policy. Terminal cleanup and ownership checks, atomic audits,
unchanged history/comparisons, resurrection prevention and authenticated expired-file
responses are implemented. No scheduled/batch deletion is enabled. See
[evidence-retention.md](evidence-retention.md).

## Short-lived evidence download links

Authenticated API issuance creates 30..300-second, one-artifact HMAC grants with a
separate private signing key. A fixed browser page removes the URL fragment and
redeems through a Bearer header, keeping credentials out of server request URLs.
Scope, metadata, purge status and stored integrity are rechecked on access. Link
creation in the dashboard remains future work; individual revocation and issuance history are now available through the API. See
[evidence-links.md](evidence-links.md).

## Request-only private repository planning

Add authenticated private intake and source analysis using an operation-scoped
GitHub credential. Source access is consented, repository-scoped and commit-pinned;
credentials are excluded from saved plans, source responses and bundles. Private
markers survive compilation/discovery. Immediate private execution is available
with a fresh request-only credential; durable private queue jobs remain blocked. Tests use mocked
GitHub responses, not a live private repository. See
[private-repository-planning.md](private-repository-planning.md).


## Request-only private execution

Private plans can now use credentialed immediate preflight and test execution through
dedicated authenticated endpoints. The bounded Git Data checkout verifies complete tree
and blob hashes, creates normalized in-memory source, and consumes GitHub access before
provisioning application containers. Existing execution history, evidence, cancellation
and reconciliation apply. Private queue jobs remain disabled; GitHub App/OAuth and the
frontend credential-entry flow are deferred. See the
[private runtime guide](private-repository-planning.md#immediate-private-preflight-and-execution).

## Private browser inspection workflow

An authenticated private-browser-discovery operation now creates and starts an
inspection using fresh request-only GitHub access. It returns plan/attempt IDs,
keeps retryable credential-free drafts when a worker is busy, and preserves the
existing evidence-import and mandatory review steps. Private markers and fresh
checkout requirements survive compilation. Checkout failures have specific
explanations for access, rate limits, verification and profile blockers. The offline
Chromium fixture covers private inspection through reviewed test execution; GitHub
responses are mocked. See [live-browser-discovery.md](live-browser-discovery.md#private-repository-inspection).


## Individual evidence-link revocation

New artifact grants are registered before issuance and checked against durable
revocation metadata on redemption. Owners can list paginated, artifact-scoped link
history and revoke one grant without deleting evidence or disabling other grants.
Audit records contain no bearer tokens or signing keys; revocation survives restarts
and is shared through the run database. Legacy v1 grants retain their bounded expiry;
new v2 grants cannot bypass missing records. See [evidence-links.md](evidence-links.md).

## Shared evidence storage quota

A persisted owner-configured limit now bounds artifact payload bytes across the
run database. Capacity checks and result/file/queue commits share one SQLite write
transaction, including across independent worker processes. Quota rejection leaves
no partial artifacts or verified verdict, records a cleanup-confirmed blocker and
releases the worker. Owners can inspect usage, change limits with revision checks,
and recover capacity through reviewed retention. See [evidence-storage.md](evidence-storage.md).

## Reviewed object response contracts

The response compiler and shared Playwright checker now support boolean
`additionalProperties` and bounded `minProperties`/`maxProperties` rules, including
nested objects and array items. Unexpected-key failures identify only the reviewed
object path, avoiding response-provided names or values in assertion evidence.
Legacy serialization remains stable; rule changes affect test comparisons. The
exported API fixture and isolated Express fixture cover execution. See
[object-contracts.md](object-contracts.md).

## Reviewed API header inputs

Standalone OpenAPI GET contracts now support an initial allowlist of non-credential
language, API-version and request/correlation-ID headers. Values are synthesized,
source-bound, shown for review and sent by the shared Playwright template. Header
names merge case insensitively; values remain separate from execution-only bearer
credentials. Comparisons and failure explanations include the new reviewed input.
Real exported API and isolated Docker fixtures verify transmission and credential
coexistence. See [header-contracts.md](header-contracts.md).

## Nullable API response contracts

The response compiler and shared Playwright checker now normalize nullable flags
and one-concrete-type-plus-null unions. Explicit nulls remain distinct from missing
required keys, enums retain their membership rules, and non-null values keep all
existing checks. Nullable shapes persist through review/compilation/comparisons;
unsupported unions fail closed. Exported API and isolated Express fixtures verify
execution. See [nullable-contracts.md](nullable-contracts.md).

## Reviewed native dropdown selection

UI contracts support `select_option` with a synthetic option value and exact
combobox, label or test-ID locators. Existing value assertions verify the choice
in legacy flows and ordered journeys. Native multiple-select controls fail before
an action is counted. Completion validation and failed-step evidence apply to
selection just as to other actions. Exported Chromium and isolated Express
fixtures exercise execution. See [ui-select-options.md](ui-select-options.md).

## Static dropdown discovery

Static HTML source can now draft native single-select choices without a UI manifest.
The compiler preserves the source value, selection/value assertion pair, pinned
source location and assumption basis through review and export. The conservative
profile excludes complex/default-selected/sensitive choices and shares the existing
ten-flow budget with text fields. API and exported Chromium fixtures cover the
source-to-review-to-execution path. See [automatic-ui-discovery.md](automatic-ui-discovery.md).

## Rendered dropdown discovery

The isolated DOM inspector now includes simple native selects in a versioned v2
report. It records one bounded option value without changing the control, then
imports source-bound assumption drafts for reviewed selection/value tests. Legacy
text reports remain readable; v1 reports cannot carry choices. Public/private
Docker fixtures and exported Chromium checks cover inspection through execution.
See [live-browser-discovery.md](live-browser-discovery.md).

## Reviewed checkbox state assertions

UI contracts now pair existing check/uncheck actions with explicit strict boolean
state expectations. Both legacy flows and ordered journeys preserve false values,
source binding, completion counts and failed-step labels. API exports, Chromium
state/mismatch fixtures and isolated Docker execution verify the shared runner.
See [checked-state-assertions.md](checked-state-assertions.md).

## Automatic checkbox discovery

Static source and v3 browser reports now produce canonical reviewed checkbox
journeys: initial unchecked assertion, check/verify, then uncheck/verify. Optional
native controls share existing discovery budgets; source payload values are omitted.
The compiler enforces the fixed sequence, and old browser reports remain readable.
API, Chromium and offline public/private Docker fixtures cover the complete path.
See [automatic-checkbox-discovery.md](automatic-checkbox-discovery.md) and the
[release acceptance checklist](release-checklist.md).

## Grouped static form journeys

Source analysis now groups fully supported fields in a static form, verifies each
edit and rechecks every final value/state. Compact typed observations rebuild a
bounded non-submitting journey at compilation. Same-line form/control references
are unique, including minified HTML. API, exported Chromium and isolated Docker
fixtures cover successful retention and a cross-field reset failure. See
[static-form-journeys.md](static-form-journeys.md).

## Rendered form journeys

Browser report v4 adds bounded, disjoint native form membership over captured
controls. Complete groups rebuild the same reviewed edit-and-retention program
as static forms, with private artifact provenance and shared draft budgets.
Inspection remains read-only; old reports remain readable. API, real Chromium
and public/private Docker fixtures cover the complete pipeline and cleanup. See
[rendered-form-journeys.md](rendered-form-journeys.md).
