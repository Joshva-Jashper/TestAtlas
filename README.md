# TestAtlas

**AI-assisted testing for GitHub repositories.** TestAtlas now provides commit-pinned repository
inspection, saved UI/API smoke suites, experimental isolated Docker execution with stored evidence,
and [source-backed test proposals with bring-your-own model](docs/source-planning.md). Saved-run
dashboards show module graphs, verified outcomes, evidence and source review. Single-owner private
GitHub operations use request-only authorization. Broader behavioral test generation, arbitrary
runtimes and production tenant controls remain outstanding.

## Open the workspace

The [frontend workspace](docs/frontend-workspace.md) is served by the existing FastAPI app. Set your private `TESTATLAS_RUN_ACCESS_TOKEN`, start `uv run uvicorn testatlas.main:app --host 127.0.0.1 --port 8000`, and open **http://127.0.0.1:8000/**. Sign in as `testatlas` with that token, paste a GitHub URL, select public or private access and choose **Analyze repository**. The interface includes run/module review, BYOK planning, execution and queue controls, evidence, comparisons, worker diagnostics and a getting-started guide. A dedicated worker is still required to execute tests.

## Implementation progress

[Milestone 1 of 4](docs/milestones.md) adds public-repository run creation at `POST /api/v1/runs`, authenticated saved plans and UI/API graphs at `/dashboard/runs`, and downloadable pytest/Playwright smoke bundles. These tests use explicit assumptions and start as not run; unsupported setups show blockers. Set `TESTATLAS_RUN_ACCESS_TOKEN` (at least 32 characters) to enable this single-owner workflow. Sign in as `testatlas` using that token as the password. See the milestone guide for setup, limitations, and the next three milestones.

An [experimental milestone 2 setup worker](docs/preflight-worker.md) now adds bounded public commit
snapshots, offline Docker install/build/start/readiness, durable phase histories, and cancellation.
The default API records `sandbox_not_configured`; no hosted executor is enabled. Preflight checks remove their container after readiness. A separate [experimental execution worker](docs/execution-worker.md)
now runs small UI/API smoke suites in a second container and persists verified outcomes, screenshots,
traces, and reports for authenticated run dashboards. Default hosted execution stays disabled.

## Product promise

The normal run should require only a GitHub repository URL. Public repositories can be inspected without connecting GitHub. Private repositories require GitHub authorization. For supported projects, users should not need to type build/start commands. The current source planner accepts a provider, exact model ID and request-only key; remembered account settings remain future work.

TestAtlas should infer project setup from repository files such as manifests, lockfiles, runtime-version files, Dockerfiles, CI workflows, and README instructions. If it cannot safely determine or satisfy a prerequisite, it should explain the blocker and ask only for the missing information.

## User run choices

- **Hosted run:** click **Run** in the dashboard and receive results and evidence there.
- **Local run:** download a portable pytest/Playwright test bundle and run it on the user's own machine or CI.

The downloadable artifact is the generated test suite and its runner configuration, not the proprietary source code of the TestAtlas hosted service.

## Planned stack

Python-first platform: FastAPI, PydanticAI, pytest, Playwright for Python, PostgreSQL, Redis-backed background jobs, object storage for evidence, and disposable isolated test-runner containers.

## Local development

Use Python 3.12 and `uv`. From the repository root:

```bash
uv sync --extra dev
uv run uvicorn testatlas.main:app --reload
```

The legacy path-only planner is unconfigured unless all three server-side values are set: `TESTATLAS_AI_PROVIDER=openai`, `TESTATLAS_AI_MODEL`, and `TESTATLAS_OPENAI_API_KEY`. Supply the key via a private `.env` file for local development or a secret manager in deployment; `.env.example` contains only commented placeholders. This legacy configuration is shared by the server. The authenticated saved-run source planner separately accepts request-only BYOK credentials and model selection; see the [source-planning guide](docs/source-planning.md). Keep model keys separate from repository intake. Private intake uses only its explicit request-only GitHub token.

The repository endpoints accept a repository URL. `POST /api/v1/repositories/inspect` returns setup evidence; `POST /api/v1/repositories/discover` returns the bounded path-only module inventory; and `POST /api/v1/repositories/plan` returns commit-pinned natural-language candidate tests when a PydanticAI agent is configured through the server environment or app injection. Example body:

```json
{"repository_url":"https://github.com/saucelabs/sample-app-web"}
```

Run the same core checks used by CI with:

```bash
uv run ruff format --check .
uv run ruff check .
uv run pytest --cov=testatlas --cov-report=term-missing --cov-fail-under=95 -q
```

## Current milestone

`POST /api/v1/repositories/inspect` validates a GitHub repository URL, reads public repository metadata from GitHub's fixed API origin, resolves the default branch to a commit SHA, and reads only bounded root setup files at that commit. For the initial Node/npm/Vite profile it returns an evidence-backed static plan, including runtime version, lockfile-based install strategy, declared build/start scripts, and a statically detected Vite port. Unsupported or ambiguous cases return blockers for review. `POST /api/v1/repositories/discover` resolves a commit and reads a recursive GitHub file tree only (maximum 2 MiB and 5,000 entries); it rejects truncated or invalid inventories rather than returning partial results. It classifies conventional page, component, API, service, and existing-test paths with confidence, evidence, and source links pinned to that commit. It does not fetch source blobs, infer behavior, or execute repository code; this is an initial path-only map, not complete source analysis.

The inspect/discover/plan flow does not execute repository code. `/plan` uses a bounded,
commit-pinned path inventory and returns natural-language candidates through PydanticAI when a
server-wide provider is configured. It sends at most 40 modules and 48 KiB of metadata, has no
source-code or execution tools, and cannot claim documented behavior from paths alone. The separate authenticated source planner reads bounded source evidence and supports request-scoped
provider/model selection. Reviewed GET contracts can now be [compiled into executable Playwright
status and JSON-shape checks](docs/contract-tests.md); [declared UI flows](docs/ui-interaction-tests.md) can also compile fill/click/check and [native dropdown selection](docs/ui-select-options.md) actions and
visible/text/value assertions. [Static HTML discovery](docs/automatic-ui-discovery.md) also drafts reviewed field-edit tests
without a manifest. [Isolated browser discovery](docs/live-browser-discovery.md) can also observe JavaScript-rendered
inputs and draft reviewed tests. [Execution explanations](docs/failure-explanations.md) now cite structured observations and separate
unconfirmed causes, with optional BYOK prioritization. Reviewed [ordered UI journeys](docs/ui-interaction-tests.md#ordered-journeys-across-pages)
support intermediate assertions, same-origin page changes and session continuity. [Execution-only credentials](docs/test-credentials.md)
enable reviewed UI login references and API bearer checks while omitting raw captures for those executions.
Reviewed [API resource workflows](docs/api-workflows.md) now compile POST/GET/PUT/PATCH/DELETE chains
with captured IDs, literal JSON checks and explicit resource cleanup. [Execution history and comparisons](docs/execution-comparisons.md)
highlight observed failures/recoveries while separating changed, missing and ambiguous checks.
[Express/npm setup](docs/express-setup.md) now supports an explicit port/readiness declaration and
offline dependency installation alongside the existing Vite profile.
Express tests may also declare one [ephemeral, exact-version Redis dependency](docs/redis-dependency.md)
inside the existing application sandbox, with fresh state per execution.

Saved credential-free runs can use the [durable execution queue](docs/execution-queue.md), with a separate worker and dashboard status/cancellation. [Worker contact diagnostics](docs/queue-worker-health.md) explain waiting and cleanup holds.
Inferred workflows, deeper diagnosis and
richer behavior remain future work.

The authenticated saved-run workflow persists setup evidence and deterministic executable smoke
tests. The dedicated offline setup worker can install/build/start supported applications temporarily.
The experimental execution worker keeps that application alive while a second container runs small
UI/API smoke suites, validates outcomes and bounded evidence, and removes both containers. Saved
run dashboards show verified results and authenticated evidence downloads. The default API has no
execution backend configured, and the legacy `/dashboard` still uses an empty result-source default.
Independent sandbox review, controlled dependency access, distributed scheduling/recovery
and production tenant controls remain outstanding. See the
[runner threat model](docs/runner-threat-model.md) and [execution guide](docs/execution-worker.md).


See [Phase 1 scope and acceptance criteria](docs/phase-1-scope.md), [runner threat model](docs/runner-threat-model.md), [fixture setup evidence](docs/fixture-setup-evidence.md), and [implementation TODO](TODO.md).

## Important boundary

A run reports what TestAtlas discovered and tested, plus items blocked or left uncovered. It does not claim complete coverage of every possible behavior. Repository code is untrusted and must execute only in a constrained disposable environment .


Interrupted newly bound attempts can use [offline operator reconciliation](docs/operator-reconciliation.md) after workers are stopped and cleanup is verified.

Reviewed GET contracts now support [bounded typed query parameters](docs/query-contracts.md), including required search/pagination inputs with schema evidence and safe Playwright encoding.

Reviewed GET contracts also support bounded synthetic path identifiers, with the
source template and selected values retained for review and comparison. See
[reviewed path inputs](docs/path-contracts.md) for the supported schema profile.

Reviewed API responses now support homogeneous array item schemas and explicit
length bounds, with exact indexed failure evidence. See [array contracts](docs/array-contracts.md).

Reviewed API scalar responses support bounded allowed-value enums, string lengths
and inclusive numeric ranges. Explicit scalar `const` declarations also compile
into [exact-value checks](docs/constant-contracts.md).
See [scalar contracts](docs/scalar-contracts.md).

Operators can preview and apply [exact-attempt evidence retention](docs/evidence-retention.md)
with an age policy, reviewed digest and atomic purge audit. Execution outcomes and
artifact hashes remain available; expired file downloads return HTTP 410.

Optional [short-lived evidence links](docs/evidence-links.md) grant access to one
integrity-checked artifact for 30..300 seconds, with a separate signing secret and
fragment-to-header browser download flow.

Authenticated owners can create and analyze [private repository plans](docs/private-repository-planning.md)
using request-only GitHub credentials. Credentials stay outside saved data and exports;
private plans now support request-only authenticated immediate preflight and execution.
Queued private runs and remembered GitHub connections remain deferred.

Private plans also support a [combined browser-inspection operation](docs/live-browser-discovery.md#private-repository-inspection)
that starts isolated UI discovery with request-only GitHub access, then feeds verified
browser observations into the existing review/compile/test workflow. Checkout blockers
now have specific source-access, rate-limit, verification and size-profile explanations.


Owners can now [list and revoke individual evidence links](docs/evidence-links.md#list-and-revoke-individual-links)
through the authenticated API. Revocation is durable, leaves other links/evidence
intact, and records metadata without storing bearer tokens or signing keys.

A [shared evidence storage quota](docs/evidence-storage.md) now bounds stored
screenshots, traces and reports across attempts. Owners can inspect usage and
change the persisted limit; over-quota bundles are rejected atomically and produce
a storage blocker after sandbox cleanup.

Reviewed API tests now support [closed objects and property counts](docs/object-contracts.md)
from OpenAPI responses, including nested objects and array items. Failures report
the reviewed object path and rule without echoing unexpected response keys or values.

Reviewed API GET tests also support [bounded non-credential header inputs](docs/header-contracts.md)
for API versions, language preferences and request/correlation IDs, alongside path
and query values. Authentication continues using execution-only credentials.

Reviewed API response tests now support [nullable fields and bounded null unions](docs/nullable-contracts.md),
while preserving required-field checks, enum restrictions and non-null constraints.

Static HTML discovery also drafts [reviewed native dropdown choices](docs/automatic-ui-discovery.md)
without a UI manifest, using bounded source option values and assumption-labelled
selection/value checks. It excludes dynamic, ambiguous and unsupported controls.

Isolated browser discovery also observes [rendered native dropdown choices](docs/live-browser-discovery.md),
records a bounded option value without selecting it, and drafts reviewed
Playwright selection/value checks. Old text-only reports remain supported.

Reviewed UI tests also support [checked/unchecked state assertions](docs/checked-state-assertions.md),
including intermediate checks in ordered journeys and exact failed-step evidence.

[Automatic checkbox discovery](docs/automatic-checkbox-discovery.md) now drafts
reviewed toggle journeys from static HTML or isolated browser observations, including
an unchecked-state guard before mutation. The [December release checklist](docs/release-checklist.md)
tracks the frozen supported-profile release scope and remaining acceptance gates.

[Static form journeys](docs/static-form-journeys.md) now group two or three eligible
fields into a reviewed edit-and-retention test. Final checks detect cross-field
resets while keeping form submission outside the generated program.

[Rendered form journeys](docs/rendered-form-journeys.md) now use verified native
form membership from isolated browser inspection. Complete groups compile into
reviewed retention tests; incomplete forms keep individual field drafts.

Operator recovery now includes [private database snapshots and restore-to-new-path commands](docs/database-backup.md), preserving evidence, queue reservations and audit records. Restore remains offline and requires review before activating the recovered deployment.

[Installed-wheel acceptance](docs/installed-wheel-acceptance.md) verifies runtime-only packaging on Python 3.12/3.13, packaged API startup and a controlled planning/recovery workflow, with CI wheel/provenance artifacts. Dedicated browser and Docker checks cover their separate execution scopes.

[Known-defect calibration](docs/known-defect-benchmark.md) runs one unchanged generated UI/API suite against a healthy fixture and deliberately faulty variants, archiving detections, false failures and an explicit business-rule blind spot.

The authenticated [workspace diagnostics](docs/workspace-diagnostics.md) view reports execution configuration, saved worker/cleanup observations and evidence capacity without starting work or treating liveness as runtime readiness.

Owners can now use the [Evidence storage screen](docs/evidence-storage.md#owner-dashboard-controls) to review capacity and confirm revision-checked limit changes. Lowering a limit keeps existing evidence and results; presets never apply automatically. Supabase PostgreSQL is the application database.

[Historical evidence controls](docs/execution-comparisons.md#evidence-in-older-attempts) expose exact-attempt file metadata and reviewed sharing controls, with independent retention labels for both sides of HTML comparisons.

The dedicated [worker inspector](docs/worker-doctor.md) checks configuration, profile hashes and reported Docker/image prerequisites without opening the run database or starting workloads.

[Packaged container acceptance](docs/packaged-container-acceptance.md) verifies reviewed HTTP planning, queued offline UI/API execution, private evidence and stored dashboard results after restart from a fresh wheel installation.

[Saved-run pagination](docs/saved-run-pagination.md) lets owners browse earlier plans beyond the newest 50, with stable cursors and clearly page-scoped counts and filters.

[Executed-evidence recovery acceptance](docs/database-backup.md#controlled-executed-evidence-acceptance) checks installed backup/restore of real results and evidence, preserved pending jobs without replay, and external evidence-link signing-key rotation.

[Workspace keyboard interaction](docs/workspace-keyboard.md) supports skip-target focus, named scrollable tables, history-page focus handoff and deliberate status refresh while preserving the user’s place.


The [workspace compatibility checks](docs/workspace-browser-compatibility.md) cover the
trusted frontend in Chromium, Firefox and WebKit. Dedicated application-container
execution remains Chromium-only; engine checks do not certify Safari or real devices.

For an API deployment handoff, [verified release bundles](docs/release-bundles.md)
include the exact wheel, hash-locked runtime requirements, standalone verifier and
revision-pinned install/recovery instructions. CI installs from these verified files;
activation and independent production security/deployment review remain manual gates.

The [release candidate reviewer](docs/release-candidate-review.md) checks same-revision
bundles, browser results, known-defect calibration and container/recovery evidence
into one private index. It preserves known misses and pending operator/security gates;
release approval and activation remain explicit decisions.

Account entry is available at `/login` and `/register` when Supabase Auth and PostgreSQL are configured. See [personal account setup](docs/account-workspace.md) for email confirmation, tab-only sessions and current workspace scope.

Signed-in users can now [create private repository plans, review pinned public or private source and compile selected proposals](docs/personal-source-review.md) into a separate owned plan. Compilation preserves the reviewed revision and does not execute tests.

The personal source-review screen also supports [request-only AI drafting](docs/personal-source-review.md#bring-your-own-ai-model) with a chosen registered provider and exact model ID. Sharing source is explicit, generated expectations require review, and concurrent refreshes invalidate older drafts.

The personal workspace supports [queued public execution and owned results/evidence](docs/personal-execution.md), disabled by default. Dedicated workers remain explicitly scoped to an owner; enabling the API does not provision workers or enable private queued checkout.

Personal execution now includes [paginated attempt history, saved failure explanations and offline HTML reports](docs/personal-execution.md#execution-history-and-explanations), including direct attempts without queue jobs. Explanations identify unconfirmed investigation options and do not call AI providers.


Personal accounts now include opt-in [password recovery](docs/account-workspace.md#password-recovery),
with explicit link confirmation, direct Supabase password updates and in-memory reset
sessions. Enable it only after configuring and testing the documented email template
and SMTP delivery. Hosted Auth acceptance remains required before release.


Personal accounts also support opt-in [GitHub/Google sign-in](docs/account-workspace.md#provider-sign-in-oauth)
with a bounded PKCE popup flow and online identity verification. Configure and verify each
hosted provider before enabling it. OAuth sign-in does not grant private-repository access.


Personal execution history now includes [saved-attempt comparisons](docs/personal-execution.md#compare-saved-attempts),
with explicit baseline/current selection, observed outcome changes and per-side evidence
retention from one owner-scoped PostgreSQL snapshot. Comparisons do not execute tests.


Personal failure explanations now offer optional [AI prioritization](docs/personal-execution.md#optional-ai-failure-prioritization):
review the metadata, choose a provider/model and explicitly share it with a request-only key.
Saved orderings cite existing facts and remain advisory; verified outcomes are unchanged.

Signed-in users can inspect [personal evidence capacity](docs/personal-execution.md#personal-evidence-capacity)
with exact account-wide bytes, available space and explicit full/uninitialized states.
The panel refreshes on request and does not change quotas or delete evidence.

Personal results also offer [reviewed evidence retention](docs/personal-execution.md#reviewed-personal-evidence-retention):
preview one eligible attempt's file count and bytes, then explicitly authorize removal.
Age, cleanup, ownership and integrity are rechecked atomically; saved outcomes remain.

Signed-in users can [inspect saved plans](docs/personal-plan-inspection.md) before
execution: review the pinned commit, setup blockers, all discovered modules and exact
saved check definitions. Searchable, paginated module counts describe planning gaps;
recorded execution outcomes remain in the execution ledger.
