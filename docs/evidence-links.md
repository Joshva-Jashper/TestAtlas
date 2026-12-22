# Short-lived evidence download links

The authenticated run API can issue a link granting temporary read access to one
saved artifact. Anyone holding that link can download that file until expiry;
the link grants no access to plans, other artifacts or the private dashboard.
Link issuance is an explicit owner action. Normal authenticated downloads remain
available independently of this feature.

## Owner dashboard

Open a saved run and expand **Manage short-lived evidence links** beside a file in
**Results & evidence**. Opening controls loads only link metadata; it does not create
a download capability. Choose 30 seconds to five minutes, authorize sharing this file,
and select **Create temporary download link**. Use **Copy link** to copy it explicitly.
The full URL is displayed only for this response; history cannot recover it.

Hide the link or close its controls to remove it from the page without revoking it.
Page transitions clear it too, and its expiry timer removes the displayed URL. Active
run polling pauses while a generated URL is shown. No capability is written to browser
storage, owner-page URLs, or history metadata. Hiding does not erase a previously
copied clipboard value or revoke the link. Use **Revoke link** in history to prevent
new redemptions, and refresh history to confirm status after uncertain requests.

History shows active/expired/revoked metadata with bounded pagination. History and
revocation remain usable after evidence retention or with link signing disabled;
new issuance is unavailable in those states. A metadata status alone cannot prove
that retained bytes or a signing key are still available. Signed capabilities and
the existing verification/registration protocol are unchanged.

## Configuration and API

Set `TESTATLAS_ARTIFACT_LINK_SECRET` to a private random secret of 32..256 characters,
separate from `TESTATLAS_RUN_ACCESS_TOKEN` and all provider/test credentials. Use the
same signing secret **and run database** across service instances. Leaving it unset disables issuance
and redemption (503). Configuration requires run access and rejects reuse of its
password as the signing key; configuration error strings hide input values.

Create a link using ordinary run authentication:

```http
POST /api/v1/runs/{run_id}/executions/{attempt_id}/artifacts/{artifact_id}/link
Authorization: Basic ...
Content-Type: application/json

{"lifetime_seconds":120}
```

The lifetime defaults to 120 seconds and must be an integer from 30 to 300. The
response contains `link_id`, `download_url` (a relative URL) and an absolute UTC `expires_at`.
The URL has the form `/evidence-download#grant=...`. It does not contain the owner's
password or signing secret. Issuance checks run/attempt scope, purge status and
stored size/hash integrity before signing.

## Browser and non-browser downloads

Open the returned URL in a browser. The small download page immediately removes
the fragment from the address bar and offers a **Download evidence** button. Its
script redeems the capability by sending `Authorization: Bearer ...` to
`POST /api/v1/evidence-downloads`. No owner login is required in that browser.

The fragment is not sent in HTTP URLs. The page uses no cookies, local/session
storage, analytics or external resources; it omits ambient credentials and
referrers on its fetch. A hash-based Content Security Policy allows only the fixed
bridge script and same-origin connection. Responses use `no-store` and
`no-referrer`. The download is an attachment with a bounded safe filename.

Non-browser clients can extract the capability after `#grant=` and send it in the
same Bearer header to the redemption endpoint. Do not move it into a query string
or path. Protect the returned link and issuance response as temporary credentials;
avoid logging response bodies or authorization headers. Deployment still requires
TLS and appropriately configured logs. The capability's signed payload is
readable, containing identifiers/digests rather than file contents.

## Expiry, scope and revocation

The fixed HMAC-SHA256 capability binds the run, attempt, artifact, complete artifact
metadata digest, issuance/expiry times, version and a random nonce. Signatures are
verified before claims are parsed. Encoding, claims and TTL are bounded; expired
or future-dated capabilities are rejected with a fixed 401 message. There is no
algorithm selection supplied by a client.

Each redemption rechecks scope, metadata, current purge state and actual file
integrity. Metadata changes invalidate the grant; corrupt files return 502 and
known purged files return 410. Wrong origins are rejected. The ordinary private
API still requires its original authentication and does not accept this grant.

Capabilities are reusable during their short lifetime; they are not single-use.
New version-2 grants require a matching, unrevoked issuance record on every redemption.
The database stores the random link ID, run/attempt/artifact scope, a digest of signed
claims, issuance/expiry times and a revocation timestamp. Bearer capabilities and
signing keys are never stored. Rotating the signing secret revokes all prior grants.
Rotating only the run-access password does not revoke existing grants. Restarting
with the same signing key preserves valid grants until their original expiry.
Purging evidence invalidates new reads, but cannot retract bytes already read or
downloaded. Owner-scoped link history and individual revocation are available through
the API below and the owner dashboard controls. Tenant-specific permissions remain
future work. Ordinary authenticated artifact downloads remain available independently.


## List and revoke individual links

Use ordinary owner authentication for both operations:

- `GET /api/v1/runs/{run_id}/executions/{attempt_id}/artifacts/{artifact_id}/links`
- `POST /api/v1/runs/{run_id}/executions/{attempt_id}/artifacts/{artifact_id}/links/{link_id}/revoke`

History returns `links` with `link_id`, `issued_at`, `expires_at`, `revoked_at` and
`status` (`active`, `expired` or `revoked`). These history timestamps are Unix seconds;
`revoked_at` is null until revocation. Lists contain at most 50 entries, ordered by
issuance time and link ID descending. Pass the returned `next_before` as the `before`
query parameter for the next page; it is null at the end. Cursors are scoped to the
same artifact. No history entry contains a download URL or token. A link ID alone
cannot download an artifact. Lifecycle status does not promise that the signing key
or underlying artifact is still available; key rotation and purge are checked separately.

Revocation is durable and idempotent: repeating it returns the original timestamp.
The response contains `link_id`, `revoked_at` and `status: "revoked"`. Another link
for the same file continues working, and ordinary owner downloads are unaffected.
Wrong run/attempt/artifact scope or unknown IDs return 404. Bearer grants cannot list
or revoke links. Cross-origin mutations remain blocked.

Revocation prevents new redemptions after its database commit. An already-authorized
read/download may finish; previously downloaded bytes cannot be recalled. History
and revocation remain available after evidence expiry/purge and while link signing
is disabled. Issuance and redemption still return 503 when signing is disabled.
The metadata audit remains stored independently of evidence-byte retention.

If registration fails, issuance does not return a capability. Missing or mismatched
registration records cause version-2 redemption to fail closed with the same 401
message used for revoked/expired grants. Revocation is visible to other service
instances sharing the database and survives restarts with the same key/database.

## Upgrade compatibility

New links use version 2 and a separate fixed HMAC signing domain. The verifier still
accepts valid legacy version-1 links until their original expiry (at most 300 seconds).
Legacy links have no issuance records and cannot be listed or individually revoked;
rotating the signing secret invalidates them along with all other prior links. A
version-2 grant cannot downgrade into the legacy path by removing its registry row
or changing its signed version. Upgrade all service instances before using the new
issuance path; older instances cannot redeem version-2 links.

Validation covers independent-link scope, pagination, idempotence, legacy expiry,
registration failure/mismatch, durable revocation across restarts/shared instances,
purge behavior and owner-only access. The browser fixture verifies a revoked link
fails while another grant continues downloading the same evidence.
