# Evidence-grounded execution explanations

Run dashboards now explain stored execution outcomes without requiring a model or API key.
The report separates the recorded mismatch from unconfirmed causes and gives private evidence
links and concrete investigation checks. It does not declare root causes, automatically rerun a
job, change application code, or turn a failed test into a confirmed application defect.

## What the report knows

Explanations use the immutable run definition, expectation basis, structured outcomes, last recorded
phase, reason code, cleanup state and artifact metadata. Every finding cites stable fact IDs with
pointers into the saved plan or execution record. Each case links its observation/screenshot/trace
artifacts when present. Global reports remain available through the existing execution artifact list.
Artifact contents, screenshots, traces, response bodies, console logs and network payloads are not
parsed by this explanation engine; availability of a screenshot is not visual proof of a cause.

The current rules identify:

- Recorded HTTP status differences and declared JSON failure paths.
- The reported UI action/assertion step and completed counts, checked against the saved definition.
- Non-visible bodies, request/browser failures, skipped checks and checks with no verified outcome.
- Blocked setup/configuration, failed execution phases, deadlines, cancellation and runner/evidence
  problems. These remain distinct from application mismatches.
- Cleanup requiring reconciliation. Passed checks remain passed when the execution fails during
  cleanup; the dashboard advises worker reconciliation before retrying.
- Browser inspections as observations, never functional test passes.

Assumption-based smoke/inferred tests explicitly ask users to confirm the expectation before treating
a mismatch as a defect. Documented contract differences still need investigation of the contract,
state, setup and application behavior. Invalid runner metadata is not interpreted as a planned check.
A passed test says only that its recorded check met its selected expectation; it does not establish
complete coverage or absence of defects.

## Optional bring-your-own model prioritization

The dashboard can use a selected provider and exact model ID to prioritize the most useful next
checks. Native and approved compatible providers use the existing request-scoped adapters; keys
are not remembered, stored in rankings, or sent to test containers.

This is a closed-list task: the model can select/order existing unconfirmed hypothesis IDs for up
to ten run/test scopes and cite their included execution/observation fact IDs. It cannot add new
causes, free-form diagnoses, commands, fixes or evidence. All descriptions/checks shown to users come
from the deterministic report. Unknown test/hypothesis IDs, cross-test citations and citations without
an observation/execution fact are rejected. The report remains useful if no model is configured.

Explicit consent is required before sharing structured facts and candidate options. The model input
excludes screenshots, traces, artifact URLs/content, response bodies, input values, cookies and
credentials. Names/paths in structured metadata can still be sensitive; review evidence before
sharing it. Known credential-like data and inputs above 48 KiB are rejected before any provider call.
This is best-effort pattern filtering, not a complete secret scanner. Provider retention/billing and
infrastructure request-body/header logging remain deployment concerns.

Provider clients close after the request; no retry/fallback silently selects another model. A single
bounded request has no tools, a 4,000 output-token request setting and usage guards. Unsupported
structured output, errors or timeouts preserve the prior ranking. No live provider was used in tests.

## Snapshot integrity and API

The report digest binds the version, full saved plan and execution snapshot. Optional AI rankings
are stored privately against the run, attempt, digest and provider/model identity. A reviewed digest
is required on POST. The database rechecks the snapshot in a transaction before saving; late results
cannot overwrite a changed execution. Stale/invalid cached rankings are not rendered. Raw execution
results and evidence remain unchanged.

Authenticated endpoints:

- `GET /api/v1/runs/{run}/executions/{attempt}/explanation` returns `{ "report": ..., "ai": ... }`.
  Missing attempts return 404; mismatched run/commit/outcome identity is rejected. Running attempts
  return a changing read-only snapshot and cannot request AI prioritization.
- `POST /api/v1/runs/{run}/executions/{attempt}/explanation/ai` accepts:

```json
{
  "provider": "openai",
  "model": "exact-provider-model-id",
  "api_key": "request-only-key",
  "api_format": "default",
  "share_evidence_with_ai": true,
  "report_digest": "64-character-digest-from-the-report"
}
```

The 201 response is a validated ranking, not a diagnosis. Invalid inputs/consent return 422; no
terminal hypotheses or stale snapshots return 409; oversized/private context returns 413; provider
or ranking errors return a credential-safe 502 and deadlines return 504. All routes and private
evidence links use the existing single-owner authentication and no-store responses.

Still to build: evidence-content interpretation with trustworthy citations, reproducibility/flakiness
analysis, deeper setup/network diagnostics, reviewed fix proposals, tenant controls and production
observability/retention. These reports do not replace independent sandbox security review.
