# TestAtlas

**AI-assisted testing for GitHub repositories.** The product goal is to accept a repository link, discover and test supported applications, and report failures with evidence. The current implementation provides safe repository inspection, static setup inference, bounded commit-pinned path-only module discovery, an immutable candidate-test contract, an isolated bounded PydanticAI planner component, and an initial server-rendered dashboard graph; source analysis, app-level provider wiring, execution, persisted run data, and production dashboard integration remain future milestones.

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

The current inspection endpoint is `POST /api/v1/repositories/inspect`. Example body:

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

This is not a preflight: no repository is cloned, no dependency is installed, no configuration or script is evaluated, and no repository code is executed. An immutable candidate-test schema bounds natural-language goals, assumptions, steps, assertions, confidence, expectation basis, and evidence; each batch is tied to the discovered inventory's repository and commit and rejects unknown modules. A separate PydanticAI planner service accepts an injected model, supplies at most 40 modules and 48 KiB of serialized path-derived metadata, validates structured proposals, and rebinds them to the trusted inventory. It has no tools or source-code access, and its proposals are not executable tests. The app does not yet select a provider or collect credentials, and no live provider has been called. A backend-neutral, fail-closed runner request/result contract and security threat model are implemented, but there is no Docker executor and execution remains disabled. A pure run lifecycle model validates commit-pinned identity, legal monotonic transitions, cancellation, and terminal states; it is not connected to persistence or a queue. The initial `/dashboard` page renders an accessible per-module test-count graph, exact status counts, and expandable test lists when supplied a typed result source; its default source intentionally shows no results because run persistence, generated tests, and execution are not implemented. Do not connect real result data until authentication and tenant-scoped authorization exist. Private-repository authorization, run persistence/orchestration, and runtime evidence capture remain future work. See the [runner threat model and enablement gates](docs/runner-threat-model.md) and the [fixture setup evidence](docs/fixture-setup-evidence.md).

See [Phase 1 scope and acceptance criteria](docs/phase-1-scope.md), [runner threat model](docs/runner-threat-model.md), [fixture setup evidence](docs/fixture-setup-evidence.md), and [implementation TODO](TODO.md).

## Important boundary

A run reports what TestAtlas discovered and tested, plus items blocked or left uncovered. It does not claim complete coverage of every possible behavior. Repository code is untrusted and must execute only in a constrained disposable environment .
