# Source-backed planning and bring-your-own model

Saved runs now have a separate reviewable source-analysis and test-proposal workflow. Proposals do
not change the executable smoke suite, count as execution, or execute AI output. A separate
[reviewed compiler](contract-tests.md) can create an executable run from supported GET contracts.
Open a saved run at `/dashboard/runs`, select **Analyze source at this commit**, and review the
excerpts, warnings, contract facts, and deterministic proposals before choosing an AI provider.

## What is analyzed

All GitHub reads use the saved run's full commit SHA and GitHub's fixed API origin. The existing
bounded recursive tree supplies regular files only. Selection prioritizes `openapi.json` and
`swagger.json`, then root README/requirements and `docs/requirements.md`, then recognized source
files from the discovered module map. At most eight files of 24 KiB each are read; hidden,
credential-related, vendor and dependency paths are excluded. Paths over 512 UTF-8 bytes are
excluded. Missing/oversized files and omitted eligible files are reported. File contents are checked
against GitHub's blob hash. Source is parsed as data; it is never imported or executed.

The initial profile supports:

- OpenAPI 3.0/3.1 **JSON**: explicit HTTP methods, concrete paths and one explicit success status.
  References are not fetched or resolved; ambiguous success responses, default/wildcard success
  profiles and duplicate JSON keys do not establish contract expectations.
- `testatlas.ui.json`: explicit bounded [UI flow contracts](ui-interaction-tests.md), with typed
  controls/actions/assertions and pinned evidence. They do not infer selectors or business behavior.
- Python: literal route decorators found through a bounded AST. These describe implementation
  observations; router prefixes, framework semantics and actual behavior remain unverified.
- Static root/public HTML: [inferred field-edit observations](automatic-ui-discovery.md), with
  explicit behavior/path assumptions and conservative exclusions. No browser exploration.
- Other selected source and documentation: bounded excerpts with pinned links and content digests.
  No JavaScript semantic analysis, YAML contracts, browser exploration or business-rule inference.

Analysis contains up to 40 modules, 64 facts and 80 evidence entries. The model context is capped
at 48 KiB; oversized inputs fail before contacting a provider rather than silently dropping evidence.
The agent has no tools and one request, with a 4,000 output-token request setting and usage guards.
Provider-specific token accounting and structured-output support can differ.

Conservative deterministic proposals are available without an AI key for simple contract GETs:
no unresolved auth, required parameters, request bodies or path substitutions. They still need
human review, a server URL, application state and a side-effect check before execution.

## Provider selection

Each AI request requires an exact model ID, a key belonging to that provider, and explicit source
sharing consent. Model names are free text; there is no hardcoded model catalog or provider lock-in.
The chosen model must support the structured output/tool schema used by PydanticAI. A valid key
for another provider, unavailable model or incompatible model returns a bounded error and preserves
the previously saved proposals. Provider compatibility is not a promise that every model works.

| Provider ID | Protocol |
| --- | --- |
| `openai` | OpenAI Chat; optionally Responses |
| `anthropic` | Native Anthropic |
| `google` | Native Google Gemini API |
| `openrouter`, `groq`, `deepseek`, `together`, `xai` | OpenAI-compatible Chat; Responses only if supported |
| Admin-defined ID | Approved OpenAI-compatible HTTPS endpoint |

Administrators can register additional endpoints in the server environment, for example:

```dotenv
TESTATLAS_AI_COMPATIBLE_ENDPOINTS={"company-model":"https://models.example.com/v1"}
```

URLs must use HTTPS, contain no credentials/query/fragment, and use a unique provider ID. This
supports custom hosted or self-hosted services behind HTTPS. Request bodies cannot supply or
change a base URL. The server administrator is responsible for approving endpoints and controlling
network access. Calls disable environment proxy inheritance, redirects and SDK retries. No fallback
uses an ambient provider key or silently switches to another model.

## Credentials and data

Keys are request-scoped. They are excluded from request model dumps/repr, database writes,
proposal responses, generated suites and containers. Validation responses strip submitted values;
provider exception text is never returned. The dashboard clears its password field on submission,
uses same-origin authenticated requests, and does not write keys to browser storage. SDK/HTTP
clients close after the request. There is no remembered-key vault or tenant credential management.
Deploy behind HTTPS and disable request-body/header logging in infrastructure and telemetry.

The service sends selected source evidence, facts and module metadata to the chosen provider
only after consent. Known token patterns and PEM private-key blocks receive best-effort redaction;
this is **not a complete secret scanner**. Review excerpts before sharing. Provider retention and
billing follow the user's provider account. Source evidence and proposals are private PostgreSQL data
under the existing single-owner access token; production tenant isolation and retention remain work.

Model output must cite included evidence from the same source module. A documented expectation
must exactly match an included API-contract fact, its sole assertion and its evidence ID. Code
observations cannot establish intended behavior. Other expectations must be marked assumption or
clarification-needed. Refreshing analysis atomically replaces its initial contract proposals; an AI
request finishing against an old analysis is rejected rather than overwriting refreshed results.

## Authenticated API

These endpoints use the existing `testatlas` HTTP Basic account and run access token:

| Endpoint | Result |
| --- | --- |
| `GET /api/v1/runs/providers` | Registered IDs/protocols; no keys |
| `POST /api/v1/runs/{id}/analysis` | Read pinned source, persist analysis and initial contract proposals |
| `GET /api/v1/runs/{id}/analysis` | Saved analysis and evidence |
| `GET /api/v1/runs/{id}/candidates` | Latest source-backed proposals |
| `POST /api/v1/runs/{id}/candidates` | Generate, validate and save request-scoped BYOK proposals |

Example candidate request body (substitute a real key only in the private HTTPS request):

```json
{
  "provider": "openai",
  "model": "exact-model-id-from-your-provider",
  "api_key": "your-request-only-key",
  "api_format": "default",
  "share_source_with_ai": true
}
```

The legacy public `/api/v1/repositories/plan` remains a path-only, optional server-configured
OpenAI planner. Do not send BYOK credentials there. Private GitHub authorization, richer UI/mutation test compilation, failure diagnosis and production
job/tenant controls remain outstanding.
