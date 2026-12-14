# Reviewed API contracts to executable Playwright tests

Saved source-backed proposals can now become a separate immutable executable run. TestAtlas compiles
contract **data** into its own Python Playwright/pytest template. Model-authored steps and repository
code are never copied into executable Python. No model call or API key is needed to compile or run.

## Dashboard flow

1. Open a saved run and analyze its pinned source. Review the contract evidence and proposals.
2. Under **Compile reviewed API tests**, select supported checks and review their HTTP status and
   JSON shape. Unsupported proposals remain visible with a manual-design blocker.
3. Confirm review of assertions, server paths, application state and GET side effects. Create the
   executable contract run. This saves a new run; it does not start an application or alter the source run.
4. Download the executable bundle, or select **Start isolated execution** on the new run. Hosted
   execution uses the existing dedicated Docker worker and still fails closed if none is configured.
5. Read actual statuses and JSON failure paths on the dashboard. Cancel active execution using its
   control. Active pages refresh every three seconds; terminal attempts retain private evidence.

Automatically inferred [static HTML input flows](automatic-ui-discovery.md) keep an assumption
basis and produce `interaction` runs. They do not become documented requirements.

The new run stores the source run, analysis ID, proposal revision digest and per-test source URL,
locator, content digest, fact ID and proposal ID. It keeps the same repository commit/setup. Refreshing
source analysis does not mutate a compiled run or earlier execution evidence. The database transaction
rejects compilation if the reviewed analysis or proposals changed before saving.

## Supported executable subset

- Explicit documented GET contracts already eligible for automatic proposals: no unresolved auth
  (a single declared HTTP bearer scheme is supported with an execution-only token),
  unsupported required request parameters or bodies.
  [Bounded typed query parameters](query-contracts.md) and
  [path identifiers](path-contracts.md) are supported after explicit review. Compiled routes must be concrete ASCII paths with
  no encoded characters, dot segments or URL-authority tricks. Server prefixes remain a review item.
- One explicit success status, including statuses other than 200. Redirects are disabled.
- An absent content declaration produces a clearly labeled **status-only** check.
- A single `application/json` response with an explicit supported schema checks Content-Type, valid
  JSON, root/property/item types, required properties and declared array length bounds. Optional properties are checked when present;
  nested required fields apply when their parent object is present. Additional properties are allowed.
- Types: object, array, string, number, integer, boolean and null. Arrays support a single explicit
  `items` schema and optional integer `minItems`/`maxItems` bounds from 0 to 1000. Every item is checked;
  a type-only array remains a type-only check. Empty arrays satisfy item schemas unless a positive
  minimum is declared. Nested array/object item shapes share the same depth/node budgets.
  Scalar schemas also support bounded `enum`, string `minLength`/`maxLength` and numeric
  `minimum`/`maximum`; see [scalar contracts](scalar-contracts.md).
  Booleans are not numbers; integral JSON numbers
  such as `1.0` satisfy integer checks. Decimal parsing avoids float overflow for large exponents. Descriptive title/description/example metadata adds no assertions.

The schema subset rejects unimplemented constraints instead of silently dropping them: references,
formats, nullable/union schemas, tuple/boolean item schemas, uniqueness/contains constraints,
exclusive/numeric-multiple bounds, patterns, composition and
`additionalProperties` rules need further compiler support. Limits are 25 selected tests, 40 shape
nodes, four nested object-property/array-item levels, 100-character nonempty property names and 64 KiB of JSON for
validation. Complex or truncated/redacted contract evidence cannot compile. Mutation operations remain
unsupported in OpenAPI compilation. [Explicit API resource workflows](api-workflows.md) support a
separate reviewed CRUD profile. Credentials and business rules are not inferred by this compiler. Explicit
[UI contracts](ui-interaction-tests.md) now provide a separate supported interaction subset.

## Results and evidence

The same isolated runner uses Playwright's request context for API calls and pytest assertions.
It reports the actual HTTP status, expected status, JSON-shape match, duration and a bounded failure
path such as `$/id:missing`, `$/items/2/id:expected_integer` or `$:min_items`; scalar rules report checks such as `$/state:enum` or `$/quantity:minimum`. A missing field is an observed assertion
failure, not proof of an application defect or a root-cause diagnosis.

The coordinator checks results against the immutable plan, including its declared success status
and the required JSON-shape observation. Old smoke plans still require HTTP 200 and a visible body
for UI cases. Application code cannot write the separate runner's evidence filesystem. API response
bodies and values are not persisted in observation files; property names and test metadata can still
be sensitive. Evidence remains authenticated and subject to existing size and cleanup controls.

## API

Use the existing authenticated saved-run endpoints:

- `GET /api/v1/runs/{source_run_id}/compilation` returns the analysis ID, proposal digest, supported
  executable preview for each proposal, or a manual-design blocker.
- `POST /api/v1/runs/{source_run_id}/compile` accepts the exact reviewed revision:

```json
{
  "analysis_id": "uuid-from-preview",
  "proposal_digest": "64-character-digest-from-preview",
  "case_ids": ["selected-proposal-id"],
  "reviewed": true
}
```

The 201 response is a new saved run. Unsupported/unreviewed selections return 422; stale revisions
return 409; failures never partially save a run. Use that new run's `/bundle`, `/executions`,
`/executions/latest` and evidence routes normally. No arbitrary source-code upload or execute endpoint
is introduced. Hosted worker security review and production deployment gates remain unchanged.
