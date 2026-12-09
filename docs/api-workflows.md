# Reviewed API resource workflows

TestAtlas can compile an explicit API workflow into its platform-owned Python Playwright/pytest
runner. One workflow creates a disposable resource, checks/updates/removes it, and attempts a declared
DELETE cleanup if the created ID is available. No model call is required. OpenAPI mutation operations
alone do not generate payloads or authorize mutations: this profile requires a reviewed workflow.

## Declare and review

Copy [the example](../examples/testatlas.api.json) to `testatlas.api.json` in the target repository.
Adapt its collection path, synthetic JSON data, response statuses and literal response checks, then
commit it. The example performs:

1. POST `/api/items`, expect 201, capture the response's top-level `id` and check `name`.
2. GET `/api/items/{id}` and verify the created name.
3. PUT the captured item and verify the updated name.
4. PATCH the captured item and verify another name change.
5. DELETE the captured item and expect 204.
6. GET the same item and expect 404.

It separately declares final cleanup at the same resource path, accepting DELETE 204 or 404. That
cleanup still runs after a failed intermediate check when the resource ID was captured. A matching
cleanup response is not independent proof that data was deleted; include an explicit absence check
when that behavior matters. Use a disposable authorized application with disposable test data.

Run **Analyze source at this commit**, inspect the deterministic proposal, and select the workflow
under **Compile reviewed tests**. Review the complete normalized workflow and mutation/cleanup side
effects before compiling. Compilation creates a new immutable plan and does not execute it. Existing
revision/digest checks, authenticated APIs, UI/API graphs and execution controls apply unchanged.
The workflow is one test case with ordered request steps; six requests are not six independent tests.

`testatlas.api.json` is read at the pinned commit under the existing bounded source-analysis profile.
Each workflow becomes a cited contract fact and module. Optional BYOK planning may propose that same
fact/expectation but cannot replace the declared request program with generated Python or JavaScript.
Exports contain the same data and fixed interpreter as hosted execution. Exported tests require the
operator to supply and isolate their own authorized target; exporting does not create a sandbox.

## Supported schema

The document has `version: 1` and up to ten uniquely identified `workflows`. Each workflow contains
`id`, `title`, optional `requires_bearer`, `steps`, and `cleanup`:

```json
{
  "id": "create-and-check",
  "title": "Create and inspect one item",
  "steps": [
    {"method":"POST","path":"/api/items","expected_status":201,
     "body":{"name":"draft"},"capture_id_from":"id"},
    {"method":"GET","path":"/api/items/{id}","expected_status":200,
     "json_equals":{"name":"draft"}}
  ],
  "cleanup":{"path":"/api/items/{id}","expected_statuses":[204,404]}
}
```

- Two to eight request steps, including a first successful POST with a required JSON body and one
  `capture_id_from` property name. Its expected status must be 2xx. Subsequent methods are GET, PUT,
  PATCH or DELETE. Later steps may expect any explicit HTTP status, including 404.
- The first path is a concrete ASCII path under the selected application origin. All later paths
  and cleanup must be exactly that collection path (without its trailing slash) plus `/{id}`.
  Cross-collection requests, URL/query/fragment templates, encoded characters and dot segments are
  rejected. Capturing another ID or issuing a second POST is unsupported.
- POST/PUT/PATCH require a flat JSON object; GET/DELETE cannot have a body. Bodies and `json_equals`
  allow at most ten properties with scalar string/integer/boolean/null literals. Names are 1–80
  characters, strings at most 200 characters, and integers within the exact JSON safe-integer range.
  Floats, nested payloads, expressions, body substitutions, raw headers and code are unsupported.
- `json_equals` checks that each declared top-level property exists and has the exact literal type
  and value. Additional response properties are allowed. An integer `1` does not satisfy `true`.
  No `json_equals` means status-only validation for that step, except ID capture on the first step.
- JSON validation requires an `application/json` object and reads at most 64 KiB for validation.
  Duplicate properties, malformed/non-finite JSON and unsupported captured IDs fail closed. IDs must
  be string/integer scalars containing 1–80 ASCII letters, digits, underscores or hyphens. A missing,
  ambiguous or unsafe ID is never substituted into a cleanup URL.
- Cleanup always uses DELETE and a unique list of one to three accepted 2xx/404 statuses. These are
  response expectations, not a claim that asynchronous deletion has completed. No automatic retries.
- Each normalized workflow is at most 3,500 bytes. Existing source, suite-size, request timeout,
  execution deadline, memory and artifact limits also apply. Responses may reach the runner before
  the JSON size check; container resource limits remain the isolation control.

## Execution and credentials

Every workflow uses one fresh Playwright APIRequestContext for its requests and cleanup. Request paths
stay under the selected origin and redirects are not followed, including during cleanup. No raw
response bodies or captured resource IDs are deliberately written to structured results.

Set `requires_bearer: true` to require one [execution-only bearer token](test-credentials.md) for that
workflow's saved API test ID. The token applies to its declared requests and cleanup, not other tests.
Credential-bearing attempts retain the restricted evidence policy: no raw captures, dynamic failure
text or response contents, with normalized structured observations and minimal host-generated JUnit.
Provider/model keys and adapters remain separate from test credentials.

Cleanup runs after primary checks, including failures, when an ID was captured. If the creation
response fails before a usable ID is available, cleanup is recorded unavailable and no guessed DELETE
is sent. The application may still have created data; container teardown remains necessary. An
execution deadline, process failure or forced cancellation can prevent application-level cleanup;
existing worker teardown/reconciliation protections still apply. Cleanup errors do not overwrite
the original failed request step.

## Results

Structured results expose completed step count, failed step (for example `step:2:GET:json`), the failed
or last completed request's HTTP status, and separate cleanup status/HTTP code. A cleanup-only failure
preserves all completed steps and has no primary failed-step label. A passed workflow requires every
step, the declared initial/final statuses, no failed step and a matching cleanup response. Contradictory
or incomplete metadata cannot produce a passed result.

The dashboard and explanation API show these observations without declaring a root cause. API
resource cleanup is distinct from `cleanup_confirmed`, which describes worker/container teardown.
A failed resource DELETE fails the test even when container teardown succeeded. Ordinary private
JUnit may contain request/error context; credential-bearing runs use minimal sanitized reports.

Still unsupported: inferred business workflows, arbitrary OpenAPI mutation compilation, multiple
resources/IDs, nested or templated payloads, general schema/value assertions, OAuth/MFA, cleanup
retries, external application execution and production multi-tenant orchestration.
