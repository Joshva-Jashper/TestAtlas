# Workspace diagnostics

Open **Queue & workers → Workspace diagnostics**, or use the owner-authenticated
`GET /api/v1/runs/workspace/status` endpoint. Run execution controls link directly
to this view. It combines configuration presence,
recent queue contact, shared-slot/cleanup observations and evidence capacity. It
never starts setup/execution, claims/releases a lease, repairs a schema, changes
storage policy or contacts GitHub, an AI provider or Docker.

`/health/live` remains a public process-liveness check. Its success does not establish
worker availability. Workspace diagnostics require normal owner authentication,
return private `no-store`/`no-referrer` responses and remain disabled with run access.
They do not expose database paths, provider URLs/keys, backend representations,
signing secrets or worker/daemon identities.

## Interpret the response

The fixed response scope is `configuration_and_saved_observations`.
`runtime_verified` and `admission_guaranteed` are always **false**. The execution
assessment is an operator observation, not a promise that a request will be admitted:

| Assessment | Meaning |
| --- | --- |
| `attention_required` | Evidence capacity is exhausted/over limit, saved cleanup needs reconciliation, or worker contact has clock uncertainty. Review the accompanying reasons. |
| `busy` | The shared worker slot is reserved. Inspect active work; a stale/unobserved owner may need recovery. |
| `configuration_observed` | An immediate backend and policy are present, or a queue consumer reported recently. Runtime behavior, profiles, dependencies and cleanup have not been probed. |
| `no_execution_route_observed` | No immediate execution configuration and no recent queue consumer were observed. Planning and saved-result review remain separate capabilities. |

Setup/preflight and immediate execution configuration are reported independently.
Backend/policy **presence** is not their validation: no daemon, image, cache, browser,
network, security profile or filesystem-permission probe is performed. Queue contact
uses the existing bounded 15-second observation window; it is not proof that its
consumer can execute this particular run. Future timestamps require clock review.

Capacity shows the current byte limit/revision, bytes used/available, file count and
over-limit flag. Exactly-full capacity needs attention even when `over_limit` is false.
The optional evidence-sharing flag describes configured signing only; disabled sharing
does not disable ordinary authenticated artifact downloads or imply worker failure.

Read-only PostgreSQL connections collect queue and capacity snapshots independently.
They cannot recreate a removed database or silently insert a missing policy row.
Failures reading required queue/capacity snapshots produce a bounded 503 diagnostics
error. The worker page additionally needs job/recovery-audit reads; failures there use
the same fixed 503 explanation. This is not a comprehensive database integrity audit
and does not repair storage.
Application startup never creates or repairs schema. Migrations provision tables; startup only inserts a missing owner storage-policy row.

## Recovery actions

The dashboard gives reason-specific guidance and links to worker/recovery guidance,
the evidence storage page and diagnostics JSON. No recovery mutation is exposed by this view.

- Configure a dedicated worker and approved policies before expecting execution.
  Public credential-free jobs may use the queue. Private and credentialed runs need
  immediate execution with fresh request-only credentials.
- Inspect active work and the original daemon before applying the existing
  [operator reconciliation procedure](operator-reconciliation.md). Stale contact,
  missing contact or diagnostics refresh never releases a lock.
- Review [evidence capacity](evidence-storage.md) and the explicit
  [retention procedure](evidence-retention.md) if capacity is exhausted. Diagnostics
  do not purge evidence or raise quotas automatically.
- Use [backup/recovery](database-backup.md) for an unavailable store, and review
  clocks before relying on future-dated contact.

Actual setup/execution requests recheck their own admission rules and persist their
real blockers/results. Observations may change immediately after this response.
The page's existing idle polling refreshes its observations; these diagnostics do
not close independent sandbox review or clean-host deployment acceptance gates.
