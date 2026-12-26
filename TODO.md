# Build TODO

Status follows repository evidence, not intention. Complete items only when the outcome is implemented and verified.

## 1. Repository-only intake and metadata

- [x] A user can submit a GitHub repository URL as the only per-run project input for the supported initial profile.
- [x] Public repository links can be inspected without GitHub authorization.
- [ ] Private links require a user-authorized GitHub connection before source access.
- [x] Inspection resolves the default branch to a commit SHA and pins all setup-file reads to that revision.
- [x] The service rejects malformed URLs, non-GitHub hosts, embedded credentials, unexpected ports, and unsupported link forms before making outbound requests.
- [x] Repository/access, rate-limit, and upstream failures map to bounded client responses without exposing upstream bodies.

## 2. Setup inference and preflight

- [x] For the initial Node/npm/Vite profile, the service reads bounded root `package.json`, npm lockfile names, `.nvmrc`, and a root Vite config; it does not yet inspect Docker/compose files, CI workflows, READMEs, existing tests, or route/API definitions.
- [x] For supported setup fields, the response includes the detected runtime, package manager, install/build/start commands, port/health-check assumption, evidence sources, and confidence before any execution.
- [ ] A deployed URL, custom command, environment variable, or test credential is optional and requested only when the repo cannot be safely run without it.
- [x] The initial profile respects exact Node pins and npm lockfiles, reports conflicting/unsupported lockfiles, and does not treat an engine range as an exact runtime version.

## 3. Secure run orchestration

- [x] The API inspection path and disabled runner placeholder never execute repository-defined commands; no run orchestrator exists yet.
- [ ] A future orchestrator dispatches untrusted commands only through the isolated backend and never executes them in the API/worker process.
- [x] A backend-neutral runner contract constrains immutable run identity, supported argv/provenance, security-policy settings, resource limits, and bounded result artifacts; its default runner fails closed.
- [ ] Repository execution uses a disposable isolated runner with explicit CPU, memory, disk, process, wall-clock, and network-egress controls.
- [ ] GitHub checkout credentials are short-lived, read-only, removed before dependency installation and test execution, and never passed to the app under test.
- [ ] AI provider credentials remain in the trusted service and are never mounted into the repository sandbox.
- [ ] Runs support explicit lifecycle states, cancellation, timeouts, bounded retries, quotas, and cleanup after completion or failure.

## 4. Module map, AI planning, and execution

- [x] A bounded recursive GitHub file-tree listing pinned to a full commit SHA classifies conventional page, component, API, service, and existing-test paths. Each emitted item has path-only evidence, confidence, and a source URL pinned to that commit; inventories over 2 MiB, over 5,000 entries, invalid, or truncated fail rather than return a partial map. Discovery fetches no source blobs and executes no repository code.
- [ ] Source-aware discovery identifies complete routes/pages, important UI components, API endpoints, existing tests, and supported deterministic services, with a source path/URL and discovery confidence for each item. The current path-only map is a conservative first step, not a complete inventory.
- [x] Immutable candidate-test schemas bound case count and field sizes, require a discovered module reference, tie batches to repository and commit identity, and require evidence whenever expected behavior is labeled documented. Natural-language steps are proposals, not executable instructions.
- [x] A bounded PydanticAI planner service accepts an injected model and produces validated natural-language candidates containing a discovered module link, goal, setup assumptions, steps, assertions, rationale, and confidence. It receives no more than 40 modules or 48 KiB of path-derived context, has no tools or source-code access, rebinds results to the trusted inventory, and rejects unknown modules. Deterministic tests use PydanticAI `TestModel`; no live provider has been called.
- [x] `POST /api/v1/repositories/plan` resolves a GitHub URL to a commit-pinned path-only inventory and returns a validated candidate batch when an agent is injected or server configuration is complete. It has a total timeout, returns no partial plan when the inventory exceeds planner caps, maps invalid/model output failures to bounded errors, and does not fetch blobs or execute repository code. With no provider settings, the default app returns 503.
- [x] Initial server-wide OpenAI provider configuration is read from `TESTATLAS_AI_PROVIDER`, `TESTATLAS_AI_MODEL`, and `TESTATLAS_OPENAI_API_KEY`; settings require all three together, use `SecretStr`, never accept a key in repository request bodies, initialize the planner in app lifespan, and close the SDK client at shutdown. No live provider call is part of startup.
- [ ] Add user-selectable providers, authenticated per-user credential handling, encrypted storage, model settings per user, and usage/cost limits. Do not accept or persist raw provider keys in the repository endpoint.
- [x] Path-only planning permits only assumption/clarification-needed expectations, not claims of documented behavior or evidence citations; proposals are not confirmed bugs or executable tests.
- [ ] pytest and Playwright for Python execute generated/approved tests deterministically and provide structured pass/fail/skip/block results.
- [ ] Tests and results are stored in a portable form users can review, rerun, and export.

## 5. Dashboard, evidence, and fixes

- [ ] The dashboard shows discovered, tested, passed, failed, not-tested, blocked, and inconclusive modules with explicit definitions and gap reasons.
- [x] The dashboard includes a per-module test-count graph: show generated/executed totals, break executed tests down by outcome when available, label exact counts, distinguish zero-test/not-yet-run modules, and let users open the module's test list. Executed counts include passed, failed, skipped, and inconclusive tests; blocked and not-run tests are separate. The accessible graph, exact-count table, drill-down, and empty state are implemented; the default data source remains empty until run-result persistence is built.
- [ ] A failure links to the exact test, assertion/error, screenshot, trace, relevant console output, network failure, duration, and commit.
- [ ] AI failure explanations separate likely app defects from setup errors, test defects, flakiness, and unavailable dependencies, and cite the supporting evidence.
- [ ] Suggested code changes remain advisory until the user explicitly enables a reviewed branch/pull-request workflow.
- [ ] Evidence is private, permission-checked, retention-controlled, and served through expiring download links.

## 6. Two run choices and portable bundle

- [ ] A user can click **Run** to execute the suite in a hosted environment and see progress/results in the dashboard.
- [ ] A user can download a portable project containing ordinary pytest/Playwright test files, dependency/configuration examples, instructions, and launch scripts.
- [ ] The downloaded bundle has a clear one-click launch path for supported desktop environments and a normal command suitable for CI.
- [ ] Local artifacts remain local unless the user explicitly chooses to upload results to the service.
- [ ] The interface explains that the download is the generated test bundle, not the private source code of the hosted TestAtlas service.

## 7. Production readiness

- [ ] User and organization authentication, tenant-scoped authorization, audit events, secure key storage, and secret redaction are implemented.
- [ ] CI runs formatting/linting, type checks where practical, unit/API/security tests, and dependency checks on each change.
- [ ] Production deployment includes managed PostgreSQL/Redis, private object storage, backups, TLS, logs/metrics/traces, rate limits, cost budgets, retention, and incident handling.
- [ ] The isolated execution backend has a reviewed threat model and passes isolation, egress, credential-separation, resource-limit, and cleanup checks before arbitrary repositories are executed.

## Current progress

- [x] Comparison picker release review: clear stale baseline IDs, preserve manual
  edits across pending requests, validate choice lists and announce loading/recovery states.

- [x] Compile explicit scalar OpenAPI response constants into bounded exact-value
  checks, preserving nullable values, contract provenance and reviewed comparisons.

- [x] Reviewed OpenAPI scalar GET query parameters with bounded synthesis, inherited overrides, evidence binding, safe runner encoding and changed-definition comparison handling.

- [x] Responsive frontend workspace for built features: repository intake, saved runs/filters, full module inventory and UI/API graphs, reviewed planning/BYOK, setup/execution/queue controls, evidence/screenshots, paginated history/baseline picker, worker diagnostics and read-only recovery audit.

- [x] Offline operator reconciliation for newly daemon-bound attempts: reviewed digest, stopped/expired exact-owned container cleanup, atomic audit/status/lease release; no automatic replay or live-container removal.

- [x] Bounded queue-worker heartbeats and authenticated read-only dispatch diagnostics; dashboard distinguishes unavailable consumers, stale/untracked owners, clock uncertainty and cleanup holds without altering leases/results.

- [x] Durable credential-free SQLite execution queue, atomic claims, separate polling worker, dashboard status/cancellation and pending-work restart recovery. In-flight crashes keep cleanup holds; distributed dispatch and automatic reconciliation remain outstanding.

The milestone guide is the current acceptance summary; older entries below record historical slices.

- [x] Reviewed contract compilation: new immutable executable runs for a bounded GET status/JSON-shape
  subset, with fixed Playwright templates, revision checks, provenance, local export and existing
  isolated execution/evidence integration. Dashboard controls support compile/start/cancel.
- [x] Explicit UI contracts compile reviewed fill/click/check/uncheck actions and visible/text/value
  assertions; saved evidence records completed counts and the exact failed step.
- [x] Static HTML discovery drafts bounded input-edit tests without a manifest, reports excluded/
  omitted controls, preserves assumption labels and compiles reviewed interaction runs.
- [x] Isolated live browser discovery captures bounded rendered input metadata without filling or
  submitting, stores private verified evidence and drafts assumption-based interaction tests.
- [x] Structured execution explanations cite evidence and separate observed mismatches from
  unconfirmed causes; optional request-scoped BYOK ranks closed-list investigation options.
- [x] Compile reviewed ordered UI journeys with intermediate assertions, same-origin navigation, URL checks and exact step-completion evidence.
- [x] Supply execution-only named UI credentials and per-test API bearer tokens, with restricted evidence and no saved credential values.
- [x] Compile explicit reviewed API CRUD workflows with one captured resource ID, bounded synthetic JSON and separate cleanup evidence.
- [x] Add authenticated paginated execution history, exact snapshots and cross-run comparisons of unchanged reviewed checks, with private evidence links.
- [x] Add a single-server Express/npm setup profile with pinned readiness declarations, offline cache installation and real Docker UI/API fixture coverage.
- [x] Add an exact-version ephemeral Redis dependency inside the Express application sandbox, with fixed readiness, shared resource limits and teardown.
- [ ] Infer workflows; deepen diagnosis, discovery coverage, richer authentication and multi-resource API flows.

- [x] Source-backed planning: bounded commit-pinned source reads, OpenAPI JSON contract expectations,
  Python AST observations, explicit evidence binding, deterministic contract proposals and persisted
  dashboard review. These natural-language proposals do not change the executable smoke suite.
- [x] Request-scoped BYOK: free-text model IDs, native OpenAI/Anthropic/Google adapters, registered
  compatible providers and admin-approved HTTPS endpoints. Consent required; keys never persisted
  or forwarded to the sandbox. Remembered tenant credentials remain outstanding.



- [x] Phase 1 scope: repo-link-only input, optional fallbacks, public Sauce Labs fixture, security boundaries, and acceptance criteria documented.
- [x] Safe repository-intake slice: typed FastAPI app, strict GitHub URL parser, fixed-origin public metadata client, and `POST /api/v1/repositories/inspect`; no clone or code execution.
- [x] Commit-pinned bounded setup inspection and deterministic Node/npm/Vite inference; the live public Sauce fixture returned a ready static plan at the recorded SHA in [fixture evidence](docs/fixture-setup-evidence.md).
- [x] Backend-neutral sandbox contract and threat model: strict initial-profile argv, immutable commit, bounded policy/result schemas, and a fail-closed placeholder; no Docker executor is configured.
- [x] Server-rendered module test-count graph at `/dashboard`, backed by a typed, injectable result-source contract; the default is an honest no-results state until persistence and execution results exist.
- [x] Immutable run lifecycle domain model validates commit-pinned run identity, legal monotonic state transitions, cancellation, terminal states, timestamps, and bounded reason codes; it does not persist or execute runs.
- [x] Verification before module discovery: 80 unit/API/contract tests passed, Ruff and locked dependency checks passed, and total coverage was 97.64% against the 95% CI gate. No target repository code was executed.
- [x] Module-discovery slice: 90 total tests pass; formatting and Ruff checks pass; total coverage is 97.01% against the 95% gate. Focused discovery tests cover classification, commit-pinned/encoded URLs, invalid paths, request bounds, entry-cap enforcement, truncation failure, and absence of blob fetches. No target repository code was executed.
- [x] Candidate-test contract slice: immutable bounded Pydantic schemas bind natural-language proposals to a discovered module and commit; documented expected behavior requires evidence. Full verification: 96 tests pass, Ruff format/lint clean, 97.16% total coverage against the 95% gate, and `git diff --check` clean. No AI model was called and no target repository code was executed.
- [x] Planner component slice: isolated PydanticAI service and deterministic `TestModel` coverage; no live provider or repository code was invoked.
- [x] Planning API slice: URL-to-commit-pinned-discovery-to-candidate-batch endpoint with injected agent, safe error handling, timeout and size bounds; deterministic API integration tests pass. Full verification: 109 tests, 96.96% total coverage against the 95% gate, and clean Ruff formatting/lint. A local Uvicorn smoke check returned health `200` and the expected planner-not-configured `503`. Provider selection/credentials and dashboard integration remain future work; no live provider or target repository code was invoked.
- [x] Provider configuration slice: server-wide OpenAI settings and startup wiring use `SecretStr`, validate all-or-none configuration, and close the SDK client on shutdown. Deterministic tests cover settings, masking, model construction, and app lifespan. Full verification: 117 tests pass, total coverage is 96.92% against the 95% gate, and Ruff format/lint pass. A Uvicorn health-only smoke check with a dummy key returned 200; no provider call occurred and the key did not appear in startup logs. Per-user provider selection and credential storage remain future work.
- [ ] Remaining foundation: private-repository authorization, durable run persistence, queue/coordinator, and an independently reviewed isolated execution backend.
- [ ] Fixture preflight: deferred until an isolated runner is available; no repository-defined scripts have been run in the API process or this sandbox.

- [x] Reviewed OpenAPI GET path identifiers: bounded synthetic values, pinned evidence,
  concrete Playwright requests, comparison and failure interpretation.

- [x] Reviewed API array response contracts: every item checked, nested shapes,
  explicit length bounds, indexed failure paths and shared bounded validation.

- [x] Reviewed API scalar response constraints: allowed values, string lengths,
  numeric ranges, decimal comparisons and value-free indexed failure observations.

- [x] Explicit exact-attempt evidence retention: recorded terminal age, reviewed digest,
  verified inventory, atomic file purge/audit, preserved outcomes and expired-download status.

- [x] Optional short-lived one-artifact download grants: authenticated issuance,
  separate signing key, exact metadata scope, fragment-to-header browser redemption,
  expiry/purge/integrity checks and no owner-password sharing.

- [x] Private-repository intake and commit-pinned source analysis with request-only
  GitHub credentials, explicit consent, scoped GET access, redacted errors and
  private-marker propagation. GitHub App connections and private checkout/execution remain open.
