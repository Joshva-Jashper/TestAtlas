# TestAtlas

**AI-assisted testing for GitHub repositories.** The product goal is to accept a repository link, discover and test supported applications, and report failures with evidence. The current implementation provides safe repository inspection, static setup inference, bounded commit-pinned path-only module discovery, an immutable candidate-test contract, a bounded PydanticAI planner with optional server-wide OpenAI configuration, an initial server-rendered dashboard graph, authenticated single-owner saved run plans, SQLite persistence, and downloadable executable UI/API smoke suites. Source analysis, per-user provider settings, production hosted execution and full tenant-aware dashboard integration remain future milestones.

## Implementation progress

[Milestone 1 of 4](docs/milestones.md) adds public-repository run creation at `POST /api/v1/runs`, authenticated saved plans and UI/API graphs at `/dashboard/runs`, and downloadable pytest/Playwright smoke bundles. These tests use explicit assumptions and remain not run; unsupported setups show blockers. Set `TESTATLAS_RUN_ACCESS_TOKEN` (at least 32 characters) to enable this single-owner workflow. Sign in as `testatlas` using that token as the password. See the milestone guide for setup, limitations, and the next three milestones.

An [experimental milestone 2 setup worker](docs/preflight-worker.md) now adds bounded public commit
snapshots, offline Docker install/build/start/readiness, durable phase histories, and cancellation.
The default API records `sandbox_not_configured`; no hosted executor is enabled. Preflight checks remove their container after readiness. A separate [experimental execution worker](docs/execution-worker.md)
now runs small UI/API smoke suites in a second container and persists verified outcomes, screenshots,
traces, and reports for authenticated run dashboards. Default hosted execution stays disabled.

## Product promise

The normal run should require only a GitHub repository URL. Public repositories can be inspected without connecting GitHub. Private repositories require GitHub authorization. After the account has an AI provider configured, a user should not have to provide a deployed URL or manually type build/start commands for supported projects.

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

The planner is unconfigured unless all three server-side values are set: `TESTATLAS_AI_PROVIDER=openai`, `TESTATLAS_AI_MODEL`, and `TESTATLAS_OPENAI_API_KEY`. Supply the key via a private `.env` file for local development or a secret manager in deployment; `.env.example` contains only commented placeholders. This initial configuration is shared by the server, not user-selectable or per-user. Never include provider keys in repository API requests.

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

The inspect/discover/plan flow is not a preflight: no repository is cloned, no dependency is installed, no configuration or script is evaluated, and no repository code is executed. The `/plan` endpoint combines the bounded commit-pinned discovery flow with the planner and returns natural-language candidates tied to that repository and commit. The optional initial provider supports one server-wide OpenAI model configured by environment variables; without complete settings, the endpoint returns `503`. The settings are secret-masked and the configured client is closed during app shutdown. This is not a user-selectable provider feature: authentication, per-user credential entry/storage, and per-user model settings are still missing, and no live provider has been called. The planner sends at most 40 modules and 48 KiB of serialized path-derived metadata, has no tools or source-code access, and returns proposals that are not executable tests. A backend-neutral, fail-closed runner request/result contract and security threat model are implemented, alongside a separate experimental offline Docker setup adapter; hosted test execution remains disabled. A pure run lifecycle model validates commit-pinned identity, legal monotonic transitions, cancellation, and terminal states; it is not connected to persistence or a queue. The initial `/dashboard` page renders an accessible per-module test-count graph, exact status counts, and expandable test lists when supplied a typed result source; its default source intentionally shows no results because planning output is not connected to persisted run/test records, and execution is not implemented. Do not connect real result data until authentication and tenant-scoped authorization exist. Private-repository authorization, execution orchestration and runtime evidence capture remain future work. The authenticated run workflow persists plans and preflight setup outcomes, and verified test results/evidence from the dedicated execution worker. See the [runner threat model and enablement gates](docs/runner-threat-model.md) and the [fixture setup evidence](docs/fixture-setup-evidence.md).

See [Phase 1 scope and acceptance criteria](docs/phase-1-scope.md), [runner threat model](docs/runner-threat-model.md), [fixture setup evidence](docs/fixture-setup-evidence.md), and [implementation TODO](TODO.md).

## Important boundary

A run reports what TestAtlas discovered and tested, plus items blocked or left uncovered. It does not claim complete coverage of every possible behavior. Repository code is untrusted and must execute only in a constrained disposable environment .

