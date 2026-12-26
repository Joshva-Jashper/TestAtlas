# Opt-in tenant identity and saved-plan reads

The application now has a separate read-only `/api/v2` boundary:

| Endpoint | Result |
| --- | --- |
| `GET /api/v2/me` | Server-verified Supabase user UUID only |
| `GET /api/v2/runs?limit=50&before=UUID` | That user's PostgreSQL saved-plan page and next cursor |
| `GET /api/v2/runs/{run_id}` | That user's exact saved plan; unknown and foreign IDs both return 404 |

These routes are disabled by default. Trusted application construction can supply
`tenant_identity_verifier` and `tenant_postgres_connection_factory` to `create_app`.
The first uses the staged Supabase verifier; the second supplies fresh transactional
PostgreSQL connections. There are no new environment settings or saved credentials.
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
Only read operations exist; there is no tenant plan creation, execution or migration
endpoint in this slice.

The legacy dashboard and `/api/v1` remain on single-owner SQLite. Login/registration,
OAuth, refresh/logout, email-verification policy, evidence/download ownership and
worker/child-record migration still need implementation. Legacy owner access must be
disabled or separated before a shared tenant deployment is activated. No SQLite data
is imported and no real Supabase user/session is created by these tests.

API checks use the actual verifier with mocked Auth transport. The disposable
PostgreSQL job additionally exercises two identities through real HTTP handlers and
the actual PostgreSQL store using privileged test connections, proving that API/store
owner predicates still restrict reads when the connection bypasses database RLS.
Hosted Supabase login, JWT verification by the service and end-to-end user journeys
remain separate acceptance requirements.
