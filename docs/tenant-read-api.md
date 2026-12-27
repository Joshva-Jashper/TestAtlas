# Opt-in tenant identity and saved plans

The application now has a separate `/api/v2` boundary:

| Endpoint | Result |
| --- | --- |
| `GET /api/v2/me` | Server-verified Supabase user UUID only |
| `GET /api/v2/runs?limit=50&before=UUID` | That user's PostgreSQL saved-plan page and next cursor |
| `GET /api/v2/runs/{run_id}` | That user's exact saved plan; unknown and foreign IDs both return 404 |
| `GET /api/v2/runs/{run_id}/bundle` | Owner-authorized pytest/Playwright ZIP for that exact plan |
| `POST /api/v2/runs` | Create an owner-scoped plan from a public GitHub URL |

These routes are disabled by default. [Development runtime settings](supabase-runtime.md)
can configure Auth and PostgreSQL without a custom entry point. Alternatively,
trusted application construction can supply
`tenant_identity_verifier` and `tenant_postgres_connection_factory` to `create_app`.
The first uses the staged Supabase verifier; the second supplies fresh transactional
PostgreSQL connections. Configured and injected tenant components cannot be mixed.
Supplying only a verifier enables identity lookup but leaves plan storage unavailable.
Do not expose this partial integration as a complete multi-user deployment.

The bearer header is the only identity input. Missing/invalid credentials produce
401 with a Bearer challenge, while unconfigured or unavailable services produce 503.
Duplicate Authorization headers are rejected. Legacy HTTP Basic authentication is
never a fallback. User metadata, query parameters and caller-submitted owner IDs do
not select the storage owner: the API constructs an owner-bound store from the
Auth-server-verified UUID. Cross-owner cursors return the same 404 as unknown cursors.

Storage errors return fixed messages rather than database exception details. Responses,
including validation/authentication failures, use no-store/no-referrer and vary by
Authorization. Invalid page limits/UUIDs retain normal bounded validation errors.
The creation body accepts only `repository_url`.
Creation additionally requires explicit `tenant_plan_creation_enabled=True` during
trusted app construction; supplying read-only configuration never enables writes.
The server validates the URL,
resolves a pinned commit, reads bounded setup/tree metadata and builds its own smoke
plan before saving it through the authenticated owner's PostgreSQL store. Request
owner IDs, provider/GitHub credentials and arbitrary plan definitions are rejected.
Private repositories remain unsupported on this intake path. Repository failures
and planning deadlines do not save a partial plan; blocked setup profiles remain
reviewable saved plans, not successful execution. Cross-origin browser changes are
rejected. No repository scripts, model calls or workers run during creation.

Creation returns 201 only after the database transaction completes. Connection
factories must configure appropriate database connection/query timeouts. If a
connection fails after a commit, its acknowledgement can be uncertain; creation is
not idempotent and has no automatic retry. Inspect the owner's run list before
explicitly resubmitting after an ambiguous failure. No tenant execution, source
planning, private intake or migration endpoint is added here.

## Local bundle downloads

The bundle endpoint uses the same owner-bound PostgreSQL lookup as plan reads before
calling the existing platform-owned exporter. It requires tenant read configuration,
not the separate plan-creation flag. Missing and foreign IDs both return
404, without an attachment. Export failures or ZIPs over 8 MiB return a fixed 503
instead of a download. The size check limits returned content, not peak generation
memory. Downloads use a run-UUID attachment filename, ZIP content type, no-sniff,
no-store, no-referrer and Authorization variance. No temporary sharing link or
unauthenticated download path is issued.

The archive contains the exact saved `plan.json`, generated pytest/Playwright files,
requirements and local run instructions. Request authentication tokens are not part
of the archive. Repository names, module paths and reviewed definitions may still be
private; this is an authorized export, not an anonymization service. Downloading
does not execute tests or certify that expectations are complete or passing.
Follow the included guide in an authorized local test environment. The downloaded
suite does not upload results to TestAtlas.

API checks cover headers, exact plan identity, generated Python syntax, token omission,
authentication, missing plans and export/size errors. The PostgreSQL HTTP scenarios
exercise both owners, foreign/unknown denial and create-to-download identity through
real storage. Both operator and tenant bundle routes use the unified owner-scoped PostgreSQL store.

The operator dashboard and `/api/v1` use the configured owner in Supabase PostgreSQL. Login/registration,
OAuth, refresh/logout, email-verification policy, evidence/download ownership and
complete multi-user UI and hosted worker acceptance still need implementation. Legacy owner access must be
disabled or separated before a shared tenant deployment is activated. No PostgreSQL data
is imported and no real Supabase user/session is created by these tests.

API checks use the actual verifier with mocked Auth transport. The disposable
PostgreSQL job additionally exercises two identities through real HTTP handlers and
the actual PostgreSQL store using privileged test connections, proving that API/store
owner predicates still restrict reads when the connection bypasses database RLS.
Hosted Supabase login, JWT verification by the service and end-to-end user journeys
remain separate acceptance requirements.
